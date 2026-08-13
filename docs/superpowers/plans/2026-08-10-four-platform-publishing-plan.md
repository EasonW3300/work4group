# Four-Platform Publishing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the approval-gated, idempotent publishing subsystem that synchronizes approved packages to Zhihu, WeChat Official Account, and CSDN as drafts through Wechatsync, and publishes approved image notes to Xiaohongshu through its local MCP REST service.

**Architecture:** Add a TypeScript publishing package with an immutable approval record, SQLite job ledger, connector protocol, and per-platform workers. Wechatsync is consumed as an external MCP service connected to a dedicated Chrome extension profile; Xiaohongshu is consumed through its local REST API. Central orchestration stores no platform cookies.

**Tech Stack:** Node.js 22+, TypeScript, Zod, Vitest, Fastify, `@modelcontextprotocol/sdk`, native `fetch`, better-sqlite3, dedicated Chrome/browser profiles, external Wechatsync MCP service, external Xiaohongshu MCP service.

## Global Constraints

- Target platforms are exactly `xiaohongshu`, `zhihu`, `wechat`, and `csdn`.
- Zhihu, WeChat Official Account, and CSDN must be synchronized as drafts through Wechatsync.
- Xiaohongshu uses the open Xiaohongshu MCP service and may submit directly only after human approval.
- No publishable job may be created from `unreviewed`, `image_review_required`, or failed-quality packages.
- Approval must record reviewer identity, timestamp, source-fact hash, package-manifest hash, and approved platform set.
- Recompute the package hash immediately before publication; reject changed artifacts.
- Use `campaign_id + version + platform` as the idempotency key.
- A successful idempotency key must never publish twice.
- Publishing failure must not trigger content or image regeneration.
- Cookies and browser profiles remain on dedicated publishing Workers and never enter the orchestrator database or logs.
- Adapter authentication failure must preserve the immutable package and move the job to `auth_required`.
- Adapter-health failure must stop automated retries.
- Formal publication remains approval-gated; no unattended approval or approval bypass exists.
- Wechatsync uses internal platform Web APIs, so adapters require health monitoring and dedicated test accounts.

## Delivery Order

This is plan 3 of 3. It requires completed outputs from:

1. `2026-08-10-content-prompt-generation-plan.md`
2. `2026-08-10-local-image-generation-quality-plan.md`

## File Structure

```text
packages/publishing/
├── src/approval/                  immutable approval records and hash checks
├── src/jobs/                      SQLite ledger and claim/retry transitions
├── src/connectors/                connector protocol and platform adapters
├── src/rendering/                 approved package to platform request conversion
├── src/worker/                    job execution and error classification
└── test/                          contract, connector, and worker tests
apps/orchestrator/src/routes/      approval, publish, status, and health endpoints
apps/publisher-worker/             long-running private publishing process
infra/publishing/                  service examples and browser-profile boundaries
scripts/smoke/                     opt-in dedicated-account smoke tests
docs/publishing.md                 operations and incident procedures
```

The orchestrator manages approvals and jobs. The publisher Worker consumes jobs. External publishing services own platform sessions.

---

### Task 1: Add publishing contracts and the immutable approval model

**Files:**
- Create: `packages/publishing/package.json`
- Create: `packages/publishing/tsconfig.json`
- Create: `packages/publishing/src/approval/types.ts`
- Create: `packages/publishing/src/approval/hash.ts`
- Create: `packages/publishing/src/approval/approve.ts`
- Create: `packages/publishing/src/index.ts`
- Test: `packages/publishing/test/approval/approve.test.ts`
- Modify: `packages/contracts/src/campaign.ts`
- Modify: `packages/contracts/src/index.ts`

**Interfaces:**
- Consumes: final campaign package, quality report, package manifest from plans 1 and 2.
- Produces: `approvePackage(input): ApprovalRecord`; `verifyApprovedPackage(record, package): VerificationResult`.

- [ ] **Step 1: Write failing approval tests**

