# Prompt and Review Management Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move all generation and review prompts into a validated, versioned registry; make review policy configurable; audit every model call; and expose a safe read-only task audit view without changing existing user workflows.

**Architecture:** A manifest-backed `PromptRegistry` loads and renders Markdown templates. Provider adapters keep their existing public return values but add auditable call methods returning `ProviderCall`; `CampaignService` persists those calls through `PromptAuditRepository` and applies thresholds from `Settings`. A read-only FastAPI endpoint and standalone page display the resulting audit chain.

**Tech Stack:** Python 3.12, FastAPI, Pydantic, SQLite, pytest, Pillow, httpx, native JavaScript and HTML.

## Global Constraints

- Work only in `/private/tmp/work4group-prompt-review-management` on branch `codex/prompt-review-management`; do not modify the main checkout.
- Preserve all existing page flows, API routes, version semantics, exports and Provider compatibility methods.
- COPY and VISUAL reviews may be skipped by `disable_auto_review`; BUNDLE review must always run.
- Image-only regeneration must continue to skip COPY review and preserve visible copy byte-for-byte.
- Review score defaults remain COPY `80`, VISUAL commercial `80`, VISUAL relevance `85`, BUNDLE `80`.
- Maximum generation/review rounds default to `3` and must be configurable from `1` through `5`.
- Regular tests must use Mock providers and make no network calls; paid smoke tests remain explicitly gated.
- Never persist API keys, authorization headers, image Base64 data, binary image data or Qwen temporary image URLs.
- Every task uses test-driven development: failing test, minimal implementation, focused pass, regression pass, commit.

---

## File Structure

```text
cloud-marketing-workbench/
├── prompts/
│   ├── manifest.json              # Template names, stages, versions and required variables
│   ├── copy-xiaohongshu.md        # Existing Xiaohongshu copy template
│   ├── copy-general.md            # Existing general copy template
│   ├── image-poster.md            # Existing poster template with normalized placeholders
│   ├── review-copy.md             # COPY review contract
│   ├── review-visual.md           # VISUAL review contract
│   └── review-bundle.md           # BUNDLE review contract
├── backend/
│   ├── prompt_registry.py         # Manifest loading, validation and rendering
│   ├── prompts.py                 # Product/channel context builders and compatibility functions
│   ├── provider_calls.py          # ProviderCall and ProviderCallError contracts
│   ├── audit.py                   # PromptAuditRepository
│   ├── config.py                  # Review thresholds, attempts and stage-specific models
│   ├── providers.py               # Auditable Provider calls without inline review prompts
│   ├── database.py                # prompt_executions schema and indexes
│   ├── service.py                 # Audited calls, policy thresholds and associations
│   └── api.py                     # Read-only task audit endpoint
├── prompt-audit.html              # Minimal internal audit page
├── prompt-audit.js                # Safe DOM rendering for audit data
├── .env.example                   # New settings documentation
└── tests/
    ├── test_prompt_registry.py
    ├── test_config.py
    ├── test_provider_calls.py
    ├── test_prompt_audit.py
    └── existing regression tests
```

---

### Task 1: Add the manifest-backed prompt registry and migrate generation templates

**Files:**
- Create: `cloud-marketing-workbench/backend/prompt_registry.py`
- Create: `cloud-marketing-workbench/prompts/manifest.json`
- Create: `cloud-marketing-workbench/prompts/copy-xiaohongshu.md`
- Create: `cloud-marketing-workbench/prompts/copy-general.md`
- Create: `cloud-marketing-workbench/prompts/image-poster.md`
- Create: `cloud-marketing-workbench/prompts/review-copy.md`
- Create: `cloud-marketing-workbench/prompts/review-visual.md`
- Create: `cloud-marketing-workbench/prompts/review-bundle.md`
- Modify: `cloud-marketing-workbench/backend/prompts.py`
- Delete: `copy-prompt-xiaohongshu.md`
- Delete: `copy-prompt-general.md`
- Delete: `poster-prompt.md`
- Test: `cloud-marketing-workbench/tests/test_prompt_registry.py`
- Test: `cloud-marketing-workbench/tests/test_prompts_rendering_chat.py`

**Interfaces:**
- Produces: `PromptRegistry.from_directory(root: Path) -> PromptRegistry`.
- Produces: `PromptRegistry.render(name: str, values: Mapping[str, object]) -> RenderedPrompt`.
- Produces: `RenderedPrompt(name, stage, version, text)`.
- Preserves: `copy_prompt(product, channel, instruction="") -> str` and `image_prompt(product, channel, feedback="") -> str`.

- [ ] **Step 1: Write failing registry tests**

