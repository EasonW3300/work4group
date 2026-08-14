from __future__ import annotations

import json
import queue
import threading

from .database import utc_now
from .security import redact_secrets

# A single in-process worker serializes image jobs and SQLite writes for the first single-user release.


class JobWorker:
    def __init__(self, database, service):
        self.database = database
        self.service = service
        self.jobs: queue.Queue[str | None] = queue.Queue()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self._run, name="marketing-generation-worker", daemon=True)
        self.thread.start()
        for job in self.database.all("SELECT id FROM generation_jobs WHERE status='QUEUED' ORDER BY created_at"):
            self.jobs.put(job["id"])

    def stop(self) -> None:
        self.jobs.put(None)
        if self.thread:
            self.thread.join(timeout=5)

    def submit(self, job_id: str) -> None:
        self.jobs.put(job_id)

    def _run(self) -> None:
        while True:
            job_id = self.jobs.get()
            if job_id is None:
                return
            self.process(job_id)

    def process(self, job_id: str) -> None:
        job = self.database.one("SELECT * FROM generation_jobs WHERE id=?", (job_id,))
        if not job or job["status"] != "QUEUED":
            return
        self.database.execute("UPDATE generation_jobs SET status='RUNNING',updated_at=? WHERE id=?", (utc_now(), job_id))
        try:
            payload = json.loads(job["input_json"])
            if job["job_type"] == "INITIAL":
                results = {}
                for channel in ("xiaohongshu", "general"):
                    # Every product-card click regenerates both bundles and links each new draft to its latest version.
                    latest = self.service._latest_version(job["campaign_id"], channel)
                    channel_payload = {
                        "base_version_id": latest["id"] if latest else None,
                        "disable_auto_review": bool(payload.get("disable_auto_review", False)),
                    }
                    results[channel] = self.service.generate_channel(job["campaign_id"], channel, "REGENERATE_BUNDLE", channel_payload, job_id)
                result = {"campaign_id": job["campaign_id"], "channels": results}
            else:
                result = self.service.generate_channel(job["campaign_id"], job["channel"], job["job_type"], payload, job_id)
            self.database.execute(
                "UPDATE generation_jobs SET status='SUCCEEDED',result_json=?,updated_at=? WHERE id=?",
                (json.dumps(result, ensure_ascii=False), utc_now(), job_id),
            )
        except Exception as error:
            self.database.execute(
                "UPDATE generation_jobs SET status='FAILED_RETRYABLE',error=?,updated_at=? WHERE id=?",
                (redact_secrets(error), utc_now(), job_id),
            )
