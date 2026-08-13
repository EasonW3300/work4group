# Local Image Generation and Quality Control Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a private Python image Worker that turns approved image briefs into reproducible local images, validates Chinese text and technical semantics, retries safely, strips metadata, and attaches passing assets and quality reports to campaign packages.

**Architecture:** Run Diffusers and the selected Qwen Image checkpoint inside an isolated FastAPI GPU service. Keep model inference, OCR, vision evaluation, fact checks, retry policy, and artifact sanitation behind independent protocols so they can be tested with fakes and later replaced by stable-diffusion.cpp or different local models.

**Tech Stack:** Python 3.12+, uv, FastAPI, Pydantic 2, Diffusers, PyTorch, Transformers, Accelerate, Pillow, RapidOCR/ONNX Runtime, pytest, Ruff, mypy, internal OpenAI-compatible vision endpoint.

## Global Constraints

- All model weights must be present locally; inference must use `local_files_only=True`.
- The Worker must not make outbound model-download or telemetry requests.
- Initial backend is Diffusers with a locally approved Qwen Image checkpoint.
- Model-weight licensing must be reviewed and recorded separately from library licensing.
- Function posters use 3:4 at 1200×1600; technical introductions use 16:9 at 1600×900.
- Each generation round produces three or four candidates.
- Product name and every required label must match OCR at 100% after normalization.
- Unknown OCR text, watermarks, third-party logos, unsupported numbers, and unapproved technical labels are failures.
- Technical images are concept illustrations, not authoritative architecture diagrams.
- Retry at most three rounds; never bypass quality rules to force success.
- Failed quality control must block downstream publication.
- Persist model identifier, model-license record, prompt version, parameters, seed, candidate score, and quality decision.
- Strip EXIF and PNG text metadata before any artifact becomes publishable.

## Delivery Order

This is plan 2 of 3. It consumes the contracts and publication-package drafts from `2026-08-10-content-prompt-generation-plan.md`. Complete it before `2026-08-10-four-platform-publishing-plan.md`.

## File Structure

```text
services/image-worker/
├── pyproject.toml                 Python tooling and locked dependencies
├── model-licenses.yaml            approved model identifiers and license evidence
├── src/image_worker/
│   ├── config.py                  validated private service configuration
│   ├── domain.py                  Pydantic request/response contracts
│   ├── runtime/                   inference protocol and Diffusers adapter
│   ├── quality/                   OCR, vision, fact, and aggregate policies
│   ├── orchestration/             candidate rounds and retry state machine
│   ├── artifacts/                 atomic storage and metadata stripping
│   └── api.py                     FastAPI composition root
└── tests/                          unit and integration tests using fakes
packages/contracts/                matching TypeScript image API schemas
apps/orchestrator/                 private image-worker client and campaign integration
```

The runtime does not decide whether content is true. Quality adapters report observations; `QualityPolicy` makes the final deterministic decision.

---

### Task 1: Scaffold the Worker and cross-language image contracts

**Files:**
- Create: `services/image-worker/pyproject.toml`
- Create: `services/image-worker/src/image_worker/__init__.py`
- Create: `services/image-worker/src/image_worker/domain.py`
- Create: `services/image-worker/src/image_worker/config.py`
- Create: `services/image-worker/tests/test_domain.py`
- Modify: `packages/contracts/src/campaign.ts`
- Modify: `packages/contracts/src/index.ts`
- Test: `packages/contracts/test/image-generation.test.ts`

**Interfaces:**
- Consumes: `ImageBrief`, `CompiledPrompt`, and campaign identifiers from plan 1.
- Produces: `ImageGenerationRequest`, `ImageGenerationResponse`, `CandidateResult`, and `QualityReport` in both Pydantic and Zod.

- [ ] **Step 1: Write failing Python domain tests**

