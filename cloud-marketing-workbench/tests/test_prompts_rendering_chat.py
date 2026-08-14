from __future__ import annotations

import inspect
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from PIL import Image

from backend.products import find_product
from backend.prompts import COPY_PROMPT_VERSIONS, copy_prompt, image_prompt
from backend.providers import _normalize_generated_copy
from backend.provider_calls import ProviderCall
from backend.rendering import compose_asset
from backend.service import ConflictError


def test_image_prompt_has_commercial_contract_and_only_snapshot_facts():
    product = find_product("baichuan-01")
    prompt = image_prompt(product, "xiaohongshu", "增加留白")
    assert "use_case=ads-marketing" in prompt
    assert product["positioning"] in prompt
    assert product["name"] in prompt
    assert product["function_text"] in prompt
    assert all(value in prompt for value in product["capabilities"])
    assert all(value in prompt for value in product["target_users"])
    assert "数字轮廓宇宙 / 收藏版叙事海报" in prompt
    assert "云服务 / 企业服务" in prompt
    assert "1024×1536" in prompt
    assert "增加留白" in prompt
    general_copy_prompt = copy_prompt(product, "general", "可信克制")
    assert "微信公众号风格" in general_copy_prompt
    assert "不得超过 2000 个汉字" in general_copy_prompt
    assert "不得超过 500 个汉字" in copy_prompt(product, "xiaohongshu")


def test_copy_prompt_loads_markdown_template_and_preserves_all_runtime_inputs():
    product = find_product("baizhi-02")
    instruction = "通用文案突出团队协作，并减少技术术语"
    prompt = copy_prompt(product, "general", instruction)
    assert "# 微信公众号产品介绍与推广文案生成模板" in prompt
    assert f"Prompt template version: {COPY_PROMPT_VERSIONS['general']}" in prompt
    assert "微信公众号风格" in prompt and "不得超过 2000 个汉字" in prompt
    assert product["name"] in prompt
    assert product["positioning"] in prompt
    assert product["function_text"] in prompt
    assert all(value in prompt for value in product["capabilities"])
    assert all(value in prompt for value in product["target_users"])
    assert instruction in prompt
    assert "{{" not in prompt


def test_copy_prompt_selects_channel_template_and_marks_missing_snapshot_fields():
    product = find_product("baizhi-01")
    xiaohongshu = copy_prompt(product, "xiaohongshu", "语气更轻松")
    general = copy_prompt(product, "general", "语气更克制")

    assert "# 小红书软件产品营销文案生成模板" in xiaohongshu
    assert "# 微信公众号产品介绍与推广文案生成模板" not in xiaohongshu
    assert f"Prompt template version: {COPY_PROMPT_VERSIONS['xiaohongshu']}" in xiaohongshu
    assert "语气更轻松" in xiaohongshu
    assert "未提供" in xiaohongshu
    assert "不得猜测、联网补充或虚构" in xiaohongshu

    assert "# 微信公众号产品介绍与推广文案生成模板" in general
    assert "# 小红书软件产品营销文案生成模板" not in general
    assert "语气更克制" in general
    assert "未提供" in general


def test_generated_copy_contract_keeps_best_title_only():
    result = _normalize_generated_copy({
        "title_candidates": ["标题一", "标题二", "标题三"],
        "title": "标题二",
        "copy": "完整正文",
    }, "test-model")

    assert result == {"title": "标题二", "copy": "完整正文", "model": "test-model"}


@pytest.mark.parametrize(
    "payload",
    [
        {"title_candidates": ["标题一", "标题二"], "title": "标题一", "copy": "正文"},
        {"title_candidates": ["标题一", "标题二", "标题三"], "title": "候选外标题", "copy": "正文"},
        {"title_candidates": ["这是一个超过二十个汉字限制且不应该被静默截断的标题", "标题二", "标题三"], "title": "标题二", "copy": "正文"},
        {"title_candidates": ["标题一", "标题二", "标题三"], "title": "标题一", "copy": ""},
        {"title_candidates": "标题一", "title": "标题一", "copy": "正文"},
    ],
)
def test_generated_copy_contract_rejects_invalid_model_output(payload):
    with pytest.raises(RuntimeError, match="模型文案输出不符合契约"):
        _normalize_generated_copy(payload, "test-model")


