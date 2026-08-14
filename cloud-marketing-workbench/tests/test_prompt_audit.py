from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest.mock import Mock

import pytest

from backend.audit import PromptAuditRepository
from backend.prompt_registry import RenderedPrompt
from backend.prompt_registry import PromptRenderError
from backend.provider_calls import ProviderCall, ProviderCallError
from backend.worker import JobWorker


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


def test_failed_job_remains_available_through_audit_view(app_services):
    _settings, _database, provider, service = app_services
    campaign, _ = service.ensure_campaign("baizhi-01")
    job_id = service.create_job(campaign["id"], "REGENERATE_BUNDLE", "general", {"base_version_id": None})
    provider.generate_copy_call = Mock(
        side_effect=ProviderCallError("boom", raw_response="bad model output", error_type="PARSE_ERROR")
    )

    with pytest.raises(ProviderCallError):
        service.generate_channel(
            campaign["id"], "general", "REGENERATE_BUNDLE", {"base_version_id": None}, job_id
        )

    payload = service.audit_view(job_id)
    assert payload["job"]["id"] == job_id
    assert payload["executions"][0]["status"] == "FAILED"
    assert payload["executions"][0]["raw_response"] == "bad model output"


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
    image_execution = next(row for row in rows if row["stage"] == "IMAGE_GENERATION")
    assert image_execution["asset_id"] == result["asset"]["id"]
    assert image_execution["rendered_prompt"] == result["asset"]["prompt"]
    assert json.loads(image_execution["parsed_response_json"])["final_asset"]["sha256"] == result["asset"]["sha256"]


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


def test_audit_failure_redacts_credentials(app_services):
    _settings, database, _provider, _service = app_services
    repository = PromptAuditRepository(database)
    execution_id = repository.start(
        job_id="job-secret", campaign_id="cmp-secret", stage="COPY_GENERATION", attempt=1,
        prompt=RenderedPrompt("copy.general", "COPY_GENERATION", "1", "prompt"),
        provider="mock", model="mock-text",
    )
    secret = "sk-test-secret-value"
    repository.fail(execution_id, ProviderCallError(
        f"Authorization: Bearer {secret}\nCookie: session={secret}; refresh=second-secret-value\n"
        f"https://temporary.example/image.png?token={secret}",
        raw_response=f'{{"api_key":"{secret}"}}',
    ))

    row = database.one("SELECT raw_response,error_message FROM prompt_executions WHERE id=?", (execution_id,))
    assert secret not in row["raw_response"]
    assert secret not in row["error_message"]
    assert "second-secret-value" not in row["error_message"]
    assert "temporary.example" not in row["error_message"]
    assert "[REDACTED]" in row["error_message"]


def test_runtime_render_failure_is_audited(app_services, monkeypatch):
    _settings, database, _provider, service = app_services
    campaign, _ = service.ensure_campaign("baizhi-01")
    monkeypatch.setattr("backend.service.copy_prompt_rendered", Mock(side_effect=PromptRenderError("missing context")))

    with pytest.raises(PromptRenderError):
        service.generate_channel(
            campaign["id"], "general", "REGENERATE_BUNDLE", {"base_version_id": None}, "job-render"
        )

    row = database.one("SELECT * FROM prompt_executions WHERE job_id='job-render'")
    assert row["status"] == "FAILED"
    assert row["error_type"] == "PromptRenderError"


def test_version_and_audit_associations_roll_back_together(app_services):
    _settings, database, _provider, service = app_services
    campaign, _ = service.ensure_campaign("baizhi-01")
    database.execute("""CREATE TRIGGER fail_prompt_version_link
        BEFORE UPDATE OF version_id ON prompt_executions
        WHEN NEW.version_id IS NOT NULL
        BEGIN SELECT RAISE(ABORT, 'link failed'); END""")

    with pytest.raises(sqlite3.IntegrityError, match="link failed"):
        service.generate_channel(
            campaign["id"], "general", "REGENERATE_BUNDLE", {"base_version_id": None}, "job-atomic"
        )

    assert service._latest_version(campaign["id"], "general") is None
    assert database.one("SELECT COUNT(*) AS count FROM assets")["count"] == 0


def test_worker_job_error_uses_the_same_secret_redaction(app_services):
    _settings, database, provider, service = app_services
    campaign, _ = service.ensure_campaign("baizhi-01")
    job_id = service.create_job(campaign["id"], "REGENERATE_BUNDLE", "general", {"base_version_id": None})
    secret = "sk-worker-secret-value"
    provider.generate_copy_call = Mock(side_effect=ProviderCallError(
        f"Cookie: session={secret} https://temporary.example/result.png?token={secret}"
    ))

    JobWorker(database, service).process(job_id)

    error = database.one("SELECT error FROM generation_jobs WHERE id=?", (job_id,))["error"]
    assert secret not in error
    assert "temporary.example" not in error
    assert "[REDACTED]" in error