```python
def test_registry_loads_every_declared_template():
    registry = PromptRegistry.from_directory(PROJECT_ROOT / "prompts")
    assert set(registry.names) == {
        "copy.xiaohongshu", "copy.general", "image.poster",
        "review.copy", "review.visual", "review.bundle",
    }


def test_registry_rejects_unknown_and_missing_variables(tmp_path):
    (tmp_path / "sample.md").write_text("Hello {{NAME}} {{UNKNOWN}}", encoding="utf-8")
    (tmp_path / "manifest.json").write_text(json.dumps({"templates": [{
        "name": "sample", "stage": "TEST", "version": "1.0.0",
        "file": "sample.md", "required_variables": ["NAME"],
    }]}), encoding="utf-8")
    with pytest.raises(PromptRegistryError, match="UNKNOWN"):
        PromptRegistry.from_directory(tmp_path)


def test_render_rejects_missing_context():
    registry = PromptRegistry.from_directory(PROJECT_ROOT / "prompts")
    with pytest.raises(PromptRenderError, match="PRODUCT_NAME"):
        registry.render("copy.xiaohongshu", {})
```

- [ ] **Step 2: Run the focused tests and verify failure**

Run: `.venv/bin/pytest -q cloud-marketing-workbench/tests/test_prompt_registry.py`

Expected: FAIL because `backend.prompt_registry` and the manifest do not exist.

- [ ] **Step 3: Implement registry contracts and strict validation**

```python
PLACEHOLDER = re.compile(r"\{\{([A-Z][A-Z0-9_]*)\}\}")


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
    @classmethod
    def from_directory(cls, root: Path) -> "PromptRegistry":
        payload = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        definitions: dict[str, TemplateDefinition] = {}
        for entry in payload["templates"]:
            name = str(entry["name"]).strip()
            version = str(entry["version"]).strip()
            if not name or not version or name in definitions:
                raise PromptRegistryError(f"模板名称或版本无效：{name}")
            path = (root / entry["file"]).resolve()
            if path.parent != root.resolve() or not path.is_file():
                raise PromptRegistryError(f"模板文件不存在：{entry['file']}")
            text = path.read_text(encoding="utf-8").strip()
            required = frozenset(entry["required_variables"])
            found = frozenset(PLACEHOLDER.findall(text))
            if found != required:
                raise PromptRegistryError(f"模板变量不匹配：{name}，声明={sorted(required)}，实际={sorted(found)}")
            definitions[name] = TemplateDefinition(name, entry["stage"], version, path, required, text)
        return cls(definitions)

    def render(self, name: str, values: Mapping[str, object]) -> RenderedPrompt:
        definition = self._definitions[name]
        missing = definition.required_variables - values.keys()
        if missing:
            raise PromptRenderError(f"缺少模板变量：{', '.join(sorted(missing))}")
        text = definition.text
        for key in definition.required_variables:
            text = text.replace("{{" + key + "}}", str(values[key]))
        if PLACEHOLDER.search(text):
            raise PromptRenderError(f"模板仍有未替换变量：{name}")
        return RenderedPrompt(name, definition.stage, definition.version, text)
```

- [ ] **Step 4: Create the six-entry manifest and move the three existing templates**

Use these stable names and stages:

```json
{
  "templates": [
    {"name":"copy.xiaohongshu","stage":"COPY_GENERATION","version":"xiaohongshu-product-copy-v2","file":"copy-xiaohongshu.md","required_variables":["PRODUCT_NAME","PRODUCT_TYPE","PRODUCT_POSITIONING","PRODUCT_CAPABILITIES","PRODUCT_TARGET_USERS","PRODUCT_DESCRIPTION","PRODUCT_ADVANTAGES","USER_PAIN_POINTS","USAGE_SCENARIOS","INDUSTRIES","DIFFERENTIATORS","TRIAL_METHOD","CALL_TO_ACTION","BRAND_TONE","USER_INSTRUCTION"]},
    {"name":"copy.general","stage":"COPY_GENERATION","version":"wechat-product-article-v2","file":"copy-general.md","required_variables":["PRODUCT_NAME","PRODUCT_TYPE","PRODUCT_POSITIONING","PRODUCT_CAPABILITIES","PRODUCT_TARGET_USERS","PRODUCT_DESCRIPTION","PRODUCT_ADVANTAGES","USER_PAIN_POINTS","USAGE_SCENARIOS","INDUSTRIES","DIFFERENTIATORS","TRIAL_METHOD","CALL_TO_ACTION","BRAND_TONE","VALUE_PROPOSITION","CUSTOMER_VALUE","USER_INSTRUCTION"]},
    {"name":"image.poster","stage":"IMAGE_GENERATION","version":"digital-silhouette-universe-v1","file":"image-poster.md","required_variables":["PRODUCT_NAME","PRODUCT_TYPE","PRODUCT_CAPABILITIES","PRODUCT_POSITIONING","PRODUCT_TARGET_USERS","PRODUCT_DESCRIPTION","CHANNEL_REQUIREMENT","USER_FEEDBACK"]},
    {"name":"review.copy","stage":"COPY_REVIEW","version":"1.0.0","file":"review-copy.md","required_variables":["CHANNEL","PRODUCT_JSON","TITLE","COPY"]},
    {"name":"review.visual","stage":"VISUAL_REVIEW","version":"1.0.0","file":"review-visual.md","required_variables":["CHANNEL","PRODUCT_JSON"]},
    {"name":"review.bundle","stage":"BUNDLE_REVIEW","version":"1.0.0","file":"review-bundle.md","required_variables":["CHANNEL","PRODUCT_JSON","TITLE","COPY"]}
  ]
}
```