def test_image_prompt_preserves_chat_instruction_and_general_channel_contract():
    product = find_product("baizhi-01")
    instruction = "把主轮廓改成克制的数字档案馆，减少人物剪影"
    prompt = image_prompt(product, "general", instruction)
    assert instruction in prompt
    assert "AI 工具 / 开发者工具" in prompt
    assert "1024×1024" in prompt
    assert "【用户调整要求与审核反馈】" in prompt


def test_regeneration_prompt_requests_a_visibly_distinct_variant(generated_campaign):
    _settings, _database, provider, service, campaign = generated_campaign
    draft = service.campaign_view(campaign["id"])["channels"]["general"]["draft"]
    captured = []
    original = provider.generate_background

    def capture(prompt, *args):
        captured.append(prompt)
        return original(prompt, *args)

    provider.generate_background = capture
    service.generate_channel(
        campaign["id"], "general", "REGENERATE_IMAGE",
        {"base_version_id": draft["id"], "title": draft["title"], "copy": draft["copy"]},
    )
    assert "与上一版本形成明显视觉差异" in captured[0]
    assert "当前生成轮次" in captured[0]


def test_rendered_assets_have_required_dimensions_and_quality(generated_campaign):
    _settings, _database, _provider, service, campaign = generated_campaign
    view = service.campaign_view(campaign["id"])
    for channel, expected in (("xiaohongshu", (1242, 1660)), ("general", (1200, 1200))):
        asset = view["channels"][channel]["draft"]["asset"]
        with Image.open(asset["path"]) as image:
            assert image.size == expected
            assert image.format == "PNG"
        assert asset["quality"]["passed"] is True
        assert asset["quality"]["commercial_score"] >= 80
        assert asset["quality"]["relevance_score"] >= 85
        assert asset["quality"]["layout_checks"]["title_overflow"] is False
        assert asset["quality"]["minimum_text_contrast_ratio"] >= 4.5
        assert Path(asset["path"]).with_suffix(".svg").exists()


def test_rendering_never_adds_fixed_marketing_labels_or_capability_footer():
    source = inspect.getsource(compose_asset)
    assert "软件产品 · 营销素材" not in source
    assert "软件产品.营销素材" not in source
    assert 'product["capabilities"]' not in source
    assert "height - 182" not in source


def test_visual_review_retries_twice_before_success(app_services):
    _settings, _database, provider, service = app_services
    campaign, _ = service.ensure_campaign("baichuan-01")
    calls = {"count": 0}

    def review(_image, _product, _channel):
        calls["count"] += 1
        if calls["count"] < 3:
            return {"commercial_score": 70, "relevance_score": 90, "blocking_issues": [], "notes": "商业完成度不足"}
        return {"commercial_score": 90, "relevance_score": 92, "blocking_issues": [], "notes": "通过"}

    provider.review_visual = review
    result = service.generate_channel(campaign["id"], "general", "REGENERATE_BUNDLE", {"base_version_id": None})
    assert calls["count"] == 3
    assert result["asset"]["quality"]["attempts"] == 3


def test_copy_threshold_is_configurable(app_services):
    settings, _database, provider, service = app_services
    object.__setattr__(settings, "copy_review_threshold", 95)
    provider.review_copy_call = Mock(return_value=ProviderCall(
        {"score": 94, "blocking_issues": [], "suggestions": [], "issue_source": "copy"},
        '{"score":94}',
        "mock-text",
        parsed={"score": 94, "blocking_issues": [], "suggestions": [], "issue_source": "copy"},
    ))
    campaign, _ = service.ensure_campaign("baizhi-01")

    with pytest.raises(RuntimeError, match="审核未通过"):
        service.generate_channel(campaign["id"], "general", "REGENERATE_BUNDLE", {"base_version_id": None})


def test_max_review_attempts_controls_provider_calls(app_services):
    settings, _database, provider, service = app_services
    object.__setattr__(settings, "max_review_attempts", 2)
    report = {
        "commercial_score": 10,
        "relevance_score": 10,
        "blocking_issues": ["bad"],
        "notes": "bad",
    }
    provider.review_visual_call = Mock(return_value=ProviderCall(
        report, json.dumps(report), "mock-vision", parsed=report
    ))
    campaign, _ = service.ensure_campaign("baizhi-01")

    with pytest.raises(RuntimeError, match="审核未通过"):
        service.generate_channel(campaign["id"], "general", "REGENERATE_BUNDLE", {"base_version_id": None})

    assert provider.review_visual_call.call_count == 2