```py
from pydantic import ValidationError
import pytest
from image_worker.domain import ImageGenerationRequest


def test_rejects_wrong_dimensions_for_technical_image():
    with pytest.raises(ValidationError):
        ImageGenerationRequest.model_validate({
            "campaign_id": "cmp-1",
            "image_type": "technical_introduction",
            "width": 1200,
            "height": 1600,
            "positive_prompt": "technical concept illustration",
            "negative_prompt": "garbled text",
            "required_text": ["企业知识助手"],
            "approved_labels": ["模型网关"],
            "approved_relation_keys": ["gateway->retrieval"],
            "prompt_version": "image-prompt-v1",
            "base_seed": 42
        })
```

- [ ] **Step 2: Write the matching failing TypeScript contract test**

```ts
expect(() => ImageGenerationRequestSchema.parse({
  campaignId: 'cmp-1',
  imageType: 'function_poster',
  width: 1600,
  height: 900
})).toThrow()
```

- [ ] **Step 3: Run both tests and confirm failure**

Run:

```bash
uv run --project services/image-worker pytest services/image-worker/tests/test_domain.py -q
pnpm vitest packages/contracts/test/image-generation.test.ts --run
```

Expected: FAIL because the schemas do not exist.

- [ ] **Step 4: Implement exact request/response models**

Python request:

```py
class ImageGenerationRequest(BaseModel):
    campaign_id: str
    image_type: Literal["function_poster", "technical_introduction"]
    width: int
    height: int
    positive_prompt: str
    negative_prompt: str
    required_text: list[str]
    approved_labels: list[str]
    approved_relation_keys: list[str]
    brand_palette: list[str]
    prompt_version: str
    base_seed: int = Field(ge=0)
    candidates_per_round: int = Field(default=4, ge=3, le=4)
    max_rounds: int = Field(default=3, ge=1, le=3)
```

Use a model validator to require 1200×1600 for `function_poster` and 1600×900 for `technical_introduction`. Define matching snake-to-camel serialization aliases or make the TypeScript client send snake_case consistently; choose snake_case for the HTTP wire format.

- [ ] **Step 5: Configure tooling and service settings**

`pyproject.toml` must define Python `>=3.12`, runtime dependencies, `pytest`, `pytest-asyncio`, `httpx`, `ruff`, and `mypy`. `Settings` must require local model path, artifact root, model ID, vision endpoint, and internal vision token. Do not default a model path or token.

- [ ] **Step 6: Run schema and type checks**

Run:

```bash
uv sync --project services/image-worker
uv run --project services/image-worker pytest services/image-worker/tests/test_domain.py -q
uv run --project services/image-worker mypy services/image-worker/src
pnpm vitest packages/contracts/test/image-generation.test.ts --run
```

Expected: PASS.

- [ ] **Step 7: Commit Worker contracts**

```bash
git add services/image-worker packages/contracts
git commit -m "feat: add image worker contracts"
```

---

### Task 2: Enforce model-license approval before loading weights

**Files:**
- Create: `services/image-worker/model-licenses.yaml`
- Create: `services/image-worker/src/image_worker/runtime/license_registry.py`
- Create: `services/image-worker/tests/fixtures/model-licenses.yaml`
- Create: `services/image-worker/tests/fixtures/empty-model.bin`
- Test: `services/image-worker/tests/runtime/test_license_registry.py`
- Modify: `services/image-worker/src/image_worker/config.py`

**Interfaces:**
- Produces: `ModelLicenseRegistry.require_approved(model_id, model_path) -> ApprovedModelRecord`.
- Consumes: local YAML records maintained by legal/engineering review.

- [ ] **Step 1: Write a failing rejection test**

```py
def test_unapproved_model_cannot_start(tmp_path):
    registry = ModelLicenseRegistry.from_yaml(FIXTURES / "model-licenses.yaml")
    with pytest.raises(UnapprovedModelError):
        registry.require_approved("unreviewed/model", tmp_path)
```

- [ ] **Step 2: Run and confirm failure**

Run: `uv run --project services/image-worker pytest services/image-worker/tests/runtime/test_license_registry.py -q`

Expected: FAIL.

- [ ] **Step 3: Define the license record format**

The production registry starts closed:

```yaml
models: []
```