When migrating the existing copy templates, preserve every existing placeholder and continue injecting `未提供` for fields absent from the reviewed product snapshot. Replace the poster template's six labeled `xxx` markers with the declared `{{...}}` variables and append `{{CHANNEL_REQUIREMENT}}` and `{{USER_FEEDBACK}}` sections. Copy the three existing Review contracts verbatim from `providers.py` into their declared Markdown files so the six-template Registry is valid before Task 1 completes; Task 3 then removes the inline copies and routes Provider calls through these files.

- [ ] **Step 5: Reimplement compatibility prompt functions using the registry**

```python
PROMPT_REGISTRY = PromptRegistry.from_directory(Path(__file__).resolve().parents[1] / "prompts")


def copy_prompt(product: dict, channel: str, instruction: str = "") -> str:
    name = "copy.xiaohongshu" if channel == "xiaohongshu" else "copy.general"
    values = _copy_values(product, channel, instruction)
    rendered = PROMPT_REGISTRY.render(name, values)
    return f"Prompt template version: {rendered.version}\n\n{rendered.text}"


def image_prompt(product: dict, channel: str, feedback: str = "") -> str:
    rendered = PROMPT_REGISTRY.render("image.poster", _image_values(product, channel, feedback))
    return f"use_case=ads-marketing\nPrompt template version: {rendered.version}\n\n{rendered.text}"
```

- [ ] **Step 6: Run focused and existing prompt tests**

Run: `.venv/bin/pytest -q cloud-marketing-workbench/tests/test_prompt_registry.py cloud-marketing-workbench/tests/test_prompts_rendering_chat.py`

Expected: PASS with no changed Prompt contract assertions.

- [ ] **Step 7: Commit the template registry**

```bash
git add cloud-marketing-workbench/prompts cloud-marketing-workbench/backend/prompt_registry.py cloud-marketing-workbench/backend/prompts.py cloud-marketing-workbench/tests/test_prompt_registry.py cloud-marketing-workbench/tests/test_prompts_rendering_chat.py copy-prompt-xiaohongshu.md copy-prompt-general.md poster-prompt.md
git commit -m "feat: add versioned prompt registry"
```

---

### Task 2: Configure review policy and stage-specific models

**Files:**
- Modify: `cloud-marketing-workbench/backend/config.py`
- Modify: `cloud-marketing-workbench/.env.example`
- Modify: `cloud-marketing-workbench/tests/conftest.py`
- Create: `cloud-marketing-workbench/tests/test_config.py`

**Interfaces:**
- Produces Settings fields: `copy_review_threshold`, `visual_commercial_threshold`, `visual_relevance_threshold`, `bundle_review_threshold`, `max_review_attempts`.
- Produces Settings fields: `copy_model`, `copy_review_model`, `visual_review_model`, `bundle_review_model` while preserving `text_model`, `image_model`, `vision_model` compatibility fields.

- [ ] **Step 1: Write failing configuration tests**

```python
def test_review_policy_defaults_and_model_fallbacks(monkeypatch):
    monkeypatch.setenv("CLOUD_MARKETING_TEXT_MODEL", "text-default")
    monkeypatch.setenv("CLOUD_MARKETING_IMAGE_MODEL", "image-default")
    monkeypatch.setenv("CLOUD_MARKETING_VISION_MODEL", "vision-default")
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


@pytest.mark.parametrize("name,value", [
    ("CLOUD_MARKETING_COPY_REVIEW_THRESHOLD", "101"),
    ("CLOUD_MARKETING_MAX_REVIEW_ATTEMPTS", "0"),
    ("CLOUD_MARKETING_MAX_REVIEW_ATTEMPTS", "abc"),
])
def test_invalid_review_configuration_fails(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        Settings.from_env()
```

- [ ] **Step 2: Verify configuration tests fail**

Run: `.venv/bin/pytest -q cloud-marketing-workbench/tests/test_config.py`

Expected: FAIL because the fields do not exist.

- [ ] **Step 3: Add validated environment parsing**

```python
def _int_env(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name, str(default))
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError(f"{name} 必须是整数") from error
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} 必须在 {minimum} 至 {maximum} 之间")
    return value
```

