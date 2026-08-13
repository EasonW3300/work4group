from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Tests import the application package from the repository root without installing it globally.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from backend.config import Settings
from backend.database import Database
from backend.providers import MockProvider
from backend.service import CampaignService


@pytest.fixture()
def app_services(tmp_path):
    settings = Settings(
        root_dir=PROJECT_ROOT,
        data_dir=tmp_path,
        database_path=tmp_path / "test.sqlite3",
        asset_dir=tmp_path / "assets",
        export_dir=tmp_path / "exports",
        frontend_dir=PROJECT_ROOT,
        provider="mock",
        text_model="mock-text",
        image_model="mock-image",
    )
    settings.ensure_directories()
    database = Database(settings.database_path)
    database.initialize()
    provider = MockProvider()
    service = CampaignService(database, provider, settings)
    return settings, database, provider, service


@pytest.fixture()
def generated_campaign(app_services):
    settings, database, provider, service = app_services
    campaign, _ = service.ensure_campaign("baizhi-01")
    for channel in ("xiaohongshu", "general"):
        service.generate_channel(campaign["id"], channel, "REGENERATE_BUNDLE", {"base_version_id": None})
    return settings, database, provider, service, campaign
