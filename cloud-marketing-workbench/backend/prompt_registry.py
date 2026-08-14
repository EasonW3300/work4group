from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


PLACEHOLDER = re.compile(r"\{\{([A-Z][A-Z0-9_]*)\}\}")


class PromptRegistryError(RuntimeError):
    pass


class PromptRenderError(RuntimeError):
    pass


@dataclass(frozen=True)
class TemplateDefinition:
    name: str
    stage: str
    version: str
    file: Path
    required_variables: frozenset[str]
    text: str


@dataclass(frozen=True)
class RenderedPrompt:
    name: str
    stage: str
    version: str
    text: str


class PromptRegistry:
    def __init__(self, definitions: dict[str, TemplateDefinition]):
        self._definitions = dict(definitions)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self._definitions)

    @classmethod
    def from_directory(
        cls,
        root: Path,
        *,
        required_names: set[str] | frozenset[str] | None = None,
        required_templates: Mapping[str, str] | None = None,
    ) -> "PromptRegistry":
        root = Path(root).resolve()
        manifest_path = root / "manifest.json"
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            entries = payload["templates"]
        except (OSError, json.JSONDecodeError, KeyError, TypeError) as error:
            raise PromptRegistryError(f"无法读取 Prompt 清单：{manifest_path}") from error
        if not isinstance(entries, list):
            raise PromptRegistryError("Prompt 清单 templates 必须是数组")

        definitions: dict[str, TemplateDefinition] = {}
        for entry in entries:
            try:
                name_value, stage_value = entry["name"], entry["stage"]
                version_value, file_value = entry["version"], entry["file"]
                required_value = entry["required_variables"]
            except (KeyError, TypeError) as error:
                raise PromptRegistryError("Prompt 清单条目字段不完整") from error
            if not all(isinstance(item, str) for item in (name_value, stage_value, version_value, file_value)):
                raise PromptRegistryError("Prompt 清单名称、阶段、版本和文件必须是字符串")
            if not isinstance(required_value, list) or not all(isinstance(item, str) and PLACEHOLDER.fullmatch("{{" + item + "}}") for item in required_value):
                raise PromptRegistryError("Prompt 清单 required_variables 必须是合法变量名数组")
            if len(required_value) != len(set(required_value)):
                raise PromptRegistryError("Prompt 清单 required_variables 不得重复")
            name = name_value.strip()
            stage = stage_value.strip()
            version = version_value.strip()
            relative_file = file_value
            required = frozenset(required_value)
            if not name or not stage or not version or name in definitions:
                raise PromptRegistryError(f"模板名称、阶段或版本无效：{name}")
            path = (root / relative_file).resolve()
            if path.parent != root or not path.is_file():
                raise PromptRegistryError(f"模板文件不存在或越界：{relative_file}")
            text = path.read_text(encoding="utf-8").strip()
            remainder = PLACEHOLDER.sub("", text)
            if "{{" in remainder or "}}" in remainder:
                raise PromptRegistryError(f"模板占位符语法无效：{name}")
            found = frozenset(PLACEHOLDER.findall(text))
            if found != required:
                unknown = sorted(found - required)
                missing = sorted(required - found)
                raise PromptRegistryError(f"模板变量不匹配：{name}；未知={unknown}；缺失={missing}")
            definitions[name] = TemplateDefinition(name, stage, version, path, required, text)
        expected = dict(required_templates or {})
        missing_templates = (set(required_names or ()) | expected.keys()) - definitions.keys()
        if missing_templates:
            raise PromptRegistryError(f"缺少必需 Prompt 模板：{', '.join(sorted(missing_templates))}")
        for name, stage in expected.items():
            if definitions[name].stage != stage:
                raise PromptRegistryError(f"Prompt 模板阶段不匹配：{name} 应为 {stage}")
        return cls(definitions)

    def definition(self, name: str) -> TemplateDefinition:
        try:
            return self._definitions[name]
        except KeyError as error:
            raise PromptRenderError(f"未知 Prompt 模板：{name}") from error

    def render(self, name: str, values: Mapping[str, object]) -> RenderedPrompt:
        try:
            definition = self._definitions[name]
        except KeyError as error:
            raise PromptRenderError(f"未知 Prompt 模板：{name}") from error
        missing = definition.required_variables - values.keys()
        if missing:
            raise PromptRenderError(f"缺少模板变量：{', '.join(sorted(missing))}")
        text = PLACEHOLDER.sub(lambda match: str(values[match.group(1)]), definition.text)
        return RenderedPrompt(definition.name, definition.stage, definition.version, text)
