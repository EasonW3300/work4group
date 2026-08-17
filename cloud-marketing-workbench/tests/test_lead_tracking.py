from __future__ import annotations

import hashlib
from datetime import datetime

import pytest
import zxingcpp
from openpyxl import load_workbook
from PIL import Image

from backend.lead_tracking import (
    LeadTrackingNotFoundError,
    LeadTrackingService,
    hash_mobile,
    mask_mobile,
    validate_mobile,
    validate_source,
)


@pytest.fixture()
def tracking_service(app_services):
    settings, database, _provider, _service = app_services
    return LeadTrackingService(database, settings)


@pytest.mark.parametrize("mobile", ["13800138000", "19912345678", "15300001111"])
def test_mobile_validation_masking_and_hashing(mobile):
    assert validate_mobile(mobile) == mobile
    assert mask_mobile(mobile) == f"{mobile[:3]}****{mobile[-4:]}"
    assert hash_mobile(mobile) == hashlib.sha256(mobile.encode()).hexdigest()


@pytest.mark.parametrize("mobile", ["", "12800138000", "1380013800", "138001380000", "138 0013 8000", 13800138000])
def test_invalid_mobile_is_rejected(mobile):
    with pytest.raises(ValueError, match="手机号"):
        validate_mobile(mobile)


@pytest.mark.parametrize("source", ["pub_001", "wechat:2026-08-17", "A.b-c_1"])
def test_source_validation_accepts_controlled_values(source):
    assert validate_source(source) == source


@pytest.mark.parametrize("source", ["", "-starts-wrong", "含中文", "with space", "a" * 129])
def test_source_validation_rejects_uncontrolled_values(source):
    with pytest.raises(ValueError, match="source"):
        validate_source(source)


def test_qr_generation_is_idempotent_and_decodes_to_landing_url(tracking_service):
    first = tracking_service.create_qr_code("baizhi-01", "xiaohongshu", "pub_001")
    second = tracking_service.create_qr_code("baizhi-01", "xiaohongshu", "pub_001")

    assert first == second
    assert first.image_path.is_file()
    assert first.landing_url.startswith("http://127.0.0.1:8000/lead.html?qr=qr_")
    assert "&product=baizhi-01&platform=xiaohongshu&source=pub_001" in first.landing_url
    image_bytes = first.image_path.read_bytes()
    assert hashlib.sha256(image_bytes).hexdigest() == first.sha256
    with Image.open(first.image_path) as image:
        assert image.size == (512, 512)
        monochrome = image.convert("1")
        pixels = [monochrome.getpixel((x, y)) for y in range(512) for x in range(512)]
        assert set(pixels) == {0, 255}
        black_pixels = [(x, y) for y in range(512) for x in range(512) if monochrome.getpixel((x, y)) == 0]
        first_black_x = min(x for x, _y in black_pixels)
        first_black_y = min(y for _x, y in black_pixels)
        top_run = 0
        for x in range(first_black_x, 512):
            if monochrome.getpixel((x, first_black_y)) != 0:
                break
            top_run += 1
        module_size = top_run // 7
        assert module_size > 0
        assert first_black_x >= 4 * module_size
        assert first_black_y >= 4 * module_size
        assert 511 - max(x for x, _y in black_pixels) >= 4 * module_size
        assert 511 - max(y for _x, y in black_pixels) >= 4 * module_size
        decoded = zxingcpp.read_barcode(image)
        assert decoded is not None and decoded.text == first.landing_url


def test_qr_generation_changes_for_platform_or_source(tracking_service):
    first = tracking_service.create_qr_code("baizhi-01", "xiaohongshu", "pub_001")
    other_platform = tracking_service.create_qr_code("baizhi-01", "wechat", "pub_001")
    other_source = tracking_service.create_qr_code("baizhi-01", "xiaohongshu", "pub_002")
    assert len({first.id, other_platform.id, other_source.id}) == 3
    assert len({first.sha256, other_platform.sha256, other_source.sha256}) == 3


@pytest.mark.parametrize(
    ("product_id", "platform_id", "source", "message"),
    [
        ("missing", "xiaohongshu", "pub_001", "未知产品"),
        ("baizhi-01", "douyin", "pub_001", "小红书"),
        ("baizhi-01", "wechat", "bad source", "source"),
    ],
)
def test_qr_generation_rejects_unknown_context(tracking_service, product_id, platform_id, source, message):
    with pytest.raises(ValueError, match=message):
        tracking_service.create_qr_code(product_id, platform_id, source)


def test_publish_handoff_returns_path_url_and_record_id(tracking_service):
    path, landing_url, qr_id = tracking_service.get_publish_asset("baizhi-02", "wechat", "publish:42")
    assert path.is_file()
    assert qr_id.startswith("qr_")
    assert tracking_service.get_qr_code(qr_id).landing_url == landing_url


