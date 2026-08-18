from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
import os
import secrets
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .config import Settings
from .database import Database
from .exports import ExportService
from .providers import create_provider
from .service import CampaignService, ConflictError, NotFoundError
from .worker import JobWorker
from .publishing import PublishScheduler, PublishService

# FastAPI exposes typed workflow endpoints and serves the existing frontend from the same origin.

settings = Settings.from_env()
settings.ensure_directories()
database = Database(settings.database_path)
database.initialize()
provider = create_provider(settings)
service = CampaignService(database, provider, settings)
worker = JobWorker(database, service)
export_service = ExportService(database, settings)
publish_service = PublishService(database, settings.asset_dir, settings.export_dir)
publish_scheduler = PublishScheduler(publish_service)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    export_service.cleanup()
    worker.start()
    publish_scheduler.start()
    yield
    publish_scheduler.stop()
    worker.stop()


app = FastAPI(title="云产品营销内容工作台", lifespan=lifespan)
app.mount("/assets", StaticFiles(directory=settings.asset_dir), name="assets")


@app.middleware("http")
async def protect_public_api(request: Request, call_next):
    expected = os.environ.get("CLOUD_MARKETING_API_TOKEN", "")
    host = request.headers.get("host", "").split(":", 1)[0]
    local = host in {"127.0.0.1", "localhost", "::1", "testserver"}
    if expected and request.url.path.startswith("/api/") and not local:
        supplied = request.headers.get("authorization", "")
        if not supplied.startswith("Bearer ") or not secrets.compare_digest(supplied[7:], expected):
            return JSONResponse({"detail": "无效或缺失的 API Token"}, status_code=401)
    return await call_next(request)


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


class PublishRequest(BaseModel):
    platforms: list[str] = Field(min_length=1, max_length=4)


class SchedulePublishRequest(PublishRequest):
    scheduled_at: str
    timezone: str = "Asia/Shanghai"


class ManualAuthorizationRequest(BaseModel):
    account_name: str = Field(default="本地授权账号", max_length=100)


class AuthorizationStartRequest(BaseModel):
    redirect_after: str = Field(default="/publish.html", max_length=500)


class ManualPublishCompleteRequest(BaseModel):
    platform_post_id: str | None = Field(default=None, max_length=200)
    platform_post_url: str | None = Field(default=None, max_length=2000)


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


@app.get("/api/platforms")
def get_platforms():
    return {"platforms": publish_service.platforms()}


@app.post("/api/platforms/{platform}/authorize/manual")
def authorize_manual(platform: str, request: ManualAuthorizationRequest | None = None):
    # Temporary/manual flow for platforms without an approved official publishing API.
    return api_call(lambda: publish_service.set_manual_authorized(platform, request.account_name if request else "本地授权账号"))


@app.post("/api/platforms/{platform}/authorize")
def authorize_platform(platform: str, request: AuthorizationStartRequest | None = None):
    return api_call(lambda: publish_service.authorization_url(platform, request.redirect_after if request else "/publish.html"))


@app.get("/api/platforms/{platform}/oauth/callback")
def platform_oauth_callback(platform: str, code: str, state: str):
    result = api_call(lambda: publish_service.oauth_callback(platform, code, state))
    separator = "&" if "?" in result["redirect_after"] else "?"
    return RedirectResponse(f"{result['redirect_after']}{separator}authorization={platform}")


@app.delete("/api/platforms/{platform}/authorization")
def revoke_platform(platform: str):
    return api_call(lambda: publish_service.revoke(platform) or {"status": "UNAUTHORIZED", "platform": platform})


@app.post("/api/campaigns/{campaign_id}/publish")
def publish_campaign(campaign_id: str, request: PublishRequest):
    return api_call(lambda: publish_service.create_batch(campaign_id, request.platforms))


@app.post("/api/campaigns/{campaign_id}/schedule-publish")
def schedule_publish(campaign_id: str, request: SchedulePublishRequest):
    return api_call(lambda: publish_service.schedule(campaign_id, request.platforms, request.scheduled_at, request.timezone))


@app.get("/api/scheduled-publications/{schedule_id}")
def scheduled_publication(schedule_id: str):
    return api_call(lambda: publish_service.schedule_view(schedule_id))


@app.get("/api/campaigns/{campaign_id}/scheduled-publications")
def campaign_scheduled_publications(campaign_id: str):
    return {"schedules": publish_service.campaign_schedules(campaign_id)}


@app.delete("/api/scheduled-publications/{schedule_id}")
def cancel_scheduled_publication(schedule_id: str):
    return api_call(lambda: publish_service.cancel_schedule(schedule_id))


@app.get("/api/publish-batches/{batch_id}")
def get_publish_batch(batch_id: str):
    return api_call(lambda: publish_service.batch(batch_id))


@app.get("/api/campaigns/{campaign_id}/publish-batches")
def get_campaign_publish_batches(campaign_id: str):
    return {"batches": publish_service.campaign_batches(campaign_id)}


@app.post("/api/publish-attempts/{attempt_id}/retry")
def retry_publish_attempt(attempt_id: str):
    return api_call(lambda: publish_service.retry_attempt(attempt_id))


@app.get("/api/publish-attempts/{attempt_id}/manual-package")
def download_manual_package(attempt_id: str):
    path, filename = api_call(lambda: publish_service.manual_package(attempt_id))
    return FileResponse(path, media_type="application/zip", filename=filename)


@app.post("/api/publish-attempts/{attempt_id}/complete-manual")
def complete_manual_publish(attempt_id: str, request: ManualPublishCompleteRequest):
    return api_call(lambda: publish_service.complete_manual(attempt_id, request.platform_post_id, request.platform_post_url))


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