```ts
it('rejects a package whose image quality is not passing', () => {
  expect(() => approvePackage({
    package: finalPackage({ status: 'image_review_required' }),
    reviewerId: 'reviewer-123',
    platforms: ['xiaohongshu'],
    approvedAt: '2026-08-10T10:00:00.000Z'
  })).toThrowError(PackageNotPublishableError)
})

it('detects artifact changes after approval', () => {
  const record = approvePackage(approvalInput(passingPackage))
  const changed = structuredClone(passingPackage)
  changed.platformArtifacts.zhihu.copy.title = '被修改的标题'
  expect(verifyApprovedPackage(record, changed).ok).toBe(false)
})
```

- [ ] **Step 2: Run and confirm failure**

Run: `pnpm vitest packages/publishing/test/approval/approve.test.ts --run`

Expected: FAIL because the publishing package does not exist.

- [ ] **Step 3: Implement approval contracts**

```ts
export type ApprovalRecord = {
  campaignId: string
  version: number
  reviewerId: string
  approvedAt: string
  sourceFactsHash: string
  packageManifestHash: string
  platforms: Platform[]
  decision: 'approved'
}
```

`approvePackage` requires:

- package status `quality_passed`;
- every required image status `passed`;
- all platform artifacts requested for approval exist;
- reviewer ID is non-empty;
- approval time is supplied by the authenticated server, not the request body.

- [ ] **Step 4: Implement canonical package hashing**

Hash the manifest, platform copy, sanitized image hashes, quality-report hashes, model IDs, prompt versions, and seeds. Exclude volatile paths and process timestamps. Use sorted-key canonical JSON and SHA-256.

- [ ] **Step 5: Run tests and type checking**

Run: `pnpm vitest packages/publishing/test/approval/approve.test.ts --run && pnpm --filter @marketing/publishing typecheck`

Expected: PASS.

- [ ] **Step 6: Commit approval contracts**

```bash
git add packages/publishing packages/contracts
git commit -m "feat: add immutable publication approvals"
```

---

### Task 2: Implement the idempotent SQLite publication-job ledger

**Files:**
- Create: `packages/publishing/src/jobs/schema.sql`
- Create: `packages/publishing/src/jobs/repository.ts`
- Create: `packages/publishing/src/jobs/state-machine.ts`
- Create: `packages/publishing/src/jobs/types.ts`
- Test: `packages/publishing/test/jobs/repository.test.ts`
- Test: `packages/publishing/test/jobs/state-machine.test.ts`

**Interfaces:**
- Consumes: `ApprovalRecord` and approved platform.
- Produces: `PublicationJobRepository.enqueue`, `claimNext`, `markPublished`, `markRetryable`, `markAuthRequired`, `markAdapterUnhealthy`.

- [ ] **Step 1: Write a failing uniqueness test**

```ts
it('returns the existing job for the same campaign version and platform', () => {
  const first = repository.enqueue(jobInput({ platform: 'zhihu' }))
  const second = repository.enqueue(jobInput({ platform: 'zhihu' }))
  expect(second.id).toBe(first.id)
  expect(repository.count()).toBe(1)
})
```

- [ ] **Step 2: Run and confirm failure**

Run: `pnpm vitest packages/publishing/test/jobs --run`

Expected: FAIL.

- [ ] **Step 3: Create the database schema**

Use a unique index over `idempotency_key`. Store:

```text
id
idempotency_key
campaign_id
campaign_version
platform
approval_hash
package_path
package_manifest_hash
status
attempt_count
next_attempt_at
claimed_at
worker_id
remote_post_id
remote_post_url
last_error_code
last_error_summary
created_at
updated_at
```

Statuses:

```ts
export const PublicationJobStatusSchema = z.enum([
  'queued',
  'publishing',
  'published',
  'failed_retryable',
  'failed_terminal',
  'auth_required',
  'adapter_unhealthy'
])
```

- [ ] **Step 4: Implement atomic enqueue and claim**

`enqueue` uses `INSERT ... ON CONFLICT(idempotency_key) DO NOTHING` and returns the existing row. `claimNext` uses an immediate transaction to select one due job and transition it to `publishing` with worker ID and claim time.

- [ ] **Step 5: Implement legal state transitions**

