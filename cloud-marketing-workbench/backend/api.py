from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .config import Settings
from .database import Database
from .exports import ExportService
from .providers import create_provider
from .service import CampaignService, ConflictError, NotFoundError
from .worker import JobWorker

# FastAPI exposes typed workflow endpoints and serves the existing frontend from the same origin.

settings = Settings.from_env()
settings.ensure_directories()
database = Database(settings.database_path)
database.initialize()
provider = create_provider(settings)
service = CampaignService(database, provider, settings)
worker = JobWorker(database, service)
export_service = ExportService(database, settings)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    export_service.cleanup()
    worker.start()
    yield
    worker.stop()


app = FastAPI(title="云产品营销内容工作台", lifespan=lifespan)
app.mount("/assets", StaticFiles(directory=settings.asset_dir), name="assets")


class VersionRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    base_version_id: Optional[str] = None
    title: str = Field(default="", max_length=20)
    marketing_copy: str = Field(default="", alias="copy")
    instruction: str = ""
    disable_auto_review: bool = False


class GenerationOptions(BaseModel):
    disable_auto_review: bool = False


class ConfirmActionRequest(BaseModel):
    disable_auto_review: bool = False


class SaveRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    base_version_id: str
    title: str = Field(min_length=1, max_length=20)
    marketing_copy: str = Field(min_length=1, alias="copy")


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


def api_call(callback):
    try:
        return callback()
    except NotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ConflictError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.get("/api/health")
def health():
    return {"status": "ok", "provider": settings.provider}


@app.post("/api/products/{product_id}/campaigns")
def create_campaign(product_id: str, request: Optional[GenerationOptions] = None):
    def operation():
        campaign, created = service.ensure_campaign(product_id)
        # The card button is an explicit generation command, including when prior drafts already exist.
        job_id = service.create_job(
            campaign["id"], "INITIAL", None,
            {"disable_auto_review": request.disable_auto_review if request else False},
        )
        worker.submit(job_id)
        return {"campaign_id": campaign["id"], "job_id": job_id, "created": created}
    return api_call(operation)


@app.get("/api/campaigns/by-product/{product_id}")
def campaign_by_product(product_id: str):
    campaign = database.one("SELECT id FROM campaigns WHERE product_id=?", (product_id,))
    if not campaign:
        raise HTTPException(status_code=404, detail="该产品尚未生成营销内容")
    return api_call(lambda: service.campaign_view(campaign["id"]))


@app.get("/api/campaigns/{campaign_id}")
def get_campaign(campaign_id: str):
    return api_call(lambda: service.campaign_view(campaign_id))


@app.post("/api/campaigns/{campaign_id}/channels/{channel}/regenerate")
def regenerate(campaign_id: str, channel: str, request: VersionRequest):
    if channel not in ("xiaohongshu", "general"):
        raise HTTPException(status_code=404, detail="未知渠道")
    job_id = api_call(lambda: service.create_job(campaign_id, "REGENERATE_BUNDLE", channel, request.model_dump(by_alias=True)))
    worker.submit(job_id)
    return {"job_id": job_id}


@app.post("/api/campaigns/{campaign_id}/channels/{channel}/regenerate-images")
def regenerate_images(campaign_id: str, channel: str, request: VersionRequest):
    if channel not in ("xiaohongshu", "general"):
        raise HTTPException(status_code=404, detail="未知渠道")
    job_id = api_call(lambda: service.create_job(campaign_id, "REGENERATE_IMAGE", channel, request.model_dump(by_alias=True)))
    worker.submit(job_id)
    return {"job_id": job_id}


@app.put("/api/campaigns/{campaign_id}/channels/{channel}/save")
def save_channel(campaign_id: str, channel: str, request: SaveRequest):
    return api_call(lambda: service.save_channel(campaign_id, channel, request.base_version_id, request.title, request.marketing_copy))


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    return api_call(lambda: service.serialize_job(job_id))


@app.get("/api/internal/jobs/{job_id}/audit")
def job_audit(job_id: str):
    return api_call(lambda: service.audit_view(job_id))


@app.post("/api/campaigns/{campaign_id}/chat/sessions")
def create_chat(campaign_id: str):
    session = api_call(lambda: service.create_chat_session(campaign_id))
    return api_call(lambda: service.chat_view(session["id"]))


@app.get("/api/chat/sessions/{session_id}")
def get_chat(session_id: str):
    return api_call(lambda: service.chat_view(session_id))


@app.post("/api/chat/sessions/{session_id}/messages")
def chat_message(session_id: str, request: ChatRequest):
    return api_call(lambda: service.add_chat_message(session_id, request.message))


@app.post("/api/chat/actions/{action_id}/confirm")
def confirm_action(action_id: str, request: Optional[ConfirmActionRequest] = None):
    result = api_call(lambda: service.resolve_action(action_id, True, request.disable_auto_review if request else False))
    if result["job_id"]:
        worker.submit(result["job_id"])
    return result


@app.post("/api/chat/actions/{action_id}/cancel")
def cancel_action(action_id: str):
    return api_call(lambda: service.resolve_action(action_id, False))


@app.post("/api/campaigns/{campaign_id}/exports")
def create_export(campaign_id: str):
    return api_call(lambda: export_service.create(campaign_id))


@app.get("/api/exports/{export_id}/files/{file_id}")
def export_file(export_id: str, file_id: str):
    path, item = api_call(lambda: export_service.file(export_id, file_id))
    return FileResponse(path, media_type=item["mime"], filename=item["name"])


@app.get("/api/exports/{export_id}/archive")
def export_archive(export_id: str):
    row, manifest = api_call(lambda: export_service.get(export_id))
    return FileResponse(row["archive_path"], media_type="application/zip", filename=manifest["archive_name"])


@app.get("/")
def root():
    return FileResponse(settings.frontend_dir / "index.html")


@app.get("/{path:path}")
def frontend(path: str):
    candidate = (settings.frontend_dir / path).resolve()
    allowed_suffixes = {".html", ".css", ".js", ".png", ".svg", ".ico"}
    if candidate.parent != settings.frontend_dir.resolve() or candidate.suffix.lower() not in allowed_suffixes or not candidate.is_file():
        raise HTTPException(status_code=404, detail="页面不存在")
    return FileResponse(candidate)
