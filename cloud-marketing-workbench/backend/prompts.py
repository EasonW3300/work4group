from __future__ import annotations

import json
from pathlib import Path

from .prompt_registry import PromptRegistry, RenderedPrompt


SYSTEM_PROMPT_TEMPLATES = {
    "copy.xiaohongshu": "COPY_GENERATION",
    "copy.general": "COPY_GENERATION",
    "image.poster": "IMAGE_GENERATION",
    "review.copy": "COPY_REVIEW",
    "review.visual": "VISUAL_REVIEW",
    "review.bundle": "BUNDLE_REVIEW",
}
PROMPT_REGISTRY = PromptRegistry.from_directory(
    Path(__file__).resolve().parents[1] / "prompts", required_templates=SYSTEM_PROMPT_TEMPLATES
)
PROMPT_VERSION = "digital-silhouette-universe-v1"
COPY_PROMPT_VERSIONS = {
    "xiaohongshu": "xiaohongshu-product-copy-v2",
    "general": "wechat-product-article-v2",
}


def _product_type(product: dict) -> str:
    """Infer a display type without changing the existing product schema."""
    text = " ".join(
        [product.get("name", ""), product.get("positioning", ""), product.get("function_text", ""), *product.get("capabilities", [])]
    ).lower()
    if "waf" in text or "防火墙" in text or "云服务" in text:
        return "云服务 / 企业服务"
    if "ai" in text or "开发" in text or "代码" in text:
        return "AI 工具 / 开发者工具"
    return "软件产品 / 企业服务"


def _copy_values(product: dict, channel: str, instruction: str) -> dict[str, str]:
    missing = "未提供"
    return {
        "PRODUCT_NAME": product["name"],
        "PRODUCT_TYPE": _product_type(product),
        "PRODUCT_POSITIONING": product["positioning"],
        "PRODUCT_CAPABILITIES": "；".join(product["capabilities"]),
        "PRODUCT_TARGET_USERS": "；".join(product["target_users"]),
        "PRODUCT_DESCRIPTION": product["function_text"],
        "PRODUCT_ADVANTAGES": missing,
        "USER_PAIN_POINTS": missing,
        "USAGE_SCENARIOS": missing,
        "INDUSTRIES": missing,
        "DIFFERENTIATORS": missing,
        "TRIAL_METHOD": missing,
        "CALL_TO_ACTION": missing,
        "BRAND_TONE": "自然、真实、实用" if channel == "xiaohongshu" else "专业、克制、可信赖",
        "VALUE_PROPOSITION": product.get("summary", missing),
        "CUSTOMER_VALUE": missing,
        "USER_INSTRUCTION": instruction.strip() or "突出核心价值并保持克制、可信的商业语气。",
    }


def copy_prompt_rendered(product: dict, channel: str, instruction: str = "") -> RenderedPrompt:
    if channel not in ("xiaohongshu", "general"):
        raise ValueError(f"不支持的文案渠道：{channel}")
    name = "copy.xiaohongshu" if channel == "xiaohongshu" else "copy.general"
    rendered = PROMPT_REGISTRY.render(name, _copy_values(product, channel, instruction))
    return RenderedPrompt(rendered.name, rendered.stage, rendered.version, f"Prompt template version: {rendered.version}\n\n{rendered.text}")


def copy_prompt(product: dict, channel: str, instruction: str = "") -> str:
    return copy_prompt_rendered(product, channel, instruction).text


def image_prompt_rendered(product: dict, channel: str, feedback: str = "") -> RenderedPrompt:
    if channel not in ("xiaohongshu", "general"):
        raise ValueError(f"不支持的图片渠道：{channel}")
    channel_requirement = (
        "当前输出为小红书 3:4 竖版产品海报，构图需适配 1024×1536，并为后续商业排版保留合理安全区域。"
        if channel == "xiaohongshu"
        else "当前输出为通用社交平台 1:1 产品介绍图，构图需适配 1024×1024，并为后续商业排版保留合理安全区域。"
    )
    rendered = PROMPT_REGISTRY.render(
        "image.poster",
        {
            "PRODUCT_NAME": product["name"],
            "PRODUCT_TYPE": _product_type(product),
            "PRODUCT_CAPABILITIES": "；".join(product["capabilities"]),
            "PRODUCT_POSITIONING": product["positioning"],
            "PRODUCT_TARGET_USERS": "；".join(product["target_users"]),
            "PRODUCT_DESCRIPTION": product["function_text"],
            "CHANNEL_REQUIREMENT": channel_requirement,
            "USER_FEEDBACK": feedback.strip() or "无额外调整，严格根据产品资料与上述模板创作。",
        },
    )
    return RenderedPrompt(
        rendered.name,
        rendered.stage,
        rendered.version,
        f"use_case=ads-marketing\nPrompt template version: {rendered.version}\n\n{rendered.text}",
    )


def image_prompt(product: dict, channel: str, feedback: str = "") -> str:
    return image_prompt_rendered(product, channel, feedback).text


def review_prompt(stage: str, product: dict, channel: str, title: str = "", copy: str = ""):
    try:
        name = {"COPY": "review.copy", "VISUAL": "review.visual", "BUNDLE": "review.bundle"}[stage]
    except KeyError as error:
        raise ValueError(f"不支持的审核阶段：{stage}") from error
    return PROMPT_REGISTRY.render(
        name,
        {
            "CHANNEL": channel,
            "PRODUCT_JSON": json.dumps(product, ensure_ascii=False),
            "TITLE": title,
            "COPY": copy,
        },
    )