Allow:

```text
queued -> publishing
failed_retryable -> publishing
publishing -> published
publishing -> failed_retryable
publishing -> failed_terminal
publishing -> auth_required
publishing -> adapter_unhealthy
auth_required -> queued      only after an explicit auth-recovery action
adapter_unhealthy -> queued  only after a passing health check
```

Reject every other transition.

- [ ] **Step 6: Run ledger tests**

Run: `pnpm vitest packages/publishing/test/jobs --run`

Expected: PASS, including concurrent claim simulation and duplicate enqueue.

- [ ] **Step 7: Commit the job ledger**

```bash
git add packages/publishing/src/jobs packages/publishing/test/jobs
git commit -m "feat: add idempotent publication job ledger"
```

---

### Task 3: Render immutable campaign artifacts for publishing connectors

**Files:**
- Create: `packages/publishing/src/rendering/markdown.ts`
- Create: `packages/publishing/src/rendering/data-uri.ts`
- Create: `packages/publishing/src/rendering/render-platform.ts`
- Test: `packages/publishing/test/rendering/render-platform.test.ts`

**Interfaces:**
- Consumes: approved package and platform.
- Produces: `renderPlatformPayload(package, platform): WechatsyncArticlePayload | XiaohongshuPayload`.

- [ ] **Step 1: Write failing rendering tests**

```ts
it('maps wechat to the Wechatsync platform id and embeds passing images', async () => {
  const result = await renderPlatformPayload(pkg, 'wechat')
  expect(result.kind).toBe('wechatsync')
  expect(result.platformId).toBe('weixin')
  expect(result.markdown).toContain('data:image/png;base64,')
})

it('uses only sanitized image paths for xiaohongshu', async () => {
  const result = await renderPlatformPayload(pkg, 'xiaohongshu')
  expect(result.kind).toBe('xiaohongshu')
  expect(result.images).toEqual([expect.stringContaining('/images/function-poster.png')])
})
```

- [ ] **Step 2: Run and confirm failure**

Run: `pnpm vitest packages/publishing/test/rendering --run`

Expected: FAIL.

- [ ] **Step 3: Implement exact platform mapping**

```ts
export const WECHATSYNC_PLATFORM_IDS = {
  zhihu: 'zhihu',
  wechat: 'weixin',
  csdn: 'csdn'
} as const
```

Build Markdown without a duplicate `#` title because Wechatsync receives title separately. Insert the functional poster and technical image at approved section boundaries. Convert local passing images to base64 data URIs for Wechatsync.

For Xiaohongshu produce:

```ts
{
  kind: 'xiaohongshu',
  title: string,
  content: string,
  images: string[],
  tags: string[],
  visibility: '公开可见' | '仅自己可见' | '仅互关好友可见'
}
```

- [ ] **Step 4: Enforce immutable-path and hash checks**

Before reading an image, resolve it under the approved campaign root, reject symlink escapes, recompute SHA-256, and compare with the approved manifest.

- [ ] **Step 5: Run rendering tests**

Run: `pnpm vitest packages/publishing/test/rendering --run`

Expected: PASS.

- [ ] **Step 6: Commit platform rendering**

```bash
git add packages/publishing/src/rendering packages/publishing/test/rendering
git commit -m "feat: render approved platform publication payloads"
```

---

### Task 4: Implement the connector protocol and Wechatsync MCP connector

**Files:**
- Create: `packages/publishing/src/connectors/types.ts`
- Create: `packages/publishing/src/connectors/errors.ts`
- Create: `packages/publishing/src/connectors/wechatsync-mcp.ts`
- Test: `packages/publishing/test/connectors/wechatsync-mcp.test.ts`

**Interfaces:**
- Produces: `PublisherConnector.checkHealth`, `checkAuth`, `publish`; `WechatsyncMcpConnector`.
- Consumes: Wechatsync MCP SSE endpoint and generated article payload.

- [ ] **Step 1: Write a failing MCP mapping test**

