from __future__ import annotations

import importlib
import time

from fastapi.testclient import TestClient


def wait_for_job(client: TestClient, job_id: str) -> dict:
    for _ in range(100):
        response = client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200
        job = response.json()
        if job["status"] in ("SUCCEEDED", "FAILED_RETRYABLE"):
            return job
        time.sleep(0.03)
    raise AssertionError("generation job timed out")


def test_same_origin_api_generate_edit_save_and_static_pages(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUD_MARKETING_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CLOUD_MARKETING_PROVIDER", "mock")
    api_module = importlib.import_module("backend.api")

    with TestClient(api_module.app) as client:
        assert client.get("/api/health").json()["status"] == "ok"
        created = client.post("/api/products/baichuan-01/campaigns")
        assert created.status_code == 200
        job_id = created.json()["job_id"]
        assert wait_for_job(client, job_id)["status"] == "SUCCEEDED"
        audit = client.get(f"/api/internal/jobs/{job_id}/audit")
        assert audit.status_code == 200
        assert audit.json()["job"]["id"] == job_id
        assert audit.json()["executions"]
        assert all("rendered_prompt" in item for item in audit.json()["executions"])
        assert client.get("/api/internal/jobs/job_missing/audit").status_code == 404
        assert client.get("/prompt-audit.html").status_code == 200
        assert client.get("/prompt-audit.js").status_code == 200

        campaign = client.get("/api/campaigns/by-product/baichuan-01").json()
        channel = campaign["channels"]["xiaohongshu"]["draft"]
        save = client.put(
            f"/api/campaigns/{campaign['id']}/channels/xiaohongshu/save",
            json={"base_version_id": channel["id"], "title": "可信安全防护", "copy": "保存后的持久化营销文案"},
        )
        assert save.status_code == 200
        refreshed = client.get(f"/api/campaigns/{campaign['id']}").json()
        assert refreshed["channels"]["xiaohongshu"]["saved"]["copy"] == "保存后的持久化营销文案"
        assert client.get(save.json()["asset"]["url"]).status_code == 200

        general = refreshed["channels"]["general"]["draft"]
        assert client.put(
            f"/api/campaigns/{campaign['id']}/channels/general/save",
            json={"base_version_id": general["id"], "title": general["title"], "copy": general["copy"]},
        ).status_code == 200
        export = client.post(f"/api/campaigns/{campaign['id']}/exports")
        assert export.status_code == 200
        manifest = export.json()
        assert len(manifest["files"]) == 4
        assert client.get(f"/api/exports/{manifest['id']}/archive").headers["content-type"] == "application/zip"
        first_file = manifest["files"][0]
        assert client.get(f"/api/exports/{manifest['id']}/files/{first_file['id']}").status_code == 200

        editor = client.get("/marketing-editor.html?product=baichuan-01")
        assert editor.status_code == 200
        assert "AI 调整助手" in editor.text
        assert client.get("/../requirements.txt").status_code == 404
