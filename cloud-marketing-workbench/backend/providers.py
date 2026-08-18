from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
from abc import ABC, abstractmethod
from io import BytesIO
from typing import Any

import httpx
from PIL import Image, ImageDraw

from .provider_calls import ProviderCall, ProviderCallError
from .prompts import review_prompt

# httpx calls Qwen's OpenAI-compatible text endpoint and native image endpoint with explicit timeouts.
# Pillow creates deterministic offline mock images; OpenAI is imported lazily for its optional provider.


def _parse_json_text(value: str) -> dict[str, Any]:
    """Parse a model JSON response while tolerating an otherwise harmless Markdown fence."""
    text = value.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if not match:
            raise RuntimeError("模型未返回有效 JSON") from None
        payload = json.loads(match.group(0))
    if not isinstance(payload, dict):
        raise RuntimeError("模型 JSON 顶层必须是对象")
    return payload


def _normalize_generated_copy(payload: dict[str, Any], model: str) -> dict[str, str]:
    """Validate untrusted model output and retain only the title/copy fields persisted by the app."""
    candidates = payload.get("title_candidates")
    title = payload.get("title")
    copy = payload.get("copy")
    valid_candidates = (
        isinstance(candidates, list)
        and len(candidates) == 3
        and all(isinstance(item, str) and item.strip() and len(item.strip()) <= 20 for item in candidates)
    )
    normalized_candidates = [item.strip() for item in candidates] if valid_candidates else []
    valid = (
        valid_candidates
        and len(set(normalized_candidates)) == 3
        and isinstance(title, str)
        and title.strip() in normalized_candidates
        and isinstance(copy, str)
        and bool(copy.strip())
    )
    if not valid:
        raise RuntimeError("模型文案输出不符合契约：需要3个不同的20字内候选标题、候选中的最佳标题及非空正文")
    return {"title": title.strip(), "copy": copy.strip(), "model": model}


def _normalize_review(payload: dict[str, Any], stage: str) -> dict[str, Any]:
    """Validate untrusted review JSON before orchestration can treat it as a pass."""
    try:
        if not isinstance(payload, dict):
            raise ValueError
        normalized = dict(payload)
        blocking = payload["blocking_issues"]
        if not isinstance(blocking, list) or not all(isinstance(item, str) for item in blocking):
            raise ValueError
        normalized["blocking_issues"] = blocking
        if not isinstance(payload["notes"], str):
            raise ValueError

        if stage == "VISUAL":
            score_names = ("commercial_score", "relevance_score")
        else:
            score_names = ("score",)
            allowed_sources = {"copy"} if stage == "COPY" else {"copy", "image", "both", "none"}
            suggestions = payload["suggestions"]
            if not isinstance(suggestions, list) or not all(isinstance(item, str) for item in suggestions):
                raise ValueError
            normalized["suggestions"] = suggestions

        for name in score_names:
            score = payload[name]
            if isinstance(score, bool) or not isinstance(score, (int, float)) or not float(score).is_integer():
                raise ValueError
            score = int(score)
            if not 0 <= score <= 100:
                raise ValueError
            normalized[name] = score

        if stage != "VISUAL":
            source = payload["issue_source"]
            if source not in allowed_sources:
                raise ValueError
            normalized["issue_source"] = source
        return normalized
    except (KeyError, TypeError, ValueError):
        raise RuntimeError(f"{stage} 审核模型输出不符合契约") from None


def _validated_review_call(value: dict[str, Any], raw: str, model: str, stage: str) -> ProviderCall:
    try:
        normalized = _normalize_review(value, stage)
    except Exception as error:
        raise ProviderCallError(str(error), raw_response=raw, error_type="CONTRACT_ERROR") from error
    return ProviderCall(normalized, raw, model, parsed=normalized)