def test_lead_submission_records_once_and_uses_official_url(tracking_service):
    record = tracking_service.create_qr_code("baichuan-01", "wechat", "pub_waf")
    first = tracking_service.submit_lead(record.id, "baichuan-01", "wechat", "pub_waf", "13800138000")
    duplicate = tracking_service.submit_lead(record.id, "baichuan-01", "wechat", "pub_waf", "13800138000")

    assert first.status == "recorded"
    assert duplicate.status == "duplicate"
    assert first.masked_mobile == "138****8000"
    assert first.redirect_url == "https://rivers.chaitin.cn/product/co2hvtla60nc73dirk3g"
    assert first.excel_synced is True
    assert duplicate.excel_synced is True
    assert tracking_service.database.one("SELECT COUNT(*) AS count FROM lead_submissions")["count"] == 1
    row = tracking_service.database.one("SELECT * FROM lead_submissions")
    assert row["product_id"] == "baichuan-01"
    assert row["platform_id"] == "wechat"
    assert row["source_key"] == "pub_waf"
    assert row["masked_mobile"] == "138****8000"
    assert row["mobile_hash"] == hash_mobile("13800138000")
    assert datetime.fromisoformat(row["submitted_at"]).utcoffset().total_seconds() == 0


@pytest.mark.parametrize(
    ("product_id", "platform_id", "source"),
    [
        ("baizhi-02", "xiaohongshu", "pub_001"),
        ("baizhi-01", "wechat", "pub_001"),
        ("baizhi-01", "xiaohongshu", "pub_002"),
    ],
)
def test_lead_submission_rejects_tampered_qr_context(tracking_service, product_id, platform_id, source):
    record = tracking_service.create_qr_code("baizhi-01", "xiaohongshu", "pub_001")
    with pytest.raises(ValueError, match="不一致"):
        tracking_service.submit_lead(record.id, product_id, platform_id, source, "13800138000")


def test_missing_qr_is_not_found(tracking_service):
    with pytest.raises(LeadTrackingNotFoundError, match="不存在"):
        tracking_service.get_qr_code("qr_missing")


def test_excel_is_rebuilt_from_sqlite_with_fixed_columns(tracking_service):
    first_qr = tracking_service.create_qr_code("baizhi-01", "xiaohongshu", "pub_excel_01")
    second_qr = tracking_service.create_qr_code("baizhi-02", "wechat", "pub_excel_02")
    tracking_service.submit_lead(first_qr.id, "baizhi-01", "xiaohongshu", "pub_excel_01", "13800138000")
    tracking_service.submit_lead(second_qr.id, "baizhi-02", "wechat", "pub_excel_02", "19912345678")

    export_path = tracking_service.settings.resolved_lead_export_path
    workbook = load_workbook(export_path, read_only=True, data_only=True)
    rows = list(workbook.active.values)
    workbook.close()

    assert rows[0] == ("手机号", "产品名", "社交平台名", "来源", "提交时间")
    assert [row[:4] for row in rows[1:]] == [
        ("13800138000", "MonkeyScan", "小红书", "pub_excel_01"),
        ("19912345678", "MonkeyCode", "微信公众号", "pub_excel_02"),
    ]
    assert all(datetime.fromisoformat(row[4]).utcoffset().total_seconds() == 0 for row in rows[1:])


def test_excel_failure_keeps_sqlite_and_later_duplicate_recovers(tracking_service, monkeypatch):
    from backend import lead_exports

    record = tracking_service.create_qr_code("baizhi-01", "wechat", "pub_recovery")
    real_replace = lead_exports.os.replace

    def fail_replace(_source, _destination):
        raise PermissionError("spreadsheet is in use")

    monkeypatch.setattr(lead_exports.os, "replace", fail_replace)
    first = tracking_service.submit_lead(record.id, "baizhi-01", "wechat", "pub_recovery", "15300001111")
    assert first.status == "recorded"
    assert first.excel_synced is False
    assert tracking_service.database.one("SELECT COUNT(*) AS count FROM lead_submissions")["count"] == 1
    assert not tracking_service.settings.resolved_lead_export_path.exists()
    assert list(tracking_service.settings.resolved_lead_export_path.parent.glob(".*.xlsx.tmp")) == []

    monkeypatch.setattr(lead_exports.os, "replace", real_replace)
    recovered = tracking_service.submit_lead(record.id, "baizhi-01", "wechat", "pub_recovery", "15300001111")
    assert recovered.status == "duplicate"
    assert recovered.excel_synced is True
    workbook = load_workbook(tracking_service.settings.resolved_lead_export_path, read_only=True, data_only=True)
    assert list(workbook.active.values)[1][:4] == ("15300001111", "MonkeyScan", "微信公众号", "pub_recovery")
    workbook.close()


def test_service_start_sync_can_recreate_missing_excel(tracking_service):
    record = tracking_service.create_qr_code("baizhi-01", "wechat", "pub_startup")
    tracking_service.submit_lead(record.id, "baizhi-01", "wechat", "pub_startup", "18800001111")
    tracking_service.settings.resolved_lead_export_path.unlink()

    assert tracking_service.sync_excel() is True
    workbook = load_workbook(tracking_service.settings.resolved_lead_export_path, read_only=True, data_only=True)
    assert len(list(workbook.active.values)) == 2
    workbook.close()
