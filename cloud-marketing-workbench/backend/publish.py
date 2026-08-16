from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .database import utc_now
from .service import NotFoundError


@dataclass(frozen=True)
class PlatformConfig:
    id: str
    name: str
    channel: str
    qr_size: int
    margin: int
    hint: str


PLATFORM_CONFIGS = {
    "xiaohongshu": PlatformConfig("xiaohongshu", "小红书", "xiaohongshu", 240, 64, "扫码了解产品"),
    "wechat": PlatformConfig("wechat", "微信公众号", "general", 200, 56, "扫码查看详情"),
    "bilibili": PlatformConfig("bilibili", "BiliBili", "general", 200, 56, "扫码查看详情"),
    "zhihu": PlatformConfig("zhihu", "知乎", "general", 200, 56, "扫码查看详情"),
}

FONT_CANDIDATES = (
    Path("C:/Windows/Fonts/msyh.ttc"),
    Path("C:/Windows/Fonts/simhei.ttf"),
    Path("/System/Library/Fonts/STHeiti Medium.ttc"),
    Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
)


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in FONT_CANDIDATES:
        if candidate.exists():
            return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default()


def _short_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _mock_part3_qr_target(base_url: str, record_id: str, product_id: str, platform_id: str) -> tuple[str, str]:
    # Part 4 only consumes this contract. Replace with Part 3's real QR record and landing URL later.
    qr_record_id = f"qr_{record_id}"
    payload = (
        f"{base_url.rstrip('/')}/third-party/landing"
        f"?qr_record={qr_record_id}&product={product_id}&platform={platform_id}"
    )
    return qr_record_id, payload


def _asset_url(settings, path: str) -> str:
    candidate = Path(path)
    try:
        return f"/assets/{candidate.relative_to(settings.asset_dir).as_posix()}"
    except ValueError:
        return f"/assets/{candidate.name}"


def build_qr_png(payload: str, out_path: Path) -> tuple[str, bytes]:
    import qrcode

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=4,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    image = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(out_path, "PNG", optimize=True)
    return str(out_path), out_path.read_bytes()


def decode_qr_from_image(image: Image.Image) -> dict:
    try:
        import cv2
        import numpy as np
    except ImportError:
        return {
            "available": False,
            "verified": False,
            "decoded_text": "",
            "note": "Install opencv-python-headless to enable QR decode verification.",
        }

    decoded_text, _points, _straight = cv2.QRCodeDetector().detectAndDecode(np.array(image.convert("RGB")))
    return {
        "available": True,
        "verified": bool(decoded_text),
        "decoded_text": decoded_text,
        "note": "" if decoded_text else "OpenCV decoder did not find a QR payload in the publish image.",
    }