class ModelProvider(ABC):
    text_model = "mock-text"
    image_model = "mock-image"

    @abstractmethod
    def generate_copy(self, prompt: str, product: dict, channel: str, revision: int) -> dict:
        raise NotImplementedError

    @abstractmethod
    def generate_background(self, prompt: str, product: dict, channel: str, size: tuple[int, int], revision: int) -> bytes:
        raise NotImplementedError

    @abstractmethod
    def route_chat(self, message: str, campaign: dict) -> dict:
        raise NotImplementedError

    def review_visual(self, image_bytes: bytes, product: dict, channel: str) -> dict:
        return {"commercial_score": 90, "relevance_score": 92, "blocking_issues": [], "notes": "基础文件与版式检测通过"}

    def review_copy(self, title: str, copy: str, product: dict, channel: str) -> dict:
        issues = []
        if not title or len(title) > 20:
            issues.append("标题必须为1至20字")
        if not copy.strip():
            issues.append("文案不能为空")
        return {"score": 92 if not issues else 60, "blocking_issues": issues, "suggestions": issues, "issue_source": "copy", "notes": "文案事实与格式审核完成"}

    def review_bundle(self, image_bytes: bytes, title: str, copy: str, product: dict, channel: str) -> dict:
        return {"score": 91, "blocking_issues": [], "suggestions": [], "issue_source": "none", "notes": "图文一致性与渠道适配审核通过"}

    def generate_copy_call(self, prompt: str, product: dict, channel: str, revision: int) -> ProviderCall:
        value = self.generate_copy(prompt, product, channel, revision)
        raw = json.dumps(value, ensure_ascii=False)
        return ProviderCall(value, raw, self.text_model, parsed=value)

    def generate_background_call(self, prompt: str, product: dict, channel: str, size: tuple[int, int], revision: int) -> ProviderCall:
        value = self.generate_background(prompt, product, channel, size, revision)
        parsed = {"sha256": hashlib.sha256(value).hexdigest(), "bytes": len(value), "width": size[0], "height": size[1]}
        return ProviderCall(value, json.dumps(parsed, ensure_ascii=False), self.image_model, parsed=parsed)

    def review_copy_call(self, title: str, copy: str, product: dict, channel: str) -> ProviderCall:
        value = self.review_copy(title, copy, product, channel)
        raw = json.dumps(value, ensure_ascii=False)
        return _validated_review_call(value, raw, getattr(self, "copy_review_model", self.text_model), "COPY")

    def review_visual_call(self, image_bytes: bytes, product: dict, channel: str) -> ProviderCall:
        value = self.review_visual(image_bytes, product, channel)
        raw = json.dumps(value, ensure_ascii=False)
        return _validated_review_call(value, raw, getattr(self, "visual_review_model", self.text_model), "VISUAL")

    def review_bundle_call(self, image_bytes: bytes, title: str, copy: str, product: dict, channel: str) -> ProviderCall:
        value = self.review_bundle(image_bytes, title, copy, product, channel)
        raw = json.dumps(value, ensure_ascii=False)
        return _validated_review_call(value, raw, getattr(self, "bundle_review_model", self.text_model), "BUNDLE")


