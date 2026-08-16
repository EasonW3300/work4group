from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .products import PRODUCTS

# sqlite3 persists workflow state; a process lock keeps short transactions deterministic for the single worker.


SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
  id TEXT PRIMARY KEY, source_id TEXT NOT NULL, name TEXT NOT NULL, snapshot_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS campaigns (
  id TEXT PRIMARY KEY, product_id TEXT NOT NULL REFERENCES products(id),
  current_xiaohongshu_version_id TEXT, current_general_version_id TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS channel_versions (
  id TEXT PRIMARY KEY, campaign_id TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
  channel TEXT NOT NULL CHECK(channel IN ('xiaohongshu','general')),
  title TEXT NOT NULL, copy TEXT NOT NULL, status TEXT NOT NULL,
  parent_version_id TEXT REFERENCES channel_versions(id), generation_type TEXT NOT NULL,
  created_at TEXT NOT NULL, saved_at TEXT
);
CREATE TABLE IF NOT EXISTS assets (
  id TEXT PRIMARY KEY, version_id TEXT NOT NULL REFERENCES channel_versions(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, path TEXT NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL,
  sha256 TEXT NOT NULL, prompt TEXT NOT NULL, model TEXT NOT NULL, quality_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS generation_jobs (
  id TEXT PRIMARY KEY, campaign_id TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
  channel TEXT, job_type TEXT NOT NULL, status TEXT NOT NULL, input_json TEXT NOT NULL,
  result_json TEXT, error TEXT, retries INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_sessions (
  id TEXT PRIMARY KEY, campaign_id TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_messages (
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
  role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS proposed_actions (
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
  action_type TEXT NOT NULL, channel TEXT, payload_json TEXT NOT NULL,
  status TEXT NOT NULL, base_version_id TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS review_reports (
  id TEXT PRIMARY KEY, job_id TEXT, version_id TEXT REFERENCES channel_versions(id) ON DELETE SET NULL,
  stage TEXT NOT NULL, attempt INTEGER NOT NULL, status TEXT NOT NULL,
  score INTEGER NOT NULL, issue_source TEXT, blocking_json TEXT NOT NULL,
  suggestions_json TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS prompt_executions (
  id TEXT PRIMARY KEY,
  job_id TEXT,
  campaign_id TEXT,
  version_id TEXT,
  asset_id TEXT,
  review_report_id TEXT,
  stage TEXT NOT NULL,
  attempt INTEGER NOT NULL,
  template_name TEXT NOT NULL,
  template_version TEXT NOT NULL,
  rendered_prompt TEXT NOT NULL,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('STARTED','SUCCEEDED','FAILED')),
  raw_response TEXT,
  parsed_response_json TEXT,
  error_type TEXT,
  error_message TEXT,
  started_at TEXT NOT NULL,
  finished_at TEXT
);
CREATE TABLE IF NOT EXISTS platform_authorizations (
  platform_id TEXT PRIMARY KEY,
  account_label TEXT NOT NULL,
  is_authenticated INTEGER NOT NULL,
  access_token TEXT NOT NULL,
  refreshed_at TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS publish_records (
  id TEXT PRIMARY KEY,
  campaign_id TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
  product_id TEXT NOT NULL REFERENCES products(id),
  platform_id TEXT NOT NULL,
  channel TEXT NOT NULL,
  version_id TEXT NOT NULL REFERENCES channel_versions(id),
  source_url TEXT NOT NULL,
  qr_record_id TEXT NOT NULL DEFAULT '',
  qr_payload TEXT NOT NULL DEFAULT '',
  qr_path TEXT NOT NULL,
  original_image_path TEXT NOT NULL DEFAULT '',
  final_image_path TEXT NOT NULL,
  qr_bounds_json TEXT NOT NULL DEFAULT '{}',
  validation_json TEXT NOT NULL DEFAULT '{}',
  sha256 TEXT NOT NULL,
  status TEXT NOT NULL,
  error TEXT,
  published_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS exports (
  id TEXT PRIMARY KEY, campaign_id TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
  manifest_json TEXT NOT NULL, archive_path TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_campaign_product ON campaigns(product_id);
CREATE INDEX IF NOT EXISTS idx_versions_campaign_channel ON channel_versions(campaign_id, channel, created_at);
CREATE INDEX IF NOT EXISTS idx_prompt_executions_job ON prompt_executions(job_id, started_at);
CREATE INDEX IF NOT EXISTS idx_prompt_executions_campaign ON prompt_executions(campaign_id, started_at);
CREATE INDEX IF NOT EXISTS idx_prompt_executions_version ON prompt_executions(version_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_publish_records_identity ON publish_records(campaign_id, platform_id, version_id);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, self.connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(SCHEMA)
            self._ensure_publish_columns(connection)
            now = utc_now()
            for product in PRODUCTS:
                connection.execute(
                    "INSERT INTO products(id,source_id,name,snapshot_json,updated_at) VALUES(?,?,?,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET source_id=excluded.source_id,name=excluded.name,snapshot_json=excluded.snapshot_json,updated_at=excluded.updated_at",
                    (product["id"], product["source_id"], product["name"], json.dumps(product, ensure_ascii=False), now),
                )
            connection.execute(
                "UPDATE generation_jobs SET status='FAILED_RETRYABLE', error='服务重启中断任务', updated_at=? WHERE status='RUNNING'",
                (now,),
            )

    def _ensure_publish_columns(self, connection: sqlite3.Connection) -> None:
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(publish_records)").fetchall()}
        additions = {
            "qr_record_id": "TEXT NOT NULL DEFAULT ''",
            "qr_payload": "TEXT NOT NULL DEFAULT ''",
            "original_image_path": "TEXT NOT NULL DEFAULT ''",
            "qr_bounds_json": "TEXT NOT NULL DEFAULT '{}'",
            "validation_json": "TEXT NOT NULL DEFAULT '{}'",
        }
        for column, definition in additions.items():
            if column not in columns:
                connection.execute(f"ALTER TABLE publish_records ADD COLUMN {column} {definition}")

    def one(self, query: str, params: tuple[Any, ...] = ()) -> dict | None:
        with self.connect() as connection:
            row = connection.execute(query, params).fetchone()
            return dict(row) if row else None

    def all(self, query: str, params: tuple[Any, ...] = ()) -> list[dict]:
        with self.connect() as connection:
            return [dict(row) for row in connection.execute(query, params).fetchall()]

    def execute(self, query: str, params: tuple[Any, ...] = ()) -> None:
        with self._lock, self.connect() as connection:
            connection.execute(query, params)

    def transaction(self, callback):
        with self._lock, self.connect() as connection:
            return callback(connection)