```ts
it('calls sync_article for one platform and requires a successful draft result', async () => {
  const transport = new FakeMcpTransport({
    content: [{ type: 'text', text: JSON.stringify([{ platform: 'zhihu', success: true, draftOnly: true, postUrl: 'https://example/edit' }]) }]
  })
  const connector = new WechatsyncMcpConnector(transport)
  const result = await connector.publish(wechatSyncPayload({ platformId: 'zhihu' }))

  expect(transport.lastCall).toEqual(expect.objectContaining({
    name: 'sync_article',
    arguments: expect.objectContaining({ platforms: ['zhihu'] })
  }))
  expect(result.mode).toBe('draft')
})
```

Also test rejection when `success` is false, `draftOnly` is false, content is malformed, or multiple platform results are returned.

- [ ] **Step 2: Run and confirm failure**

Run: `pnpm vitest packages/publishing/test/connectors/wechatsync-mcp.test.ts --run`

Expected: FAIL.

- [ ] **Step 3: Implement the connector protocol**

```ts
export interface PublisherConnector<TPayload> {
  checkHealth(): Promise<ConnectorHealth>
  checkAuth(platform: Platform): Promise<AuthStatus>
  publish(payload: TPayload): Promise<PublishResult>
}
```

Use typed error codes: `AUTH_REQUIRED`, `ADAPTER_UNHEALTHY`, `RATE_LIMITED`, `REMOTE_REJECTED`, `MALFORMED_RESPONSE`, `TIMEOUT`, and `UNKNOWN`.

- [ ] **Step 4: Implement Wechatsync MCP transport**

Use `@modelcontextprotocol/sdk` with `SSEClientTransport` against the configured private `/sse` endpoint. Call:

```ts
client.callTool({
  name: 'sync_article',
  arguments: {
    platforms: [payload.platformId],
    title: payload.title,
    markdown: payload.markdown,
    content: payload.html,
    cover: payload.coverDataUri
  }
})
```

Parse text content as JSON, require exactly one result, require matching platform, `success: true`, and `draftOnly: true`.

- [ ] **Step 5: Implement health and auth checks**

Use MCP `list_platforms` for health and `check_auth` with platform IDs `zhihu`, `weixin`, and `csdn`. Treat extension-disconnected errors as `ADAPTER_UNHEALTHY`, not bad account credentials.

- [ ] **Step 6: Run connector tests**

Run: `pnpm vitest packages/publishing/test/connectors/wechatsync-mcp.test.ts --run`

Expected: PASS.

- [ ] **Step 7: Commit Wechatsync integration**

```bash
git add packages/publishing/src/connectors packages/publishing/test/connectors/wechatsync-mcp.test.ts
git commit -m "feat: add Wechatsync draft connector"
```

---

### Task 5: Implement the Xiaohongshu REST connector

**Files:**
- Create: `packages/publishing/src/connectors/xiaohongshu-rest.ts`
- Test: `packages/publishing/test/connectors/xiaohongshu-rest.test.ts`

**Interfaces:**
- Consumes: local Xiaohongshu MCP base URL and approved `XiaohongshuPayload`.
- Produces: health, auth, and direct-publish results.

- [ ] **Step 1: Write failing request/response tests**

```ts
it('posts the approved image note to /api/v1/publish', async () => {
  const fetchFn = mockFetchSequence([
    jsonResponse({ success: true, data: { status: 'healthy' } }),
    jsonResponse({ success: true, data: { is_logged_in: true, username: 'test' } }),
    jsonResponse({ success: true, data: { title: '标题', images: 1, status: '发布完成' }, message: '发布成功' })
  ])
  const connector = new XiaohongshuRestConnector({ baseUrl: 'http://xhs-worker:18060', fetchFn })
  const result = await connector.publish(xhsPayload)
  expect(result.mode).toBe('direct')
  expect(fetchFn).toHaveBeenLastCalledWith(
    'http://xhs-worker:18060/api/v1/publish',
    expect.objectContaining({ method: 'POST' })
  )
})
```

- [ ] **Step 2: Run and confirm failure**

Run: `pnpm vitest packages/publishing/test/connectors/xiaohongshu-rest.test.ts --run`

Expected: FAIL.

- [ ] **Step 3: Implement documented REST calls**