Populate model fields using exact fallbacks:

```python
text_model = os.environ.get("CLOUD_MARKETING_TEXT_MODEL", "gpt-5.6-terra")
vision_model = os.environ.get("CLOUD_MARKETING_VISION_MODEL", "qwen3-vl-flash")
copy_model = os.environ.get("CLOUD_MARKETING_COPY_MODEL", text_model)
copy_review_model = os.environ.get("CLOUD_MARKETING_COPY_REVIEW_MODEL", text_model)
review_model_fallback = text_model if provider == "openai" else vision_model
visual_review_model = os.environ.get("CLOUD_MARKETING_VISUAL_REVIEW_MODEL", review_model_fallback)
bundle_review_model = os.environ.get("CLOUD_MARKETING_BUNDLE_REVIEW_MODEL", review_model_fallback)
```

- [ ] **Step 4: Update fixtures and `.env.example`**

Set all new fixture fields explicitly to the defaults so direct `Settings(...)` construction remains deterministic. Document each environment variable without inserting real keys.

- [ ] **Step 5: Run configuration and full baseline tests**

Run: `.venv/bin/pytest -q cloud-marketing-workbench/tests/test_config.py cloud-marketing-workbench/tests`

Expected: all tests PASS; paid smoke tests remain skipped.

- [ ] **Step 6: Commit configuration**

```bash
git add cloud-marketing-workbench/backend/config.py cloud-marketing-workbench/.env.example cloud-marketing-workbench/tests/conftest.py cloud-marketing-workbench/tests/test_config.py
git commit -m "feat: configure review policy and models"
```

---

### Task 3: Externalize Review prompts and add auditable Provider calls

**Files:**
- Create: `cloud-marketing-workbench/backend/provider_calls.py`
- Modify: `cloud-marketing-workbench/prompts/review-copy.md`
- Modify: `cloud-marketing-workbench/prompts/review-visual.md`
- Modify: `cloud-marketing-workbench/prompts/review-bundle.md`
- Modify: `cloud-marketing-workbench/backend/prompts.py`
- Modify: `cloud-marketing-workbench/backend/providers.py`
- Create: `cloud-marketing-workbench/tests/test_provider_calls.py`
- Modify: `cloud-marketing-workbench/tests/test_qwen_provider.py`

**Interfaces:**
- Produces: `ProviderCall(value, raw_response, model, parsed=None, metadata={})`.
- Produces: `ProviderCallError(message, raw_response="", error_type="PROVIDER_ERROR")`.
- Produces: `review_prompt(stage, product, channel, title="", copy="") -> RenderedPrompt`.
- Adds `generate_copy_call`, `generate_background_call`, `review_copy_call`, `review_visual_call`, `review_bundle_call` while preserving existing compatibility methods and their return values.

- [ ] **Step 1: Write failing Provider contract tests**

```python
def test_mock_call_contract_preserves_legacy_values():
    provider = MockProvider()
    product = find_product("baizhi-01")
    call = provider.generate_copy_call("prompt", product, "general", 1)
    assert call.value == provider.generate_copy("prompt", product, "general", 1)
    assert json.loads(call.raw_response)["title"] == call.value["title"]
    assert call.model == "mock-text"


def test_review_templates_are_not_inline_in_provider_source():
    source = Path(providers.__file__).read_text(encoding="utf-8")
    assert "审核营销标题和文案，只返回 JSON" not in source
    assert "审核这张软件/SaaS 营销图片" not in source
    assert "审核最终软件营销素材" not in source
```

- [ ] **Step 2: Run tests and verify failure**

Run: `.venv/bin/pytest -q cloud-marketing-workbench/tests/test_provider_calls.py`

Expected: FAIL because the call contracts do not exist and review prompts remain inline.

- [ ] **Step 3: Add immutable call contracts**

```python
@dataclass(frozen=True)
class ProviderCall:
    value: Any
    raw_response: str
    model: str
    parsed: Any = None
    metadata: dict[str, Any] = field(default_factory=dict)


class ProviderCallError(RuntimeError):
    def __init__(self, message: str, *, raw_response: str = "", error_type: str = "PROVIDER_ERROR"):
        super().__init__(message)
        self.raw_response = raw_response
        self.error_type = error_type
```

- [ ] **Step 4: Move exact Review contracts into Markdown and render them through the registry**

The three Markdown files preserve current JSON output keys and review scope verbatim. Implement:

```python
def review_prompt(stage: str, product: dict, channel: str, title: str = "", copy: str = "") -> RenderedPrompt:
    name = {"COPY": "review.copy", "VISUAL": "review.visual", "BUNDLE": "review.bundle"}[stage]
    return PROMPT_REGISTRY.render(name, {
        "CHANNEL": channel,
        "PRODUCT_JSON": json.dumps(product, ensure_ascii=False),
        "TITLE": title,
        "COPY": copy,
    })
```

