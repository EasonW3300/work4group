from __future__ import annotations

import json
import re
import shutil
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from docx import Document
from docx.shared import Pt

from .database import new_id, utc_now
from .products import find_product
from .service import NotFoundError

# ExportService snapshots saved versions into portable channel folders without modifying source assets.


def safe_name(value: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "-", value).strip(" .") or "营销素材"


class ExportService:
    def __init__(self, database, settings):
        self.database = database
        self.settings = settings

    def cleanup(self, max_age_hours: int = 24) -> None:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=max_age_hours)
        for row in self.database.all("SELECT id,archive_path,created_at FROM exports"):
            if datetime.fromisoformat(row["created_at"]) < cutoff:
                shutil.rmtree(Path(row["archive_path"]).parent, ignore_errors=True)
                self.database.execute("DELETE FROM exports WHERE id=?", (row["id"],))

    def create(self, campaign_id: str) -> dict:
        self.cleanup()
        campaign = self.database.one("SELECT * FROM campaigns WHERE id=?", (campaign_id,))
        if not campaign:
            raise NotFoundError("未找到营销任务")
        saved = {}
        for channel in ("xiaohongshu", "general"):
            version_id = campaign[f"current_{channel}_version_id"]
            version = self.database.one("SELECT * FROM channel_versions WHERE id=? AND status='SAVED'", (version_id,)) if version_id else None
            if not version:
                raise ValueError("请先保存小红书和通用渠道的营销内容后再复制")
            asset = self.database.one("SELECT * FROM assets WHERE version_id=? ORDER BY created_at DESC LIMIT 1", (version_id,))
            if not asset or not Path(asset["path"]).is_file():
                raise ValueError("已保存版本缺少可导出的图片")
            saved[channel] = (version, asset)

        product = find_product(campaign["product_id"])
        product_name = safe_name(product["name"])
        export_id = new_id("exp")
        root = self.settings.export_dir / export_id
        root.mkdir(parents=True, exist_ok=False)
        manifest_files = []
        definitions = {
            "xiaohongshu": (f"{product_name}-小红书素材", f"{product_name}-小红书海报.png", f"{product_name}-小红书标题与文案.docx", "小红书"),
            "general": (f"{product_name}-通用素材", f"{product_name}-通用介绍图.png", f"{product_name}-通用标题与文案.docx", "通用素材"),
        }
        for channel, (folder, image_name, word_name, channel_label) in definitions.items():
            version, asset = saved[channel]
            folder_path = root / folder
            folder_path.mkdir()
            image_path = folder_path / image_name
            shutil.copyfile(asset["path"], image_path)
            word_path = folder_path / word_name
            self._write_word(word_path, product["name"], channel_label, version)
            for kind, path, mime in (
                ("image", image_path, "image/png"),
                ("word", word_path, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
            ):
                file_id = new_id("file")
                manifest_files.append({"id": file_id, "folder": folder, "name": path.name, "kind": kind, "mime": mime, "path": str(path)})

        archive = root / f"{product_name}-营销素材.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            for item in manifest_files:
                bundle.write(item["path"], f"{item['folder']}/{item['name']}")
        manifest = {"id": export_id, "campaign_id": campaign_id, "product_name": product["name"], "files": manifest_files, "archive_name": archive.name, "created_at": utc_now()}
        self.database.execute(
            "INSERT INTO exports(id,campaign_id,manifest_json,archive_path,created_at) VALUES(?,?,?,?,?)",
            (export_id, campaign_id, json.dumps(manifest, ensure_ascii=False), str(archive), manifest["created_at"]),
        )
        return self.public_manifest(manifest)

    def _write_word(self, path: Path, product_name: str, channel: str, version: dict) -> None:
        document = Document()
        document.styles["Normal"].font.name = "Microsoft YaHei"
        document.styles["Normal"].font.size = Pt(11)
        document.add_heading(f"{product_name} · {channel}营销内容", level=1)
        document.add_paragraph(f"产品：{product_name}")
        document.add_paragraph(f"渠道：{channel}")
        document.add_paragraph(f"保存时间：{version['saved_at']}")
        document.add_heading("营销标题", level=2)
        document.add_paragraph(version["title"])
        document.add_heading("营销文案", level=2)
        document.add_paragraph(version["copy"])
        document.save(path)

    def get(self, export_id: str) -> tuple[dict, dict]:
        row = self.database.one("SELECT * FROM exports WHERE id=?", (export_id,))
        if not row:
            raise NotFoundError("导出任务不存在或已过期")
        return row, json.loads(row["manifest_json"])

    def file(self, export_id: str, file_id: str) -> tuple[Path, dict]:
        _row, manifest = self.get(export_id)
        item = next((item for item in manifest["files"] if item["id"] == file_id), None)
        if not item or not Path(item["path"]).is_file():
            raise NotFoundError("导出文件不存在")
        return Path(item["path"]), item

    def public_manifest(self, manifest: dict) -> dict:
        return {**manifest, "files": [{key: value for key, value in item.items() if key != "path"} for item in manifest["files"]]}