Use:

```text
GET  /health
GET  /api/v1/login/status
POST /api/v1/publish
```

Send title, content, local absolute sanitized image paths, tags, visibility, and only approved optional scheduling fields. Require at least one image. Apply connection and total request timeouts.

- [ ] **Step 4: Classify Xiaohongshu failures**

Map logged-out state to `AUTH_REQUIRED`; service-health failure or browser crash to `ADAPTER_UNHEALTHY`; explicit risk-control or verification response to `REMOTE_REJECTED` and terminal status; timeout before a definitive response to `UNKNOWN_OUTCOME`, which must not be automatically retried because publication may have succeeded remotely.

- [ ] **Step 5: Run connector tests**

Run: `pnpm vitest packages/publishing/test/connectors/xiaohongshu-rest.test.ts --run`

Expected: PASS.

- [ ] **Step 6: Commit Xiaohongshu integration**

```bash
git add packages/publishing/src/connectors/xiaohongshu-rest.ts packages/publishing/test/connectors/xiaohongshu-rest.test.ts
git commit -m "feat: add approval-gated Xiaohongshu connector"
```

---

### Task 6: Implement publication execution, error policy, and safe retries

**Files:**
- Create: `packages/publishing/src/worker/error-policy.ts`
- Create: `packages/publishing/src/worker/execute-job.ts`
- Create: `packages/publishing/src/worker/recovery.ts`
- Test: `packages/publishing/test/worker/execute-job.test.ts`

**Interfaces:**
- Consumes: repository, approval record, immutable package, connector registry.
- Produces: `executePublicationJob(jobId, dependencies): Promise<void>`.

- [ ] **Step 1: Write failing worker-state tests**

Test these exact outcomes:

```ts
it.each([
  ['AUTH_REQUIRED', 'auth_required'],
  ['ADAPTER_UNHEALTHY', 'adapter_unhealthy'],
  ['REMOTE_REJECTED', 'failed_terminal'],
  ['RATE_LIMITED', 'failed_retryable'],
  ['UNKNOWN_OUTCOME', 'failed_terminal']
] as const)('maps %s to %s', async (errorCode, expectedStatus) => {
  await executeWithConnectorError(errorCode)
  expect(repository.get(job.id).status).toBe(expectedStatus)
})
```

- [ ] **Step 2: Run and confirm failure**

Run: `pnpm vitest packages/publishing/test/worker/execute-job.test.ts --run`

Expected: FAIL.

- [ ] **Step 3: Implement the pre-publish gates**

For every claimed job:

1. Load approval and package.
2. Verify platform is in the approval set.
3. Recompute manifest and artifact hashes.
4. Verify current connector health.
5. Verify platform authentication.
6. Render the connector payload.
7. Publish exactly once.
8. Persist the remote result before acknowledging job completion.

Any gate failure occurs before the connector’s publish call.

- [ ] **Step 4: Implement retry policy**

Only retry errors known to occur before submission, such as connection failure before a request is written or explicit rate-limit rejection. Use capped exponential delays of 1, 5, and 20 minutes with maximum three attempts. Never automatically retry `UNKNOWN_OUTCOME`, browser risk-control, or a direct Xiaohongshu timeout after request submission.

- [ ] **Step 5: Implement stale-claim recovery**

A stale `publishing` Wechatsync job may return to `queued` only if the connector can prove no request was submitted. Otherwise transition to `failed_terminal` with `MANUAL_RECONCILIATION_REQUIRED`. Direct-publish Xiaohongshu jobs always require manual reconciliation after an unknown Worker crash.

- [ ] **Step 6: Run worker tests**

Run: `pnpm vitest packages/publishing/test/worker --run`

Expected: PASS.

- [ ] **Step 7: Commit job execution**

```bash
git add packages/publishing/src/worker packages/publishing/test/worker
git commit -m "feat: execute publication jobs safely"
```

---

### Task 7: Add approval and publishing HTTP routes