`PromptRegistry.render` must ignore extra context keys so VISUAL can share this call without declaring TITLE and COPY.

- [ ] **Step 5: Add call methods while preserving compatibility methods**

Use this pattern for every public operation:

```python
def generate_copy(self, prompt, product, channel, revision):
    return self.generate_copy_call(prompt, product, channel, revision).value


def generate_copy_call(self, prompt, product, channel, revision):
    payload = self._text_call(prompt, model=self.copy_model)
    try:
        parsed = _normalize_generated_copy(_parse_json_text(payload.raw_text), self.copy_model)
    except Exception as error:
        raise ProviderCallError(str(error), raw_response=payload.raw_text, error_type="PARSE_ERROR") from error
    return ProviderCall(parsed, payload.raw_text, self.copy_model, parsed=parsed, metadata=payload.metadata)
```

For image calls, `raw_response` must be sanitized JSON metadata and `parsed` must be the same JSON-safe metadata object. Neither may contain Base64 nor Qwen temporary URLs. `value` remains image bytes so existing callers and smoke tests keep working. For text calls, `parsed` is the normalized model result and `value` remains the legacy return value.

Update `OpenAIProvider` and `QwenProvider` constructors with optional keyword-only `copy_model`, `copy_review_model`, `visual_review_model` and `bundle_review_model` arguments whose defaults preserve their current positional constructor behavior. `create_provider(settings)` passes the stage-specific Settings values explicitly. The public positional arguments used by existing smoke tests remain valid.

- [ ] **Step 6: Verify Qwen uses stage-specific models and sanitized image metadata**

Extend the existing `httpx.MockTransport` test to assert COPY uses `copy_model`, VISUAL uses `visual_review_model`, BUNDLE uses `bundle_review_model`, and `ProviderCall.raw_response` contains no `assets.test` URL or Base64 payload.

- [ ] **Step 7: Run Provider and prompt tests**

Run: `.venv/bin/pytest -q cloud-marketing-workbench/tests/test_provider_calls.py cloud-marketing-workbench/tests/test_qwen_provider.py cloud-marketing-workbench/tests/test_prompts_rendering_chat.py`

Expected: PASS with legacy `generate_copy`, `generate_background` and review return types unchanged.

- [ ] **Step 8: Commit Provider call boundaries**

```bash
git add cloud-marketing-workbench/backend/provider_calls.py cloud-marketing-workbench/backend/providers.py cloud-marketing-workbench/backend/prompts.py cloud-marketing-workbench/prompts cloud-marketing-workbench/tests/test_provider_calls.py cloud-marketing-workbench/tests/test_qwen_provider.py
git commit -m "feat: externalize review prompts"
```

---

### Task 4: Persist prompt executions and audit failed calls

**Files:**
- Modify: `cloud-marketing-workbench/backend/database.py`
- Create: `cloud-marketing-workbench/backend/audit.py`
- Modify: `cloud-marketing-workbench/backend/service.py`
- Create: `cloud-marketing-workbench/tests/test_prompt_audit.py`

**Interfaces:**
- Produces: `PromptAuditRepository.start(...) -> str`.
- Produces: `PromptAuditRepository.succeed(execution_id, call)`.
- Produces: `PromptAuditRepository.fail(execution_id, error)`.
- Produces: `PromptAuditRepository.link_version(job_id, version_id)` and `link_review(execution_id, review_report_id)`.
- `CampaignService` executes every generation/review Provider call through `_audited_call`.

- [ ] **Step 1: Write failing schema and repository tests**

```python
def test_prompt_execution_lifecycle(app_services):
    settings, database, provider, service = app_services
    repository = PromptAuditRepository(database)
    execution_id = repository.start(
        job_id="job-1", campaign_id="cmp-1", stage="COPY_REVIEW", attempt=1,
        prompt=RenderedPrompt("review.copy", "COPY_REVIEW", "1.0.0", "rendered"),
        provider="mock", model="mock-text",
    )
    repository.succeed(execution_id, ProviderCall({"score": 90}, '{"score":90}', "mock-text"))
    row = database.one("SELECT * FROM prompt_executions WHERE id=?", (execution_id,))
    assert row["status"] == "SUCCEEDED"
    assert json.loads(row["parsed_response_json"])["score"] == 90


def test_provider_failure_is_audited_before_job_fails(app_services):
    settings, database, provider, service = app_services
    provider.generate_copy_call = Mock(side_effect=ProviderCallError("boom", raw_response="bad", error_type="PARSE_ERROR"))
    campaign, _ = service.ensure_campaign("baizhi-01")
    with pytest.raises(ProviderCallError):
        service.generate_channel(campaign["id"], "general", "REGENERATE_BUNDLE", {"base_version_id": None}, "job-1")
    row = database.one("SELECT * FROM prompt_executions ORDER BY started_at DESC LIMIT 1")
    assert row["status"] == "FAILED"
    assert row["raw_response"] == "bad"
    assert row["error_type"] == "PARSE_ERROR"
```