def test_visual_thresholds_are_configurable(app_services):
    settings, database, provider, service = app_services
    object.__setattr__(settings, "max_review_attempts", 1)
    object.__setattr__(settings, "visual_commercial_threshold", 95)
    report = {"commercial_score": 94, "relevance_score": 100, "blocking_issues": [], "notes": "below policy"}
    provider.review_visual_call = Mock(return_value=ProviderCall(
        report, json.dumps(report), "mock-vision", parsed=report
    ))
    campaign, _ = service.ensure_campaign("baizhi-01")

    with pytest.raises(RuntimeError, match="审核未通过"):
        service.generate_channel(campaign["id"], "general", "REGENERATE_BUNDLE", {"base_version_id": None})

    assert database.one("SELECT status FROM review_reports WHERE stage='VISUAL'")["status"] == "FAILED"


def test_bundle_threshold_is_configurable(app_services):
    settings, database, provider, service = app_services
    object.__setattr__(settings, "max_review_attempts", 1)
    object.__setattr__(settings, "bundle_review_threshold", 95)
    report = {"score": 94, "blocking_issues": [], "suggestions": [], "issue_source": "both"}
    provider.review_bundle_call = Mock(return_value=ProviderCall(
        report, json.dumps(report), "mock-text", parsed=report
    ))
    campaign, _ = service.ensure_campaign("baizhi-01")

    with pytest.raises(RuntimeError, match="审核未通过"):
        service.generate_channel(campaign["id"], "general", "REGENERATE_BUNDLE", {"base_version_id": None})

    assert database.one("SELECT status FROM review_reports WHERE stage='BUNDLE'")["status"] == "FAILED"


@pytest.mark.parametrize(
    ("message", "expected", "channel", "targets"),
    [
        ("把小红书文案语气改得克制", "ADJUST_FIELDS", "xiaohongshu", ["copy"]),
        ("小红书图片换成更深的背景", "ADJUST_FIELDS", "xiaohongshu", ["image"]),
        ("通用平台整套重新生成", "REGENERATE_BUNDLE", "general", ["image", "title", "copy"]),
        ("通用平台图片和文案都突出安全", "ADJUST_FIELDS", "general", ["image", "copy"]),
        ("把图片调整一下", "CLARIFY", None, ["image"]),
        ("调整小红书素材", "CLARIFY", "xiaohongshu", []),
        ("你能做什么？", "REJECT", None, []),
    ],
)
def test_chat_routes_precise_targets(generated_campaign, message, expected, channel, targets):
    _settings, _database, provider, service, campaign = generated_campaign
    route = provider.route_chat(message, service.campaign_view(campaign["id"]))
    assert route["type"] == expected
    assert route["channel"] == channel
    assert route["targets"] == targets


def test_chat_rejects_unrelated_content_with_fixed_reply(generated_campaign):
    _settings, _database, _provider, service, campaign = generated_campaign
    session = service.create_chat_session(campaign["id"])
    result = service.add_chat_message(session["id"], "今天天气怎么样")
    assert result["reply"] == "很抱歉，您的输出不涉及图片或文案的内容调整"
    assert result["action"] is None


def test_image_only_chat_adjustment_preserves_every_other_field(generated_campaign):
    _settings, _database, _provider, service, campaign = generated_campaign
    before = service.campaign_view(campaign["id"])
    xhs = before["channels"]["xiaohongshu"]["draft"]
    general = before["channels"]["general"]["draft"]
    result = service.generate_channel(
        campaign["id"], "xiaohongshu", "ADJUST_FIELDS",
        {"base_version_id": xhs["id"], "targets": ["image"], "title": xhs["title"], "copy": xhs["copy"], "instruction": "风格更克制"},
    )
    after = service.campaign_view(campaign["id"])
    assert result["title"] == xhs["title"] and result["copy"] == xhs["copy"]
    assert result["asset"]["sha256"] != xhs["asset"]["sha256"]
    assert after["channels"]["general"]["draft"]["id"] == general["id"]
    assert after["channels"]["general"]["draft"]["asset"]["sha256"] == general["asset"]["sha256"]