**Files:**
- Create: `apps/orchestrator/src/routes/approval.ts`
- Create: `apps/orchestrator/src/routes/publication.ts`
- Create: `apps/orchestrator/src/auth/reviewer.ts`
- Test: `apps/orchestrator/test/approval-route.test.ts`
- Test: `apps/orchestrator/test/publication-route.test.ts`
- Modify: `apps/orchestrator/src/config.ts`
- Modify: `apps/orchestrator/src/server.ts`
- Modify: `.env.example`

**Interfaces:**
- Produces: approval, enqueue, status, and recovery endpoints.
- Consumes: authenticated reviewer identity and publishing repository.

- [ ] **Step 1: Write failing authorization tests**

```ts
it('does not accept reviewer identity from the request body', async () => {
  const response = await app.inject({
    method: 'POST',
    url: '/v1/campaigns/cmp-1/versions/1/approve',
    payload: { reviewerId: 'forged', platforms: ['xiaohongshu'] }
  })
  expect(response.statusCode).toBe(401)
})
```

Also test that image-review-required packages return `409`, unapproved publication returns `409`, and duplicate enqueue returns the existing job.

- [ ] **Step 2: Run and confirm failure**

Run: `pnpm vitest apps/orchestrator/test/approval-route.test.ts apps/orchestrator/test/publication-route.test.ts --run`

Expected: FAIL.

- [ ] **Step 3: Implement authenticated reviewer extraction**

Implement `ReviewerAuthenticator` with three reverse-proxy headers: `x-authenticated-user-id`, `x-authenticated-user-timestamp`, and `x-authenticated-user-signature`. Verify the signature as lowercase hex HMAC-SHA256 over `${timestamp}\n${userId}` with `AUTH_PROXY_SHARED_SECRET`, compare with `timingSafeEqual`, and reject timestamps more than 60 seconds from server time. Require `AUTH_PROXY_SHARED_SECRET` at orchestrator startup and document it in `.env.example` without a value. Strip any inbound copies of these headers at the edge proxy before it adds trusted values. Never accept reviewer ID from JSON, cookies, query parameters, or an unsigned header.

- [ ] **Step 4: Implement routes**

```text
POST /v1/campaigns/:campaignId/versions/:version/approve
POST /v1/campaigns/:campaignId/versions/:version/publish
GET  /v1/publication-jobs/:jobId
POST /v1/publication-jobs/:jobId/auth-recovered
POST /v1/connectors/:platform/recheck
```

`approve` creates an immutable approval. `publish` enqueues only approved platforms. Recovery routes require an authenticated operator and a passing connector check.

- [ ] **Step 5: Add audit events**

Record approval, enqueue, claim, connector call start/end, state transition, recovery, and operator identity. Do not record content bodies, prompts, tokens, cookies, QR codes, or image base64.

- [ ] **Step 6: Run route and full TypeScript checks**

Run: `pnpm test && pnpm typecheck`

Expected: PASS.

- [ ] **Step 7: Commit publishing routes**

```bash
git add apps/orchestrator/src/routes apps/orchestrator/src/auth apps/orchestrator/test
git commit -m "feat: add approval-gated publishing API"
```

---

### Task 8: Build the dedicated publisher Worker process

**Files:**
- Create: `apps/publisher-worker/package.json`
- Create: `apps/publisher-worker/tsconfig.json`
- Create: `apps/publisher-worker/src/config.ts`
- Create: `apps/publisher-worker/src/connector-registry.ts`
- Create: `apps/publisher-worker/src/main.ts`
- Test: `apps/publisher-worker/test/worker-loop.test.ts`
- Modify: `.env.example`

**Interfaces:**
- Consumes: queued jobs and private connector endpoints.
- Produces: a long-running process that claims one job at a time and reports health.

- [ ] **Step 1: Write a failing Worker-loop test**

Use fake timers and an in-memory repository. Assert that the loop claims a due job, executes it once, waits when none are available, and stops cleanly on abort.

- [ ] **Step 2: Run and confirm failure**

Run: `pnpm vitest apps/publisher-worker/test/worker-loop.test.ts --run`

Expected: FAIL.

- [ ] **Step 3: Implement validated Worker configuration**

Require:

