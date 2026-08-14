from __future__ import annotations

import json
from io import BytesIO

import httpx
from PIL import Image

from backend.products import find_product
from backend.providers import QwenProvider, _parse_json_text

# MockTransport exercises the exact outbound Qwen payloads without network access or API charges.


def _png_bytes() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (16, 16), "navy").save(buffer, "PNG")
    return buffer.getvalue()


def test_parse_qwen_json_accepts_markdown_fence():
    assert _parse_json_text('```json\n{"title":"测试"}\n```') == {"title": "测试"}


def test_qwen_provider_uses_compatible_text_and_native_image_contracts():
    requests: list[httpx.Request] = []
    png = _png_bytes()

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/chat/completions"):
            body = json.loads(request.content)
            assert body["model"] == "qwen-flash"
            assert body["enable_thinking"] is False
            content = '{"title_candidates":["低成本生成","可信产品介绍","高效工作方式"],"title":"低成本生成","copy":"可信文案"}'
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})
        if request.url.path.endswith("/generation"):
            body = json.loads(request.content)
            assert body["model"] == "qwen-image-3.0"
            assert body["parameters"]["size"] == "1024*1536"
            assert body["parameters"]["watermark"] is False
            return httpx.Response(200, json={"output": {"choices": [{"message": {"content": [{"image": "https://assets.test/result.png"}]}}]}})
        if request.url.host == "assets.test":
            return httpx.Response(200, content=png, headers={"content-type": "image/png"})
        raise AssertionError(f"unexpected request: {request.method} {request.url}")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = QwenProvider(
        "qwen-flash",
        "qwen-image-3.0",
        "qwen3-vl-flash",
        "https://dashscope.test/compatible-mode/v1",
        "https://dashscope.test/api/v1/services/aigc/multimodal-generation/generation",
        api_key="test-key",
        http_client=client,
    )
    product = find_product("baizhi-01")

    copy = provider.generate_copy("只返回 JSON", product, "xiaohongshu", 1)
    image = provider.generate_background("商业科技主视觉", product, "xiaohongshu", (1024, 1536), 1)
    copy_call = provider.generate_copy_call("只返回 JSON", product, "xiaohongshu", 1)
    image_call = provider.generate_background_call("商业科技主视觉", product, "xiaohongshu", (1024, 1536), 1)

    assert copy == {"title": "低成本生成", "copy": "可信文案", "model": "qwen-flash"}
    assert image == png
    assert "title_candidates" in copy_call.raw_response
    assert copy_call.parsed == copy_call.value
    assert image_call.value == png
    assert image_call.parsed["sha256"]
    assert "assets.test" not in image_call.raw_response
    assert "base64" not in image_call.raw_response
    assert requests[0].headers["authorization"] == "Bearer test-key"


def test_qwen_visual_review_uses_separate_vl_model():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["model"] == "qwen3-vl-flash"
        content = body["messages"][0]["content"]
        assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")
        result = {"commercial_score": 90, "relevance_score": 91, "blocking_issues": [], "notes": "通过"}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result, ensure_ascii=False)}}]})

    provider = QwenProvider(
        "qwen-flash",
        "qwen-image-3.0",
        "qwen3-vl-flash",
        "https://dashscope.test/compatible-mode/v1",
        "https://dashscope.test/generation",
        api_key="test-key",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    report = provider.review_visual(_png_bytes(), find_product("baizhi-01"), "general")
    assert report["blocking_issues"] == []
