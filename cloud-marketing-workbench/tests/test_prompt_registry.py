from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.prompt_registry import PromptRegistry, PromptRegistryError, PromptRenderError


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_registry_loads_every_declared_template():
    registry = PromptRegistry.from_directory(PROJECT_ROOT / "prompts")
    assert set(registry.names) == {
        "copy.xiaohongshu",
        "copy.general",
        "image.poster",
        "review.copy",
        "review.visual",
        "review.bundle",
    }


def test_registry_rejects_unknown_template_variable(tmp_path):
    (tmp_path / "sample.md").write_text("Hello {{NAME}} {{UNKNOWN}}", encoding="utf-8")
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "templates": [
                    {
                        "name": "sample",
                        "stage": "TEST",
                        "version": "1.0.0",
                        "file": "sample.md",
                        "required_variables": ["NAME"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(PromptRegistryError, match="UNKNOWN"):
        PromptRegistry.from_directory(tmp_path)


def test_render_rejects_missing_context():
    registry = PromptRegistry.from_directory(PROJECT_ROOT / "prompts")
    with pytest.raises(PromptRenderError, match="PRODUCT_NAME"):
        registry.render("copy.xiaohongshu", {})


def test_render_ignores_extra_context_and_replaces_every_placeholder():
    registry = PromptRegistry.from_directory(PROJECT_ROOT / "prompts")
    rendered = registry.render(
        "review.visual",
        {"CHANNEL": "general", "PRODUCT_JSON": '{"name":"产品"}', "EXTRA": "ignored"},
    )
    assert rendered.stage == "VISUAL_REVIEW"
    assert rendered.version == "1.0.0"
    assert "general" in rendered.text
    assert "{{" not in rendered.text


def test_render_does_not_recursively_expand_placeholder_like_values(tmp_path):
    (tmp_path / "sample.md").write_text("A={{FIRST}} B={{SECOND}}", encoding="utf-8")
    (tmp_path / "manifest.json").write_text(json.dumps({"templates": [{
        "name": "sample", "stage": "TEST", "version": "1", "file": "sample.md",
        "required_variables": ["FIRST", "SECOND"],
    }]}), encoding="utf-8")
    registry = PromptRegistry.from_directory(tmp_path)

    rendered = registry.render("sample", {"FIRST": "{{SECOND}}", "SECOND": "safe"})

    assert rendered.text == "A={{SECOND}} B=safe"


def test_registry_can_require_the_complete_system_template_set(tmp_path):
    (tmp_path / "sample.md").write_text("Hello {{NAME}}", encoding="utf-8")
    (tmp_path / "manifest.json").write_text(json.dumps({"templates": [{
        "name": "sample", "stage": "TEST", "version": "1", "file": "sample.md",
        "required_variables": ["NAME"],
    }]}), encoding="utf-8")

    with pytest.raises(PromptRegistryError, match="review.copy"):
        PromptRegistry.from_directory(tmp_path, required_names={"sample", "review.copy"})


def test_registry_rejects_malformed_placeholder_syntax(tmp_path):
    (tmp_path / "sample.md").write_text("Hello {{lowercase}}", encoding="utf-8")
    (tmp_path / "manifest.json").write_text(json.dumps({"templates": [{
        "name": "sample", "stage": "TEST", "version": "1", "file": "sample.md",
        "required_variables": [],
    }]}), encoding="utf-8")

    with pytest.raises(PromptRegistryError, match="占位符语法"):
        PromptRegistry.from_directory(tmp_path)


def test_registry_rejects_null_metadata_and_wrong_required_stage(tmp_path):
    (tmp_path / "sample.md").write_text("Hello", encoding="utf-8")
    entry = {
        "name": None, "stage": "TEST", "version": "1", "file": "sample.md", "required_variables": [],
    }
    (tmp_path / "manifest.json").write_text(json.dumps({"templates": [entry]}), encoding="utf-8")
    with pytest.raises(PromptRegistryError, match="必须是字符串"):
        PromptRegistry.from_directory(tmp_path)

    entry["name"] = "sample"
    (tmp_path / "manifest.json").write_text(json.dumps({"templates": [entry]}), encoding="utf-8")
    with pytest.raises(PromptRegistryError, match="阶段不匹配"):
        PromptRegistry.from_directory(tmp_path, required_templates={"sample": "COPY_REVIEW"})
