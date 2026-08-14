from __future__ import annotations

import pytest

from backend.config import Settings


def test_review_policy_defaults_and_model_fallbacks(monkeypatch):
    monkeypatch.setenv("CLOUD_MARKETING_TEXT_MODEL", "text-default")
    monkeypatch.setenv("CLOUD_MARKETING_IMAGE_MODEL", "image-default")
    monkeypatch.setenv("CLOUD_MARKETING_VISION_MODEL", "vision-default")
    for name in (
        "CLOUD_MARKETING_COPY_MODEL",
        "CLOUD_MARKETING_COPY_REVIEW_MODEL",
        "CLOUD_MARKETING_VISUAL_REVIEW_MODEL",
        "CLOUD_MARKETING_BUNDLE_REVIEW_MODEL",
        "CLOUD_MARKETING_COPY_REVIEW_THRESHOLD",
        "CLOUD_MARKETING_VISUAL_COMMERCIAL_THRESHOLD",
        "CLOUD_MARKETING_VISUAL_RELEVANCE_THRESHOLD",
        "CLOUD_MARKETING_BUNDLE_REVIEW_THRESHOLD",
        "CLOUD_MARKETING_MAX_REVIEW_ATTEMPTS",
    ):
        monkeypatch.delenv(name, raising=False)

    settings = Settings.from_env()

    assert settings.copy_review_threshold == 80
    assert settings.visual_commercial_threshold == 80
    assert settings.visual_relevance_threshold == 85
    assert settings.bundle_review_threshold == 80
    assert settings.max_review_attempts == 3
    assert settings.copy_model == "text-default"
    assert settings.copy_review_model == "text-default"
    assert settings.visual_review_model == "vision-default"
    assert settings.bundle_review_model == "vision-default"


def test_stage_specific_models_override_fallbacks(monkeypatch):
    monkeypatch.setenv("CLOUD_MARKETING_COPY_MODEL", "copy-stage")
    monkeypatch.setenv("CLOUD_MARKETING_COPY_REVIEW_MODEL", "copy-review-stage")
    monkeypatch.setenv("CLOUD_MARKETING_VISUAL_REVIEW_MODEL", "visual-stage")
    monkeypatch.setenv("CLOUD_MARKETING_BUNDLE_REVIEW_MODEL", "bundle-stage")
    settings = Settings.from_env()
    assert settings.copy_model == "copy-stage"
    assert settings.copy_review_model == "copy-review-stage"
    assert settings.visual_review_model == "visual-stage"
    assert settings.bundle_review_model == "bundle-stage"


def test_openai_visual_reviews_fall_back_to_openai_text_model(monkeypatch):
    monkeypatch.setenv("CLOUD_MARKETING_PROVIDER", "openai")
    monkeypatch.setenv("CLOUD_MARKETING_TEXT_MODEL", "openai-text")
    monkeypatch.setenv("CLOUD_MARKETING_VISION_MODEL", "qwen-vision")
    monkeypatch.delenv("CLOUD_MARKETING_VISUAL_REVIEW_MODEL", raising=False)
    monkeypatch.delenv("CLOUD_MARKETING_BUNDLE_REVIEW_MODEL", raising=False)

    settings = Settings.from_env()

    assert settings.visual_review_model == "openai-text"
    assert settings.bundle_review_model == "openai-text"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CLOUD_MARKETING_COPY_REVIEW_THRESHOLD", "101"),
        ("CLOUD_MARKETING_VISUAL_RELEVANCE_THRESHOLD", "-1"),
        ("CLOUD_MARKETING_MAX_REVIEW_ATTEMPTS", "0"),
        ("CLOUD_MARKETING_MAX_REVIEW_ATTEMPTS", "abc"),
    ],
)
def test_invalid_review_configuration_fails(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        Settings.from_env()
