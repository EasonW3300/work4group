from __future__ import annotations

import os
from io import BytesIO

import pytest
from PIL import Image

from backend.config import Settings
from backend.products import find_product
from backend.prompts import copy_prompt, image_prompt
from backend.providers import QwenProvider


@pytest.mark.skipif(os.environ.get("RUN_QWEN_SMOKE") != "1", reason="真实千问冒烟测试默认关闭")
def test_real_qwen_copy_and_image_smoke():
    settings = Settings.from_env()
    provider = QwenProvider(
        settings.text_model,
        settings.image_model,
        settings.vision_model,
        settings.qwen_text_base_url,
        settings.qwen_image_endpoint,
    )
    product = find_product("baizhi-01")
    generated_copy = provider.generate_copy(copy_prompt(product, "xiaohongshu"), product, "xiaohongshu", 1)
    assert generated_copy["title"] and generated_copy["copy"]
    image = provider.generate_background(image_prompt(product, "general"), product, "general", (1024, 1024), 1)
    assert len(image) > 10_000
    Image.open(BytesIO(image)).verify()


@pytest.mark.skipif(os.environ.get("RUN_QWEN_SMOKE") != "1", reason="真实千问冒烟测试默认关闭")
def test_real_qwen_visual_review_smoke():
    settings = Settings.from_env()
    provider = QwenProvider(
        settings.text_model,
        settings.image_model,
        settings.vision_model,
        settings.qwen_text_base_url,
        settings.qwen_image_endpoint,
    )
    buffer = BytesIO()
    Image.new("RGB", (256, 256), "navy").save(buffer, "PNG")
    report = provider.review_visual(buffer.getvalue(), find_product("baizhi-01"), "general")
    assert isinstance(report.get("commercial_score"), (int, float))
    assert isinstance(report.get("relevance_score"), (int, float))
    assert isinstance(report.get("blocking_issues"), list)
