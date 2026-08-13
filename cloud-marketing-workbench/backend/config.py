from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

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
    qwen_text_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    qwen_image_endpoint: str = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"

    @classmethod
    def from_env(cls) -> "Settings":
        root = Path(__file__).resolve().parents[1]
        # A project-local file takes precedence; the workspace-level file remains compatible with the existing layout.
        load_dotenv(root / ".env", override=False)
        load_dotenv(root.parent / ".env", override=False)
        data = Path(os.environ.get("CLOUD_MARKETING_DATA_DIR", root / "backend" / "data"))
        return cls(
            root_dir=root,
            data_dir=data,
            database_path=data / "workbench.sqlite3",
            asset_dir=data / "assets",
            export_dir=data / "exports",
            frontend_dir=root,
            provider=os.environ.get("CLOUD_MARKETING_PROVIDER", "mock").lower(),
            text_model=os.environ.get("CLOUD_MARKETING_TEXT_MODEL", "gpt-5.6-terra"),
            image_model=os.environ.get("CLOUD_MARKETING_IMAGE_MODEL", "gpt-image-2"),
            vision_model=os.environ.get("CLOUD_MARKETING_VISION_MODEL", "qwen3-vl-flash"),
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
