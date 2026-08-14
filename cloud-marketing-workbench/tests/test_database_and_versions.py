from __future__ import annotations

import sqlite3
import shutil

import pytest

from backend.database import Database, new_id, utc_now
from backend.service import CampaignService, ConflictError


def test_sqlite_enables_wal_foreign_keys_and_recovers_running_jobs(app_services):
    settings, database, _provider, service = app_services
    with database.connect() as connection:
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO campaigns(id,product_id,created_at,updated_at) VALUES(?,?,?,?)",
                ("bad", "missing", utc_now(), utc_now()),
            )
    campaign, _ = service.ensure_campaign("baizhi-01")
    job_id = service.create_job(campaign["id"], "INITIAL", None, {})
    database.execute("UPDATE generation_jobs SET status='RUNNING' WHERE id=?", (job_id,))
    Database(settings.database_path).initialize()
    assert database.one("SELECT status FROM generation_jobs WHERE id=?", (job_id,))["status"] == "FAILED_RETRYABLE"


def test_save_persists_and_switches_current_pointer_atomically(generated_campaign):
    settings, database, _provider, service, campaign = generated_campaign
    draft = service.campaign_view(campaign["id"])["channels"]["xiaohongshu"]["draft"]
    saved = service.save_channel(campaign["id"], "xiaohongshu", draft["id"], "手动标题", "手动编辑后的正文")
    reopened = CampaignService(Database(settings.database_path), _provider, settings)
    view = reopened.campaign_view(campaign["id"])
    assert view["channels"]["xiaohongshu"]["saved"]["id"] == saved["id"]
    assert view["channels"]["xiaohongshu"]["saved"]["copy"] == "手动编辑后的正文"
    assert saved["asset"]["sha256"] == draft["asset"]["sha256"]


def test_regeneration_creates_draft_without_overwriting_saved_version(generated_campaign):
    _settings, _database, _provider, service, campaign = generated_campaign
    before = service.campaign_view(campaign["id"])["channels"]["general"]["draft"]
    saved = service.save_channel(campaign["id"], "general", before["id"], before["title"], before["copy"])
    new_draft = service.generate_channel(
        campaign["id"], "general", "REGENERATE_BUNDLE", {"base_version_id": saved["id"]}
    )
    view = service.campaign_view(campaign["id"])["channels"]["general"]
    assert new_draft["id"] != saved["id"]
    assert view["saved"]["id"] == saved["id"]
    with pytest.raises(ConflictError):
        service.save_channel(campaign["id"], "general", saved["id"], "旧页面", "不能覆盖")


def test_image_only_regeneration_preserves_visible_copy_byte_for_byte(generated_campaign):
    _settings, _database, _provider, service, campaign = generated_campaign
    draft = service.campaign_view(campaign["id"])["channels"]["xiaohongshu"]["draft"]
    title = "用户未保存标题"
    copy = "空格  与标点，必须逐字保持。\n第二行也要保留。"
    result = service.generate_channel(
        campaign["id"], "xiaohongshu", "REGENERATE_IMAGE",
        {"base_version_id": draft["id"], "title": title, "copy": copy},
    )
    assert result["title"] == title
    assert result["copy"] == copy
    assert result["asset"]["sha256"] != draft["asset"]["sha256"]


def test_image_only_regeneration_skips_copy_review(generated_campaign):
    _settings, database, provider, service, campaign = generated_campaign
    draft = service.campaign_view(campaign["id"])["channels"]["xiaohongshu"]["draft"]
    provider.review_copy = lambda *_args: (_ for _ in ()).throw(AssertionError("image-only must skip copy review"))

    result = service.generate_channel(
        campaign["id"], "xiaohongshu", "REGENERATE_IMAGE",
        {"base_version_id": draft["id"], "title": draft["title"], "copy": draft["copy"]},
        "job-image-only",
    )

    assert result["title"] == draft["title"] and result["copy"] == draft["copy"]
    stages = [row["stage"] for row in database.all("SELECT stage FROM review_reports WHERE job_id=?", ("job-image-only",))]
    assert "COPY" not in stages
    assert stages == ["VISUAL", "BUNDLE"]


def test_image_regeneration_retries_when_rendered_hash_matches_parent(generated_campaign, monkeypatch):
    _settings, _database, provider, service, campaign = generated_campaign
    draft = service.campaign_view(campaign["id"])["channels"]["general"]["draft"]
    original_generate = provider.generate_background
    calls = {"count": 0}

    def count_generation(prompt, product, channel, size, revision):
        calls["count"] += 1
        return original_generate(prompt, product, channel, size, revision + 1)

    provider.generate_background = count_generation
    from backend import service as service_module
    original_compose = service_module.compose_asset

    def duplicate_once(background, product, channel, title, copy, output):
        if calls["count"] == 1:
            shutil.copyfile(draft["asset"]["path"], output)
            data = output.read_bytes()
            return {
                "path": str(output), "template_path": str(output.with_suffix(".svg")),
                "width": 1200, "height": 1200, "sha256": draft["asset"]["sha256"], "bytes": data,
            }
        return original_compose(background, product, channel, title, copy, output)

    monkeypatch.setattr(service_module, "compose_asset", duplicate_once)
    result = service.generate_channel(
        campaign["id"], "general", "REGENERATE_IMAGE",
        {"base_version_id": draft["id"], "title": draft["title"], "copy": draft["copy"]},
    )
    assert calls["count"] == 2
    assert result["asset"]["sha256"] != draft["asset"]["sha256"]


def test_manual_save_uses_rules_without_model_review(generated_campaign):
    _settings, _database, provider, service, campaign = generated_campaign
    draft = service.campaign_view(campaign["id"])["channels"]["general"]["draft"]
    provider.review_copy = lambda *_args: (_ for _ in ()).throw(AssertionError("manual save must not call model review"))
    saved = service.save_channel(campaign["id"], "general", draft["id"], "规则校验标题", "规则校验正文")
    assert saved["title"] == "规则校验标题"
    with pytest.raises(ValueError, match="标题"):
        service.save_channel(campaign["id"], "general", saved["id"], "超过二十个字的标题超过二十个字的标题超过二十个字", "正文")


def test_disabled_auto_review_still_runs_bundle_and_preserves_image_only_copy(generated_campaign):
    _settings, database, provider, service, campaign = generated_campaign
    draft = service.campaign_view(campaign["id"])["channels"]["xiaohongshu"]["draft"]
    provider.review_copy = lambda *_args: (_ for _ in ()).throw(AssertionError("COPY must be skipped"))
    provider.review_visual = lambda *_args: (_ for _ in ()).throw(AssertionError("VISUAL must be skipped"))
    calls = {"bundle": 0}

    def bundle(*_args):
        calls["bundle"] += 1
        return {"score": 90, "blocking_issues": [], "suggestions": [], "issue_source": "none", "notes": "通过"}

    provider.review_bundle = bundle
    result = service.generate_channel(
        campaign["id"], "xiaohongshu", "REGENERATE_IMAGE",
        {"base_version_id": draft["id"], "title": draft["title"], "copy": draft["copy"], "disable_auto_review": True},
        "job-no-auto-review",
    )
    assert result["title"] == draft["title"] and result["copy"] == draft["copy"]
    assert calls["bundle"] == 1
    assert [row["stage"] for row in database.all("SELECT stage FROM review_reports WHERE job_id=?", ("job-no-auto-review",))] == ["BUNDLE"]
