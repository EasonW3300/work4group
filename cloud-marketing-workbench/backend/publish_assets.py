from __future__ import annotations

import hashlib
import base64
import json
import os
import zipfile
from pathlib import Path
from urllib.parse import urlencode

import qrcode
import httpx
from PIL import Image

from .database import Database, new_id, utc_now


class PublishAssetService:
    """Builds a unique platform QR code and an immutable QR-stamped image per attempt."""

    def __init__(self, database: Database, asset_dir: Path, export_dir: Path):
        self.database = database
        self.asset_dir = Path(asset_dir)
        self.export_dir = Path(export_dir)

    def prepare(self, attempt_id: str, campaign_id: str, platform: str, version_id: str) -> dict:
        source = self.database.one(
            "SELECT * FROM assets WHERE version_id=? ORDER BY created_at DESC LIMIT 1", (version_id,)
        )
        if not source or not Path(source["path"]).is_file():
            raise RuntimeError("发布图片素材不存在，请重新生成并保存内容")

        campaign = self.database.one(
            "SELECT c.product_id,p.name FROM campaigns c JOIN products p ON p.id=c.product_id WHERE c.id=?",
            (campaign_id,),
        )
        if not campaign:
            raise RuntimeError("营销活动不存在")

        public_base = os.environ.get("CLOUD_MARKETING_PUBLIC_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
        landing_url = f"{public_base}/landing.html?{urlencode({'product': campaign['product_id'], 'campaign': campaign_id, 'platform': platform, 'source': attempt_id})}"
        output_dir = self.asset_dir / "publishing" / attempt_id
        output_dir.mkdir(parents=True, exist_ok=True)

        qr_path = output_dir / "qr.png"
        qr_service = os.environ.get("CLOUD_MARKETING_QR_SERVICE_URL", "").strip()
        if qr_service:
            landing_url = self._request_qr_service(qr_service, qr_path, campaign["product_id"], campaign_id, platform, attempt_id)
        else:
            qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_H, box_size=10, border=4)
            qr.add_data(landing_url)
            qr.make(fit=True)
            qr.make_image(fill_color="black", back_color="white").convert("RGB").save(qr_path, "PNG")

        publish_path = output_dir / "publish.jpg"
        compositor = os.environ.get("CLOUD_MARKETING_QR_IMAGE_SERVICE_URL", "").strip()
        if compositor:
            self._request_image_service(compositor, Path(source["path"]), qr_path, publish_path, platform, landing_url)
        else:
            self._stamp_qr(Path(source["path"]), qr_path, publish_path)
        qr_id = self._insert_asset(version_id, "platform_qr", qr_path, "local-qr", {"platform": platform, "landing_url": landing_url})
        publish_id = self._insert_asset(version_id, "publish_with_qr", publish_path, "local-compositor", {"platform": platform, "qr_asset_id": qr_id})
        self.database.execute(
            "UPDATE publish_attempts SET landing_url=?,qr_asset_id=?,publish_asset_id=?,updated_at=? WHERE id=?",
            (landing_url, qr_id, publish_id, utc_now(), attempt_id),
        )
        return {"landing_url": landing_url, "qr_asset_id": qr_id, "publish_asset_id": publish_id, "publish_path": str(publish_path)}

    @staticmethod
    def _request_qr_service(url: str, output: Path, product_id: str, campaign_id: str, platform: str, attempt_id: str) -> str:
        response = httpx.post(url, json={"product_id": product_id, "campaign_id": campaign_id, "platform_id": platform, "publish_attempt_id": attempt_id}, timeout=30)
        response.raise_for_status()
        data = response.json()
        landing_url = data.get("landing_url")
        if not landing_url:
            raise RuntimeError("第三部分二维码服务未返回 landing_url")
        if data.get("qr_image_base64"):
            output.write_bytes(base64.b64decode(data["qr_image_base64"]))
        elif data.get("qr_image_url"):
            image = httpx.get(data["qr_image_url"], timeout=30)
            image.raise_for_status()
            output.write_bytes(image.content)
        else:
            raise RuntimeError("第三部分二维码服务未返回二维码图片")
        return landing_url

    @staticmethod
    def _request_image_service(url: str, source: Path, qr: Path, output: Path, platform: str, landing_url: str) -> None:
        with source.open("rb") as source_file, qr.open("rb") as qr_file:
            response = httpx.post(url, data={"platform_id": platform, "landing_url": landing_url}, files={
                "source_image": (source.name, source_file, "application/octet-stream"),
                "qr_image": (qr.name, qr_file, "image/png"),
            }, timeout=60)
        response.raise_for_status()
        if response.headers.get("content-type", "").startswith("image/"):
            output.write_bytes(response.content)
            return
        data = response.json()
        if data.get("image_base64"):
            output.write_bytes(base64.b64decode(data["image_base64"]))
        elif data.get("image_url"):
            image = httpx.get(data["image_url"], timeout=60)
            image.raise_for_status()
            output.write_bytes(image.content)
        else:
            raise RuntimeError("第四部分图片服务未返回最终发布图片")

    def package(self, attempt_id: str) -> tuple[Path, str]:
        attempt = self.database.one("SELECT * FROM publish_attempts WHERE id=?", (attempt_id,))
        if not attempt:
            raise ValueError("发布记录不存在")
        version = self.database.one("SELECT title,copy FROM channel_versions WHERE id=?", (attempt["channel_version_id"],))
        qr = self.database.one("SELECT path FROM assets WHERE id=?", (attempt["qr_asset_id"],))
        image = self.database.one("SELECT path FROM assets WHERE id=?", (attempt["publish_asset_id"],))
        if not version or not qr or not image:
            raise ValueError("人工发布素材尚未准备完成")
        package_dir = self.export_dir / "publishing"
        package_dir.mkdir(parents=True, exist_ok=True)
        archive = package_dir / f"{attempt_id}.zip"
        instructions = {
            "platform": attempt["platform"], "title": version["title"], "copy": version["copy"],
            "landing_url": attempt["landing_url"], "status": attempt["status"],
        }
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr("发布内容.json", json.dumps(instructions, ensure_ascii=False, indent=2))
            bundle.writestr("标题.txt", version["title"])
            bundle.writestr("文案.txt", version["copy"])
            bundle.write(qr["path"], "平台专属二维码.png")
            bundle.write(image["path"], "带二维码发布图片.jpg")
        return archive, f"{attempt['platform']}-人工发布包.zip"

    def _insert_asset(self, version_id: str, kind: str, path: Path, model: str, quality: dict) -> str:
        asset_id = new_id("ast")
        with Image.open(path) as image:
            width, height = image.size
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        self.database.execute(
            "INSERT INTO assets(id,version_id,kind,path,width,height,sha256,prompt,model,quality_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (asset_id, version_id, kind, str(path), width, height, digest, "platform publishing derivative", model, json.dumps(quality, ensure_ascii=False), utc_now()),
        )
        return asset_id

    @staticmethod
    def _stamp_qr(source_path: Path, qr_path: Path, output_path: Path) -> None:
        with Image.open(source_path) as opened:
            source = opened.convert("RGB")
        with Image.open(qr_path) as opened:
            qr = opened.convert("RGB")
        side = max(160, min(source.size) // 4)
        qr.thumbnail((side, side), Image.Resampling.LANCZOS)
        padding = max(16, side // 12)
        panel = Image.new("RGB", (qr.width + padding * 2, qr.height + padding * 2), "white")
        panel.paste(qr, (padding, padding))
        x = max(0, source.width - panel.width - padding)
        y = max(0, source.height - panel.height - padding)
        source.paste(panel, (x, y))
        source.save(output_path, "JPEG", quality=94, optimize=True)