```text
PUBLISHING_DB_PATH
ARTIFACT_ROOT
WECHATSYNC_MCP_SSE_URL
XHS_MCP_BASE_URL
PUBLISHER_WORKER_ID
XHS_VISIBILITY
```

Default no endpoint. Reject public-host endpoints unless explicitly allowlisted by deployment policy. Use `仅自己可见` in staging and require an explicit production configuration change for `公开可见`.

- [ ] **Step 4: Implement the Worker loop**

Claim one job, execute, persist final state, then claim the next. Use an abort signal for shutdown. Do not process two jobs for the same platform account concurrently.

- [ ] **Step 5: Add a local health listener**

Expose process health, database reachability, and connector states on a private local endpoint. Do not expose tokens, service URLs, usernames, browser profile paths, or campaign content.

- [ ] **Step 6: Run Worker tests**

Run: `pnpm vitest apps/publisher-worker/test/worker-loop.test.ts --run && pnpm typecheck`

Expected: PASS.

- [ ] **Step 7: Commit the publisher Worker**

```bash
git add apps/publisher-worker .env.example
git commit -m "feat: add dedicated publication worker"
```

---

### Task 9: Define isolated deployment boundaries and license handling

**Files:**
- Create: `infra/publishing/compose.example.yaml`
- Create: `infra/publishing/README.md`
- Create: `infra/publishing/egress-policy.md`
- Create: `THIRD_PARTY_NOTICES.md`

**Interfaces:**
- Consumes: external Wechatsync and Xiaohongshu MCP deployments.
- Produces: reproducible service boundaries without bundling browser cookies into the application.

- [ ] **Step 1: Define four service boundaries**

The example deployment contains:

```text
orchestrator       no platform cookies; internal API only
publisher-worker   no browser cookies; talks to connector services
wechatsync-worker  dedicated Chrome profile and extension; MCP bridge only
xhs-worker         dedicated Xiaohongshu browser profile; REST service only
```

Mount separate persistent browser-profile volumes. Do not share them with the orchestrator or each other.

- [ ] **Step 2: Restrict networking**

Allow the orchestrator to reach the database and image Worker. Allow the publisher Worker to reach only Wechatsync MCP and Xiaohongshu MCP. Allow each connector Worker to reach only its target platform plus required static/CDN hosts. Use VPN or encrypted tunnel because Wechatsync’s bridge token may otherwise travel in plaintext.

- [ ] **Step 3: Document third-party license boundaries**

Record actual checked versions and licenses before deployment. Treat Wechatsync as a separate external service and do not copy its adapter code. Resolve the repository/package license inconsistency through legal review before distribution. Record Xiaohongshu MCP’s Apache-2.0 notices. Disable Wechatsync analytics configuration and block analytics egress.

- [ ] **Step 4: Validate compose configuration**

Run: `docker compose -f infra/publishing/compose.example.yaml config`

Expected: valid configuration with no secrets embedded and no shared browser-profile volume.

- [ ] **Step 5: Commit deployment boundaries**

```bash
git add infra/publishing THIRD_PARTY_NOTICES.md
git commit -m "docs: define isolated publishing deployment"
```

---

### Task 10: Add connector health monitoring and dedicated-account smoke tests

**Files:**
- Create: `packages/publishing/src/health/monitor.ts`
- Create: `packages/publishing/test/health/monitor.test.ts`
- Create: `scripts/smoke/wechatsync-drafts.ts`
- Create: `scripts/smoke/xiaohongshu-private-note.ts`
- Create: `docs/publishing.md`

**Interfaces:**
- Consumes: connector health/auth interfaces and dedicated test accounts.
- Produces: health state, alerts, and opt-in platform smoke tests.

- [ ] **Step 1: Write a failing health-transition test**

```ts
it('requires two consecutive passes before recovering an unhealthy adapter', async () => {
  const monitor = new ConnectorHealthMonitor({ passesRequiredForRecovery: 2 })
  monitor.record('zhihu', unhealthy())
  monitor.record('zhihu', healthy())
  expect(monitor.status('zhihu')).toBe('unhealthy')
  monitor.record('zhihu', healthy())
  expect(monitor.status('zhihu')).toBe('healthy')
})
```

