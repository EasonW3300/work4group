from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# Path centralizes database, generated-asset, and frontend locations so tests can isolate all writes.

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
# Load files once at module import. Re-loading inside from_env would repopulate values deliberately
# removed by tests, subprocesses, or callers that need an isolated configuration snapshot.
load_dotenv(_PROJECT_ROOT / ".env", override=False)
load_dotenv(_PROJECT_ROOT.parent / ".env", override=False)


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

    @classmethod
    def from_env(cls) -> "Settings":
        root = _PROJECT_ROOT
        data = Path(os.environ.get("CLOUD_MARKETING_DATA_DIR", root / "backend" / "data"))
        provider = os.environ.get("CLOUD_MARKETING_PROVIDER", "mock").lower()
        text_model = os.environ.get("CLOUD_MARKETING_TEXT_MODEL", "gpt-5.6-terra")
        vision_model = os.environ.get("CLOUD_MARKETING_VISION_MODEL", "qwen3-vl-flash")
        review_model_fallback = text_model if provider == "openai" else vision_model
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
        )

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.asset_dir.mkdir(parents=True, exist_ok=True)
        self.export_dir.mkdir(parents=True, exist_ok=True)


def _int_env(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name, str(default))
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError(f"{name} 必须是整数") from error
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} 必须在 {minimum} 至 {maximum} 之间")
    return value