The test fixture demonstrates the complete record using an empty synthetic model file whose SHA-256 is known:

```yaml
models:
  - model_id: test-only-empty-model
    local_path_env: TEST_IMAGE_MODEL_PATH
    upstream_repository: local/test-fixture
    license_spdx: LicenseRef-Test-Only
    license_reviewed_at: "2026-08-10"
    license_reviewed_by: automated-test-fixture
    commercial_use_approved: true
    artifact_hash_sha256: e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855
```

Production startup must remain blocked until the organization adds a separately reviewed record with the real model repository, reviewer, SPDX conclusion, commercial approval, and artifact hash. The implementation must never infer approval from the test record.

- [ ] **Step 4: Implement registry checks**

Require exact model ID, resolved local path, commercial approval, SHA-256 match, reviewer, review date, and SPDX value. A missing or mismatched value raises `UnapprovedModelError` before model loading.

- [ ] **Step 5: Run tests**

Run: `uv run --project services/image-worker pytest services/image-worker/tests/runtime/test_license_registry.py -q`

Expected: PASS for synthetic approved records and rejection of all incomplete records.

- [ ] **Step 6: Commit the license gate**

```bash
git add services/image-worker/model-licenses.yaml services/image-worker/src/image_worker/runtime services/image-worker/tests/runtime
git commit -m "feat: require approved image model licenses"
```

---

### Task 3: Implement the replaceable image runtime and Diffusers adapter

**Files:**
- Create: `services/image-worker/src/image_worker/runtime/base.py`
- Create: `services/image-worker/src/image_worker/runtime/diffusers_runtime.py`
- Create: `services/image-worker/src/image_worker/runtime/fake_runtime.py`
- Test: `services/image-worker/tests/runtime/test_diffusers_runtime.py`

**Interfaces:**
- Produces: `ImageRuntime.generate(spec: RuntimeGenerationSpec) -> list[GeneratedCandidate]`; `DiffusersRuntime`.
- Consumes: approved local model record and generation request.

- [ ] **Step 1: Write a failing protocol test with a fake pipeline**

```py
@pytest.mark.asyncio
async def test_uses_local_weights_and_explicit_seeds(tmp_path):
    pipeline = FakePipeline()
    runtime = DiffusersRuntime(pipeline=pipeline, device="cuda")
    candidates = await runtime.generate(runtime_spec(base_seed=100, count=3, output_dir=tmp_path))

    assert [item.seed for item in candidates] == [100, 101, 102]
    assert pipeline.calls[0]["width"] == 1200
    assert pipeline.calls[0]["height"] == 1600
```

- [ ] **Step 2: Run and verify failure**

Run: `uv run --project services/image-worker pytest services/image-worker/tests/runtime/test_diffusers_runtime.py -q`

Expected: FAIL.

- [ ] **Step 3: Define the runtime protocol**

```py
class ImageRuntime(Protocol):
    async def generate(self, spec: RuntimeGenerationSpec) -> list[GeneratedCandidate]: ...
```

`RuntimeGenerationSpec` contains positive/negative prompt, dimensions, base seed, candidate count, inference steps, guidance scale, and output directory. `GeneratedCandidate` contains only path, seed, model ID, dimensions, and generation duration.

- [ ] **Step 4: Implement Diffusers loading and inference**

Load only after license approval:

```py
pipeline = DiffusionPipeline.from_pretrained(
    model_path,
    torch_dtype=torch.bfloat16,
    local_files_only=True,
)
pipeline.to(device)
```

For each candidate, use an explicit `torch.Generator(device=device).manual_seed(seed)`. Call the pipeline with prompt, negative prompt, dimensions, configured inference steps, guidance scale, and generator. Write images into a per-request temporary directory. Convert CUDA OOM, model-load, and timeout conditions into typed runtime errors.

- [ ] **Step 5: Prevent accidental network access**

At process startup set offline mode for Hugging Face libraries and fail if the configured model path is not a local directory. Add a test that passes a repository-like string and expects `LocalModelRequiredError`.

- [ ] **Step 6: Run runtime tests**