- [ ] **Step 2: Run and confirm failure**

Run: `pnpm vitest packages/publishing/test/health/monitor.test.ts --run`

Expected: FAIL.

- [ ] **Step 3: Implement monitored health states**

Track `healthy`, `auth_required`, `unhealthy`, and `unknown`. Alert on state changes. Require two consecutive healthy checks before automated jobs resume. Never log usernames returned by account endpoints.

- [ ] **Step 4: Add opt-in smoke scripts**

Wechatsync script:

- checks extension connectivity;
- checks auth for `zhihu`, `weixin`, and `csdn`;
- submits a uniquely titled minimal draft to each dedicated test account;
- requires `draftOnly: true`;
- reports edit URLs for operator cleanup.

Xiaohongshu script:

- checks health and login;
- requires `XHS_SMOKE_VISIBILITY=仅自己可见`;
- publishes a uniquely titled one-image note only when `RUN_PLATFORM_SMOKE_TESTS=1`;
- never runs in normal CI.

- [ ] **Step 5: Document incident procedures**

Cover auth expiry, disconnected extension, browser risk-control, unknown publish outcome, platform UI/API drift, duplicate reconciliation, disabling a connector, and manually requeueing only after confirmation.

- [ ] **Step 6: Run all offline checks**

Run:

```bash
pnpm test
pnpm typecheck
docker compose -f infra/publishing/compose.example.yaml config
```

Expected: PASS. Do not run live smoke scripts without dedicated accounts and explicit environment flags.

- [ ] **Step 7: Commit health monitoring and operations docs**

```bash
git add packages/publishing/src/health packages/publishing/test/health scripts/smoke docs/publishing.md
git commit -m "test: add publishing health and smoke checks"
```

---

### Task 11: Run the full approval-to-publication acceptance suite

**Files:**
- Create: `apps/orchestrator/test/publication-flow.e2e.test.ts`
- Create: `fixtures/publication/passing-campaign-package.json`
- Create: `fixtures/publication/changed-campaign-package.json`

**Interfaces:**
- Consumes: all three plans.
- Produces: offline end-to-end assurance with fake connectors.

- [ ] **Step 1: Write the successful acceptance test**

The test must:

1. Load a quality-passed package.
2. Approve all four platforms as an authenticated reviewer.
3. Enqueue four jobs.
4. Execute each through fake connectors.
5. Assert three draft results and one direct Xiaohongshu result.
6. Re-submit the publish request.
7. Assert the database still contains exactly four jobs and each connector was called once.

- [ ] **Step 2: Write rejection acceptance tests**

Verify no connector is called when:

- image quality requires review;
- package hash changed after approval;
- platform is absent from approval;
- auth is missing;
- connector is unhealthy;
- a successful idempotency key already exists.

- [ ] **Step 3: Run the full suite**

Run:

```bash
pnpm test
pnpm typecheck
uv run --project services/image-worker pytest -m "not real_model" -q
uv run --project services/image-worker ruff check .
uv run --project services/image-worker mypy services/image-worker/src
```

Expected: PASS with no live platform or public AI calls.

- [ ] **Step 4: Commit the final acceptance suite**

```bash
git add apps/orchestrator/test/publication-flow.e2e.test.ts fixtures/publication
git commit -m "test: verify approval-to-publication workflow"
```

## Plan 3 Completion Gate

Production rollout is blocked until:

- Every publication has an immutable human approval record.
- Artifact hashes are rechecked immediately before connector calls.
- Duplicate publish requests result in one connector call per platform.
- Wechatsync returns `draftOnly: true` for Zhihu, WeChat, and CSDN test accounts.
- Xiaohongshu direct publication is tested first with `仅自己可见` on a dedicated account.
- Unknown direct-publish outcomes require manual reconciliation and are never automatically retried.
- Browser cookies remain only inside connector Worker profiles.
- Wechatsync analytics are disabled and blocked at egress.
- Third-party versions and licenses are reviewed and recorded.
- Adapter health monitoring can suspend and recover each platform independently.
