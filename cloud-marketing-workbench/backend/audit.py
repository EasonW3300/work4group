from __future__ import annotations

import json
from typing import Any

from .database import Database, new_id, utc_now
from .provider_calls import ProviderCall, ProviderCallError
from .security import redact_secrets


class PromptAuditRepository:
    """Persists a sanitized lifecycle record around each provider call."""

    def __init__(self, database: Database):
        self.database = database

    def start(self, *, job_id: str | None, campaign_id: str, stage: str, attempt: int, prompt, provider: str, model: str) -> str:
        execution_id = new_id("pex")
        self.database.execute(
            """INSERT INTO prompt_executions(
                 id,job_id,campaign_id,stage,attempt,template_name,template_version,
                 rendered_prompt,provider,model,status,started_at
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                execution_id, job_id, campaign_id, stage, attempt, prompt.name, prompt.version,
                prompt.text, provider, model, "STARTED", utc_now(),
            ),
        )
        return execution_id

    def succeed(self, execution_id: str, call: ProviderCall) -> None:
        parsed: Any = call.parsed if call.parsed is not None else call.value
        self.database.execute(
            """UPDATE prompt_executions
               SET status='SUCCEEDED',raw_response=?,parsed_response_json=?,model=?,finished_at=?
               WHERE id=?""",
            (call.raw_response, json.dumps(parsed, ensure_ascii=False), call.model, utc_now(), execution_id),
        )

    def fail(self, execution_id: str, error: Exception) -> None:
        raw_response = error.raw_response if isinstance(error, ProviderCallError) else ""
        error_type = error.error_type if isinstance(error, ProviderCallError) else type(error).__name__
        self.database.execute(
            """UPDATE prompt_executions
               SET status='FAILED',raw_response=?,error_type=?,error_message=?,finished_at=?
               WHERE id=?""",
            (redact_secrets(raw_response), error_type, redact_secrets(error), utc_now(), execution_id),
        )

    def link_version(self, job_id: str | None, version_id: str, execution_ids: list[str] | None = None) -> None:
        if execution_ids:
            placeholders = ",".join("?" for _ in execution_ids)
            self.database.execute(
                f"UPDATE prompt_executions SET version_id=? WHERE id IN ({placeholders})",
                (version_id, *execution_ids),
            )
        elif job_id is not None:
            self.database.execute(
                "UPDATE prompt_executions SET version_id=? WHERE job_id=?",
                (version_id, job_id),
            )

    def link_review(self, execution_id: str, review_report_id: str) -> None:
        self.database.execute(
            "UPDATE prompt_executions SET review_report_id=? WHERE id=?",
            (review_report_id, execution_id),
        )

    def executions_for_job(self, job_id: str) -> list[dict]:
        rows = self.database.all(
            """SELECT pe.*,
                      rr.status AS review_status, rr.score AS review_score,
                      rr.issue_source AS review_issue_source,
                      rr.blocking_json AS review_blocking_json,
                      rr.suggestions_json AS review_suggestions_json
               FROM prompt_executions pe
               LEFT JOIN review_reports rr ON rr.id=pe.review_report_id
               WHERE pe.job_id=?
               ORDER BY pe.started_at, pe.attempt, pe.id""",
            (job_id,),
        )
        result = []
        for row in rows:
            item = dict(row)
            parsed = item.pop("parsed_response_json")
            item["parsed_response"] = json.loads(parsed) if parsed else None
            blocking = item.pop("review_blocking_json")
            suggestions = item.pop("review_suggestions_json")
            if item["review_report_id"]:
                item["review"] = {
                    "id": item["review_report_id"],
                    "status": item.pop("review_status"),
                    "score": item.pop("review_score"),
                    "issue_source": item.pop("review_issue_source"),
                    "blocking_issues": json.loads(blocking or "[]"),
                    "suggestions": json.loads(suggestions or "[]"),
                }
            else:
                item["review"] = None
                item.pop("review_status")
                item.pop("review_score")
                item.pop("review_issue_source")
            result.append(item)
        return result