- [ ] **Step 2: Run audit tests and verify failure**

Run: `.venv/bin/pytest -q cloud-marketing-workbench/tests/test_prompt_audit.py`

Expected: FAIL because the table and repository do not exist.

- [ ] **Step 3: Add the `prompt_executions` table and indexes**

```sql
CREATE TABLE IF NOT EXISTS prompt_executions (
  id TEXT PRIMARY KEY,
  job_id TEXT,
  campaign_id TEXT,
  version_id TEXT,
  review_report_id TEXT,
  stage TEXT NOT NULL,
  attempt INTEGER NOT NULL,
  template_name TEXT NOT NULL,
  template_version TEXT NOT NULL,
  rendered_prompt TEXT NOT NULL,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('STARTED','SUCCEEDED','FAILED')),
  raw_response TEXT,
  parsed_response_json TEXT,
  error_type TEXT,
  error_message TEXT,
  started_at TEXT NOT NULL,
  finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_prompt_executions_job ON prompt_executions(job_id, started_at);
CREATE INDEX IF NOT EXISTS idx_prompt_executions_campaign ON prompt_executions(campaign_id, started_at);
CREATE INDEX IF NOT EXISTS idx_prompt_executions_version ON prompt_executions(version_id);
```

- [ ] **Step 4: Implement repository lifecycle methods**

`start` inserts before the callback. `succeed` JSON-serializes `call.parsed` when present and otherwise serializes `call.value`; image call methods are required to populate `parsed` with JSON-safe metadata. `fail` records `ProviderCallError.raw_response` and `error_type`, defaulting other exceptions to their class name without a traceback or credentials.

- [ ] **Step 5: Add one audited-call helper to CampaignService**

```python
def _audited_call(self, *, job_id, campaign_id, stage, attempt, prompt, model, callback):
    execution_id = self.audit.start(
        job_id=job_id, campaign_id=campaign_id, stage=stage, attempt=attempt,
        prompt=prompt, provider=self.settings.provider, model=model,
    )
    try:
        call = callback()
    except Exception as error:
        self.audit.fail(execution_id, error)
        raise
    self.audit.succeed(execution_id, call)
    return call.value, execution_id
```

Use it for COPY_GENERATION, IMAGE_GENERATION, COPY_REVIEW, VISUAL_REVIEW and BUNDLE_REVIEW. After `_record_review`, call `link_review`; after `_insert_version`, link all task executions to the new version.

- [ ] **Step 6: Run audit, worker and database tests**

Run: `.venv/bin/pytest -q cloud-marketing-workbench/tests/test_prompt_audit.py cloud-marketing-workbench/tests/test_worker.py cloud-marketing-workbench/tests/test_database_and_versions.py`

Expected: PASS; failed reviews create no draft and failed calls remain queryable.

- [ ] **Step 7: Commit audit persistence**

```bash
git add cloud-marketing-workbench/backend/database.py cloud-marketing-workbench/backend/audit.py cloud-marketing-workbench/backend/service.py cloud-marketing-workbench/tests/test_prompt_audit.py
git commit -m "feat: audit prompt executions"
```

---

### Task 5: Apply configurable thresholds and retry limits without behavior regressions

**Files:**
- Modify: `cloud-marketing-workbench/backend/service.py`
- Modify: `cloud-marketing-workbench/tests/test_prompts_rendering_chat.py`
- Modify: `cloud-marketing-workbench/tests/test_database_and_versions.py`
- Modify: `cloud-marketing-workbench/tests/test_worker.py`

**Interfaces:**
- Consumes Settings policy fields from Task 2.
- Preserves all public `CampaignService` method signatures and job result shapes.

- [ ] **Step 1: Write failing boundary and retry tests**

```python
def test_copy_threshold_is_configurable(app_services):
    settings, database, provider, service = app_services
    object.__setattr__(settings, "copy_review_threshold", 95)
    provider.review_copy_call = Mock(return_value=ProviderCall({
        "score": 94, "blocking_issues": [], "suggestions": [], "issue_source": "copy"
    }, '{"score":94}', "mock-text"))
    campaign, _ = service.ensure_campaign("baizhi-01")
    with pytest.raises(RuntimeError, match="审核未通过"):
        service.generate_channel(campaign["id"], "general", "REGENERATE_BUNDLE", {"base_version_id": None})


def test_max_review_attempts_controls_provider_calls(app_services):
    settings, database, provider, service = app_services
    object.__setattr__(settings, "max_review_attempts", 2)
    provider.review_visual_call = Mock(return_value=ProviderCall({
        "commercial_score": 10, "relevance_score": 10,
        "blocking_issues": ["bad"], "notes": "bad"
    }, '{"commercial_score":10}', "mock-vision"))
    campaign, _ = service.ensure_campaign("baizhi-01")
    with pytest.raises(RuntimeError):
        service.generate_channel(campaign["id"], "general", "REGENERATE_BUNDLE", {"base_version_id": None})
    assert provider.review_visual_call.call_count == 2
```

