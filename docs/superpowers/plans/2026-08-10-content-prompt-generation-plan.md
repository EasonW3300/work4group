# Content and Prompt Generation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the private TypeScript content engine that validates product facts, generates two content templates, renders four platform copies, compiles two image briefs/prompts, and produces an auditable publication-package draft.

**Architecture:** Use a pnpm monorepo with shared Zod contracts and a framework-independent content engine. An internal OpenAI-compatible JSON LLM adapter is injected behind a narrow interface; deterministic validation, platform limits, fact allowlists, and package construction remain outside the model.

**Tech Stack:** Node.js 22+, pnpm 10+, TypeScript 5.x strict mode, Zod, Vitest, Fastify, native `fetch`, JSON Schema structured output.

## Global Constraints

- Data crawling and analytics are out of scope.
- Product data, prompts, copy, and images must remain inside the enterprise network.
- Maintain exactly two semantic templates: `xiaohongshu` and `long_form`.
- Produce platform copy for `xiaohongshu`, `zhihu`, `wechat`, and `csdn`.
- Xiaohongshu title is limited to 20 Chinese characters; body target is 500–800 Chinese characters, with the hard platform limit supplied by configuration.
- Produce two image types: `function_poster` at 3:4 and `technical_introduction` at 16:9.
- Technical images are concept illustrations, not authoritative engineering diagrams.
- Never invent capabilities, architecture relations, customers, awards, certifications, or performance numbers.
- No final publication is allowed without a traceable human approval.
- Use injectable model interfaces; do not couple domain code to a specific model vendor.
- Record source-fact hash, prompt version, model identifier, and seed inputs for auditability.

## Delivery Order

This is plan 1 of 3. Complete it before:

1. `2026-08-10-local-image-generation-quality-plan.md`
2. `2026-08-10-four-platform-publishing-plan.md`

## File Structure

```text
package.json                         workspace scripts and engine constraints
pnpm-workspace.yaml                 workspace package discovery
tsconfig.base.json                  strict TypeScript defaults
.env.example                        internal endpoint variables without secrets
packages/contracts/                 shared schemas consumed by all three plans
packages/content-engine/            deterministic content and prompt domain logic
apps/orchestrator/                   private HTTP API and composition root
fixtures/products/                  representative non-secret golden inputs
```

`packages/contracts` contains only schemas and serializable types. `packages/content-engine` contains no HTTP server, database, image-runtime, or platform-publishing code. `apps/orchestrator` wires adapters to domain services.

---

### Task 1: Establish the monorepo and shared campaign contracts

**Files:**
- Create: `package.json`
- Create: `pnpm-workspace.yaml`
- Create: `tsconfig.base.json`
- Create: `.gitignore`
- Create: `.env.example`
- Create: `packages/contracts/package.json`
- Create: `packages/contracts/tsconfig.json`
- Create: `packages/contracts/src/product-facts.ts`
- Create: `packages/contracts/src/campaign.ts`
- Create: `packages/contracts/src/index.ts`
- Test: `packages/contracts/test/product-facts.test.ts`

**Interfaces:**
- Produces: `ProductFactsSchema`, `ProductFacts`, `Platform`, `TemplateType`, `ImageType`, `ContentPlanSchema`, `ImageBriefSchema`, `PublicationPackageDraftSchema`.
- Consumes: none.

- [ ] **Step 1: Write the failing contract test**

