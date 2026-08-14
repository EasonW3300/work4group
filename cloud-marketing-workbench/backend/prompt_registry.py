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
    def from_directory(cls, root: Path) -> "PromptRegistry":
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
                name = str(entry["name"]).strip()
                stage = str(entry["stage"]).strip()
                version = str(entry["version"]).strip()
                relative_file = str(entry["file"])
                required = frozenset(str(item) for item in entry["required_variables"])
            except (KeyError, TypeError) as error:
                raise PromptRegistryError("Prompt 清单条目字段不完整") from error
            if not name or not stage or not version or name in definitions:
                raise PromptRegistryError(f"模板名称、阶段或版本无效：{name}")
            path = (root / relative_file).resolve()
            if path.parent != root or not path.is_file():
                raise PromptRegistryError(f"模板文件不存在或越界：{relative_file}")
            text = path.read_text(encoding="utf-8").strip()
            found = frozenset(PLACEHOLDER.findall(text))
            if found != required:
                unknown = sorted(found - required)
                missing = sorted(required - found)
                raise PromptRegistryError(f"模板变量不匹配：{name}；未知={unknown}；缺失={missing}")
            definitions[name] = TemplateDefinition(name, stage, version, path, required, text)
        return cls(definitions)

    def render(self, name: str, values: Mapping[str, object]) -> RenderedPrompt:
        try:
            definition = self._definitions[name]
        except KeyError as error:
            raise PromptRenderError(f"未知 Prompt 模板：{name}") from error
        missing = definition.required_variables - values.keys()
        if missing:
            raise PromptRenderError(f"缺少模板变量：{', '.join(sorted(missing))}")
        text = definition.text
        for key in definition.required_variables:
            text = text.replace("{{" + key + "}}", str(values[key]))
        unresolved = PLACEHOLDER.findall(text)
        if unresolved:
            raise PromptRenderError(f"模板仍有未替换变量：{', '.join(sorted(set(unresolved)))}")
        return RenderedPrompt(definition.name, definition.stage, definition.version, text)