- [ ] **Step 2: Verify the new policy tests fail**

Run: `.venv/bin/pytest -q cloud-marketing-workbench/tests/test_prompts_rendering_chat.py -k 'threshold or max_review'`

Expected: FAIL because service still uses `80`, `85` and `range(3)` literals.

- [ ] **Step 3: Replace policy literals with Settings fields**

Use:

```python
for attempt in range(self.settings.max_review_attempts):
    ...
copy_passed = not copy_review["blocking_issues"] and copy_review["score"] >= self.settings.copy_review_threshold
visual_passed = (
    not visual_review["blocking_issues"]
    and visual_review["commercial_score"] >= self.settings.visual_commercial_threshold
    and visual_review["relevance_score"] >= self.settings.visual_relevance_threshold
)
bundle_passed = not bundle_review["blocking_issues"] and bundle_review["score"] >= self.settings.bundle_review_threshold
```

Update `_record_review` so its status uses the stage-specific threshold supplied by the caller rather than a hard-coded `80`.

- [ ] **Step 4: Run policy and compatibility tests**

Run: `.venv/bin/pytest -q cloud-marketing-workbench/tests/test_prompts_rendering_chat.py cloud-marketing-workbench/tests/test_database_and_versions.py cloud-marketing-workbench/tests/test_worker.py`

Expected: PASS, including skip-review, image-only preservation and no-draft-on-failure assertions.

- [ ] **Step 5: Run all backend regressions**

Run: `.venv/bin/pytest -q cloud-marketing-workbench/tests`

Expected: all non-smoke tests PASS and the same paid smoke tests are skipped.

- [ ] **Step 6: Commit configurable orchestration**

```bash
git add cloud-marketing-workbench/backend/service.py cloud-marketing-workbench/tests/test_prompts_rendering_chat.py cloud-marketing-workbench/tests/test_database_and_versions.py cloud-marketing-workbench/tests/test_worker.py
git commit -m "feat: apply configurable review policy"
```

---

### Task 6: Expose the read-only task audit API and safe internal page

**Files:**
- Modify: `cloud-marketing-workbench/backend/audit.py`
- Modify: `cloud-marketing-workbench/backend/api.py`
- Create: `cloud-marketing-workbench/prompt-audit.html`
- Create: `cloud-marketing-workbench/prompt-audit.js`
- Modify: `cloud-marketing-workbench/tests/test_prompt_audit.py`
- Modify: `cloud-marketing-workbench/tests/test_api_integration.py`

**Interfaces:**
- Produces: `PromptAuditRepository.executions_for_job(job_id: str) -> list[dict]`.
- Produces: `CampaignService.audit_view(job_id: str) -> dict`.
- Produces: `GET /api/internal/jobs/{job_id}/audit`.
- Produces: `/prompt-audit.html?job={job_id}`.

- [ ] **Step 1: Write failing API tests**

```python
def test_task_audit_api_and_page(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUD_MARKETING_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CLOUD_MARKETING_PROVIDER", "mock")
    api_module = importlib.import_module("backend.api")
    with TestClient(api_module.app) as client:
        created = client.post("/api/products/baizhi-01/campaigns").json()
        assert wait_for_job(client, created["job_id"])["status"] == "SUCCEEDED"
        response = client.get(f"/api/internal/jobs/{created['job_id']}/audit")
        assert response.status_code == 200
        payload = response.json()
        assert payload["job"]["id"] == created["job_id"]
        assert [item["stage"] for item in payload["executions"]]
        assert all("rendered_prompt" in item for item in payload["executions"])
        assert client.get("/api/internal/jobs/job_missing/audit").status_code == 404
        assert client.get("/prompt-audit.html").status_code == 200
        assert client.get("/prompt-audit.js").status_code == 200
```

- [ ] **Step 2: Run API tests and verify failure**

Run: `.venv/bin/pytest -q cloud-marketing-workbench/tests/test_prompt_audit.py cloud-marketing-workbench/tests/test_api_integration.py`

Expected: FAIL with `404` for the audit API and missing static files.

- [ ] **Step 3: Implement repository serialization and API route**

```python
@app.get("/api/internal/jobs/{job_id}/audit")
def job_audit(job_id: str):
    return api_call(lambda: service.audit_view(job_id))
```

`CampaignService.audit_view` reuses `serialize_job`, so missing tasks continue to raise the existing `NotFoundError` handled by `api_call`. It combines the job with `PromptAuditRepository.executions_for_job`, which parses `parsed_response_json`, review blocking issues and suggestions and orders executions by `started_at`, then `attempt`.

