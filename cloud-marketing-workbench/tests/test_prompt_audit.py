from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from backend.audit import PromptAuditRepository
from backend.prompt_registry import RenderedPrompt
from backend.provider_calls import ProviderCall, ProviderCallError


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_prompt_execution_lifecycle(app_services):
    _settings, database, _provider, _service = app_services
    repository = PromptAuditRepository(database)
    execution_id = repository.start(
        job_id="job-1",
        campaign_id="cmp-1",
        stage="COPY_REVIEW",
        attempt=1,
        prompt=RenderedPrompt("review.copy", "COPY_REVIEW", "1.0.0", "rendered"),
        provider="mock",
        model="mock-text",
    )
    repository.succeed(execution_id, ProviderCall({"score": 90}, '{"score":90}', "mock-text", parsed={"score": 90}))

    row = database.one("SELECT * FROM prompt_executions WHERE id=?", (execution_id,))
    assert row["status"] == "SUCCEEDED"
    assert json.loads(row["parsed_response_json"])["score"] == 90
    assert row["finished_at"]


def test_provider_failure_is_audited_before_generation_fails(app_services):
    _settings, database, provider, service = app_services
    provider.generate_copy_call = Mock(
        side_effect=ProviderCallError("boom", raw_response="bad model output", error_type="PARSE_ERROR")
    )
    campaign, _ = service.ensure_campaign("baizhi-01")

    with pytest.raises(ProviderCallError):
        service.generate_channel(
            campaign["id"], "general", "REGENERATE_BUNDLE", {"base_version_id": None}, "job-1"
        )

    row = database.one("SELECT * FROM prompt_executions ORDER BY started_at DESC LIMIT 1")
    assert row["status"] == "FAILED"
    assert row["raw_response"] == "bad model output"
    assert row["error_type"] == "PARSE_ERROR"
    assert service._latest_version(campaign["id"], "general") is None


def test_successful_generation_links_all_calls_and_reviews(app_services):
    _settings, database, _provider, service = app_services
    campaign, _ = service.ensure_campaign("baizhi-01")
    result = service.generate_channel(
        campaign["id"], "general", "REGENERATE_BUNDLE", {"base_version_id": None}, "job-audit"
    )

    rows = database.all("SELECT * FROM prompt_executions WHERE job_id=? ORDER BY started_at", ("job-audit",))
    assert [row["stage"] for row in rows] == [
        "COPY_GENERATION", "COPY_REVIEW", "IMAGE_GENERATION", "VISUAL_REVIEW", "BUNDLE_REVIEW"
    ]
    assert all(row["status"] == "SUCCEEDED" for row in rows)
    assert all(row["version_id"] == result["id"] for row in rows)
    assert all(row["review_report_id"] for row in rows if row["stage"].endswith("REVIEW"))
    assert all("Prompt template version:" in row["rendered_prompt"] or row["stage"].endswith("REVIEW") for row in rows)


def test_later_unscoped_success_does_not_link_an_earlier_failed_call(app_services):
    _settings, database, provider, service = app_services
    campaign, _ = service.ensure_campaign("baizhi-01")
    original = provider.generate_copy_call
    provider.generate_copy_call = Mock(side_effect=ProviderCallError("boom", raw_response="bad"))
    with pytest.raises(ProviderCallError):
        service.generate_channel(campaign["id"], "general", "REGENERATE_BUNDLE", {"base_version_id": None})
    failed_id = database.one("SELECT id FROM prompt_executions WHERE status='FAILED'")["id"]

    provider.generate_copy_call = original
    service.generate_channel(campaign["id"], "general", "REGENERATE_BUNDLE", {"base_version_id": None})

    assert database.one("SELECT version_id FROM prompt_executions WHERE id=?", (failed_id,))["version_id"] is None


def test_audit_page_uses_safe_dom_rendering():
    source = (PROJECT_ROOT / "prompt-audit.js").read_text(encoding="utf-8")
    assert ".innerHTML" not in source
    assert "textContent" in source
