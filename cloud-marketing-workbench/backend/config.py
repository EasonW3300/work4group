from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from dotenv import load_dotenv

# Path centralizes database, generated-asset, and frontend locations so tests can isolate all writes.


@dataclass(frozen=True)
class Settings:
    root_dir: Path
    data_dir: Path
    database_path: Path
    asset_dir: Path
    export_dir: Path
    frontend_dir: Path
    provider: str
    text_model: str
    image_model: str
    vision_model: str = "qwen3-vl-flash"
    copy_model: str = "gpt-5.6-terra"
    copy_review_model: str = "gpt-5.6-terra"
    visual_review_model: str = "qwen3-vl-flash"
    bundle_review_model: str = "qwen3-vl-flash"
    copy_review_threshold: int = 80
    visual_commercial_threshold: int = 80
    visual_relevance_threshold: int = 85
    bundle_review_threshold: int = 80
    max_review_attempts: int = 3
    qwen_text_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    qwen_image_endpoint: str = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
    public_base_url: str = "http://127.0.0.1:8000"
    qr_code_dir: Path | None = None
    lead_export_path: Path | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "public_base_url", _validate_public_base_url(self.public_base_url))

    @classmethod
    def from_env(cls) -> "Settings":
        root = Path(__file__).resolve().parents[1]
        # A project-local file takes precedence; the workspace-level file remains compatible with the existing layout.
        load_dotenv(root / ".env", override=False)
        load_dotenv(root.parent / ".env", override=False)
        data = Path(os.environ.get("CLOUD_MARKETING_DATA_DIR", root / "backend" / "data"))
        provider = os.environ.get("CLOUD_MARKETING_PROVIDER", "mock").lower()
        text_model = os.environ.get("CLOUD_MARKETING_TEXT_MODEL", "gpt-5.6-terra")
        vision_model = os.environ.get("CLOUD_MARKETING_VISION_MODEL", "qwen3-vl-flash")
        review_model_fallback = text_model if provider == "openai" else vision_model
        public_base_url = os.environ.get("CLOUD_MARKETING_PUBLIC_BASE_URL", "http://127.0.0.1:8000")
        return cls(
            root_dir=root,
            data_dir=data,
            database_path=data / "workbench.sqlite3",
            asset_dir=data / "assets",
            export_dir=data / "exports",
            frontend_dir=root,
            provider=provider,
            text_model=text_model,
            image_model=os.environ.get("CLOUD_MARKETING_IMAGE_MODEL", "gpt-image-2"),
            vision_model=vision_model,
            copy_model=os.environ.get("CLOUD_MARKETING_COPY_MODEL", text_model),
            copy_review_model=os.environ.get("CLOUD_MARKETING_COPY_REVIEW_MODEL", text_model),
            visual_review_model=os.environ.get("CLOUD_MARKETING_VISUAL_REVIEW_MODEL", review_model_fallback),
            bundle_review_model=os.environ.get("CLOUD_MARKETING_BUNDLE_REVIEW_MODEL", review_model_fallback),
            copy_review_threshold=_int_env("CLOUD_MARKETING_COPY_REVIEW_THRESHOLD", 80, 0, 100),
            visual_commercial_threshold=_int_env("CLOUD_MARKETING_VISUAL_COMMERCIAL_THRESHOLD", 80, 0, 100),
            visual_relevance_threshold=_int_env("CLOUD_MARKETING_VISUAL_RELEVANCE_THRESHOLD", 85, 0, 100),
            bundle_review_threshold=_int_env("CLOUD_MARKETING_BUNDLE_REVIEW_THRESHOLD", 80, 0, 100),
            max_review_attempts=_int_env("CLOUD_MARKETING_MAX_REVIEW_ATTEMPTS", 3, 1, 5),
            qwen_text_base_url=os.environ.get(
                "DASHSCOPE_TEXT_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
            ).rstrip("/"),
            qwen_image_endpoint=os.environ.get(
                "DASHSCOPE_IMAGE_ENDPOINT",
                "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation",
            ),
            public_base_url=public_base_url,
            qr_code_dir=Path(os.environ.get("CLOUD_MARKETING_QR_CODE_DIR", data / "qrcodes")),
            lead_export_path=Path(os.environ.get("CLOUD_MARKETING_LEAD_EXPORT_PATH", data / "leads.xlsx")),
        )

    @property
    def resolved_qr_code_dir(self) -> Path:
        return self.qr_code_dir or self.data_dir / "qrcodes"

    @property
    def resolved_lead_export_path(self) -> Path:
        return self.lead_export_path or self.data_dir / "leads.xlsx"

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.asset_dir.mkdir(parents=True, exist_ok=True)
        self.export_dir.mkdir(parents=True, exist_ok=True)
        self.resolved_qr_code_dir.mkdir(parents=True, exist_ok=True)
        self.resolved_lead_export_path.parent.mkdir(parents=True, exist_ok=True)


def _int_env(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name, str(default))
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError(f"{name} 必须是整数") from error
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} 必须在 {minimum} 至 {maximum} 之间")
    return value


def _validate_public_base_url(raw: str) -> str:
    value = raw.strip().rstrip("/")
    parsed = urlsplit(value)
    if not value or parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("CLOUD_MARKETING_PUBLIC_BASE_URL 必须是完整的 HTTP(S) 地址")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("CLOUD_MARKETING_PUBLIC_BASE_URL 不得包含认证信息、查询参数或片段")
    local_hosts = {"localhost", "127.0.0.1", "::1"}
    if parsed.scheme != "https" and parsed.hostname.lower() not in local_hosts:
        raise ValueError("CLOUD_MARKETING_PUBLIC_BASE_URL 的非本机地址必须使用 HTTPS")
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))