Run: `uv run --project services/image-worker pytest services/image-worker/tests/runtime -q`

Expected: PASS without loading real weights.

- [ ] **Step 7: Commit the image runtime**

```bash
git add services/image-worker/src/image_worker/runtime services/image-worker/tests/runtime
git commit -m "feat: add local diffusers image runtime"
```

---

### Task 4: Implement Chinese OCR normalization and exact-label checks

**Files:**
- Create: `services/image-worker/src/image_worker/quality/ocr.py`
- Create: `services/image-worker/src/image_worker/quality/text_normalization.py`
- Test: `services/image-worker/tests/quality/test_ocr.py`

**Interfaces:**
- Produces: `OcrEngine.read(path) -> list[OcrToken]`; `evaluate_required_text(tokens, required, approved) -> TextQualityResult`.
- Consumes: candidate image path and approved label lists.

- [ ] **Step 1: Write failing normalization and policy tests**

```py
def test_requires_all_core_labels_and_rejects_unknown_text():
    tokens = [OcrToken(text="企业 知识助手", confidence=0.98), OcrToken(text="模型网关", confidence=0.96), OcrToken(text="乱码X7", confidence=0.91)]
    result = evaluate_required_text(
        tokens=tokens,
        required=["企业知识助手"],
        approved=["企业知识助手", "模型网关"]
    )
    assert result.required_match_rate == 1.0
    assert result.unknown_text == ["乱码X7"]
    assert result.passed is False
```

- [ ] **Step 2: Run and confirm failure**

Run: `uv run --project services/image-worker pytest services/image-worker/tests/quality/test_ocr.py -q`

Expected: FAIL.

- [ ] **Step 3: Implement OCR adapter and normalization**

Use `RapidOCR` behind `OcrEngine`; do not expose library-specific tuples to domain code. Normalize Unicode with NFKC, remove whitespace around Chinese text, normalize full-width punctuation, and preserve letters/numbers because invented numbers are significant.

Ignore OCR tokens below a configurable confidence floor only when they are not close matches to required text. A low-confidence near-match to required text must fail rather than disappear.

- [ ] **Step 4: Implement exact acceptance rules**

Pass only when:

- normalized required-label match rate equals `1.0`;
- every high-confidence recognized token is approved or punctuation-only;
- there are no near-match required labels;
- no unapproved numeric token appears.

- [ ] **Step 5: Run OCR tests**

Run: `uv run --project services/image-worker pytest services/image-worker/tests/quality/test_ocr.py -q`

Expected: PASS.

- [ ] **Step 6: Commit OCR quality checks**

```bash
git add services/image-worker/src/image_worker/quality services/image-worker/tests/quality/test_ocr.py
git commit -m "feat: validate generated Chinese image text"
```

---

### Task 5: Add local vision evaluation with structured results

**Files:**
- Create: `services/image-worker/src/image_worker/quality/vision.py`
- Create: `services/image-worker/src/image_worker/quality/vision_client.py`
- Test: `services/image-worker/tests/quality/test_vision.py`

**Interfaces:**
- Produces: `VisionEvaluator.evaluate(image, brief) -> VisionQualityResult`.
- Consumes: internal OpenAI-compatible vision endpoint and a sanitized image copy.

- [ ] **Step 1: Write a failing structured-result test**

```py
@pytest.mark.asyncio
async def test_rejects_wrong_technical_relation():
    evaluator = VisionEvaluator(client=FakeVisionClient({
        "main_subject_clear": True,
        "text_legible": True,
        "cropped_elements": False,
        "watermark_detected": False,
        "third_party_logo_detected": False,
        "observed_relation_keys": ["retrieval->gateway"],
        "unsupported_numbers": []
    }))
    result = await evaluator.evaluate(Path("candidate.png"), technical_brief())
    assert result.passed is False
    assert "RELATION_MISMATCH" in result.failure_codes
```

- [ ] **Step 2: Run and confirm failure**

Run: `uv run --project services/image-worker pytest services/image-worker/tests/quality/test_vision.py -q`

Expected: FAIL.

