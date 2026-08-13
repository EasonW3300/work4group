from __future__ import annotations

from pathlib import Path

# Path loads the user-maintained poster template without duplicating its long creative specification in code.
# Prompt construction still injects the existing product snapshot and Chatbot instruction fields.

PROMPT_VERSION = "digital-silhouette-universe-v1"
COPY_PROMPT_VERSION = "enterprise-copy-v1"
POSTER_PROMPT_PATH = Path(__file__).resolve().parents[2] / "poster-prompt.md"
COPY_PROMPT_PATH = Path(__file__).resolve().parents[2] / "copy-prompt.md"


def _product_type(product: dict) -> str:
    """Infer a display type from existing fields so callers do not need a new product schema field."""
    text = " ".join(
        [product.get("name", ""), product.get("positioning", ""), product.get("function_text", ""), *product.get("capabilities", [])]
    ).lower()
    if "waf" in text or "防火墙" in text or "云服务" in text:
        return "云服务 / 企业服务"
    if "ai" in text or "开发" in text or "代码" in text:
        return "AI 工具 / 开发者工具"
    return "软件产品 / 企业服务"


def _poster_template() -> str:
    if not POSTER_PROMPT_PATH.is_file():
        raise RuntimeError(f"未找到图片 Prompt 模板：{POSTER_PROMPT_PATH}")
    return POSTER_PROMPT_PATH.read_text(encoding="utf-8").strip()


def _copy_template() -> str:
    if not COPY_PROMPT_PATH.is_file():
        raise RuntimeError(f"未找到文案 Prompt 模板：{COPY_PROMPT_PATH}")
    return COPY_PROMPT_PATH.read_text(encoding="utf-8").strip()


def image_prompt(product: dict, channel: str, feedback: str = "") -> str:
    template = _poster_template()
    replacements = {
        "【产品名称：xxx】": f"【产品名称：{product['name']}】",
        "【产品类型：软件产品 / 云服务 / AI 工具 / 开发者工具 / 数据平台 / 企业服务 / 其他】": f"【产品类型：{_product_type(product)}】",
        "【核心功能：xxx】": f"【核心功能：{'；'.join(product['capabilities'])}】",
        "【产品定位：xxx】": f"【产品定位：{product['positioning']}】",
        "【目标用户：xxx】": f"【目标用户：{'；'.join(product['target_users'])}】",
        "【产品详细介绍：xxx】": f"【产品详细介绍：{product['function_text']}】",
    }
    # Exact labeled replacements preserve every other word of the user's template verbatim.
    for marker, value in replacements.items():
        if marker not in template:
            raise RuntimeError(f"图片 Prompt 模板缺少占位字段：{marker}")
        template = template.replace(marker, value, 1)

    channel_requirement = (
        "当前输出为小红书 3:4 竖版产品海报，构图需适配 1024×1536，并为后续商业排版保留合理安全区域。"
        if channel == "xiaohongshu"
        else "当前输出为通用社交平台 1:1 产品介绍图，构图需适配 1024×1024，并为后续商业排版保留合理安全区域。"
    )
    adjustment = feedback.strip() or "无额外调整，严格根据产品资料与上述模板创作。"
    return (
        f"use_case=ads-marketing\nPrompt template version: {PROMPT_VERSION}\n\n{template}\n\n"
        f"【当前渠道与画幅要求】\n{channel_requirement}\n\n"
        f"【用户调整要求与审核反馈】\n{adjustment}"
    )


def copy_prompt(product: dict, channel: str, instruction: str = "") -> str:
    template = _copy_template()
    replacements = {
        "{{CHANNEL_NAME}}": "小红书" if channel == "xiaohongshu" else "通用社交平台",
        "{{COPY_TARGET_LENGTH}}": "300" if channel == "xiaohongshu" else "800",
        "{{PRODUCT_NAME}}": product["name"],
        "{{PRODUCT_TYPE}}": _product_type(product),
        "{{PRODUCT_POSITIONING}}": product["positioning"],
        "{{PRODUCT_CAPABILITIES}}": "；".join(product["capabilities"]),
        "{{PRODUCT_TARGET_USERS}}": "；".join(product["target_users"]),
        "{{PRODUCT_DESCRIPTION}}": product["function_text"],
        "{{USER_INSTRUCTION}}": instruction.strip() or "突出核心价值并保持克制、可信的商业语气。",
    }
    # Validate every contract field so an accidental Markdown edit cannot silently drop runtime context.
    for marker, value in replacements.items():
        if marker not in template:
            raise RuntimeError(f"文案 Prompt 模板缺少占位字段：{marker}")
        template = template.replace(marker, value)
    return f"Prompt template version: {COPY_PROMPT_VERSION}\n\n{template}"
