from __future__ import annotations

import os

import pytest

from backend.config import Settings
from backend.products import find_product
from backend.prompts import copy_prompt, image_prompt
from backend.providers import OpenAIProvider


@pytest.mark.skipif(os.environ.get("RUN_OPENAI_SMOKE") != "1", reason="真实 OpenAI 冒烟测试默认关闭")
def test_real_openai_copy_and_image_smoke():
    settings = Settings.from_env()
    provider = OpenAIProvider(settings.text_model, settings.image_model)
    product = find_product("baizhi-01")
    generated_copy = provider.generate_copy(copy_prompt(product, "xiaohongshu"), product, "xiaohongshu", 1)
    assert generated_copy["title"] and generated_copy["copy"]
    image = provider.generate_background(image_prompt(product, "general"), product, "general", (1024, 1024), 1)
    assert len(image) > 10_000