- [ ] **Step 3: Define the structured vision schema**

```py
class VisionObservation(BaseModel):
    main_subject_clear: bool
    text_legible: bool
    cropped_elements: bool
    visible_overlap: bool
    watermark_detected: bool
    third_party_logo_detected: bool
    fake_ui_detected: bool
    observed_module_labels: list[str]
    observed_relation_keys: list[str]
    unsupported_numbers: list[str]
    notes: list[str]
```

The model reports observations; deterministic code compares them with the brief.

- [ ] **Step 4: Implement the private vision client**

Send a base64 data URI to the internal endpoint, request JSON, validate through Pydantic, and perform one schema-repair attempt. Apply a timeout and redact image/prompt bodies from logs. Never configure a public default endpoint.

- [ ] **Step 5: Implement deterministic vision policy**

Fail on unclear subject, illegible text, crop, overlap, watermark, third-party logo, fake UI, unsupported number, unknown module, or relation mismatch. For function posters, relation keys are ignored. For technical images, observed relation keys must be a subset of approved relation keys and must include every relation marked required by the brief.

- [ ] **Step 6: Run vision tests**

Run: `uv run --project services/image-worker pytest services/image-worker/tests/quality/test_vision.py -q`

Expected: PASS.

- [ ] **Step 7: Commit vision evaluation**

```bash
git add services/image-worker/src/image_worker/quality/vision.py services/image-worker/src/image_worker/quality/vision_client.py services/image-worker/tests/quality/test_vision.py
git commit -m "feat: add private vision quality evaluation"
```

---

### Task 6: Aggregate quality results with a non-bypassable policy

**Files:**
- Create: `services/image-worker/src/image_worker/quality/policy.py`
- Create: `services/image-worker/src/image_worker/quality/scoring.py`
- Test: `services/image-worker/tests/quality/test_policy.py`

**Interfaces:**
- Consumes: OCR and vision results.
- Produces: `QualityPolicy.evaluate(...) -> CandidateQualityReport` and ranked passing candidates.

- [ ] **Step 1: Write a failing hard-gate test**

```py
def test_high_aesthetic_score_cannot_override_text_failure():
    report = QualityPolicy().evaluate(
        ocr=ocr_result(required_match_rate=0.8, passed=False),
        vision=vision_result(passed=True),
        aesthetic_score=0.99
    )
    assert report.passed is False
    assert report.failure_codes == ["REQUIRED_TEXT_MISMATCH"]
```

- [ ] **Step 2: Run and confirm failure**

Run: `uv run --project services/image-worker pytest services/image-worker/tests/quality/test_policy.py -q`

Expected: FAIL.

- [ ] **Step 3: Implement hard gates and ranking**

Hard failures always reject a candidate. Aesthetic score is used only to rank candidates that passed every hard gate. Store all observations and codes in the report; never store hidden chain-of-thought or unrestricted model prose.

- [ ] **Step 4: Run policy tests**

Run: `uv run --project services/image-worker pytest services/image-worker/tests/quality/test_policy.py -q`

Expected: PASS.

- [ ] **Step 5: Commit quality aggregation**

```bash
git add services/image-worker/src/image_worker/quality/policy.py services/image-worker/src/image_worker/quality/scoring.py services/image-worker/tests/quality/test_policy.py
git commit -m "feat: enforce image quality hard gates"
```

---

### Task 7: Implement candidate rounds and the three-step retry policy

**Files:**
- Create: `services/image-worker/src/image_worker/orchestration/prompt_simplifier.py`
- Create: `services/image-worker/src/image_worker/orchestration/generate_and_validate.py`
- Test: `services/image-worker/tests/orchestration/test_generate_and_validate.py`

**Interfaces:**
- Consumes: `ImageRuntime`, `OcrEngine`, `VisionEvaluator`, `QualityPolicy`.
- Produces: `GenerateAndValidate.execute(request) -> ImageGenerationResponse`.

- [ ] **Step 1: Write failing retry tests**

