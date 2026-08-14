from __future__ import annotations

import json
from base64 import b64encode
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import backend.providers as providers
import pytest
from PIL import Image
from backend.products import find_product
from backend.prompts import review_prompt
from backend.providers import MockProvider, OpenAIProvider
from backend.provider_calls import ProviderCallError


def test_mock_call_contract_preserves_legacy_values():
    provider = MockProvider()
    product = find_product("baizhi-01")
    call = provider.generate_copy_call("prompt", product, "general", 1)
    legacy = provider.generate_copy("prompt", product, "general", 1)
    assert call.value == legacy
    assert json.loads(call.raw_response)["title"] == legacy["title"]
    assert call.parsed == legacy
    assert call.model == "mock-text"


def test_review_prompt_uses_registry_metadata_and_runtime_values():
    product = find_product("baizhi-01")
    rendered = review_prompt("COPY", product, "general", "标题", "正文")
    assert rendered.name == "review.copy"
    assert rendered.stage == "COPY_REVIEW"
    assert rendered.version == "1.0.0"
    assert product["name"] in rendered.text
    assert "标题" in rendered.text
    assert "正文" in rendered.text


def test_review_templates_are_not_inline_in_provider_source():
    source = Path(providers.__file__).read_text(encoding="utf-8")
    assert "审核营销标题和文案，只返回 JSON" not in source
    assert "审核这张软件/SaaS 营销图片并只返回 JSON" not in source
    assert "审核最终软件营销素材，只返回 JSON" not in source


def test_openai_call_contract_keeps_raw_text_and_sanitizes_image_response():
    product = find_product("baizhi-01")
    buffer = BytesIO()
    Image.new("RGB", (8, 8), "navy").save(buffer, "PNG")
    image_bytes = buffer.getvalue()
    raw_copy = json.dumps({
        "title_candidates": ["标题一", "标题二", "标题三"],
        "title": "标题一",
        "copy": "正文",
    }, ensure_ascii=False)

    class Responses:
        def create(self, **kwargs):
            return SimpleNamespace(output_text=raw_copy)

    class Images:
        def generate(self, **kwargs):
            return SimpleNamespace(data=[SimpleNamespace(
                b64_json=b64encode(image_bytes).decode("ascii"),
                url="https://temporary.example/image.png",
            )])

    provider = OpenAIProvider.__new__(OpenAIProvider)
    provider.client = SimpleNamespace(responses=Responses(), images=Images())
    provider.text_model = "text-default"
    provider.copy_model = "copy-model"
    provider.image_model = "image-model"

    copy_call = provider.generate_copy_call("prompt", product, "general", 1)
    image_call = provider.generate_background_call("prompt", product, "general", (1024, 1024), 1)

    assert copy_call.raw_response == raw_copy
    assert copy_call.model == "copy-model"
    assert image_call.value == image_bytes
    assert image_call.parsed["sha256"]
    assert "temporary.example" not in image_call.raw_response
    assert b64encode(image_bytes).decode("ascii") not in image_call.raw_response


@pytest.mark.parametrize("payload", [
    {"score": 1000, "blocking_issues": [], "suggestions": [], "issue_source": "unknown", "notes": "bad"},
    {"score": 90, "blocking_issues": [], "suggestions": [], "issue_source": "none"},
    {"score": 90, "blocking_issues": [], "suggestions": [], "notes": "missing source"},
])
def test_review_call_rejects_out_of_range_or_malformed_contracts(payload):
    provider = MockProvider()
    product = find_product("baizhi-01")
    provider.review_bundle = lambda *_args: payload

    with pytest.raises(ProviderCallError, match="审核模型输出不符合契约"):
        provider.review_bundle_call(b"image", "标题", "正文", product, "general")


def test_openai_labels_valid_json_with_invalid_review_contract_separately():
    raw = json.dumps({"score": 90, "blocking_issues": [], "suggestions": [], "issue_source": "copy"})

    class Responses:
        def create(self, **kwargs):
            return SimpleNamespace(output_text=raw)

    provider = OpenAIProvider.__new__(OpenAIProvider)
    provider.client = SimpleNamespace(responses=Responses())
    provider.copy_review_model = "review-model"

    with pytest.raises(ProviderCallError) as captured:
        provider.review_copy_call("标题", "正文", find_product("baizhi-01"), "general")

    assert captured.value.error_type == "CONTRACT_ERROR"
    assert captured.value.raw_response == raw
