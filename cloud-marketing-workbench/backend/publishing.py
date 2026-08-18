from __future__ import annotations

import json
import os
import hashlib
import threading
import time
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import httpx

from .database import Database, new_id, utc_now
from .publish_assets import PublishAssetService
from .wechat import WechatOfficialAccountAdapter

PLATFORMS = {
    "xiaohongshu": {"name": "小红书", "channel": "xiaohongshu", "mode": "manual"},
    "wechat": {"name": "微信公众号", "channel": "general", "mode": "manual"},
    "bilibili": {"name": "BiliBili", "channel": "general", "mode": "manual"},
    "zhihu": {"name": "知乎", "channel": "general", "mode": "manual"},
}


def _configured_modes() -> dict[str, str]:
    raw = os.environ.get("CLOUD_MARKETING_AUTO_PLATFORMS", "")
    result = {key: value["mode"] for key, value in PLATFORMS.items()}
    for platform in raw.split(","):
        if platform.strip() in result:
            result[platform.strip()] = "auto"
    return result


class PublishService:
    def __init__(self, database: Database, asset_dir=None, export_dir=None):
        self.database = database
        self.wechat = WechatOfficialAccountAdapter()
        self.assets = PublishAssetService(database, asset_dir, export_dir) if asset_dir and export_dir else None

    def platforms(self) -> list[dict[str, Any]]:
        self._expire_accounts()
        accounts = {row["platform"]: row for row in self.database.all("SELECT * FROM platform_accounts")}
        modes = _configured_modes()
        result = []
        for platform, config in PLATFORMS.items():
            account = accounts.get(platform)
            direct_wechat = platform == "wechat" and bool(os.environ.get("WECHAT_OFFICIAL_ACCOUNT_APP_ID") and os.environ.get("WECHAT_OFFICIAL_ACCOUNT_APP_SECRET"))
            oauth_available = self._oauth_config(platform) is not None
            result.append({
                "id": platform, "name": config["name"], "channel": config["channel"],
                "mode": modes[platform], "authenticated": direct_wechat or bool(account and account["auth_status"] == "AUTHORIZED"),
                "account_name": "已绑定公众号" if direct_wechat else account.get("account_name") if account else None,
                "auth_status": "AUTHORIZED" if direct_wechat else account.get("auth_status", "UNAUTHORIZED") if account else "UNAUTHORIZED",
                "token_expires_at": account.get("token_expires_at") if account else None,
                "authorization_type": "official" if direct_wechat or oauth_available else "manual",
                "oauth_available": oauth_available,
            })
        return result

    @staticmethod
    def _oauth_config(platform: str) -> dict[str, str] | None:
        prefix = platform.upper()
        config = {
            "authorize_url": os.environ.get(f"{prefix}_OAUTH_AUTHORIZE_URL", ""),
            "token_url": os.environ.get(f"{prefix}_OAUTH_TOKEN_URL", ""),
            "client_id": os.environ.get(f"{prefix}_OAUTH_CLIENT_ID", ""),
            "client_secret": os.environ.get(f"{prefix}_OAUTH_CLIENT_SECRET", ""),
            "scope": os.environ.get(f"{prefix}_OAUTH_SCOPES", ""),
            "redirect_uri": os.environ.get(f"{prefix}_OAUTH_REDIRECT_URI", ""),
        }
        return config if all(config[key] for key in ("authorize_url", "token_url", "client_id", "client_secret", "redirect_uri")) else None

    def authorization_url(self, platform: str, redirect_after: str = "/publish.html") -> dict[str, str]:
        if platform not in PLATFORMS:
            raise ValueError("未知平台")
        config = self._oauth_config(platform)
        if not config:
            raise ValueError(f"{PLATFORMS[platform]['name']}尚未配置官方授权参数，请使用人工发布模式")
        state = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        self.database.execute(
            "INSERT INTO platform_oauth_states(state,platform,redirect_after,created_at,expires_at) VALUES(?,?,?,?,?)",
            (state, platform, redirect_after, now.isoformat(), (now + timedelta(minutes=10)).isoformat()),
        )
        query = {"response_type": "code", "client_id": config["client_id"], "redirect_uri": config["redirect_uri"], "state": state}
        if config["scope"]:
            query["scope"] = config["scope"]
        return {"authorization_url": f"{config['authorize_url']}?{urlencode(query)}", "state": state}

    def oauth_callback(self, platform: str, code: str, state: str) -> dict[str, str]:
        row = self.database.one("SELECT * FROM platform_oauth_states WHERE state=? AND platform=?", (state, platform))
        if not row or row["expires_at"] <= utc_now():
            raise ValueError("授权状态无效或已过期，请重新登录")
        config = self._oauth_config(platform)
        if not config:
            raise ValueError("平台 OAuth 配置不完整")
        response = httpx.post(config["token_url"], data={
            "grant_type": "authorization_code", "code": code, "client_id": config["client_id"],
            "client_secret": config["client_secret"], "redirect_uri": config["redirect_uri"],
        }, timeout=20)
        response.raise_for_status()
        payload = response.json()
        access_token = payload.get("access_token")
        if not access_token:
            raise ValueError(f"平台未返回访问令牌：{payload.get('error_description') or payload.get('message') or '未知错误'}")
        now = datetime.now(timezone.utc)
        expires_at = (now + timedelta(seconds=int(payload.get("expires_in", 7200)))).isoformat()
        external_id = str(payload.get("open_id") or payload.get("openid") or payload.get("uid") or "") or None
        account_name = payload.get("account_name") or payload.get("nickname") or f"已授权{PLATFORMS[platform]['name']}账号"
        self.database.execute(
            "INSERT INTO platform_accounts(id,platform,external_account_id,account_name,auth_status,access_token,refresh_token,token_expires_at,scopes_json,metadata_json,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(platform) DO UPDATE SET external_account_id=excluded.external_account_id,account_name=excluded.account_name,auth_status='AUTHORIZED',access_token=excluded.access_token,refresh_token=excluded.refresh_token,token_expires_at=excluded.token_expires_at,metadata_json=excluded.metadata_json,updated_at=excluded.updated_at",
            (new_id("acct"), platform, external_id, account_name, "AUTHORIZED", access_token, payload.get("refresh_token"), expires_at, json.dumps(config["scope"].split()), json.dumps({"token_type": payload.get("token_type")}), now.isoformat(), now.isoformat()),
        )
        self.database.execute("DELETE FROM platform_oauth_states WHERE state=?", (state,))
        return {"redirect_after": row["redirect_after"], "platform": platform}

    def _expire_accounts(self) -> None:
        now = utc_now()
        for account in self.database.all(
            "SELECT * FROM platform_accounts WHERE auth_status='AUTHORIZED' AND token_expires_at IS NOT NULL AND token_expires_at<=?",
            (now,),
        ):
            if account.get("refresh_token") and self._oauth_config(account["platform"]):
                try:
                    self._refresh_account(account)
                    continue
                except Exception as error:
                    self.database.execute(
                        "UPDATE platform_accounts SET last_error=?,updated_at=? WHERE id=?",
                        (f"令牌刷新失败：{error}", now, account["id"]),
                    )
        self.database.execute(
            "UPDATE platform_accounts SET auth_status='EXPIRED',last_error='授权已过期，请重新登录',updated_at=? "
            "WHERE auth_status='AUTHORIZED' AND token_expires_at IS NOT NULL AND token_expires_at<=?",
            (now, now),
        )

    def _refresh_account(self, account: dict[str, Any]) -> None:
        config = self._oauth_config(account["platform"])
        response = httpx.post(config["token_url"], data={
            "grant_type": "refresh_token", "refresh_token": account["refresh_token"],
            "client_id": config["client_id"], "client_secret": config["client_secret"],
        }, timeout=20)
        response.raise_for_status()
        payload = response.json()
        if not payload.get("access_token"):
            raise RuntimeError(payload.get("error_description") or "平台未返回访问令牌")
        expires_at = (datetime.now(timezone.utc) + timedelta(seconds=int(payload.get("expires_in", 7200)))).isoformat()
        self.database.execute(
            "UPDATE platform_accounts SET access_token=?,refresh_token=?,token_expires_at=?,auth_status='AUTHORIZED',last_error=NULL,updated_at=? WHERE id=?",
            (payload["access_token"], payload.get("refresh_token") or account["refresh_token"], expires_at, utc_now(), account["id"]),
        )

    def set_manual_authorized(self, platform: str, account_name: str = "本地授权账号") -> dict[str, Any]:
        if platform not in PLATFORMS:
            raise ValueError("未知平台")
        now = utc_now()
        account_id = new_id("acct")
        self.database.execute(
            "INSERT INTO platform_accounts(id,platform,external_account_id,account_name,auth_status,scopes_json,metadata_json,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(platform) DO UPDATE SET account_name=excluded.account_name,auth_status=excluded.auth_status,updated_at=excluded.updated_at",
            (account_id, platform, None, account_name, "AUTHORIZED", "[]", "{}", now, now),
        )
        return next(item for item in self.platforms() if item["id"] == platform)

    def revoke(self, platform: str) -> None:
        self.database.execute("DELETE FROM platform_accounts WHERE platform=?", (platform,))

    def create_batch(self, campaign_id: str, platforms: list[str], *, scheduled_auto_publish: bool = False) -> dict[str, Any]:
        if not platforms or any(platform not in PLATFORMS for platform in platforms):
            raise ValueError("请选择有效的发布平台")
        campaign = self.database.one("SELECT id FROM campaigns WHERE id=?", (campaign_id,))
        if not campaign:
            raise ValueError("营销活动不存在")
        batch_id = new_id("pub")
        now = utc_now()
        states = {item["id"]: item for item in self.platforms()}
        unauthorized = [PLATFORMS[item]["name"] for item in dict.fromkeys(platforms) if not states[item]["authenticated"]]
        if unauthorized:
            raise ValueError(f"请先授权平台：{'、'.join(unauthorized)}")
        prepared = []
        for platform in dict.fromkeys(platforms):
            channel = PLATFORMS[platform]["channel"]
            column = "current_xiaohongshu_version_id" if channel == "xiaohongshu" else "current_general_version_id"
            version = self.database.one(f"SELECT {column} AS id FROM campaigns WHERE id=?", (campaign_id,))
            if not version or not version["id"]:
                raise ValueError(f"{PLATFORMS[platform]['name']}缺少已保存素材")
            content = self.database.one("SELECT title,copy,saved_at FROM channel_versions WHERE id=?", (version["id"],))
            if not content or not content["saved_at"]:
                raise ValueError(f"{PLATFORMS[platform]['name']}只能发布已保存素材")
            fingerprint = hashlib.sha256(f"{platform}\n{content['title'].strip()}\n{content['copy'].strip()}".encode()).hexdigest()
            duplicate = self.database.one("SELECT id FROM publication_fingerprints WHERE platform=? AND fingerprint=?", (platform, fingerprint))
            if duplicate:
                raise ValueError(f"{PLATFORMS[platform]['name']}本次内容与历史发布相同，请先修改并保存内容")
            prepared.append((platform, channel, version["id"], fingerprint))
        self.database.execute("INSERT INTO publish_batches(id,campaign_id,requested_platforms_json,status,created_at) VALUES(?,?,?,?,?)", (batch_id, campaign_id, json.dumps(platforms), "RUNNING", now))
        for platform, channel, version_id, fingerprint in prepared:
            attempt_id = new_id("attempt")
            mode = _configured_modes()[platform]
            status = "MANUAL_ACTION_REQUIRED" if mode == "manual" else "QUEUED"
            self.database.execute(
                "INSERT INTO publish_attempts(id,batch_id,campaign_id,platform,channel,channel_version_id,status,request_json,idempotency_key,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (attempt_id, batch_id, campaign_id, platform, channel, version_id, status, json.dumps({"mode": mode}), f"{batch_id}:{platform}", now, now),
            )
            try:
                prepared_assets = self.assets.prepare(attempt_id, campaign_id, platform, version_id) if self.assets else {}
                version_payload = self.database.one("SELECT title,copy FROM channel_versions WHERE id=?", (version_id,)) or {}
                platform_payload = {
                    "title": version_payload.get("title", ""), "body": version_payload.get("copy", ""),
                    "image_path": prepared_assets.get("publish_path"), "landing_url": prepared_assets.get("landing_url"),
                    "image_format": "image/jpeg", "platform": platform,
                }
                self.database.execute(
                    "UPDATE publish_attempts SET request_json=?,updated_at=? WHERE id=?",
                    (json.dumps({"mode": mode, "platform_payload": platform_payload}, ensure_ascii=False), utc_now(), attempt_id),
                )
                self.database.execute(
                    "INSERT OR IGNORE INTO publication_fingerprints(id,platform,campaign_id,channel_version_id,fingerprint,publish_attempt_id,created_at) VALUES(?,?,?,?,?,?,?)",
                    (new_id("fp"), platform, campaign_id, version_id, fingerprint, attempt_id, utc_now()),
                )
                if platform == "wechat" and mode == "auto":
                    self._publish_wechat(attempt_id, campaign_id, version_id, fingerprint, submit=scheduled_auto_publish, image_path=prepared_assets.get("publish_path"))
            except Exception as error:
                self.database.execute(
                    "UPDATE publish_attempts SET status='FAILED',error_code='ASSET_PREPARATION_FAILED',error_message=?,updated_at=? WHERE id=?",
                    (str(error), utc_now(), attempt_id),
                )
        return self.batch(batch_id)

    def _publish_wechat(self, attempt_id: str, campaign_id: str, version_id: str, fingerprint: str, *, submit: bool, image_path: str | None = None) -> None:
        self.database.execute("UPDATE publish_attempts SET status='UPLOADING',started_at=?,updated_at=? WHERE id=?", (utc_now(), utc_now(), attempt_id))
        try:
            version = self.database.one("SELECT title,copy FROM channel_versions WHERE id=?", (version_id,))
            asset = {"path": image_path} if image_path else self.database.one("SELECT path FROM assets WHERE version_id=? ORDER BY created_at DESC LIMIT 1", (version_id,))
            if not version or not asset:
                raise RuntimeError("微信公众号发布素材不完整")
            result = self.wechat.create_draft(version["title"], version["copy"], asset["path"])
            now = utc_now()
            self.database.execute("UPDATE publish_attempts SET status='DRAFT_CREATED',platform_post_id=?,response_json=?,updated_at=? WHERE id=?", (result["media_id"], json.dumps(result), now, attempt_id))
            if submit:
                try:
                    submitted = self.wechat.submit_publish(result["media_id"])
                    result.update({"publish_id": submitted["publish_id"], "publish_status": "SUBMITTED"})
                    self.database.execute("UPDATE publish_attempts SET status='SUBMITTED',platform_post_id=?,response_json=?,published_at=?,updated_at=? WHERE id=?", (submitted["publish_id"], json.dumps(result), utc_now(), utc_now(), attempt_id))
                except Exception as error:
                    self.database.execute("UPDATE publish_attempts SET status='DRAFT_CREATED',error_code='WECHAT_PUBLISH_FAILED',error_message=?,updated_at=? WHERE id=?", (f"草稿已创建；自动发布未完成：{error}", utc_now(), attempt_id))
        except Exception as error:
            code = "WECHAT_PUBLISH_FAILED" if "提交发布失败" in str(error) else "WECHAT_DRAFT_FAILED"
            self.database.execute("UPDATE publish_attempts SET status='FAILED',error_code=?,error_message=?,updated_at=? WHERE id=?", (code, str(error), utc_now(), attempt_id))

    def schedule(self, campaign_id: str, platforms: list[str], scheduled_at: str, timezone_name: str) -> dict[str, Any]:
        moment = datetime.fromisoformat(scheduled_at.replace("Z", "+00:00"))
        if moment.tzinfo is None:
            raise ValueError("scheduled_at 必须包含时区")
        if moment <= datetime.now(timezone.utc):
            raise ValueError("定时时间必须晚于当前时间")
        schedule_id, now = new_id("schedule"), utc_now()
        self.database.execute("INSERT INTO scheduled_publications(id,campaign_id,platforms_json,scheduled_at,timezone,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)", (schedule_id, campaign_id, json.dumps(platforms), moment.astimezone(timezone.utc).isoformat(), timezone_name, "SCHEDULED", now, now))
        return self.schedule_view(schedule_id)

    def schedule_view(self, schedule_id: str) -> dict[str, Any]:
        row = self.database.one("SELECT * FROM scheduled_publications WHERE id=?", (schedule_id,))
        if not row: raise ValueError("定时发布任务不存在")
        row["platforms"] = json.loads(row.pop("platforms_json"))
        return row

    def due_schedules(self) -> list[dict[str, Any]]:
        now = utc_now()
        def claim(connection):
            rows = [dict(row) for row in connection.execute(
                "SELECT * FROM scheduled_publications WHERE status='SCHEDULED' AND scheduled_at<=? ORDER BY scheduled_at", (now,)
            ).fetchall()]
            claimed = []
            for row in rows:
                changed = connection.execute(
                    "UPDATE scheduled_publications SET status='PROCESSING',updated_at=? WHERE id=? AND status='SCHEDULED'",
                    (now, row["id"]),
                ).rowcount
                if changed:
                    row["status"] = "PROCESSING"
                    claimed.append(row)
            return claimed
        return self.database.transaction(claim)

    def campaign_schedules(self, campaign_id: str) -> list[dict[str, Any]]:
        return [self.schedule_view(row["id"]) for row in self.database.all(
            "SELECT id FROM scheduled_publications WHERE campaign_id=? ORDER BY created_at DESC", (campaign_id,)
        )]

    def execute_schedule(self, row: dict[str, Any]) -> None:
        now = utc_now()
        try:
            batch = self.create_batch(row["campaign_id"], json.loads(row["platforms_json"]), scheduled_auto_publish=True)
            statuses = [item["status"] for item in batch["attempts"]]
            status = "FAILED" if statuses and all(value == "FAILED" for value in statuses) else "COMPLETED_PARTIAL" if any(value in {"FAILED", "DRAFT_CREATED"} for value in statuses) else "COMPLETED"
            error = "；".join(item["error_message"] for item in batch["attempts"] if item.get("error_message")) or None
            self.database.execute("UPDATE scheduled_publications SET status=?,batch_id=?,error=?,updated_at=? WHERE id=?", (status, batch["id"], error, now, row["id"]))
        except Exception as error:
            self.database.execute("UPDATE scheduled_publications SET status='FAILED',error=?,updated_at=? WHERE id=?", (str(error), now, row["id"]))

    def batch(self, batch_id: str) -> dict[str, Any]:
        batch = self.database.one("SELECT * FROM publish_batches WHERE id=?", (batch_id,))
        if not batch:
            raise ValueError("发布批次不存在")
        attempts = self.database.all("SELECT * FROM publish_attempts WHERE batch_id=? ORDER BY created_at", (batch_id,))
        batch["requested_platforms"] = json.loads(batch.pop("requested_platforms_json"))
        batch["attempts"] = attempts
        if attempts and all(item["status"] in {"PUBLISHED", "SUBMITTED", "DRAFT_CREATED", "MANUAL_ACTION_REQUIRED", "FAILED", "AUTH_EXPIRED"} for item in attempts):
            batch["status"] = "COMPLETED"
        return batch

    def campaign_batches(self, campaign_id: str) -> list[dict[str, Any]]:
        return [self.batch(row["id"]) for row in self.database.all("SELECT id FROM publish_batches WHERE campaign_id=? ORDER BY created_at DESC", (campaign_id,))]

    def cancel_schedule(self, schedule_id: str) -> dict[str, Any]:
        row = self.schedule_view(schedule_id)
        if row["status"] != "SCHEDULED": raise ValueError("只能取消尚未执行的定时任务")
        self.database.execute("UPDATE scheduled_publications SET status='CANCELLED',updated_at=? WHERE id=?", (utc_now(), schedule_id))
        return self.schedule_view(schedule_id)

    def retry_attempt(self, attempt_id: str) -> dict[str, Any]:
        attempt = self.database.one("SELECT * FROM publish_attempts WHERE id=?", (attempt_id,))
        if not attempt: raise ValueError("发布记录不存在")
        if attempt["status"] != "FAILED": raise ValueError("只能重试失败的发布记录")
        self.database.execute("DELETE FROM publication_fingerprints WHERE publish_attempt_id=?", (attempt_id,))
        return self.create_batch(attempt["campaign_id"], [attempt["platform"]])

    def manual_package(self, attempt_id: str):
        return self.assets.package(attempt_id)

    def complete_manual(self, attempt_id: str, platform_post_id: str | None = None, platform_post_url: str | None = None) -> dict[str, Any]:
        attempt = self.database.one("SELECT * FROM publish_attempts WHERE id=?", (attempt_id,))
        if not attempt:
            raise ValueError("发布记录不存在")
        if attempt["status"] != "MANUAL_ACTION_REQUIRED":
            raise ValueError("只有等待人工发布的任务可以标记完成")
        now = utc_now()
        self.database.execute(
            "UPDATE publish_attempts SET status='PUBLISHED',platform_post_id=?,platform_post_url=?,published_at=?,updated_at=? WHERE id=?",
            (platform_post_id, platform_post_url, now, now, attempt_id),
        )
        return self.database.one("SELECT * FROM publish_attempts WHERE id=?", (attempt_id,))


class PublishScheduler:
    def __init__(self, service: PublishService): self.service, self.stop_event, self.thread = service, threading.Event(), None
    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True); self.thread.start()
    def stop(self):
        self.stop_event.set()
        if self.thread: self.thread.join(timeout=3)
    def _run(self):
        while not self.stop_event.wait(2):
            for row in self.service.due_schedules(): self.service.execute_schedule(row)