```py
@pytest.mark.asyncio
async def test_stops_after_three_failed_rounds_and_requires_human_review():
    service = build_service(runtime=always_generates_bad_candidates())
    result = await service.execute(request(max_rounds=3, candidates_per_round=3))
    assert result.status == "requires_human_review"
    assert len(result.rounds) == 3
    assert result.selected_candidate is None
```

Also test that the service stops immediately after a round yields passing candidates and chooses the highest-ranked passing candidate.

- [ ] **Step 2: Run and confirm failure**

Run: `uv run --project services/image-worker pytest services/image-worker/tests/orchestration/test_generate_and_validate.py -q`

Expected: FAIL.

- [ ] **Step 3: Implement deterministic prompt simplification**

Round policies:

1. Round 1 uses the original prompt and labels.
2. Round 2 removes optional labels and secondary visual elements; it keeps product name and all required labels.
3. Round 3 replaces long labels only with aliases already present in `approved_labels`, chooses `simple-layers` or `left-to-right`, and removes optional relations.

Never change product facts, required labels, required relations, brand palette, or negative safety terms.

- [ ] **Step 4: Implement generation orchestration**

Use non-overlapping seed ranges: `base_seed + (round_index * 100) + candidate_index`. Store each round’s input prompt version, actual prompt hash, seeds, runtime result, quality report, and status.

- [ ] **Step 5: Run orchestration tests**

Run: `uv run --project services/image-worker pytest services/image-worker/tests/orchestration -q`

Expected: PASS.

- [ ] **Step 6: Commit retry orchestration**

```bash
git add services/image-worker/src/image_worker/orchestration services/image-worker/tests/orchestration
git commit -m "feat: add bounded image generation retries"
```

---

### Task 8: Sanitize and atomically store passing artifacts

**Files:**
- Create: `services/image-worker/src/image_worker/artifacts/sanitize.py`
- Create: `services/image-worker/src/image_worker/artifacts/store.py`
- Test: `services/image-worker/tests/artifacts/test_sanitize.py`
- Test: `services/image-worker/tests/artifacts/test_store.py`

**Interfaces:**
- Produces: `sanitize_png(source, destination) -> SanitizedArtifact`; `ArtifactStore.promote(candidate, report) -> StoredImage`.

- [ ] **Step 1: Write a failing metadata-removal test**

Create a PNG fixture containing a text chunk and assert the promoted image has no `info` entries other than fields required to decode pixels.

- [ ] **Step 2: Run and confirm failure**

Run: `uv run --project services/image-worker pytest services/image-worker/tests/artifacts -q`

Expected: FAIL.

- [ ] **Step 3: Implement pixel-only re-encoding**

Open with Pillow, convert to RGB or RGBA, create a fresh image, copy pixel data, save into a temporary file without metadata, fsync, then atomically rename. Compute SHA-256 after sanitation.

- [ ] **Step 4: Restrict artifact paths**

Resolve every output beneath `ARTIFACT_ROOT/<campaign_id>/images/`. Reject traversal, symlinks escaping the root, and caller-provided absolute output paths.

- [ ] **Step 5: Run artifact tests**

Run: `uv run --project services/image-worker pytest services/image-worker/tests/artifacts -q`

Expected: PASS.

- [ ] **Step 6: Commit artifact sanitation**

```bash
git add services/image-worker/src/image_worker/artifacts services/image-worker/tests/artifacts
git commit -m "feat: sanitize generated image artifacts"
```

---

### Task 9: Expose the private image API and integrate the orchestrator

**Files:**
- Create: `services/image-worker/src/image_worker/api.py`
- Create: `services/image-worker/tests/test_api.py`
- Create: `apps/orchestrator/src/image-worker/client.ts`
- Create: `apps/orchestrator/src/image-worker/generate-campaign-images.ts`
- Test: `apps/orchestrator/test/image-worker-client.test.ts`
- Modify: `apps/orchestrator/src/server.ts`
- Modify: `.env.example`

**Interfaces:**
- Produces: `POST /v1/images/generate`; `GET /health`; TypeScript `ImageWorkerClient.generate(request)`.
- Consumes: plan-1 package draft and image briefs.

