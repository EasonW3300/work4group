from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from docx import Document

from backend.exports import ExportService


def test_export_requires_both_saved_channels(generated_campaign):
    settings, database, _provider, service, campaign = generated_campaign
    with pytest.raises(ValueError, match="请先保存"):
        ExportService(database, settings).create(campaign["id"])


def test_export_contains_two_channel_folders_images_and_word_files(generated_campaign):
    settings, database, _provider, service, campaign = generated_campaign
    for channel in ("xiaohongshu", "general"):
        draft = service.campaign_view(campaign["id"])["channels"][channel]["draft"]
        service.save_channel(campaign["id"], channel, draft["id"], draft["title"], draft["copy"])
    manifest = ExportService(database, settings).create(campaign["id"])
    assert len(manifest["files"]) == 4
    folders = {item["folder"] for item in manifest["files"]}
    assert folders == {"MonkeyScan-小红书素材", "MonkeyScan-通用素材"}
    row = database.one("SELECT * FROM exports WHERE id=?", (manifest["id"],))
    with zipfile.ZipFile(row["archive_path"]) as archive:
        names = archive.namelist()
        assert len(names) == 4
        assert sum(name.endswith(".png") for name in names) == 2
        assert sum(name.endswith(".docx") for name in names) == 2
    _row, stored = ExportService(database, settings).get(manifest["id"])
    word_item = next(item for item in stored["files"] if item["kind"] == "word")
    text = "\n".join(paragraph.text for paragraph in Document(word_item["path"]).paragraphs)
    assert "MonkeyScan" in text and "营销标题" in text and "营销文案" in text
