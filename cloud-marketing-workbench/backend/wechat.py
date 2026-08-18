from __future__ import annotations

import html
import os
import time

import httpx


class WechatOfficialAccountAdapter:
    def __init__(self):
        self.app_id = os.environ.get("WECHAT_OFFICIAL_ACCOUNT_APP_ID", "")
        self.app_secret = os.environ.get("WECHAT_OFFICIAL_ACCOUNT_APP_SECRET", "")
        self._token = ""
        self._expires_at = 0.0

    def _access_token(self) -> str:
        if self._token and time.time() < self._expires_at:
            return self._token
        response = httpx.get("https://api.weixin.qq.com/cgi-bin/token", params={"grant_type": "client_credential", "appid": self.app_id, "secret": self.app_secret}, timeout=20)
        response.raise_for_status()
        data = response.json()
        if not data.get("access_token"):
            raise RuntimeError(f"微信授权失败：{data.get('errcode')} {data.get('errmsg')}")
        self._token = data["access_token"]
        self._expires_at = time.time() + int(data.get("expires_in", 7200)) - 300
        return self._token

    def create_draft(self, title: str, copy: str, image_path: str) -> dict:
        token = self._access_token()
        with open(image_path, "rb") as image_file:
            upload = httpx.post(
                "https://api.weixin.qq.com/cgi-bin/material/add_material",
                params={"access_token": token, "type": "image"},
                files={"media": ("cover.png", image_file, "image/png")}, timeout=60,
            )
        upload.raise_for_status()
        uploaded = upload.json()
        if not uploaded.get("media_id"):
            raise RuntimeError(f"微信封面上传失败：{uploaded.get('errcode')} {uploaded.get('errmsg')}")
        paragraphs = "".join(f"<p>{html.escape(line)}</p>" for line in copy.splitlines() if line.strip())
        response = httpx.post(
            "https://api.weixin.qq.com/cgi-bin/draft/add", params={"access_token": token},
            json={"articles": [{"title": title[:64], "author": "云工作台", "digest": copy[:120], "content": paragraphs or "<p></p>", "content_source_url": "", "thumb_media_id": uploaded["media_id"], "need_open_comment": 0, "only_fans_can_comment": 0}]},
            timeout=60,
        )
        response.raise_for_status()
        data = response.json()
        if not data.get("media_id"):
            raise RuntimeError(f"微信草稿创建失败：{data.get('errcode')} {data.get('errmsg')}")
        return {"media_id": data["media_id"], "cover_media_id": uploaded["media_id"]}

    def submit_publish(self, media_id: str) -> dict:
        token = self._access_token()
        response = httpx.post(
            "https://api.weixin.qq.com/cgi-bin/freepublish/submit",
            params={"access_token": token}, json={"media_id": media_id}, timeout=30,
        )
        response.raise_for_status()
        data = response.json()
        if not data.get("publish_id"):
            raise RuntimeError(f"微信提交发布失败：{data.get('errcode')} {data.get('errmsg')}")
        return data