```ts
import { describe, expect, it } from 'vitest'
import { ProductFactsSchema } from '../src/product-facts.js'

describe('ProductFactsSchema', () => {
  it('rejects evidence-free quantitative claims and confidential public fields', () => {
    const parsed = ProductFactsSchema.safeParse({
      productName: '企业知识助手',
      oneLineSummary: '在内网检索企业知识',
      problems: ['知识分散'],
      capabilities: [{ id: 'search', name: '知识检索', description: '检索已授权资料' }],
      audiences: ['企业员工'],
      scenarios: ['制度查询'],
      architecture: { modules: [], relations: [] },
      differentiators: [],
      evidence: [],
      claims: [{ text: '效率提升 80%', evidenceId: 'missing' }],
      brand: { palette: ['#2457FF'], visualPreferences: [] },
      prohibitedClaims: [],
      publicFields: ['confidentialFields'],
      confidentialFields: ['roadmap'],
      approvedAliases: {}
    })

    expect(parsed.success).toBe(false)
  })
})
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `pnpm vitest packages/contracts/test/product-facts.test.ts --run`

Expected: FAIL because the workspace and schema do not exist.

- [ ] **Step 3: Create workspace configuration**

Use these root scripts in `package.json`:

```json
{
  "name": "enterprise-marketing-generator",
  "private": true,
  "packageManager": "pnpm@10",
  "engines": { "node": ">=22" },
  "scripts": {
    "typecheck": "pnpm -r typecheck",
    "test": "vitest --run",
    "lint": "eslint ."
  },
  "devDependencies": {
    "typescript": "^5",
    "vitest": "^3",
    "eslint": "^9",
    "@types/node": "^22"
  }
}
```

Set `strict`, `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`, NodeNext modules, and ES2023 target in `tsconfig.base.json`. Add `.env`, generated packages, image artifacts, cookies, browser profiles, and model files to `.gitignore`.

- [ ] **Step 4: Implement the core Zod schemas**

Define factual entities with stable IDs:

```ts
const EvidenceSchema = z.object({
  id: z.string().min(1),
  description: z.string().min(1),
  source: z.string().min(1)
})

const ClaimSchema = z.object({
  text: z.string().min(1),
  evidenceId: z.string().min(1)
})