def test_title_only_adjustment_preserves_copy_and_image(generated_campaign):
    _settings, _database, _provider, service, campaign = generated_campaign
    before = service.campaign_view(campaign["id"])["channels"]["general"]["draft"]
    result = service.generate_channel(
        campaign["id"], "general", "ADJUST_FIELDS",
        {"base_version_id": before["id"], "targets": ["title"], "instruction": "标题更简洁"},
    )
    assert result["copy"] == before["copy"]
    assert result["asset"]["sha256"] == before["asset"]["sha256"]


def test_review_failure_does_not_create_draft(app_services):
    _settings, database, provider, service = app_services
    campaign, _ = service.ensure_campaign("baichuan-01")
    provider.review_bundle = lambda *_args: {
        "score": 40, "blocking_issues": ["图文不一致"], "suggestions": ["重新生成"],
        "issue_source": "both", "notes": "图文不一致",
    }
    with pytest.raises(RuntimeError, match="审核未通过"):
        service.generate_channel(campaign["id"], "general", "REGENERATE_BUNDLE", {"base_version_id": None}, "job-review")
    assert service._latest_version(campaign["id"], "general") is None
    assert database.all("SELECT * FROM review_reports WHERE job_id='job-review'")


def test_bundle_review_retry_regenerates_only_reported_source(app_services):
    _settings, _database, provider, service = app_services
    campaign, _ = service.ensure_campaign("baizhi-02")
    calls = {"copy": 0, "image": 0, "bundle": 0}
    original_copy = provider.generate_copy
    original_image = provider.generate_background

    def generate_copy(*args):
        calls["copy"] += 1
        return original_copy(*args)

    def generate_image(*args):
        calls["image"] += 1
        return original_image(*args)

    def bundle(*_args):
        calls["bundle"] += 1
        if calls["bundle"] == 1:
            return {
                "score": 50, "blocking_issues": ["文案语气不匹配"], "suggestions": ["调整文案"],
                "issue_source": "copy", "notes": "需要调整文案",
            }
        return {"score": 90, "blocking_issues": [], "suggestions": [], "issue_source": "none", "notes": "通过"}

    provider.generate_copy = generate_copy
    provider.generate_background = generate_image
    provider.review_bundle = bundle
    service.generate_channel(campaign["id"], "general", "REGENERATE_BUNDLE", {"base_version_id": None})
    assert calls == {"copy": 2, "image": 1, "bundle": 2}


def test_chat_confirmation_cancel_duplicate_and_stale_conflict(generated_campaign):
    _settings, database, _provider, service, campaign = generated_campaign
    session = service.create_chat_session(campaign["id"])
    proposal = service.add_chat_message(session["id"], "小红书图片换成青色背景")["action"]
    cancelled = service.resolve_action(proposal["id"], False)
    assert cancelled["job_id"] is None
    with pytest.raises(ConflictError):
        service.resolve_action(proposal["id"], True)

    proposal = service.add_chat_message(session["id"], "小红书文案语气改得克制")["action"]
    confirmed = service.resolve_action(proposal["id"], True)
    assert confirmed["job_id"]
    with pytest.raises(ConflictError):
        service.resolve_action(proposal["id"], True)

    stale = service.add_chat_message(session["id"], "通用平台图片换成绿色背景")["action"]
    draft = service.campaign_view(campaign["id"])["channels"]["general"]["draft"]
    service.generate_channel(
        campaign["id"], "general", "REGENERATE_IMAGE",
        {"base_version_id": draft["id"], "title": draft["title"], "copy": draft["copy"]},
    )
    with pytest.raises(ConflictError):
        service.resolve_action(stale["id"], True)
    assert database.one("SELECT status FROM proposed_actions WHERE id=?", (stale["id"],))["status"] == "PENDING"


def test_chat_confirmation_captures_disable_auto_review_at_confirmation(generated_campaign):
    _settings, database, _provider, service, campaign = generated_campaign
    session = service.create_chat_session(campaign["id"])
    proposal = service.add_chat_message(session["id"], "小红书图片换成新的主轮廓")["action"]

    confirmed = service.resolve_action(proposal["id"], True, disable_auto_review=True)

    job = service.serialize_job(confirmed["job_id"])
    assert job["input"]["disable_auto_review"] is True
    assert database.one("SELECT status FROM proposed_actions WHERE id=?", (proposal["id"],))["status"] == "CONFIRMED"