class MockProvider(ModelProvider):
    """Deterministic provider used for local demos and all regular tests."""

    def generate_copy(self, prompt: str, product: dict, channel: str, revision: int) -> dict:
        title = f"{product['name']}，让工作更安心"[:20]
        candidates = [title, f"认识{product['name']}"[:20], f"{product['name']}适合谁"[:20]]
        facts = "、".join(product["capabilities"][:3])
        if channel == "xiaohongshu":
            copy = (
                f"如果你正在寻找更省心的{product['name']}使用方式，可以先从它的核心价值开始了解。"
                f"它面向{'、'.join(product['target_users'][:2])}，重点提供{facts}等能力。"
                f"整个产品定位清晰，强调真实工作场景中的效率与可控性。当前为第{revision}版营销草稿，"
                "适合用于产品介绍与体验引导；正式发布前请结合实际业务资料再次审核，避免超出产品能力边界。"
            )
        else:
            copy = (
                f"{product['name']}是一款面向{'、'.join(product['target_users'])}的软件产品。{product['positioning']}"
                f"围绕实际使用过程，产品提供{facts}等核心能力。{product['function_text']}"
                "对于希望提升工作效率、降低使用门槛并保持过程可控的团队而言，这些能力可以帮助其建立更清晰的工作路径。"
                f"本内容为第{revision}版营销草稿，旨在以克制、可信的方式呈现产品定位和适用范围。"
                "正式对外发布前，仍需由产品、品牌与合规人员核对功能边界、渠道格式和视觉素材，确保所有表述与官方资料一致。"
            )
        return _normalize_generated_copy(
            {"title_candidates": candidates, "title": title, "copy": copy}, self.text_model
        )

    def generate_background(self, prompt: str, product: dict, channel: str, size: tuple[int, int], revision: int) -> bytes:
        width, height = size
        primary = product["theme"]["primary"]
        accent = product["theme"]["accent"]
        image = Image.new("RGB", size, primary)
        draw = ImageDraw.Draw(image, "RGBA")
        for y in range(height):
            ratio = y / max(height - 1, 1)
            base = tuple(int(primary[index:index + 2], 16) for index in (1, 3, 5))
            color = tuple(int(value * (0.68 + 0.32 * (1 - ratio))) for value in base)
            draw.line((0, y, width, y), fill=(*color, 255))
        accent_rgb = tuple(int(accent[index:index + 2], 16) for index in (1, 3, 5))
        offset = (revision * 37) % max(width // 5, 1)
        draw.ellipse((width * .48 + offset, height * .18, width * 1.02, height * .70), fill=(*accent_rgb, 90))
        draw.ellipse((width * .58, height * .35, width * .92, height * .72), outline=(255, 255, 255, 90), width=max(3, width // 260))
        for index in range(5):
            x = int(width * (.48 + index * .085))
            y = int(height * (.28 + (index % 2) * .12))
            draw.line((x, y, int(width * .82), int(height * .56)), fill=(255, 255, 255, 70), width=max(2, width // 400))
            draw.ellipse((x - 10, y - 10, x + 10, y + 10), fill=(255, 255, 255, 150))
        buffer = BytesIO()
        image.save(buffer, "PNG")
        return buffer.getvalue()

    def route_chat(self, message: str, campaign: dict) -> dict:
        text = message.strip()
        channel = None
        if "小红书" in text or "海报" in text:
            channel = "xiaohongshu"
        elif "通用" in text or "介绍图" in text:
            channel = "general"
        image_words = ("图片", "海报", "介绍图", "颜色", "视觉", "背景", "风格")
        copy_words = ("文案", "正文", "文字", "语气", "字数")
        title_words = ("标题",)
        wants_image = any(word in text for word in image_words)
        wants_copy = any(word in text for word in copy_words)
        wants_title = any(word in text for word in title_words)
        wants_bundle = any(word in text for word in ("整套重新生成", "全部重新生成", "整体重新生成"))
        adjustment_words = ("调整", "修改", "改变", "更换", "换成", "重新生成", "优化")
        is_adjustment = wants_image or wants_copy or wants_title or wants_bundle or ("素材" in text and any(word in text for word in adjustment_words))
        targets = [name for name, wanted in (("image", wants_image), ("title", wants_title), ("copy", wants_copy)) if wanted]
        if wants_bundle:
            targets = ["image", "title", "copy"]
        if not is_adjustment:
            return {"type": "REJECT", "reply": "很抱歉，您的输出不涉及图片或文案的内容调整", "is_material_adjustment": False, "channel": channel, "targets": [], "needs_clarification": False}
        if not channel:
            return {"type": "CLARIFY", "reply": "请说明要调整“小红书”还是“通用平台”内容。", "is_material_adjustment": True, "channel": None, "targets": targets, "needs_clarification": True}
        if not targets:
            return {"type": "CLARIFY", "reply": "请说明要调整图片、标题还是文案。", "is_material_adjustment": True, "channel": channel, "targets": [], "needs_clarification": True}
        if wants_bundle:
            action_type = "REGENERATE_BUNDLE"
        else:
            action_type = "ADJUST_FIELDS"
        preserve_fields = [field for field in ("image", "title", "copy") if field not in targets]
        return {
            "type": action_type,
            "reply": "我已整理修改计划，请确认后执行。",
            "is_material_adjustment": True,
            "channel": channel,
            "targets": targets,
            "instruction": text,
            "preserve_fields": preserve_fields,
            "needs_clarification": False,
        }


class OpenAIProvider(MockProvider):
    text_model: str
    image_model: str

    def __init__(
        self,
        text_model: str,
        image_model: str,
        *,
        copy_model: str | None = None,
        copy_review_model: str | None = None,
        visual_review_model: str | None = None,
        bundle_review_model: str | None = None,
    ):
        from openai import OpenAI

        self.client = OpenAI(
            api_key=os.environ.get("OPENAI_API_KEY"),
            base_url=os.environ.get("OPENAI_BASE_URL") or None,
            timeout=240.0,
        )
        image_base_url = os.environ.get("IMAGE_API_BASE_URL")
        image_api_key = os.environ.get("IMAGE_API_KEY") or os.environ.get("OPENAI_API_KEY")
        self.image_client = OpenAI(api_key=image_api_key, base_url=image_base_url) if image_base_url else self.client
        self.text_model = text_model
        self.image_model = image_model
        self.copy_model = copy_model or text_model
        self.copy_review_model = copy_review_model or text_model
        self.visual_review_model = visual_review_model or text_model
        self.bundle_review_model = bundle_review_model or text_model

    def _completion_text(self, model: str, content: str | list[dict[str, object]]) -> str:
        if hasattr(self.client, "responses"):
            response = self.client.responses.create(model=model, input=content)
            return response.output_text or ""
        response = self.client.chat.completions.create(model=model, messages=[{"role": "user", "content": content}])
        return response.choices[0].message.content or ""

    def generate_copy(self, prompt: str, product: dict, channel: str, revision: int) -> dict:
        return self.generate_copy_call(prompt, product, channel, revision).value

    def generate_copy_call(self, prompt: str, product: dict, channel: str, revision: int) -> ProviderCall:
        raw = self._completion_text(self.copy_model, prompt)
        try:
            value = _normalize_generated_copy(_parse_json_text(raw), self.copy_model)
        except Exception as error:
            raise ProviderCallError(str(error), raw_response=raw, error_type="PARSE_ERROR") from error
        return ProviderCall(value, raw, self.copy_model, parsed=value)

    def generate_background(self, prompt: str, product: dict, channel: str, size: tuple[int, int], revision: int) -> bytes:
        # Normal configured instances may opt into a fixed image for local flow testing. Lightweight
        # provider instances used by contract tests should still exercise their supplied image client.
        fixed_image_path = os.environ.get("FIXED_TEST_IMAGE_PATH") if hasattr(self, "image_client") else None
        if fixed_image_path:
            path = os.path.abspath(fixed_image_path)
            if not os.path.isfile(path):
                raise RuntimeError("固定测试图片不存在")
            with open(path, "rb") as image_file:
                return image_file.read()
        # Contract tests may construct a lightweight provider with a stub client while the
        # developer's .env contains a real endpoint; never let that ambient setting bypass the stub.
        native_endpoint = os.environ.get("IMAGE_API_ENDPOINT") if hasattr(self, "image_client") else None
        if native_endpoint:
            width, height = size
            if native_endpoint.rstrip("/").endswith("/text_to_image"):
                headers = {"Authorization": f"Bearer {os.environ.get('IMAGE_API_KEY', '')}", "Content-Type": "application/json"}
                response = httpx.post(native_endpoint, headers=headers, json={"prompt": prompt, "width": width, "height": height}, timeout=30)
                response.raise_for_status()
                task_id = response.json().get("data", {}).get("task_id")
                if not task_id:
                    raise RuntimeError("图像网关未返回 task_id")
                task_endpoint = f"{native_endpoint.rsplit('/', 1)[0]}/tasks/{task_id}"
                for _ in range(120):
                    task_response = httpx.get(task_endpoint, headers=headers, timeout=30)
                    task_response.raise_for_status()
                    task_data = task_response.json().get("data", {})
                    image_urls = task_data.get("image_urls") or []
                    if image_urls:
                        image_response = httpx.get(image_urls[0], timeout=120)
                        image_response.raise_for_status()
                        return image_response.content
                    if task_data.get("status") in {"failed", "error"}:
                        raise RuntimeError(task_data.get("error") or "图像生成任务失败")
                    time.sleep(2)
                raise TimeoutError("图像生成任务轮询超时")
            response = httpx.post(native_endpoint, headers={"Authorization": f"Bearer {os.environ.get('IMAGE_API_KEY', '')}", "Content-Type": "application/json"}, json={
                "model": self.image_model,
                "input": {"messages": [{"role": "user", "content": [{"text": prompt}]}]},
                "parameters": {"size": f"{width}*{height}", "n": 1, "watermark": False},
                }, timeout=240)
            response.raise_for_status()
            data = response.json()
            item = data["output"]["choices"][0]["message"]["content"][0]
            image_url = item.get("image") or item.get("image_url")
            if not image_url:
                raise RuntimeError("千问原生生图接口未返回图片地址")
            image_response = httpx.get(image_url, timeout=120)
            image_response.raise_for_status()
            return image_response.content
        image_client = getattr(self, "image_client", self.client)
        response = image_client.images.generate(model=self.image_model, prompt=prompt, size="1024x1536" if channel == "xiaohongshu" else "1024x1024")
        item = response.data[0]
        if getattr(item, "b64_json", None):
            return base64.b64decode(item.b64_json)
        raise RuntimeError("图像接口未返回可用的 base64 图片")

    def generate_background_call(self, prompt: str, product: dict, channel: str, size: tuple[int, int], revision: int) -> ProviderCall:
        value = self.generate_background(prompt, product, channel, size, revision)
        metadata = {
            "sha256": hashlib.sha256(value).hexdigest(),
            "bytes": len(value),
            "width": size[0],
            "height": size[1],
        }
        return ProviderCall(value, json.dumps(metadata, ensure_ascii=False), self.image_model, parsed=metadata)

    def route_chat(self, message: str, campaign: dict) -> dict:
        # The model proposes a constrained operation only; CampaignService owns confirmation and writes.
        context = json.dumps(campaign, ensure_ascii=False, default=str)
        prompt = f"""你是营销素材调整路由器。根据用户要求和当前草稿返回一个 JSON 对象，不要输出 Markdown。
返回字段：type、reply、is_material_adjustment、channel、targets、instruction、preserve_fields、needs_clarification。
type 只能是 ADJUST_FIELDS、REGENERATE_BUNDLE、CLARIFY、REJECT；channel 只能是 xiaohongshu、general 或 null；targets 只能包含 image、title、copy。
与营销图片、标题、文案调整无关时使用 REJECT，reply 必须是“很抱歉，您的输出不涉及图片或文案的内容调整”。目标或渠道不明确时必须 CLARIFY；你只能提出计划，不能声称已修改数据。
当前数据：{context}
用户要求：{message}"""
        payload = json.loads(self._completion_text(self.text_model, prompt))
        if payload.get("type") not in {"ADJUST_FIELDS", "REGENERATE_BUNDLE", "CLARIFY", "REJECT"}:
            raise RuntimeError("路由模型返回了不支持的操作")
        if payload["type"] == "REJECT":
            payload.update({"reply": "很抱歉，您的输出不涉及图片或文案的内容调整", "is_material_adjustment": False, "channel": None, "targets": [], "needs_clarification": False})
        targets = list(dict.fromkeys(payload.get("targets", [])))
        if any(target not in {"image", "title", "copy"} for target in targets):
            raise RuntimeError("路由模型返回了不支持的调整字段")
        payload["targets"] = targets
        payload["preserve_fields"] = [field for field in ("image", "title", "copy") if field not in targets]
        if payload["type"] in {"ADJUST_FIELDS", "REGENERATE_BUNDLE"} and (payload.get("channel") not in {"xiaohongshu", "general"} or not targets):
            payload.update({"type": "CLARIFY", "reply": "请明确要调整的渠道，以及图片、标题或文案。", "needs_clarification": True})
        return payload

    def review_copy(self, title: str, copy: str, product: dict, channel: str) -> dict:
        return self.review_copy_call(title, copy, product, channel).value

    def review_copy_call(self, title: str, copy: str, product: dict, channel: str) -> ProviderCall:
        prompt = review_prompt("COPY", product, channel, title, copy).text
        raw = self._completion_text(self.copy_review_model, prompt)
        try:
            value = _parse_json_text(raw)
        except Exception as error:
            raise ProviderCallError(str(error), raw_response=raw, error_type="PARSE_ERROR") from error
        return _validated_review_call(value, raw, self.copy_review_model, "COPY")

    def review_visual(self, image_bytes: bytes, product: dict, channel: str) -> dict:
        return self.review_visual_call(image_bytes, product, channel).value

    def review_visual_call(self, image_bytes: bytes, product: dict, channel: str) -> ProviderCall:
        encoded = base64.b64encode(image_bytes).decode("ascii")
        prompt = review_prompt("VISUAL", product, channel).text
        raw = self._completion_text(self.visual_review_model, [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{encoded}"}},
        ])
        try:
            value = _parse_json_text(raw)
        except Exception as error:
            raise ProviderCallError(str(error), raw_response=raw, error_type="PARSE_ERROR") from error
        return _validated_review_call(value, raw, self.visual_review_model, "VISUAL")

    def review_bundle(self, image_bytes: bytes, title: str, copy: str, product: dict, channel: str) -> dict:
        return self.review_bundle_call(image_bytes, title, copy, product, channel).value

    def review_bundle_call(self, image_bytes: bytes, title: str, copy: str, product: dict, channel: str) -> ProviderCall:
        encoded = base64.b64encode(image_bytes).decode("ascii")
        prompt = review_prompt("BUNDLE", product, channel, title, copy).text
        raw = self._completion_text(self.bundle_review_model, [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{encoded}"}},
        ])
        try:
            value = _parse_json_text(raw)
        except Exception as error:
            raise ProviderCallError(str(error), raw_response=raw, error_type="PARSE_ERROR") from error
        return _validated_review_call(value, raw, self.bundle_review_model, "BUNDLE")


class QwenProvider(OpenAIProvider):
    """Alibaba Cloud Model Studio provider using compatible chat and native image APIs."""

    def __init__(
        self,
        text_model: str,
        image_model: str,
        vision_model: str,
        text_base_url: str,
        image_endpoint: str,
        api_key: str | None = None,
        http_client: httpx.Client | None = None,
        *,
        copy_model: str | None = None,
        copy_review_model: str | None = None,
        visual_review_model: str | None = None,
        bundle_review_model: str | None = None,
    ):
        # Qwen image generation is not OpenAI Images compatible, so both protocols share one HTTP client.
        self.api_key = api_key or os.environ.get("DASHSCOPE_API_KEY", "")
        self.text_model = text_model
        self.image_model = image_model
        self.vision_model = vision_model
        self.copy_model = copy_model or text_model
        self.copy_review_model = copy_review_model or text_model
        self.visual_review_model = visual_review_model or vision_model
        self.bundle_review_model = bundle_review_model or vision_model
        self.text_endpoint = f"{text_base_url.rstrip('/')}/chat/completions"
        self.image_endpoint = image_endpoint
        self.http = http_client or httpx.Client(timeout=httpx.Timeout(240.0, connect=20.0))

    @property
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def _chat_response(self, prompt: str, *, image_bytes: bytes | None = None, model: str | None = None) -> tuple[str, dict[str, Any]]:
        model = model or (self.vision_model if image_bytes is not None else self.text_model)
        if image_bytes is None:
            content: str | list[dict[str, Any]] = prompt
        else:
            encoded = base64.b64encode(image_bytes).decode("ascii")
            content = [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{encoded}"}},
            ]
        # Non-thinking mode reduces cost and prevents hidden reasoning from contaminating strict JSON output.
        response = self.http.post(
            self.text_endpoint,
            headers=self._headers,
            json={
                "model": model,
                "messages": [{"role": "user", "content": content}],
                "response_format": {"type": "json_object"},
                "enable_thinking": False,
            },
        )
        response.raise_for_status()
        data = response.json()
        try:
            message = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as error:
            raise RuntimeError("千问文本接口未返回有效消息") from error
        try:
            parsed = _parse_json_text(message)
        except Exception as error:
            raise ProviderCallError(str(error), raw_response=message, error_type="PARSE_ERROR") from error
        return message, parsed

    def _chat_json(self, prompt: str, *, image_bytes: bytes | None = None, model: str | None = None) -> dict[str, Any]:
        return self._chat_response(prompt, image_bytes=image_bytes, model=model)[1]

    def generate_copy(self, prompt: str, product: dict, channel: str, revision: int) -> dict:
        return self.generate_copy_call(prompt, product, channel, revision).value

    def generate_copy_call(self, prompt: str, product: dict, channel: str, revision: int) -> ProviderCall:
        raw, parsed = self._chat_response(prompt, model=self.copy_model)
        try:
            value = _normalize_generated_copy(parsed, self.copy_model)
        except Exception as error:
            raise ProviderCallError(str(error), raw_response=raw, error_type="PARSE_ERROR") from error
        return ProviderCall(value, raw, self.copy_model, parsed=value)

    def generate_background(self, prompt: str, product: dict, channel: str, size: tuple[int, int], revision: int) -> bytes:
        width, height = size
        # The native Qwen Image contract uses `width*height` and returns a short-lived download URL.
        response = self.http.post(
            self.image_endpoint,
            headers=self._headers,
            json={
                "model": self.image_model,
                "input": {"messages": [{"role": "user", "content": [{"text": prompt}]}]},
                "parameters": {
                    "size": f"{width}*{height}",
                    "n": 1,
                    "prompt_extend": True,
                    "prompt_extend_mode": "agent",
                    "watermark": False,
                },
            },
        )
        response.raise_for_status()
        data = response.json()
        try:
            item = data["output"]["choices"][0]["message"]["content"][0]
            image_url = item.get("image") or item.get("image_url")
        except (KeyError, IndexError, TypeError, AttributeError) as error:
            raise RuntimeError("千问生图接口未返回有效图片地址") from error
        if not image_url:
            raise RuntimeError("千问生图接口未返回有效图片地址")
        image_response = self.http.get(image_url)
        image_response.raise_for_status()
        if not image_response.content:
            raise RuntimeError("千问生成图片下载结果为空")
        return image_response.content

    def generate_background_call(self, prompt: str, product: dict, channel: str, size: tuple[int, int], revision: int) -> ProviderCall:
        value = self.generate_background(prompt, product, channel, size, revision)
        metadata = {
            "sha256": hashlib.sha256(value).hexdigest(),
            "bytes": len(value),
            "width": size[0],
            "height": size[1],
        }
        return ProviderCall(value, json.dumps(metadata, ensure_ascii=False), self.image_model, parsed=metadata)

    def route_chat(self, message: str, campaign: dict) -> dict:
        context = json.dumps(campaign, ensure_ascii=False, default=str)
        prompt = f"""你是营销素材调整路由器。根据用户要求和当前草稿返回一个 JSON 对象，不要输出 Markdown。
返回字段：type、reply、is_material_adjustment、channel、targets、instruction、preserve_fields、needs_clarification。
type 只能是 ADJUST_FIELDS、REGENERATE_BUNDLE、CLARIFY、REJECT；channel 只能是 xiaohongshu、general 或 null；targets 只能包含 image、title、copy。
与营销图片、标题、文案调整无关时使用 REJECT，reply 必须是“很抱歉，您的输出不涉及图片或文案的内容调整”。目标或渠道不明确时必须 CLARIFY；你只能提出计划，不能声称已修改数据。
当前数据：{context}
用户要求：{message}"""
        payload = self._chat_json(prompt)
        if payload.get("type") not in {"ADJUST_FIELDS", "REGENERATE_BUNDLE", "CLARIFY", "REJECT"}:
            raise RuntimeError("路由模型返回了不支持的操作")
        if payload["type"] == "REJECT":
            payload.update({"reply": "很抱歉，您的输出不涉及图片或文案的内容调整", "is_material_adjustment": False, "channel": None, "targets": [], "needs_clarification": False})
        targets = list(dict.fromkeys(payload.get("targets", [])))
        if any(target not in {"image", "title", "copy"} for target in targets):
            raise RuntimeError("路由模型返回了不支持的调整字段")
        payload["targets"] = targets
        payload["preserve_fields"] = [field for field in ("image", "title", "copy") if field not in targets]
        if payload["type"] in {"ADJUST_FIELDS", "REGENERATE_BUNDLE"} and (payload.get("channel") not in {"xiaohongshu", "general"} or not targets):
            payload.update({"type": "CLARIFY", "reply": "请明确要调整的渠道，以及图片、标题或文案。", "needs_clarification": True})
        return payload

    def review_copy(self, title: str, copy: str, product: dict, channel: str) -> dict:
        return self.review_copy_call(title, copy, product, channel).value

    def review_copy_call(self, title: str, copy: str, product: dict, channel: str) -> ProviderCall:
        prompt = review_prompt("COPY", product, channel, title, copy).text
        raw, value = self._chat_response(prompt, model=self.copy_review_model)
        return _validated_review_call(value, raw, self.copy_review_model, "COPY")

    def review_visual(self, image_bytes: bytes, product: dict, channel: str) -> dict:
        return self.review_visual_call(image_bytes, product, channel).value

    def review_visual_call(self, image_bytes: bytes, product: dict, channel: str) -> ProviderCall:
        prompt = review_prompt("VISUAL", product, channel).text
        raw, value = self._chat_response(prompt, image_bytes=image_bytes, model=self.visual_review_model)
        return _validated_review_call(value, raw, self.visual_review_model, "VISUAL")

    def review_bundle(self, image_bytes: bytes, title: str, copy: str, product: dict, channel: str) -> dict:
        return self.review_bundle_call(image_bytes, title, copy, product, channel).value

    def review_bundle_call(self, image_bytes: bytes, title: str, copy: str, product: dict, channel: str) -> ProviderCall:
        prompt = review_prompt("BUNDLE", product, channel, title, copy).text
        raw, value = self._chat_response(prompt, image_bytes=image_bytes, model=self.bundle_review_model)
        return _validated_review_call(value, raw, self.bundle_review_model, "BUNDLE")

def create_provider(settings) -> ModelProvider:
    if settings.provider == "openai":
        if not os.environ.get("OPENAI_API_KEY"):
            raise RuntimeError("CLOUD_MARKETING_PROVIDER=openai 时必须设置 OPENAI_API_KEY")
        return OpenAIProvider(
            settings.text_model,
            settings.image_model,
            copy_model=settings.copy_model,
            copy_review_model=settings.copy_review_model,
            visual_review_model=settings.visual_review_model,
            bundle_review_model=settings.bundle_review_model,
        )
    if settings.provider == "qwen":
        if not os.environ.get("DASHSCOPE_API_KEY"):
            raise RuntimeError("CLOUD_MARKETING_PROVIDER=qwen 时必须设置 DASHSCOPE_API_KEY")
        return QwenProvider(
            settings.text_model,
            settings.image_model,
            settings.vision_model,
            settings.qwen_text_base_url,
            settings.qwen_image_endpoint,
            copy_model=settings.copy_model,
            copy_review_model=settings.copy_review_model,
            visual_review_model=settings.visual_review_model,
            bundle_review_model=settings.bundle_review_model,
        )
    return MockProvider()
