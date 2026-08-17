from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

import qrcode
import zxingcpp
from PIL import Image

from .config import Settings
from .database import Database, new_id, utc_now
from .products import find_product


PLATFORMS = {
    "xiaohongshu": "小红书",
    "wechat": "微信公众号",
}
SOURCE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
MOBILE_PATTERN = re.compile(r"^1[3-9]\d{9}$")
QR_IMAGE_SIZE = 512
QR_BORDER_MODULES = 4


class LeadTrackingNotFoundError(LookupError):
    pass


@dataclass(frozen=True)
class TrackingQRCode:
    id: str
    product_id: str
    product_name: str
    platform_id: str
    platform_name: str
    source: str
    landing_url: str
    image_path: Path
    sha256: str
    created_at: str

    def public_view(self) -> dict:
        return {
            "id": self.id,
            "product_id": self.product_id,
            "product_name": self.product_name,
            "platform_id": self.platform_id,
            "platform_name": self.platform_name,
            "source": self.source,
            "landing_url": self.landing_url,
            "image_url": f"/api/tracking/qrcodes/{self.id}/image",
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class LeadSubmissionResult:
    status: str
    masked_mobile: str
    redirect_url: str
    excel_synced: bool = False

    def public_view(self) -> dict:
        return {
            "status": self.status,
            "masked_mobile": self.masked_mobile,
            "redirect_url": self.redirect_url,
            "excel_synced": self.excel_synced,
        }


def validate_source(source: str) -> str:
    if not isinstance(source, str) or not SOURCE_PATTERN.fullmatch(source):
        raise ValueError("source 格式不合法")
    return source


def validate_mobile(mobile: str) -> str:
    if not isinstance(mobile, str) or not MOBILE_PATTERN.fullmatch(mobile):
        raise ValueError("手机号格式不合法")
    return mobile


def mask_mobile(mobile: str) -> str:
    validated = validate_mobile(mobile)
    return f"{validated[:3]}****{validated[-4:]}"


def hash_mobile(mobile: str) -> str:
    validated = validate_mobile(mobile)
    return hashlib.sha256(validated.encode("utf-8")).hexdigest()


class LeadTrackingService:
    def __init__(self, database: Database, settings: Settings, excel_exporter=None):
        self.database = database
        self.settings = settings
        self._submission_lock = threading.RLock()
        if excel_exporter is None:
            from .lead_exports import LeadExcelExporter

            excel_exporter = LeadExcelExporter(database, settings.resolved_lead_export_path)
        self.excel_exporter = excel_exporter

    def sync_excel(self) -> bool:
        with self._submission_lock:
            try:
                self.excel_exporter.rebuild()
                return True
            except Exception:
                # SQLite is the source of truth. A later submission or service start retries the full rebuild.
                return False

    def create_qr_code(self, product_id: str, platform_id: str, source: str) -> TrackingQRCode:
        product = self._validated_product(product_id)
        self._validated_platform(platform_id)
        source = validate_source(source)
        existing = self.database.one(
            "SELECT * FROM tracking_qr_codes WHERE product_id=? AND platform_id=? AND source_key=?",
            (product_id, platform_id, source),
        )
        if existing:
            return self._qr_from_row(existing)

        qr_id = new_id("qr")
        landing_url = self._landing_url(qr_id, product_id, platform_id, source)
        image_path = self.settings.resolved_qr_code_dir / f"{qr_id}.png"
        sha256 = self._write_verified_qr(landing_url, image_path)
        created_at = utc_now()

        try:
            self.database.execute(
                "INSERT INTO tracking_qr_codes("
                "id,product_id,platform_id,source_key,landing_url,image_path,sha256,created_at"
                ") VALUES(?,?,?,?,?,?,?,?)",
                (qr_id, product_id, platform_id, source, landing_url, str(image_path), sha256, created_at),
            )
        except sqlite3.IntegrityError:
            image_path.unlink(missing_ok=True)
            concurrent = self.database.one(
                "SELECT * FROM tracking_qr_codes WHERE product_id=? AND platform_id=? AND source_key=?",
                (product_id, platform_id, source),
            )
            if not concurrent:
                raise
            return self._qr_from_row(concurrent)

        return TrackingQRCode(
            id=qr_id,
            product_id=product_id,
            product_name=product["name"],
            platform_id=platform_id,
            platform_name=PLATFORMS[platform_id],
            source=source,
            landing_url=landing_url,
            image_path=image_path,
            sha256=sha256,
            created_at=created_at,
        )

    def get_qr_code(self, qr_id: str) -> TrackingQRCode:
        row = self.database.one("SELECT * FROM tracking_qr_codes WHERE id=?", (qr_id,))
        if not row:
            raise LeadTrackingNotFoundError("二维码记录不存在")
        return self._qr_from_row(row)

    def get_publish_asset(self, product_id: str, platform_id: str, source: str) -> tuple[Path, str, str]:
        record = self.create_qr_code(product_id, platform_id, source)
        return record.image_path, record.landing_url, record.id

    def submit_lead(
        self,
        qr_id: str,
        product_id: str,
        platform_id: str,
        source: str,
        mobile: str,
    ) -> LeadSubmissionResult:
        with self._submission_lock:
            return self._submit_lead(qr_id, product_id, platform_id, source, mobile)

    def _submit_lead(
        self,
        qr_id: str,
        product_id: str,
        platform_id: str,
        source: str,
        mobile: str,
    ) -> LeadSubmissionResult:
        record = self.get_qr_code(qr_id)
        source = validate_source(source)
        mobile = validate_mobile(mobile)
        if (record.product_id, record.platform_id, record.source) != (product_id, platform_id, source):
            raise ValueError("提交参数与二维码记录不一致")

        product = self._validated_product(product_id)
        masked = mask_mobile(mobile)
        mobile_digest = hash_mobile(mobile)
        lead_id = new_id("lead")
        submitted_at = utc_now()
        status = "recorded"
        try:
            self.database.execute(
                "INSERT INTO lead_submissions("
                "id,qr_code_id,product_id,platform_id,source_key,mobile,masked_mobile,mobile_hash,submitted_at"
                ") VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    lead_id,
                    qr_id,
                    product_id,
                    platform_id,
                    source,
                    mobile,
                    masked,
                    mobile_digest,
                    submitted_at,
                ),
            )
        except sqlite3.IntegrityError:
            duplicate = self.database.one(
                "SELECT id FROM lead_submissions WHERE qr_code_id=? AND mobile_hash=?",
                (qr_id, mobile_digest),
            )
            if not duplicate:
                raise
            status = "duplicate"

        return LeadSubmissionResult(
            status=status,
            masked_mobile=masked,
            redirect_url=product["official_url"],
            excel_synced=self.sync_excel(),
        )

    def _validated_product(self, product_id: str) -> dict:
        product = find_product(product_id)
        if not product:
            raise ValueError("未知产品")
        return product

    @staticmethod
    def _validated_platform(platform_id: str) -> str:
        if platform_id not in PLATFORMS:
            raise ValueError("仅支持小红书和微信公众号")
        return platform_id

    def _landing_url(self, qr_id: str, product_id: str, platform_id: str, source: str) -> str:
        query = urlencode(
            {
                "qr": qr_id,
                "product": product_id,
                "platform": platform_id,
                "source": source,
            },
            safe="._:-",
        )
        return f"{self.settings.public_base_url.rstrip('/')}/lead.html?{query}"

    def _qr_from_row(self, row: dict) -> TrackingQRCode:
        product = self._validated_product(row["product_id"])
        self._validated_platform(row["platform_id"])
        return TrackingQRCode(
            id=row["id"],
            product_id=row["product_id"],
            product_name=product["name"],
            platform_id=row["platform_id"],
            platform_name=PLATFORMS[row["platform_id"]],
            source=row["source_key"],
            landing_url=row["landing_url"],
            image_path=Path(row["image_path"]),
            sha256=row["sha256"],
            created_at=row["created_at"],
        )

    @staticmethod
    def _write_verified_qr(landing_url: str, destination: Path) -> str:
        destination.parent.mkdir(parents=True, exist_ok=True)
        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=1,
            border=QR_BORDER_MODULES,
        )
        qr.add_data(landing_url)
        qr.make(fit=True)
        base_image = qr.make_image(fill_color="black", back_color="white").convert("1")
        scale = QR_IMAGE_SIZE // base_image.width
        if scale < 1:
            raise ValueError("二维码内容过长，无法生成 512×512 图片")
        scaled_size = base_image.width * scale
        scaled = base_image.resize((scaled_size, scaled_size), Image.Resampling.NEAREST)
        final_image = Image.new("1", (QR_IMAGE_SIZE, QR_IMAGE_SIZE), color=1)
        offset = (QR_IMAGE_SIZE - scaled_size) // 2
        final_image.paste(scaled, (offset, offset))

        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{destination.stem}-",
            suffix=".png.tmp",
            dir=destination.parent,
        )
        os.close(descriptor)
        temporary_path = Path(temporary_name)
        try:
            final_image.save(temporary_path, format="PNG", optimize=True)
            with Image.open(temporary_path) as saved_image:
                decoded = zxingcpp.read_barcode(saved_image)
                if decoded is None or decoded.text != landing_url:
                    raise ValueError("二维码反向解码校验失败")
            payload = temporary_path.read_bytes()
            digest = hashlib.sha256(payload).hexdigest()
            os.replace(temporary_path, destination)
            return digest
        finally:
            temporary_path.unlink(missing_ok=True)