- [ ] **Step 4: Build a minimal safe audit page**

The JavaScript must create DOM nodes and assign untrusted values only with `textContent`:

```javascript
function text(tag, value, className = '') {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = value == null ? '' : String(value);
  return node;
}

function detail(label, value) {
  const root = document.createElement('details');
  root.append(text('summary', label), text('pre', value));
  return root;
}
```

Read `job` with `URLSearchParams`, fetch only `/api/internal/jobs/${encodeURIComponent(job)}/audit`, show a clear missing-ID or request failure message, and never use `innerHTML`.

- [ ] **Step 5: Add a static safety assertion**

```python
source = (PROJECT_ROOT / "prompt-audit.js").read_text(encoding="utf-8")
assert ".innerHTML" not in source
assert "textContent" in source
```

- [ ] **Step 6: Run API, static and full regression tests**

Run: `.venv/bin/pytest -q cloud-marketing-workbench/tests/test_prompt_audit.py cloud-marketing-workbench/tests/test_api_integration.py cloud-marketing-workbench/tests`

Expected: all non-smoke tests PASS.

- [ ] **Step 7: Commit the audit viewer**

```bash
git add cloud-marketing-workbench/backend/audit.py cloud-marketing-workbench/backend/api.py cloud-marketing-workbench/prompt-audit.html cloud-marketing-workbench/prompt-audit.js cloud-marketing-workbench/tests/test_prompt_audit.py cloud-marketing-workbench/tests/test_api_integration.py
git commit -m "feat: add prompt audit viewer"
```

---

### Task 7: Update documentation and perform final regression verification

**Files:**
- Modify: `cloud-marketing-workbench/README.md`
- Modify: `cloud-marketing-workbench/.env.example`
- Modify: `TODOLIST.md`
- Test: all `cloud-marketing-workbench/tests/*.py`

**Interfaces:**
- Documents template maintenance, version bump rules, configuration variables and audit URL.
- Marks only completed bullets in TODOLIST module 3; no other module status changes.

- [ ] **Step 1: Update README with exact operator workflow**

Document:

```text
1. Edit the Markdown template under cloud-marketing-workbench/prompts/.
2. Update the matching version in prompts/manifest.json when behavior changes.
3. Run pytest -q tests/test_prompt_registry.py before starting the service.
4. Inspect a task at /prompt-audit.html?job=<job_id>.
```

List every new environment variable, default, valid range and fallback model.

- [ ] **Step 2: Update TODOLIST accurately**

Remove module 3 from the remaining-work list only if every Issue #1 acceptance criterion is implemented and verified. If any criterion remains, keep the module and mark only exact residual bullets; do not claim completion based on passing tests alone.

- [ ] **Step 3: Run formatting and syntax checks**

Run: `python3 -m compileall -q cloud-marketing-workbench/backend cloud-marketing-workbench/tests`

Expected: exit code `0`.

Run: `for file in cloud-marketing-workbench/*.js; do node --check "$file"; done`

Expected: exit code `0` for every JavaScript file.

- [ ] **Step 4: Run the complete offline test suite twice**

Run: `.venv/bin/pytest -q cloud-marketing-workbench/tests`

Expected: all regular tests PASS; only explicitly gated OpenAI and Qwen smoke tests are skipped.

Run the same command a second time to catch order-dependent SQLite, global Registry or Provider state leakage.

Expected: identical PASS/skip counts.

- [ ] **Step 5: Confirm main checkout was untouched**

Run in `/Users/lixin/PanPan files/工作内容/github仓库/agent 实战/work4group`:

```bash
git branch --show-current
git status --short
```

Expected: branch `main` and no status output.

- [ ] **Step 6: Review the complete feature diff**

Run: `git diff --check main...HEAD`

Expected: no whitespace errors.

Run: `git diff --stat main...HEAD`

Expected: changes are limited to the approved prompt/review management scope.

- [ ] **Step 7: Commit documentation**

```bash
git add cloud-marketing-workbench/README.md cloud-marketing-workbench/.env.example TODOLIST.md
git commit -m "docs: document prompt review management"
```

## Final Completion Gate

Do not report completion until all conditions are true:

- [ ] Issue #1 acceptance criteria are each mapped to implemented code or tests.
- [ ] All new unit tests pass.
- [ ] The complete offline regression suite passes twice with identical results.
- [ ] Python and JavaScript syntax checks pass.
- [ ] `git diff --check main...HEAD` reports no errors.
- [ ] The main checkout remains on `main` with a clean status.
- [ ] No API key, authorization header, Base64 image or temporary image URL appears in audit fixtures or persisted test rows.
- [ ] Existing content generation, review skipping, versioning, saving, exporting and chatbot adjustment behavior remains covered and passing.