class PublishService:
    def __init__(self, database, campaign_service, settings):
        self.database = database
        self.campaign_service = campaign_service
        self.settings = settings
        self._ensure_platform_rows()

    def _ensure_platform_rows(self) -> None:
        now = utc_now()
        for platform_id, config in PLATFORM_CONFIGS.items():
            self.database.execute(
                "INSERT INTO platform_authorizations(platform_id,account_label,is_authenticated,access_token,refreshed_at,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(platform_id) DO UPDATE SET account_label=excluded.account_label, updated_at=excluded.updated_at",
                (platform_id, config.name, 0, "", now, now, now),
            )

    def list_platforms(self) -> list[dict]:
        rows = self.database.all("SELECT * FROM platform_authorizations ORDER BY platform_id")
        return [
            {
                "id": row["platform_id"],
                "name": PLATFORM_CONFIGS[row["platform_id"]].name,
                "channel": PLATFORM_CONFIGS[row["platform_id"]].channel,
                "authenticated": bool(row["is_authenticated"]),
                "account_label": row["account_label"],
                "refreshed_at": row["refreshed_at"],
            }
            for row in rows
            if row["platform_id"] in PLATFORM_CONFIGS
        ]

    def set_platform_auth(self, platform_id: str, authenticated: bool) -> dict:
        if platform_id not in PLATFORM_CONFIGS:
            raise NotFoundError("未知平台")
        now = utc_now()
        token = _short_id("tok") if authenticated else ""
        self.database.execute(
            "UPDATE platform_authorizations SET is_authenticated=?, access_token=?, refreshed_at=?, updated_at=? WHERE platform_id=?",
            (1 if authenticated else 0, token, now, now, platform_id),
        )
        return self.get_platform(platform_id)

    def get_platform(self, platform_id: str) -> dict:
        row = self.database.one("SELECT * FROM platform_authorizations WHERE platform_id=?", (platform_id,))
        if not row or platform_id not in PLATFORM_CONFIGS:
            raise NotFoundError("未知平台")
        config = PLATFORM_CONFIGS[platform_id]
        return {
            "id": config.id,
            "name": config.name,
            "channel": config.channel,
            "authenticated": bool(row["is_authenticated"]),
            "account_label": row["account_label"],
            "refreshed_at": row["refreshed_at"],
        }

    def publish_campaign(self, campaign_id: str, platform_ids: list[str], base_url: str) -> dict:
        campaign = self.campaign_service.campaign_view(campaign_id)
        if not platform_ids:
            raise ValueError("请至少选择一个平台")
        results = []
        seen: set[str] = set()
        for platform_id in platform_ids:
            if platform_id in seen:
                continue
            seen.add(platform_id)
            try:
                results.append(self._publish_one(campaign, platform_id, base_url))
            except Exception as error:
                config = PLATFORM_CONFIGS.get(platform_id)
                channel = config.channel if config else "general"
                version_id = self._saved_version_id(campaign, channel) or _short_id("ver")
                results.append(self._failed_record(campaign, platform_id, channel, version_id, str(error)))
        return {"campaign_id": campaign_id, "product_id": campaign["product"]["id"], "results": results}

    def _saved_version_id(self, campaign: dict, channel: str) -> str | None:
        saved = campaign["channels"].get(channel, {}).get("saved")
        return saved["id"] if saved else None

    def _publish_one(self, campaign: dict, platform_id: str, base_url: str) -> dict:
        config = PLATFORM_CONFIGS.get(platform_id)
        if not config:
            raise NotFoundError("未知平台")
        channel = config.channel
        saved = campaign["channels"][channel]["saved"]
        if not saved:
            raise ValueError("请先保存营销内容")
        auth = self.database.one("SELECT * FROM platform_authorizations WHERE platform_id=?", (platform_id,))
        if not auth or not auth["is_authenticated"]:
            raise ValueError("平台尚未登录")

        version_id = saved["id"]
        existing = self.database.one(
            "SELECT * FROM publish_records WHERE campaign_id=? AND platform_id=? AND version_id=?",
            (campaign["id"], platform_id, version_id),
        )
        if existing:
            return self._record_view(existing)

        record_id = _short_id("pub")
        product = campaign["product"]
        qr_record_id, qr_payload = _mock_part3_qr_target(base_url, record_id, product["id"], platform_id)
        qr_path = self.settings.asset_dir / "publish" / f"{record_id}-qr.png"
        final_path = self.settings.asset_dir / "publish" / f"{record_id}-{platform_id}.png"
        original_path = Path(saved["asset"]["path"])

        _qr_file, qr_bytes = build_qr_png(qr_payload, qr_path)
        final_bytes, qr_bounds = self._compose_publish_image(original_path, qr_bytes, platform_id, product["name"], config)
        final_path.parent.mkdir(parents=True, exist_ok=True)
        final_path.write_bytes(final_bytes)
        sha = _sha256_bytes(final_bytes)
        validation = self._validate_publish_image(original_path, final_path, qr_path, qr_bounds, sha, qr_payload)
        status = "SUCCEEDED" if validation["passed"] else "FAILED"
        error = None if validation["passed"] else "; ".join(validation["issues"])
        now = utc_now()
        self.database.execute(
            "INSERT INTO publish_records(id,campaign_id,product_id,platform_id,channel,version_id,source_url,qr_record_id,qr_payload,qr_path,original_image_path,final_image_path,qr_bounds_json,validation_json,sha256,status,error,published_at,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                record_id, campaign["id"], product["id"], platform_id, channel, version_id, qr_payload,
                qr_record_id, qr_payload, str(qr_path), str(original_path), str(final_path),
                json.dumps(qr_bounds, ensure_ascii=False), json.dumps(validation, ensure_ascii=False),
                sha, status, error, now if validation["passed"] else None, now, now,
            ),
        )
        return self.get_record(record_id)

    def _failed_record(self, campaign: dict, platform_id: str, channel: str, version_id: str, error: str) -> dict:
        existing = self.database.one(
            "SELECT * FROM publish_records WHERE campaign_id=? AND platform_id=? AND version_id=?",
            (campaign["id"], platform_id, version_id),
        )
        if existing:
            return self._record_view(existing)
        record_id = _short_id("pub")
        now = utc_now()
        product = campaign["product"]
        self.database.execute(
            "INSERT INTO publish_records(id,campaign_id,product_id,platform_id,channel,version_id,source_url,qr_record_id,qr_payload,qr_path,original_image_path,final_image_path,qr_bounds_json,validation_json,sha256,status,error,published_at,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                record_id, campaign["id"], product["id"], platform_id, channel, version_id, "",
                "", "", "", "", "", "{}", json.dumps({"passed": False, "issues": [error]}, ensure_ascii=False),
                "", "FAILED", error, None, now, now,
            ),
        )
        return self.get_record(record_id)

    def _compose_publish_image(self, original_path: Path, qr_bytes: bytes, platform_id: str, product_name: str, config: PlatformConfig) -> tuple[bytes, dict]:
        original = Image.open(original_path).convert("RGBA")
        qr = Image.open(BytesIO(qr_bytes)).convert("RGBA")
        width, height = original.size
        box = Image.new("RGBA", original.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(box, "RGBA")
        qr_size = config.qr_size
        card_width = qr_size + 64
        card_height = qr_size + 106
        x0 = max(config.margin, width - card_width - config.margin)
        y0 = max(config.margin, height - card_height - config.margin)
        draw.rounded_rectangle((x0, y0, x0 + card_width, y0 + card_height), radius=28, fill=(255, 255, 255, 244), outline=(26, 26, 26, 42), width=2)
        draw.text((x0 + 24, y0 + 18), platform_id.upper(), font=_font(18), fill=(70, 70, 70, 255))
        draw.text((x0 + 24, y0 + 44), config.hint, font=_font(22), fill=(25, 25, 25, 255))
        qr = qr.resize((qr_size, qr_size), Image.Resampling.NEAREST)
        qr_x = x0 + 32
        qr_y = y0 + 68
        box.alpha_composite(qr, dest=(qr_x, qr_y))
        draw.text((x0 + 24, y0 + qr_size + 72), product_name, font=_font(18), fill=(70, 70, 70, 255))
        composed = Image.alpha_composite(original, box).convert("RGB")
        out = BytesIO()
        composed.save(out, "PNG", optimize=True)
        return out.getvalue(), {
            "x": qr_x,
            "y": qr_y,
            "size": qr_size,
            "card_x": x0,
            "card_y": y0,
            "card_width": card_width,
            "card_height": card_height,
            "image_width": width,
            "image_height": height,
            "hint": config.hint,
        }

    def _validate_publish_image(self, original_path: Path, final_path: Path, qr_path: Path, bounds: dict, sha256: str, expected_payload: str) -> dict:
        issues: list[str] = []
        decoder = {"available": False, "verified": False, "decoded_text": "", "note": ""}
        try:
            original = Image.open(original_path)
            final = Image.open(final_path)
            qr = Image.open(qr_path)
            if original.size != final.size:
                issues.append(f"final image size {final.size} differs from original {original.size}")
            if final.format != "PNG":
                issues.append("final image is not PNG")
            if qr.format != "PNG":
                issues.append("qr image is not PNG")
            if bounds["x"] < 0 or bounds["y"] < 0:
                issues.append("qr bounds start outside image")
            if bounds["x"] + bounds["size"] > bounds["image_width"] or bounds["y"] + bounds["size"] > bounds["image_height"]:
                issues.append("qr bounds exceed image")
            if bounds["size"] < 160:
                issues.append("qr size is too small for publishing")
            if _sha256_bytes(Path(original_path).read_bytes()) == sha256:
                issues.append("publish copy is byte-identical to original")
            crop = final.crop((
                max(0, int(bounds["x"])),
                max(0, int(bounds["y"])),
                min(final.width, int(bounds["x"]) + int(bounds["size"])),
                min(final.height, int(bounds["y"]) + int(bounds["size"])),
            ))
            decoder = decode_qr_from_image(crop)
            if not decoder["available"]:
                issues.append("qr decoder dependency is unavailable")
            elif not decoder["verified"]:
                issues.append("qr decoder could not decode final image payload")
            elif decoder["decoded_text"] != expected_payload:
                issues.append("decoded qr payload does not match provided Part 3 URL")
        except Exception as error:
            issues.append(str(error))
        return {
            "passed": not issues,
            "issues": issues,
            "checks": {
                "non_destructive_copy": str(original_path) != str(final_path),
                "qr_bounds": bounds,
                "sha256": sha256,
            },
            "decoder": decoder,
        }

    def get_record(self, record_id: str) -> dict:
        row = self.database.one("SELECT * FROM publish_records WHERE id=?", (record_id,))
        if not row:
            raise NotFoundError("未找到发布记录")
        return self._record_view(row)

    def validate_record(self, record_id: str) -> dict:
        row = self.database.one("SELECT * FROM publish_records WHERE id=?", (record_id,))
        if not row:
            raise NotFoundError("未找到发布记录")
        if row["status"] != "SUCCEEDED":
            return self._record_view(row)
        bounds = json.loads(row.get("qr_bounds_json") or "{}")
        validation = self._validate_publish_image(
            Path(row["original_image_path"]),
            Path(row["final_image_path"]),
            Path(row["qr_path"]),
            bounds,
            row["sha256"],
            row["qr_payload"],
        )
        now = utc_now()
        self.database.execute(
            "UPDATE publish_records SET validation_json=?, status=?, error=?, updated_at=? WHERE id=?",
            (
                json.dumps(validation, ensure_ascii=False),
                "SUCCEEDED" if validation["passed"] else "FAILED",
                None if validation["passed"] else "; ".join(validation["issues"]),
                now,
                record_id,
            ),
        )
        return self.get_record(record_id)

    def _record_view(self, row: dict) -> dict:
        platform = PLATFORM_CONFIGS.get(row["platform_id"])
        qr_url = _asset_url(self.settings, row["qr_path"]) if row["qr_path"] else ""
        image_url = _asset_url(self.settings, row["final_image_path"]) if row["final_image_path"] else ""
        product_row = self.campaign_service.database.one("SELECT name FROM products WHERE id=?", (row["product_id"],))
        return {
            "id": row["id"],
            "campaign_id": row["campaign_id"],
            "product_id": row["product_id"],
            "product_name": product_row["name"] if product_row else row["product_id"],
            "platform_id": row["platform_id"],
            "platform_name": platform.name if platform else row["platform_id"],
            "channel": row["channel"],
            "version_id": row["version_id"],
            "source_url": row["source_url"],
            "qr_record_id": row.get("qr_record_id", ""),
            "qr_payload": row.get("qr_payload", ""),
            "qr_url": qr_url,
            "image_url": image_url,
            "original_image_path": row.get("original_image_path", ""),
            "final_image_path": row.get("final_image_path", ""),
            "qr_bounds": json.loads(row.get("qr_bounds_json") or "{}"),
            "validation": json.loads(row.get("validation_json") or "{}"),
            "sha256": row["sha256"],
            "status": row["status"],
            "error": row["error"],
            "published_at": row["published_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
