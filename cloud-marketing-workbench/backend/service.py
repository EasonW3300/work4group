from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .audit import PromptAuditRepository
from .database import Database, new_id, utc_now
from .products import find_product
from .prompt_registry import RenderedPrompt
from .prompts import PROMPT_REGISTRY, copy_prompt_rendered, image_prompt_rendered, review_prompt
from .rendering import compose_asset, inspect_asset

# CampaignService owns version transitions so API handlers and the worker cannot bypass save semantics.


class ConflictError(RuntimeError):
    pass


class NotFoundError(RuntimeError):
    pass


class CampaignService:
    def __init__(self, database: Database, provider, settings):
        self.database = database
        self.provider = provider
        self.settings = settings
        self.audit = PromptAuditRepository(database)

    def _audited_call(self, *, job_id: str | None, campaign_id: str, stage: str, attempt: int, prompt, model: str, callback):
        execution_id = self.audit.start(
            job_id=job_id,
            campaign_id=campaign_id,
            stage=stage,
            attempt=attempt,
            prompt=prompt,
            provider=self.settings.provider,
            model=model,
        )
        try:
            call = callback()
        except Exception as error:
            self.audit.fail(execution_id, error)
            raise
        self.audit.succeed(execution_id, call)
        return call.value, execution_id

    def _render_for_audit(
        self, *, job_id: str | None, campaign_id: str, template_name: str,
        stage: str, attempt: int, model: str, callback,
    ):
        try:
            return callback()
        except Exception as error:
            definition = PROMPT_REGISTRY.definition(template_name)
            failed_prompt = RenderedPrompt(template_name, stage, definition.version, "")
            execution_id = self.audit.start(
                job_id=job_id, campaign_id=campaign_id, stage=stage, attempt=attempt,
                prompt=failed_prompt, provider=self.settings.provider, model=model,
            )
            self.audit.fail(execution_id, error)
            raise

    def ensure_campaign(self, product_id: str) -> tuple[dict, bool]:
        product = find_product(product_id)
        if not product:
            raise NotFoundError("未找到产品")
        existing = self.database.one("SELECT * FROM campaigns WHERE product_id=?", (product_id,))
        if existing:
            return existing, False
        campaign_id = new_id("cmp")
        now = utc_now()
        self.database.execute(
            "INSERT INTO campaigns(id,product_id,created_at,updated_at) VALUES(?,?,?,?)",
            (campaign_id, product_id, now, now),
        )
        return self.database.one("SELECT * FROM campaigns WHERE id=?", (campaign_id,)), True

    def create_job(self, campaign_id: str, job_type: str, channel: str | None, payload: dict) -> str:
        if not self.database.one("SELECT id FROM campaigns WHERE id=?", (campaign_id,)):
            raise NotFoundError("未找到营销任务")
        job_id = new_id("job")
        now = utc_now()
        self.database.execute(
            "INSERT INTO generation_jobs(id,campaign_id,channel,job_type,status,input_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
            (job_id, campaign_id, channel, job_type, "QUEUED", json.dumps(payload, ensure_ascii=False), now, now),
        )
        return job_id

    def serialize_job(self, job_id: str) -> dict:
        job = self.database.one("SELECT * FROM generation_jobs WHERE id=?", (job_id,))
        if not job:
            raise NotFoundError("未找到生成任务")
        job["input"] = json.loads(job.pop("input_json"))
        job["result"] = json.loads(job.pop("result_json")) if job.get("result_json") else None
        return job

    def audit_view(self, job_id: str) -> dict:
        return {"job": self.serialize_job(job_id), "executions": self.audit.executions_for_job(job_id)}

    def campaign_view(self, campaign_id: str) -> dict:
        campaign = self.database.one("SELECT * FROM campaigns WHERE id=?", (campaign_id,))
        if not campaign:
            raise NotFoundError("未找到营销任务")
        product = find_product(campaign["product_id"])
        channels = {}
        for channel in ("xiaohongshu", "general"):
            draft = self.database.one(
                "SELECT * FROM channel_versions WHERE campaign_id=? AND channel=? ORDER BY created_at DESC LIMIT 1",
                (campaign_id, channel),
            )
            saved_id = campaign[f"current_{channel}_version_id"]
            saved = self.database.one("SELECT * FROM channel_versions WHERE id=?", (saved_id,)) if saved_id else None
            channels[channel] = {"draft": self._version_view(draft), "saved": self._version_view(saved)}
        return {"id": campaign_id, "product": product, "channels": channels, "updated_at": campaign["updated_at"]}

    def _version_view(self, version: dict | None) -> dict | None:
        if not version:
            return None
        asset = self.database.one("SELECT * FROM assets WHERE version_id=? ORDER BY created_at DESC LIMIT 1", (version["id"],))
        result = dict(version)
        if asset:
            asset["quality"] = json.loads(asset.pop("quality_json"))
            asset["url"] = f"/assets/{Path(asset['path']).name}"
        result["asset"] = asset
        return result

    def _latest_version(self, campaign_id: str, channel: str) -> dict | None:
        return self.database.one(
            "SELECT * FROM channel_versions WHERE campaign_id=? AND channel=? ORDER BY created_at DESC LIMIT 1",
            (campaign_id, channel),
        )

    def validate_base(self, campaign_id: str, channel: str, base_version_id: str | None) -> dict | None:
        latest = self._latest_version(campaign_id, channel)
        if latest and latest["id"] != base_version_id:
            raise ConflictError("内容版本已变化，请刷新后重试")
        if not latest and base_version_id:
            raise ConflictError("内容版本已变化，请刷新后重试")
        return latest

    def _record_review(
        self,
        job_id: str | None,
        stage: str,
        attempt: int,
        report: dict,
        model: str,
        passed: bool,
    ) -> str:
        report_id = new_id("rev")
        score = int(report.get("score", report.get("commercial_score", 0)))
        blocking = list(report.get("blocking_issues", []))
        self.database.execute(
            "INSERT INTO review_reports(id,job_id,stage,attempt,status,score,issue_source,blocking_json,suggestions_json,provider,model,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                report_id, job_id, stage, attempt,
                "PASSED" if passed else "FAILED",
                score, report.get("issue_source", stage), json.dumps(blocking, ensure_ascii=False),
                json.dumps(report.get("suggestions", []), ensure_ascii=False), self.settings.provider,
                model, utc_now(),
            ),
        )
        return report_id

    def generate_channel(self, campaign_id: str, channel: str, generation_type: str, payload: dict, job_id: str | None = None) -> dict:
        campaign = self.database.one("SELECT * FROM campaigns WHERE id=?", (campaign_id,))
        if not campaign:
            raise NotFoundError("未找到营销任务")
        product = find_product(campaign["product_id"])
        parent = self.validate_base(campaign_id, channel, payload.get("base_version_id"))
        revision = len(self.database.all("SELECT id FROM channel_versions WHERE campaign_id=? AND channel=?", (campaign_id, channel))) + 1
        if generation_type in ("REGENERATE_BUNDLE", "INITIAL"):
            targets = ["image", "title", "copy"]
        elif generation_type == "REGENERATE_IMAGE":
            targets = ["image"]
        elif generation_type == "REVISE_COPY":
            targets = ["title", "copy"]
        else:
            targets = list(payload.get("targets", []))
        if not targets or any(target not in ("image", "title", "copy") for target in targets):
            raise ValueError("调整目标无效")
        parent_view = self._version_view(parent) if parent else None
        title = payload.get("title") or (parent_view["title"] if parent_view else "")
        copy = payload.get("copy") or (parent_view["copy"] if parent_view else "")
        inherited_asset = parent_view.get("asset") if parent_view else None
        if "image" in targets and not title and "title" not in targets:
            raise ValueError("保留文案重新生成图片时必须提交当前标题和文案")

        instruction = payload.get("instruction", "")
        disable_auto_review = bool(payload.get("disable_auto_review", False))
        expected = (1242, 1660) if channel == "xiaohongshu" else (1200, 1200)
        raw_size = (1024, 1536) if channel == "xiaohongshu" else (1024, 1024)
        asset_data = None
        review_ids: list[str] = []
        failure = None
        background = None
        image_execution_id: str | None = None
        execution_ids: list[str] = []
        # The dedicated image-only button treats visible copy as immutable input; Chatbot adjustments retain full review rules.
        skip_copy_review = generation_type == "REGENERATE_IMAGE" or disable_auto_review
        for attempt in range(self.settings.max_review_attempts):
            feedback = "" if not failure else "; ".join(failure.get("blocking_issues", []))
            issue_source = failure.get("issue_source", "both") if failure else "both"
            retry_text = attempt == 0 or issue_source in ("copy", "both")
            retry_image = attempt == 0 or issue_source in ("image", "both")
            if ("title" in targets or "copy" in targets) and retry_text:
                copy_model = getattr(self.provider, "copy_model", self.provider.text_model)
                rendered_copy_prompt = self._render_for_audit(
                    job_id=job_id, campaign_id=campaign_id,
                    template_name="copy.xiaohongshu" if channel == "xiaohongshu" else "copy.general",
                    stage="COPY_GENERATION", attempt=attempt + 1, model=copy_model,
                    callback=lambda: copy_prompt_rendered(product, channel, f"{instruction} {feedback}"),
                )
                generated, execution_id = self._audited_call(
                    job_id=job_id,
                    campaign_id=campaign_id,
                    stage="COPY_GENERATION",
                    attempt=attempt + 1,
                    prompt=rendered_copy_prompt,
                    model=copy_model,
                    callback=lambda: self.provider.generate_copy_call(
                        rendered_copy_prompt.text, product, channel, revision + attempt
                    ),
                )
                execution_ids.append(execution_id)
                if "title" in targets:
                    title = generated["title"]
                if "copy" in targets:
                    copy = generated["copy"]
            if not skip_copy_review:
                copy_review_model = getattr(self.provider, "copy_review_model", self.provider.text_model)
                rendered_review_prompt = self._render_for_audit(
                    job_id=job_id, campaign_id=campaign_id, template_name="review.copy",
                    stage="COPY_REVIEW", attempt=attempt + 1, model=copy_review_model,
                    callback=lambda: review_prompt("COPY", product, channel, title, copy),
                )
                copy_review, execution_id = self._audited_call(
                    job_id=job_id,
                    campaign_id=campaign_id,
                    stage="COPY_REVIEW",
                    attempt=attempt + 1,
                    prompt=rendered_review_prompt,
                    model=copy_review_model,
                    callback=lambda: self.provider.review_copy_call(title, copy, product, channel),
                )
                execution_ids.append(execution_id)
                copy_passed = (
                    not copy_review.get("blocking_issues")
                    and int(copy_review.get("score", 0)) >= self.settings.copy_review_threshold
                )
                review_id = self._record_review(
                    job_id, "COPY", attempt + 1, copy_review,
                    copy_review_model,
                    copy_passed,
                )
                review_ids.append(review_id)
                self.audit.link_review(execution_id, review_id)
                if not copy_passed:
                    failure = copy_review
                    if "title" in targets or "copy" in targets:
                        continue
                    break

            if "image" in targets:
                if background is None or retry_image:
                    variation = (
                        f"当前生成轮次：{revision + attempt}。这是重新生成任务，必须与上一版本形成明显视觉差异；"
                        "至少改变主轮廓载体、核心构图、叙事空间或主色关系之一，不得只做轻微位移或亮度变化。"
                        if parent_view else f"当前生成轮次：{revision + attempt}。"
                    )
                    image_feedback = " ".join(part for part in (instruction, feedback, variation) if part)
                    rendered_image_prompt = self._render_for_audit(
                        job_id=job_id, campaign_id=campaign_id, template_name="image.poster",
                        stage="IMAGE_GENERATION", attempt=attempt + 1, model=self.provider.image_model,
                        callback=lambda: image_prompt_rendered(product, channel, image_feedback),
                    )
                    background, execution_id = self._audited_call(
                        job_id=job_id,
                        campaign_id=campaign_id,
                        stage="IMAGE_GENERATION",
                        attempt=attempt + 1,
                        prompt=rendered_image_prompt,
                        model=self.provider.image_model,
                        callback=lambda: self.provider.generate_background_call(
                            rendered_image_prompt.text, product, channel, raw_size, revision + attempt
                        ),
                    )
                    execution_ids.append(execution_id)
                    image_execution_id = execution_id
                output = self.settings.asset_dir / f"{campaign_id}-{channel}-{new_id('asset')}.png"
                rendered = compose_asset(background, product, channel, title, copy, output)
                if disable_auto_review:
                    visual_model_review = None
                    visual_execution_id = None
                else:
                    visual_review_model = getattr(self.provider, "visual_review_model", self.provider.text_model)
                    rendered_review_prompt = self._render_for_audit(
                        job_id=job_id, campaign_id=campaign_id, template_name="review.visual",
                        stage="VISUAL_REVIEW", attempt=attempt + 1, model=visual_review_model,
                        callback=lambda: review_prompt("VISUAL", product, channel),
                    )
                    visual_model_review, visual_execution_id = self._audited_call(
                        job_id=job_id,
                        campaign_id=campaign_id,
                        stage="VISUAL_REVIEW",
                        attempt=attempt + 1,
                        prompt=rendered_review_prompt,
                        model=visual_review_model,
                        callback=lambda: self.provider.review_visual_call(rendered["bytes"], product, channel),
                    )
                    execution_ids.append(visual_execution_id)
                visual_review = inspect_asset(output, expected, visual_model_review)
                # A regeneration is not successful when the final publishable PNG is byte-identical to its parent.
                if inherited_asset and rendered["sha256"] == inherited_asset["sha256"]:
                    visual_review["blocking_issues"].append("图片与上一版本完全相同")
                    visual_review["passed"] = False
                    visual_review["notes"] = "必须重新生成具有明显视觉差异的新图片"
                visual_review["score"] = 100 if disable_auto_review else min(visual_review["commercial_score"], visual_review["relevance_score"])
                visual_review["suggestions"] = [visual_review.get("notes", "")]
                visual_review["issue_source"] = "image"
                visual_review["attempts"] = attempt + 1
                visual_review["copy_review_skipped"] = skip_copy_review
                asset_data = {
                    **rendered,
                    "prompt": rendered_image_prompt.text,
                    "model": self.provider.image_model,
                    "quality": visual_review,
                }
            else:
                if not inherited_asset:
                    raise ValueError("当前版本没有可继承的图片")
                rendered = {"bytes": Path(inherited_asset["path"]).read_bytes()}
                if disable_auto_review:
                    visual_model_review = None
                    visual_execution_id = None
                else:
                    visual_review_model = getattr(self.provider, "visual_review_model", self.provider.text_model)
                    rendered_review_prompt = self._render_for_audit(
                        job_id=job_id, campaign_id=campaign_id, template_name="review.visual",
                        stage="VISUAL_REVIEW", attempt=attempt + 1, model=visual_review_model,
                        callback=lambda: review_prompt("VISUAL", product, channel),
                    )
                    visual_model_review, visual_execution_id = self._audited_call(
                        job_id=job_id,
                        campaign_id=campaign_id,
                        stage="VISUAL_REVIEW",
                        attempt=attempt + 1,
                        prompt=rendered_review_prompt,
                        model=visual_review_model,
                        callback=lambda: self.provider.review_visual_call(rendered["bytes"], product, channel),
                    )
                    execution_ids.append(visual_execution_id)
                visual_review = inspect_asset(Path(inherited_asset["path"]), expected, visual_model_review)
                visual_review["score"] = 100 if disable_auto_review else min(visual_review["commercial_score"], visual_review["relevance_score"])
                visual_review["suggestions"] = [visual_review.get("notes", "")]
                visual_review["issue_source"] = "image"
                visual_review["copy_review_skipped"] = skip_copy_review
                if disable_auto_review:
                    asset_data = {
                        "path": inherited_asset["path"], "width": inherited_asset["width"],
                        "height": inherited_asset["height"], "sha256": inherited_asset["sha256"],
                        "prompt": inherited_asset["prompt"], "model": inherited_asset["model"],
                        "quality": visual_review,
                    }
            if not disable_auto_review:
                visual_review["passed"] = (
                    not visual_review["blocking_issues"]
                    and visual_review["commercial_score"] >= self.settings.visual_commercial_threshold
                    and visual_review["relevance_score"] >= self.settings.visual_relevance_threshold
                )
            if not disable_auto_review:
                review_id = self._record_review(
                    job_id, "VISUAL", attempt + 1, visual_review,
                    visual_review_model,
                    visual_review["passed"],
                )
                review_ids.append(review_id)
                self.audit.link_review(visual_execution_id, review_id)
            if not visual_review["passed"]:
                failure = visual_review
                if "image" in targets:
                    continue
                break

            bundle_review_model = getattr(self.provider, "bundle_review_model", self.provider.text_model)
            rendered_review_prompt = self._render_for_audit(
                job_id=job_id, campaign_id=campaign_id, template_name="review.bundle",
                stage="BUNDLE_REVIEW", attempt=attempt + 1, model=bundle_review_model,
                callback=lambda: review_prompt("BUNDLE", product, channel, title, copy),
            )
            bundle_review, execution_id = self._audited_call(
                job_id=job_id,
                campaign_id=campaign_id,
                stage="BUNDLE_REVIEW",
                attempt=attempt + 1,
                prompt=rendered_review_prompt,
                model=bundle_review_model,
                callback=lambda: self.provider.review_bundle_call(rendered["bytes"], title, copy, product, channel),
            )
            execution_ids.append(execution_id)
            bundle_passed = (
                not bundle_review.get("blocking_issues")
                and int(bundle_review.get("score", 0)) >= self.settings.bundle_review_threshold
            )
            review_id = self._record_review(
                job_id, "BUNDLE", attempt + 1, bundle_review,
                bundle_review_model,
                bundle_passed,
            )
            review_ids.append(review_id)
            self.audit.link_review(execution_id, review_id)
            if bundle_passed:
                version = self._insert_version(
                    campaign_id, channel, title, copy, parent, generation_type, asset_data,
                    review_ids=review_ids,
                    execution_ids=execution_ids,
                    image_execution_id=image_execution_id,
                )
                return version
            failure = bundle_review
            source = bundle_review.get("issue_source", "both")
            if source == "copy" and not ({"title", "copy"} & set(targets)):
                break
            if source == "image" and "image" not in targets:
                break
        raise RuntimeError(f"审核未通过：{json.dumps(failure, ensure_ascii=False)}")

    def _insert_version(
        self,
        campaign_id: str,
        channel: str,
        title: str,
        copy: str,
        parent: dict | None,
        generation_type: str,
        asset_data: dict | None,
        *,
        review_ids: list[str] | None = None,
        execution_ids: list[str] | None = None,
        image_execution_id: str | None = None,
    ) -> dict:
        version_id = new_id("ver")
        now = utc_now()
        asset_id = new_id("ast") if asset_data else None
        # Copy-only revisions inherit the parent's immutable image metadata so every draft remains a complete bundle.
        inherited_asset = None
        if not asset_data and parent:
            inherited_asset = self.database.one(
                "SELECT * FROM assets WHERE version_id=? ORDER BY created_at DESC LIMIT 1", (parent["id"],)
            )

        def insert(connection):
            connection.execute(
                "INSERT INTO channel_versions(id,campaign_id,channel,title,copy,status,parent_version_id,generation_type,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (version_id, campaign_id, channel, title[:20], copy, "DRAFT", parent["id"] if parent else None, generation_type, now),
            )
            if asset_data:
                connection.execute(
                    "INSERT INTO assets(id,version_id,kind,path,width,height,sha256,prompt,model,quality_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        asset_id, version_id, "poster" if channel == "xiaohongshu" else "introduction",
                        asset_data["path"], asset_data["width"], asset_data["height"], asset_data["sha256"],
                        asset_data["prompt"], asset_data["model"], json.dumps(asset_data["quality"], ensure_ascii=False), now,
                    ),
                )
            elif inherited_asset:
                connection.execute(
                    "INSERT INTO assets(id,version_id,kind,path,width,height,sha256,prompt,model,quality_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        new_id("ast"), version_id, inherited_asset["kind"], inherited_asset["path"],
                        inherited_asset["width"], inherited_asset["height"], inherited_asset["sha256"],
                        inherited_asset["prompt"], inherited_asset["model"], inherited_asset["quality_json"], now,
                    ),
                )
            connection.execute("UPDATE campaigns SET updated_at=? WHERE id=?", (now, campaign_id))
            if review_ids:
                placeholders = ",".join("?" for _ in review_ids)
                connection.execute(
                    f"UPDATE review_reports SET version_id=? WHERE id IN ({placeholders})",
                    (version_id, *review_ids),
                )
            if execution_ids:
                placeholders = ",".join("?" for _ in execution_ids)
                connection.execute(
                    f"UPDATE prompt_executions SET version_id=? WHERE id IN ({placeholders})",
                    (version_id, *execution_ids),
                )
            if asset_id and image_execution_id:
                row = connection.execute(
                    "SELECT parsed_response_json FROM prompt_executions WHERE id=?", (image_execution_id,)
                ).fetchone()
                parsed = json.loads(row["parsed_response_json"]) if row and row["parsed_response_json"] else {}
                parsed["final_asset"] = {
                    "id": asset_id,
                    "sha256": asset_data["sha256"],
                    "width": asset_data["width"],
                    "height": asset_data["height"],
                }
                connection.execute(
                    "UPDATE prompt_executions SET asset_id=?,parsed_response_json=? WHERE id=?",
                    (asset_id, json.dumps(parsed, ensure_ascii=False), image_execution_id),
                )

        self.database.transaction(insert)
        return self._version_view(self.database.one("SELECT * FROM channel_versions WHERE id=?", (version_id,)))

    def save_channel(self, campaign_id: str, channel: str, base_version_id: str, title: str, copy: str) -> dict:
        title = title.strip()
        if not title or len(title) > 20:
            raise ValueError("标题必须为1至20字")
        if not copy.strip() or len(copy) > 20_000:
            raise ValueError("文案不能为空且不能超过20000字")
        latest = self.validate_base(campaign_id, channel, base_version_id)
        if not latest:
            raise NotFoundError("没有可保存的草稿")
        version_id = new_id("ver")
        now = utc_now()
        source_asset = self.database.one("SELECT * FROM assets WHERE version_id=? ORDER BY created_at DESC LIMIT 1", (latest["id"],))

        def save(connection):
            connection.execute(
                "INSERT INTO channel_versions(id,campaign_id,channel,title,copy,status,parent_version_id,generation_type,created_at,saved_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (version_id, campaign_id, channel, title, copy, "SAVED", latest["id"], "MANUAL_SAVE", now, now),
            )
            if source_asset:
                connection.execute(
                    "INSERT INTO assets(id,version_id,kind,path,width,height,sha256,prompt,model,quality_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (new_id("ast"), version_id, source_asset["kind"], source_asset["path"], source_asset["width"], source_asset["height"], source_asset["sha256"], source_asset["prompt"], source_asset["model"], source_asset["quality_json"], now),
                )
            column = "current_xiaohongshu_version_id" if channel == "xiaohongshu" else "current_general_version_id"
            connection.execute(f"UPDATE campaigns SET {column}=?, updated_at=? WHERE id=?", (version_id, now, campaign_id))

        self.database.transaction(save)
        return self._version_view(self.database.one("SELECT * FROM channel_versions WHERE id=?", (version_id,)))

    def create_chat_session(self, campaign_id: str) -> dict:
        existing = self.database.one("SELECT * FROM chat_sessions WHERE campaign_id=? ORDER BY updated_at DESC LIMIT 1", (campaign_id,))
        if existing:
            return existing
        session_id, now = new_id("chat"), utc_now()
        self.database.execute("INSERT INTO chat_sessions(id,campaign_id,created_at,updated_at) VALUES(?,?,?,?)", (session_id, campaign_id, now, now))
        return self.database.one("SELECT * FROM chat_sessions WHERE id=?", (session_id,))

    def chat_view(self, session_id: str) -> dict:
        session = self.database.one("SELECT * FROM chat_sessions WHERE id=?", (session_id,))
        if not session:
            raise NotFoundError("未找到助手会话")
        messages = self.database.all("SELECT * FROM chat_messages WHERE session_id=? ORDER BY created_at", (session_id,))
        actions = self.database.all("SELECT * FROM proposed_actions WHERE session_id=? ORDER BY created_at", (session_id,))
        for action in actions:
            action["payload"] = json.loads(action.pop("payload_json"))
        return {**session, "messages": messages, "actions": actions}

    def add_chat_message(self, session_id: str, message: str) -> dict:
        session = self.database.one("SELECT * FROM chat_sessions WHERE id=?", (session_id,))
        if not session:
            raise NotFoundError("未找到助手会话")
        campaign = self.campaign_view(session["campaign_id"])
        now = utc_now()
        self.database.execute("INSERT INTO chat_messages(id,session_id,role,content,created_at) VALUES(?,?,?,?,?)", (new_id("msg"), session_id, "user", message, now))
        route = self.provider.route_chat(message, campaign)
        self.database.execute("INSERT INTO chat_messages(id,session_id,role,content,created_at) VALUES(?,?,?,?,?)", (new_id("msg"), session_id, "assistant", route["reply"], utc_now()))
        action = None
        if route["type"] not in ("CLARIFY", "REJECT"):
            channel = route.get("channel")
            draft = campaign["channels"][channel]["draft"] if channel else None
            action_id = new_id("act")
            targets = route.get("targets", [])
            preserve_fields = route.get("preserve_fields", [])
            payload = {
                "instruction": route.get("instruction", message), "targets": targets,
                "preserve_fields": preserve_fields, "preserve": "、".join(preserve_fields) or "无",
                "title": draft["title"] if draft else "", "copy": draft["copy"] if draft else "",
            }
            self.database.execute(
                "INSERT INTO proposed_actions(id,session_id,action_type,channel,payload_json,status,base_version_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (action_id, session_id, route["type"], channel, json.dumps(payload, ensure_ascii=False), "PENDING", draft["id"] if draft else None, now, now),
            )
            action = {"id": action_id, "action_type": route["type"], "channel": channel, "payload": payload, "status": "PENDING", "base_version_id": draft["id"] if draft else None}
        self.database.execute("UPDATE chat_sessions SET updated_at=? WHERE id=?", (utc_now(), session_id))
        return {"reply": route["reply"], "route": route["type"], "action": action}

    def resolve_action(self, action_id: str, confirm: bool, disable_auto_review: bool = False) -> dict:
        action = self.database.one("SELECT * FROM proposed_actions WHERE id=?", (action_id,))
        if not action:
            raise NotFoundError("未找到调整操作")
        if action["status"] != "PENDING":
            raise ConflictError("该调整操作已经处理")
        status = "CONFIRMED" if confirm else "CANCELLED"
        if not confirm:
            self.database.execute("UPDATE proposed_actions SET status=?,updated_at=? WHERE id=?", (status, utc_now(), action_id))
            return {"status": status, "job_id": None}
        session = self.database.one("SELECT * FROM chat_sessions WHERE id=?", (action["session_id"],))
        self.validate_base(session["campaign_id"], action["channel"], action["base_version_id"])
        payload = json.loads(action["payload_json"])
        payload["base_version_id"] = action["base_version_id"]
        payload["disable_auto_review"] = disable_auto_review
        job_type = "REGENERATE_BUNDLE" if action["action_type"] == "REGENERATE_BUNDLE" else "ADJUST_FIELDS"
        job_id = self.create_job(session["campaign_id"], job_type, action["channel"], payload)
        self.database.execute("UPDATE proposed_actions SET status=?,updated_at=? WHERE id=?", (status, utc_now(), action_id))
        return {"status": status, "job_id": job_id}
