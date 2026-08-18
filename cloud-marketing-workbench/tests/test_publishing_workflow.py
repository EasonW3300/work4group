from __future__ import annotations

import zipfile

from backend.publishing import PublishService


def test_manual_publish_prepares_unique_qr_images_and_package(generated_campaign):
    settings, database, _provider, campaign_service, campaign = generated_campaign
    for channel in ("xiaohongshu", "general"):
        draft = campaign_service.campaign_view(campaign["id"])["channels"][channel]["draft"]
        campaign_service.save_channel(campaign["id"], channel, draft["id"], draft["title"], draft["copy"])

    publishing = PublishService(database, settings.asset_dir, settings.export_dir)
    publishing.set_manual_authorized("xiaohongshu", "测试小红书账号")
    publishing.set_manual_authorized("bilibili", "测试哔哩哔哩账号")
    batch = publishing.create_batch(campaign["id"], ["xiaohongshu", "bilibili"])

    assert len(batch["attempts"]) == 2
    assert all(item["status"] == "MANUAL_ACTION_REQUIRED" for item in batch["attempts"])
    assert batch["attempts"][0]["landing_url"] != batch["attempts"][1]["landing_url"]
    assert batch["attempts"][0]["qr_asset_id"] != batch["attempts"][1]["qr_asset_id"]
    assert batch["attempts"][0]["publish_asset_id"] != batch["attempts"][1]["publish_asset_id"]

    archive, _filename = publishing.manual_package(batch["attempts"][0]["id"])
    with zipfile.ZipFile(archive) as package:
        assert {"发布内容.json", "标题.txt", "文案.txt", "平台专属二维码.png", "带二维码发布图片.jpg"} <= set(package.namelist())

    completed = publishing.complete_manual(batch["attempts"][0]["id"], platform_post_url="https://example.test/post/1")
    assert completed["status"] == "PUBLISHED"
    assert completed["platform_post_url"] == "https://example.test/post/1"


def test_expired_authorization_is_rejected(app_services):
    settings, database, _provider, _service = app_services
    publishing = PublishService(database, settings.asset_dir, settings.export_dir)
    publishing.set_manual_authorized("zhihu", "测试知乎账号")
    database.execute("UPDATE platform_accounts SET token_expires_at='2000-01-01T00:00:00+00:00' WHERE platform='zhihu'")
    state = next(item for item in publishing.platforms() if item["id"] == "zhihu")
    assert state["authenticated"] is False
    assert state["auth_status"] == "EXPIRED"