- [ ] **Step 1: Write failing FastAPI and TypeScript client tests**

FastAPI test expects `422` for wrong dimensions and `200` with `status: passed` for a fake passing pipeline. TypeScript test validates the Worker response with `ImageGenerationResponseSchema` and rejects malformed responses.

- [ ] **Step 2: Run and confirm failure**

Run:

```bash
uv run --project services/image-worker pytest services/image-worker/tests/test_api.py -q
pnpm vitest apps/orchestrator/test/image-worker-client.test.ts --run
```

Expected: FAIL.

- [ ] **Step 3: Implement private endpoints**

`GET /health` reports process status, model loaded state, approved model ID, and no filesystem paths or tokens. `POST /v1/images/generate` runs the bounded service and returns either `passed`, `requires_human_review`, or typed runtime failure.

Bind to the configured private interface. Add body-size limits, request timeout, and request ID. Do not add a public CORS wildcard.

- [ ] **Step 4: Implement orchestrator integration**

For each brief in a publication-package draft, call the Worker once. Attach only sanitized passing images and quality reports. If any required image returns `requires_human_review`, set campaign status to `image_review_required`; do not mark the package publishable.

- [ ] **Step 5: Run API, integration, type, and lint checks**

Run:

```bash
uv run --project services/image-worker pytest -q
uv run --project services/image-worker ruff check .
uv run --project services/image-worker mypy services/image-worker/src
pnpm test
pnpm typecheck
```

Expected: PASS.

- [ ] **Step 6: Commit Worker API integration**

```bash
git add services/image-worker apps/orchestrator packages/contracts .env.example
git commit -m "feat: integrate private image generation worker"
```

---

### Task 10: Add real-model smoke tests and operational documentation

**Files:**
- Create: `services/image-worker/tests/smoke/test_real_model.py`
- Create: `docs/image-worker.md`
- Create: `scripts/check-image-worker-egress.sh`

**Interfaces:**
- Consumes: an approved local model and private vision endpoint.
- Produces: an opt-in smoke test and deployment checklist; it does not run in normal CI.

- [ ] **Step 1: Add an opt-in real-model smoke test**

Mark it `@pytest.mark.real_model` and skip unless `RUN_REAL_MODEL_TESTS=1`. Generate one low-batch function poster with explicit seed, then assert dimensions, artifact hash, OCR report presence, and no PNG metadata.

- [ ] **Step 2: Add the egress check script**

The script starts the Worker in an environment where public DNS and outbound network are blocked, calls `/health`, runs a fake-runtime generation, and fails if startup attempts a model download or telemetry request.

- [ ] **Step 3: Document deployment and model approval**

Document GPU Worker isolation, local model path, license registry process, OCR and vision endpoint configuration, artifact permissions, health checks, backup behavior, and how to add a future `stable-diffusion.cpp` adapter without changing domain contracts.

- [ ] **Step 4: Run all non-model checks and the fake egress test**

Run:

```bash
uv run --project services/image-worker pytest -m "not real_model" -q
uv run --project services/image-worker ruff check .
uv run --project services/image-worker mypy services/image-worker/src
bash scripts/check-image-worker-egress.sh
pnpm test
pnpm typecheck
```

Expected: PASS without public network access.

- [ ] **Step 5: Commit plan-2 completion**

```bash
git add services/image-worker/tests/smoke docs/image-worker.md scripts/check-image-worker-egress.sh
git commit -m "test: verify private image generation pipeline"
```

## Plan 2 Completion Gate

Do not start plan 3 until:

- Unapproved or hash-mismatched model weights cannot load.
- Tests make no public network calls.
- Required OCR labels must match exactly and unknown high-confidence text fails.
- Technical relation mismatches fail.
- Aesthetic ranking cannot override hard failures.
- Three failed rounds produce `requires_human_review` with no publishable image.
- Passing images are re-encoded without metadata and stored atomically.
- The campaign package contains image hashes, seeds, model ID, prompt version, and complete quality reports.
