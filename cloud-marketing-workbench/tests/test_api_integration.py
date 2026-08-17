from __future__ import annotations

import importlib
import io
import time

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PIL import Image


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

        qr_response = client.post(
            "/api/tracking/qrcodes",
            json={"product_id": "baizhi-01", "platform_id": "xiaohongshu", "source": "pub_api_001"},
        )
        assert qr_response.status_code == 200
        qr_record = qr_response.json()
        assert qr_record["product_name"] == "MonkeyScan"
        assert qr_record["platform_name"] == "小红书"
        assert "image_path" not in qr_record
        assert client.post(
            "/api/tracking/qrcodes",
            json={"product_id": "baizhi-01", "platform_id": "xiaohongshu", "source": "pub_api_001"},
        ).json()["id"] == qr_record["id"]

        context = client.get(f"/api/tracking/qrcodes/{qr_record['id']}")
        assert context.status_code == 200
        assert context.json() == qr_record
        image_response = client.get(qr_record["image_url"])
        assert image_response.status_code == 200
        assert image_response.headers["content-type"] == "image/png"
        with Image.open(io.BytesIO(image_response.content)) as qr_image:
            assert qr_image.size == (512, 512)

        lead_payload = {
            "qr_id": qr_record["id"],
            "product_id": "baizhi-01",
            "platform_id": "xiaohongshu",
            "source": "pub_api_001",
            "mobile": "13800138000",
        }
        lead_response = client.post("/api/tracking/leads", json=lead_payload)
        assert lead_response.status_code == 200
        assert lead_response.json() == {
            "status": "recorded",
            "masked_mobile": "138****8000",
            "redirect_url": "https://monkeyscan-ai.com/",
            "excel_synced": True,
        }
        assert "13800138000" not in lead_response.text
        assert client.post("/api/tracking/leads", json=lead_payload).json()["status"] == "duplicate"

        tampered = {**lead_payload, "source": "pub_tampered"}
        assert client.post("/api/tracking/leads", json=tampered).status_code == 422
        invalid_mobile = {**lead_payload, "mobile": "12345678901"}
        invalid_response = client.post("/api/tracking/leads", json=invalid_mobile)
        assert invalid_response.status_code == 422
        assert "12345678901" not in invalid_response.text
        missing_context = client.post("/api/tracking/leads", json={"mobile": "13800138000"})
        assert missing_context.status_code == 422
        assert "13800138000" not in missing_context.text
        assert client.get("/api/tracking/qrcodes/qr_missing").status_code == 404
        assert client.post(
            "/api/tracking/qrcodes",
            json={"product_id": "missing", "platform_id": "xiaohongshu", "source": "pub_api_001"},
        ).status_code == 422
        assert client.post(
            "/api/tracking/qrcodes",
            json={"product_id": "baizhi-01", "platform_id": "douyin", "source": "pub_api_001"},
        ).status_code == 422
        assert client.post(
            "/api/tracking/qrcodes",
            json={"product_id": "baizhi-01", "platform_id": "wechat", "source": "bad source"},
        ).status_code == 422

        lead_page = client.get("/lead.html")
        lead_script = client.get("/lead.js")
        assert lead_page.status_code == 200 and 'type="tel"' in lead_page.text
        assert 'inputmode="numeric"' in lead_page.text
        assert lead_script.status_code == 200
        assert "innerHTML" not in lead_script.text
        assert "localStorage" not in lead_script.text

        lead_export = tmp_path / "leads.xlsx"
        assert lead_export.is_file()
        workbook = load_workbook(lead_export, read_only=True, data_only=True)
        assert list(workbook.active.values) == [
            ("手机号", "产品名", "社交平台名", "来源", "提交时间"),
            ("13800138000", "MonkeyScan", "小红书", "pub_api_001", lead_export_time(api_module.database)),
        ]
        workbook.close()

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


def lead_export_time(database) -> str:
    return database.one("SELECT submitted_at FROM lead_submissions WHERE mobile_hash IS NOT NULL")["submitted_at"]