export const ProductFactsSchema = z.object({
  productName: z.string().min(1),
  oneLineSummary: z.string().min(1),
  problems: z.array(z.string().min(1)).min(1),
  capabilities: z.array(z.object({
    id: z.string().min(1),
    name: z.string().min(1),
    description: z.string().min(1)
  })).min(1),
  audiences: z.array(z.string().min(1)).min(1),
  scenarios: z.array(z.string().min(1)).min(1),
  architecture: z.object({
    modules: z.array(z.object({ id: z.string(), name: z.string(), description: z.string() })),
    relations: z.array(z.object({ from: z.string(), to: z.string(), description: z.string() }))
  }),
  differentiators: z.array(z.string()),
  evidence: z.array(EvidenceSchema),
  claims: z.array(ClaimSchema).default([]),
  brand: z.object({
    palette: z.array(z.string().regex(/^#[0-9A-Fa-f]{6}$/)).min(1),
    logoAsset: z.string().optional(),
    visualPreferences: z.array(z.string())
  }),
  prohibitedClaims: z.array(z.string()),
  publicFields: z.array(z.string()),
  confidentialFields: z.array(z.string()),
  approvedAliases: z.record(z.string(), z.string())
}).superRefine((facts, ctx) => {
  const evidenceIds = new Set(facts.evidence.map(item => item.id))
  for (const claim of facts.claims) {
    if (!evidenceIds.has(claim.evidenceId)) {
      ctx.addIssue({ code: 'custom', path: ['claims'], message: `Missing evidence: ${claim.evidenceId}` })
    }
  }
  for (const field of facts.publicFields) {
    if (facts.confidentialFields.includes(field)) {
      ctx.addIssue({ code: 'custom', path: ['publicFields'], message: `Confidential field exposed: ${field}` })
    }
  }
})
```

Define enums exactly as:

```ts
export const PlatformSchema = z.enum(['xiaohongshu', 'zhihu', 'wechat', 'csdn'])
export const TemplateTypeSchema = z.enum(['xiaohongshu', 'long_form'])
export const ImageTypeSchema = z.enum(['function_poster', 'technical_introduction'])
```

- [ ] **Step 5: Run contracts tests and type checking**

Run: `pnpm install && pnpm vitest packages/contracts/test/product-facts.test.ts --run && pnpm --filter @marketing/contracts typecheck`

Expected: PASS.

- [ ] **Step 6: Commit the contracts foundation**

```bash
git add package.json pnpm-workspace.yaml tsconfig.base.json .gitignore .env.example packages/contracts
git commit -m "feat: add marketing campaign contracts"
```

---

### Task 2: Normalize product facts and build deterministic allowlists

**Files:**
- Create: `packages/content-engine/package.json`
- Create: `packages/content-engine/tsconfig.json`
- Create: `packages/content-engine/src/facts/normalize.ts`
- Create: `packages/content-engine/src/facts/allowlist.ts`
- Create: `packages/content-engine/src/errors.ts`
- Create: `packages/content-engine/src/index.ts`
- Test: `packages/content-engine/test/facts/normalize.test.ts`

**Interfaces:**
- Consumes: `ProductFacts` from `@marketing/contracts`.
- Produces: `normalizeProductFacts(input: unknown): NormalizedProductFacts`; `buildFactAllowlist(facts): FactAllowlist`.

- [ ] **Step 1: Write failing normalization tests**

```ts
it('trims, deduplicates, verifies relations, and applies approved aliases', () => {
  const result = normalizeProductFacts(validFacts({
    audiences: ['研发团队', ' 研发团队 '],
    architecture: {
      modules: [{ id: 'gateway', name: '统一模型访问网关', description: '路由模型请求' }],
      relations: [{ from: 'gateway', to: 'missing', description: '调用' }]
    },
    approvedAliases: { gateway: '模型网关' }
  }))

  expect(result.ok).toBe(false)
  expect(result.errors).toContainEqual(expect.objectContaining({ code: 'UNKNOWN_RELATION_TARGET' }))
})
```

- [ ] **Step 2: Run the test and verify failure**

Run: `pnpm vitest packages/content-engine/test/facts/normalize.test.ts --run`

Expected: FAIL because normalization is not implemented.

- [ ] **Step 3: Implement typed domain errors and normalization**

Return a discriminated result instead of throwing for user-correctable input:

```ts
export type ValidationError = {
  code: 'INVALID_SCHEMA' | 'UNKNOWN_RELATION_SOURCE' | 'UNKNOWN_RELATION_TARGET' | 'ALIAS_TOO_LONG'
  path: string
  message: string
}

export type ValidationResult<T> =
  | { ok: true; value: T }
  | { ok: false; errors: ValidationError[] }
```

Normalization must trim strings, remove exact duplicates while preserving order, ensure architecture relations reference existing module IDs, and reject aliases longer than 12 Chinese characters.

- [ ] **Step 4: Implement the fact allowlist**

```ts
export type FactAllowlist = {
  capabilityIds: ReadonlySet<string>
  capabilityNames: ReadonlySet<string>
  moduleIds: ReadonlySet<string>
  moduleLabels: ReadonlySet<string>
  relationKeys: ReadonlySet<string>
  evidenceBackedClaims: ReadonlySet<string>
  prohibitedClaims: readonly string[]
}
```

Build relation keys as `${from}->${to}`. Include the original module name and approved alias in `moduleLabels`.

- [ ] **Step 5: Run focused and package tests**

Run: `pnpm vitest packages/content-engine/test/facts/normalize.test.ts --run && pnpm --filter @marketing/content-engine typecheck`

Expected: PASS.

- [ ] **Step 6: Commit normalization**

```bash
git add packages/content-engine
git commit -m "feat: normalize product marketing facts"
```

---

### Task 3: Implement the two deterministic content-plan templates

**Files:**
- Create: `packages/content-engine/src/planning/template-policy.ts`
- Create: `packages/content-engine/src/planning/create-plan.ts`
- Test: `packages/content-engine/test/planning/create-plan.test.ts`

**Interfaces:**
- Consumes: `NormalizedProductFacts`, `TemplateType`.
- Produces: `createContentPlan(facts, request): ContentPlan`.

- [ ] **Step 1: Write failing tests for exact template behavior**

```ts
it('creates only a function poster for xiaohongshu', () => {
  const plan = createContentPlan(facts, { templateType: 'xiaohongshu', campaignAngle: '减少重复整理' })
  expect(plan.platformTargets).toEqual(['xiaohongshu'])
  expect(plan.imageBriefs.map(item => item.imageType)).toEqual(['function_poster'])
  expect(plan.copySections).toEqual(['pain', 'introduction', 'functions', 'audience', 'call_to_action', 'hashtags'])
})

it('creates both image briefs and three platform targets for long_form', () => {
  const plan = createContentPlan(facts, { templateType: 'long_form', campaignAngle: '企业知识流转' })
  expect(plan.platformTargets).toEqual(['zhihu', 'wechat', 'csdn'])
  expect(plan.imageBriefs.map(item => item.imageType)).toEqual(['function_poster', 'technical_introduction'])
})
```

- [ ] **Step 2: Verify tests fail**

Run: `pnpm vitest packages/content-engine/test/planning/create-plan.test.ts --run`

Expected: FAIL with missing `createContentPlan`.

- [ ] **Step 3: Implement immutable template policies**

```ts
export const TEMPLATE_POLICIES = {
  xiaohongshu: {
    platforms: ['xiaohongshu'],
    copySections: ['pain', 'introduction', 'functions', 'audience', 'call_to_action', 'hashtags'],
    imageTypes: ['function_poster']
  },
  long_form: {
    platforms: ['zhihu', 'wechat', 'csdn'],
    copySections: ['background', 'introduction', 'architecture', 'functions', 'scenarios', 'audience', 'value', 'call_to_action'],
    imageTypes: ['function_poster', 'technical_introduction']
  }
} as const
```

`createContentPlan` must select only public facts, cap function-poster capabilities at five, cap technical modules at five, and reject `long_form` if architecture modules are empty.

- [ ] **Step 4: Run tests**

Run: `pnpm vitest packages/content-engine/test/planning/create-plan.test.ts --run`

Expected: PASS.

- [ ] **Step 5: Commit template planning**

```bash
git add packages/content-engine/src/planning packages/content-engine/test/planning
git commit -m "feat: add two marketing content templates"
```

---

### Task 4: Add the internal structured-output LLM boundary

**Files:**
- Create: `packages/content-engine/src/llm/types.ts`
- Create: `packages/content-engine/src/llm/openai-compatible-client.ts`
- Create: `packages/content-engine/src/llm/schema-repair.ts`
- Test: `packages/content-engine/test/llm/openai-compatible-client.test.ts`

**Interfaces:**
- Produces: `StructuredLlmClient.generate<T>(request): Promise<T>`; `OpenAiCompatibleStructuredClient`.
- Consumes: internal endpoint URL, API token, model identifier, Zod schema.

- [ ] **Step 1: Write a failing mocked-fetch test**

```ts
it('sends no confidential fields and parses JSON through the requested schema', async () => {
  const fetchFn = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    choices: [{ message: { content: '{"title":"安全标题"}' } }]
  }), { status: 200 }))
  const client = new OpenAiCompatibleStructuredClient({
    baseUrl: 'http://llm.internal/v1', token: 'test', model: 'internal-copy-model', fetchFn
  })

  const output = await client.generate({
    system: 'Return JSON.',
    input: { publicSummary: '公开资料' },
    schema: z.object({ title: z.string() })
  })

  expect(output.title).toBe('安全标题')
  expect(JSON.stringify(fetchFn.mock.calls)).not.toContain('confidential')
})
```

- [ ] **Step 2: Run and confirm failure**

Run: `pnpm vitest packages/content-engine/test/llm/openai-compatible-client.test.ts --run`

Expected: FAIL because the client does not exist.

- [ ] **Step 3: Implement the boundary and one repair attempt**

Use native `fetch` against `${baseUrl}/chat/completions`. Request JSON mode, set a bounded timeout with `AbortSignal.timeout`, and parse the returned content with the supplied Zod schema. On invalid JSON or schema mismatch, make exactly one repair request containing the validation issues and invalid model output; throw `LlmSchemaError` after the second failure.

```ts
export interface StructuredLlmClient {
  generate<T>(request: {
    system: string
    input: unknown
    schema: z.ZodType<T>
  }): Promise<T>
}
```

Never log request bodies, response bodies, or authorization headers.

- [ ] **Step 4: Add tests for timeout, HTTP error, invalid JSON, and failed repair**

Run: `pnpm vitest packages/content-engine/test/llm/openai-compatible-client.test.ts --run`

Expected: PASS for success and all typed error paths.

- [ ] **Step 5: Commit the LLM adapter**

```bash
git add packages/content-engine/src/llm packages/content-engine/test/llm
git commit -m "feat: add private structured LLM adapter"
```

---

### Task 5: Generate grounded copy and render four platform variants

**Files:**
- Create: `packages/content-engine/src/copy/copy-schema.ts`
- Create: `packages/content-engine/src/copy/generate-copy.ts`
- Create: `packages/content-engine/src/copy/platform-policies.ts`
- Create: `packages/content-engine/src/copy/render-platform.ts`
- Create: `packages/content-engine/src/copy/grounding.ts`
- Test: `packages/content-engine/test/copy/generate-copy.test.ts`
- Test: `packages/content-engine/test/copy/platform-policies.test.ts`

**Interfaces:**
- Consumes: `StructuredLlmClient`, `ContentPlan`, `FactAllowlist`.
- Produces: `generateGroundedCopy(plan, facts, client): Promise<PlatformCopy[]>`; `validateGrounding(copy, allowlist): GroundingReport`.

- [ ] **Step 1: Write tests for all platform policies**

```ts
it.each([
  ['xiaohongshu', 20],
  ['zhihu', 60],
  ['wechat', 64],
  ['csdn', 80]
] as const)('enforces the %s title limit', (platform, maxTitleChars) => {
  const result = validatePlatformCopy(platform, {
    title: '标'.repeat(maxTitleChars + 1), body: '正文', hashtags: []
  }, policyConfig)
  expect(result.ok).toBe(false)
  expect(result.errors[0]?.code).toBe('TITLE_TOO_LONG')
})
```

Also test that Xiaohongshu output has introduction, functions, audience, CTA, and hashtags; long-form outputs have architecture, functions, scenarios, and audience.

- [ ] **Step 2: Verify failure**

Run: `pnpm vitest packages/content-engine/test/copy --run`

Expected: FAIL because copy policies are missing.

- [ ] **Step 3: Implement copy schemas and configurable limits**

```ts
export type PlatformPolicyConfig = {
  xiaohongshu: { titleMax: 20; bodyTargetMin: 500; bodyTargetMax: 800; bodyHardMax: number }
  zhihu: { titleMax: number; bodyHardMax: number }
  wechat: { titleMax: number; bodyHardMax: number }
  csdn: { titleMax: number; bodyHardMax: number }
}
```

Only `xiaohongshu.titleMax`, `bodyTargetMin`, and `bodyTargetMax` are fixed by this plan. Load mutable platform hard limits from environment-backed configuration and reject startup if absent.

- [ ] **Step 4: Implement copy generation and grounding**

The model must return fact references with every section:

```ts
const CopySectionSchema = z.object({
  kind: z.string(),
  text: z.string(),
  factRefs: z.array(z.string()).min(1)
})
```

`validateGrounding` rejects unknown capability IDs, module IDs, evidence IDs, and any exact prohibited phrase. It also rejects numeric claims without an evidence reference. Do not ask the model to self-certify grounding.

- [ ] **Step 5: Implement platform-specific rendering**

Keep shared semantics but apply these deterministic profiles:

```ts
export const PLATFORM_VOICE = {
  xiaohongshu: 'concise-scenario-led',
  zhihu: 'analytical-and-restrained',
  wechat: 'narrative-business-value',
  csdn: 'technical-engineering-value'
} as const
```

The model may rewrite prose, but it receives only selected public facts and must return `factRefs`.

- [ ] **Step 6: Run copy tests**

Run: `pnpm vitest packages/content-engine/test/copy --run && pnpm --filter @marketing/content-engine typecheck`

Expected: PASS.

- [ ] **Step 7: Commit grounded copy generation**

```bash
git add packages/content-engine/src/copy packages/content-engine/test/copy
git commit -m "feat: generate grounded platform marketing copy"
```

---

### Task 6: Build the two image briefs and model prompt compiler

**Files:**
- Create: `packages/content-engine/src/images/brief-builder.ts`
- Create: `packages/content-engine/src/images/brief-policy.ts`
- Create: `packages/content-engine/src/prompts/prompt-compiler.ts`
- Create: `packages/content-engine/src/prompts/prompt-version.ts`
- Test: `packages/content-engine/test/images/brief-builder.test.ts`
- Test: `packages/content-engine/test/prompts/prompt-compiler.test.ts`

**Interfaces:**
- Consumes: `ContentPlan`, `NormalizedProductFacts`.
- Produces: `buildImageBriefs(plan, facts): ImageBrief[]`; `compileImagePrompt(brief, target): CompiledPrompt`.

- [ ] **Step 1: Write failing brief-policy tests**

```ts
it('caps poster text and technical labels', () => {
  const briefs = buildImageBriefs(longFormPlan, facts)
  const poster = briefs.find(item => item.imageType === 'function_poster')!
  const technical = briefs.find(item => item.imageType === 'technical_introduction')!

  expect(poster.aspectRatio).toBe('3:4')
  expect(poster.requiredText.length).toBeLessThanOrEqual(5)
  expect(technical.aspectRatio).toBe('16:9')
  expect(technical.approvedLabels.length).toBeLessThanOrEqual(6)
  expect(technical.authority).toBe('concept-illustration')
})
```

- [ ] **Step 2: Run and confirm failure**

Run: `pnpm vitest packages/content-engine/test/images packages/content-engine/test/prompts --run`

Expected: FAIL.

- [ ] **Step 3: Implement exact image policies**

Function poster:

```ts
{
  aspectRatio: '3:4',
  width: 1200,
  height: 1600,
  capabilityMin: 3,
  capabilityMax: 5,
  requiredTextMax: 5,
  textAreaTargetPercentMax: 15
}
```

Technical introduction:

```ts
{
  aspectRatio: '16:9',
  width: 1600,
  height: 900,
  moduleMin: 3,
  moduleMax: 5,
  approvedLabelMax: 6,
  allowedLayouts: ['center-radial', 'left-to-right', 'simple-layers'],
  authority: 'concept-illustration'
}
```

Reject technical briefs with relations outside the fact allowlist.

- [ ] **Step 4: Implement prompt compilation**

```ts
export type CompiledPrompt = {
  promptVersion: string
  positive: string
  negative: string
  requiredText: string[]
  approvedLabels: string[]
  seedPolicy: 'explicit'
}
```

The positive prompt must include purpose, subject, visual metaphor, composition, hierarchy, brand palette, exact quoted text, and professional abstract style traits. The negative prompt must include garbled text, extra labels, watermarks, third-party logos, fake UI, small paragraphs, awards, certifications, and unsupported numbers.

- [ ] **Step 5: Test deterministic compilation**

Verify that the same brief produces byte-identical prompts and a stable prompt version. Verify that confidential fields and prohibited claims never appear.

Run: `pnpm vitest packages/content-engine/test/images packages/content-engine/test/prompts --run`

Expected: PASS.

- [ ] **Step 6: Commit image briefs and prompt compiler**

```bash
git add packages/content-engine/src/images packages/content-engine/src/prompts packages/content-engine/test/images packages/content-engine/test/prompts
git commit -m "feat: compile grounded marketing image prompts"
```

---

### Task 7: Construct immutable publication-package drafts

**Files:**
- Create: `packages/content-engine/src/package/hash.ts`
- Create: `packages/content-engine/src/package/build-draft.ts`
- Create: `packages/content-engine/src/package/serialize.ts`
- Test: `packages/content-engine/test/package/build-draft.test.ts`

**Interfaces:**
- Consumes: product facts, plan, platform copies, briefs, compiled prompts.
- Produces: `buildPublicationPackageDraft(input): PublicationPackageDraft`; `serializeDraft(draft, root): Promise<void>`.

- [ ] **Step 1: Write the failing package test**

```ts
it('creates stable hashes and all required platform artifacts', async () => {
  const draft = buildPublicationPackageDraft(input)
  expect(draft.sourceFactsHash).toMatch(/^[a-f0-9]{64}$/)
  expect(Object.keys(draft.platformArtifacts).sort()).toEqual(['csdn', 'wechat', 'xiaohongshu', 'zhihu'])
  expect(draft.approvalStatus).toBe('unreviewed')
  expect(draft.idempotencyKeys.xiaohongshu).toBe(`${draft.campaignId}:${draft.version}:xiaohongshu`)
})
```

- [ ] **Step 2: Verify failure**

Run: `pnpm vitest packages/content-engine/test/package/build-draft.test.ts --run`

Expected: FAIL.

- [ ] **Step 3: Implement canonical hashing and package construction**

Use sorted-key canonical JSON and SHA-256. Never hash raw object insertion order. Generate campaign IDs outside this function and require explicit version numbers.

`serializeDraft` writes only JSON and text drafts in plan 1; image files and quality reports are added by plan 2. Use atomic write-then-rename so partial packages are not visible.

- [ ] **Step 4: Test stable serialization**

Run: `pnpm vitest packages/content-engine/test/package/build-draft.test.ts --run`

Expected: PASS and identical hashes for semantically identical objects with different key insertion order.

- [ ] **Step 5: Commit package drafts**

```bash
git add packages/content-engine/src/package packages/content-engine/test/package
git commit -m "feat: build auditable publication package drafts"
```

---

### Task 8: Expose the private content-generation API

**Files:**
- Create: `apps/orchestrator/package.json`
- Create: `apps/orchestrator/tsconfig.json`
- Create: `apps/orchestrator/src/config.ts`
- Create: `apps/orchestrator/src/routes/content.ts`
- Create: `apps/orchestrator/src/server.ts`
- Create: `apps/orchestrator/src/redaction.ts`
- Test: `apps/orchestrator/test/content-route.test.ts`
- Create: `fixtures/products/enterprise-knowledge-assistant.json`

**Interfaces:**
- Consumes: contracts and content-engine services.
- Produces: `POST /v1/content/generate` returning `PublicationPackageDraft`.

- [ ] **Step 1: Write a failing route test**

```ts
it('returns a package draft and never returns confidential input', async () => {
  const response = await app.inject({
    method: 'POST',
    url: '/v1/content/generate',
    payload: { productFacts: fixture, templateTypes: ['xiaohongshu', 'long_form'], campaignAngle: '知识流转' }
  })

  expect(response.statusCode).toBe(201)
  expect(response.json().approvalStatus).toBe('unreviewed')
  expect(response.body).not.toContain('internalRoadmap')
})
```

- [ ] **Step 2: Run and confirm failure**

Run: `pnpm vitest apps/orchestrator/test/content-route.test.ts --run`

Expected: FAIL because the app does not exist.

- [ ] **Step 3: Implement validated configuration and route composition**

Require:

```text
INTERNAL_LLM_BASE_URL
INTERNAL_LLM_API_TOKEN
INTERNAL_LLM_MODEL
PLATFORM_LIMITS_JSON
ARTIFACT_ROOT
```

Bind the HTTP server to a configurable private interface and reject startup when secrets or limits are missing. The route performs normalization, planning, grounded copy generation, brief compilation, and package-draft construction.

- [ ] **Step 4: Add structured redacted logging**

Allow campaign ID, stage, duration, error code, and model identifier. Redact authorization, cookies, tokens, product input, prompts, copy bodies, and confidential paths.

- [ ] **Step 5: Run API tests and full plan-1 checks**

Run:

```bash
pnpm test
pnpm typecheck
```

Expected: all contract, engine, and orchestrator tests PASS.

- [ ] **Step 6: Commit the content API**

```bash
git add apps/orchestrator fixtures/products .env.example
git commit -m "feat: expose private marketing content API"
```

---

### Task 9: Add plan-1 operational documentation and acceptance test

**Files:**
- Create: `docs/content-engine.md`
- Create: `apps/orchestrator/test/content-generation.e2e.test.ts`
- Modify: `.env.example`

**Interfaces:**
- Consumes: the complete plan-1 API.
- Produces: reproducible local startup and a golden end-to-end content-package test.

- [ ] **Step 1: Write an end-to-end test using a deterministic fake LLM**

The fake must return grounded sections with valid fact references for all four platforms and both image briefs. Assert:

```ts
expect(packageDraft.platformArtifacts.xiaohongshu.copy.title.length).toBeLessThanOrEqual(20)
expect(packageDraft.imageBriefs.map(item => item.imageType).sort()).toEqual([
  'function_poster', 'technical_introduction'
])
expect(packageDraft.approvalStatus).toBe('unreviewed')
```

- [ ] **Step 2: Run the end-to-end test**

Run: `pnpm vitest apps/orchestrator/test/content-generation.e2e.test.ts --run`

Expected: PASS.

- [ ] **Step 3: Document local operation and privacy boundaries**

Document the request schema, response schema, required environment variables, use of a fake internal endpoint for tests, confidential-field behavior, and the rule that plan 1 never generates images or publishes content.

- [ ] **Step 4: Run all checks**

Run: `pnpm test && pnpm typecheck`

Expected: PASS with no external network access in tests.

- [ ] **Step 5: Commit plan-1 completion**

```bash
git add docs/content-engine.md apps/orchestrator/test/content-generation.e2e.test.ts .env.example
git commit -m "test: verify content generation pipeline"
```

## Plan 1 Completion Gate

Do not start plan 2 until:

- All tests and strict type checking pass.
- The golden fixture generates both template families and all four platform copies.
- Grounding rejects unknown facts and evidence-free quantitative claims.
- Confidential fields never enter LLM input, logs, prompts, or serialized packages.
- The package remains `unreviewed` and contains no publication side effects.
