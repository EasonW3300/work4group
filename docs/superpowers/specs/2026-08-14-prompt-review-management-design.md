# Prompt 与 Review 规则管理设计

- 日期：2026-08-14
- 状态：已实施，待合并
- 对应 Issue：https://github.com/EasonW3300/work4group/issues/1
- 实施分支：`codex/prompt-review-management`

## 1. 背景

当前工作台已经将小红书文案、通用文案和图片生成 Prompt 放在独立 Markdown 文件中，并在图片资产与审核报告中保存部分模型信息。但是 COPY、VISUAL、BUNDLE Review Prompt 仍写在 `backend/providers.py` 中，模板版本、审核阈值、重试次数、模型选择和模型原始响应也没有统一管理。

本设计完成 `TODOLIST.md` 第 3 个模块，在不更换现有 FastAPI、SQLite 和原生 JavaScript 架构的前提下，为生成与审核调用建立统一的模板、配置和审计机制。

## 2. 目标

完成后，每次文案生成、图片生成和审核调用都可以回答以下问题：

- 使用了哪个模板和哪一版规则；
- 实际发送给模型的完整 Prompt 是什么；
- 使用了哪个 Provider 和模型；
- 模型返回了什么原始结果；
- 结构化解析结果和最终审核结论是什么；
- 调用在哪一轮发生，成功还是失败；
- 该调用属于哪个任务、营销活动、内容版本和审核报告。

系统同时应保持现有生成、重新生成、图片单独重新生成、AI 助手调整、人工保存和导出行为兼容。

## 3. 非目标

本阶段不实现：

- 在线编辑、发布、审批或回滚 Prompt；
- 产品资料抓取；
- OCR、感知哈希或新的图片质量算法；
- 新的持久化任务队列；
- 用户登录和权限体系；
- 真实社交平台发布；
- 通用运营管理后台。

内部审计页面在当前单用户模式下只表示内部工具，不代表已经具备访问控制。权限保护由 `TODOLIST.md` 第 6 个模块负责。

## 4. 总体架构

```text
CampaignService
      │
      ▼
PromptRegistry ── 加载、校验和版本化 Markdown 模板
      │
      ▼
PromptRenderer ── 注入产品、渠道、内容和审核上下文
      │
      ▼
ModelProvider ── 调用 Mock、OpenAI 或千问并返回标准结果
      │
      ▼
PromptAuditRepository ── 保存 Prompt、模型、原始响应和解析结果
```

### 4.1 PromptRegistry

`PromptRegistry` 负责：

- 读取 `cloud-marketing-workbench/prompts/manifest.json`；
- 加载清单声明的 Markdown 文件；
- 校验模板名称、阶段、版本、文件路径和必填变量；
- 拒绝重复名称、空版本、缺失文件、未知变量和未声明变量；
- 向调用方提供不可变的模板定义。

所有模板集中到 `cloud-marketing-workbench/prompts/`：

- `copy-xiaohongshu.md`
- `copy-general.md`
- `image-poster.md`
- `review-copy.md`
- `review-visual.md`
- `review-bundle.md`

现有三个生成模板迁入该目录，内容保持兼容；三个审核模板从 Provider 代码迁出。

### 4.2 PromptRenderer

`PromptRenderer` 使用统一的 `{{VARIABLE_NAME}}` 占位符格式。它负责：

- 校验调用上下文是否包含所有必填变量；
- 将变量替换为已归一化的字符串或 JSON；
- 渲染后检查是否仍有未替换占位符；
- 返回完整 Prompt 以及模板名称、阶段和版本。

产品快照、模型审核输入等结构化数据统一使用 `json.dumps(..., ensure_ascii=False)` 注入，避免手工拼接产生含义不一致。

### 4.3 ModelProvider

Provider 不再拥有或拼接 COPY、VISUAL、BUNDLE Review Prompt，只负责：

- 接收已经渲染好的 Prompt；
- 调用对应文本、图片或视觉模型；
- 返回标准化的 `ModelCallResult`；
- 保留原始响应和解析后的结果；
- 报告实际使用的模型与可审计元数据。

`ModelCallResult` 至少包含：

- `model`
- `raw_response`
- `parsed`
- `metadata`

Mock Provider 也返回相同结构，确保常规测试能够完整覆盖审计流程。

### 4.4 PromptAuditRepository

`PromptAuditRepository` 管理模型调用审计记录。审计记录必须在模型调用前创建；如果无法写入审计记录，则不允许继续调用模型，以避免出现不可追踪的付费调用。

## 5. 模板清单与版本规则

`manifest.json` 中每个模板包含：

```json
{
  "name": "review.copy",
  "stage": "COPY_REVIEW",
  "version": "1.0.0",
  "file": "review-copy.md",
  "required_variables": ["CHANNEL", "PRODUCT_JSON", "TITLE", "COPY"]
}
```

模板版本使用显式字符串。修改会影响模型语义或输出契约的模板内容时必须提升版本；仅修正文档注释而不改变实际 Prompt 时可以保持版本不变。

服务创建应用对象时加载并校验整个 Registry。任何模板配置错误都阻止服务启动，而不是等到生成任务执行中途才失败。

## 6. 配置设计

`Settings` 增加以下配置及安全默认值：

| 配置 | 默认值 |
|---|---:|
| 文案审核通过分数 | 80 |
| 图片商业完成度分数 | 80 |
| 图片相关性分数 | 85 |
| 图文综合审核分数 | 80 |
| 最大生成审核轮数 | 3 |

分数只能位于 `0–100`，最大轮数只能位于 `1–5`。环境变量值无法解析或超出范围时，服务启动失败并报告具体配置项。

模型配置按调用职责拆分：

- 文案生成模型；
- 图片生成模型；
- COPY Review 模型；
- VISUAL Review 模型；
- BUNDLE Review 模型。

为保持兼容，未设置新环境变量时采用现有配置回退：

- 文案生成和 COPY Review 回退到 `CLOUD_MARKETING_TEXT_MODEL`；
- 图片生成继续使用 `CLOUD_MARKETING_IMAGE_MODEL`；
- 千问的 VISUAL 和 BUNDLE Review 回退到 `CLOUD_MARKETING_VISION_MODEL`；OpenAI 为保持原有调用兼容性回退到 `CLOUD_MARKETING_TEXT_MODEL`；
- Mock Provider 使用固定 Mock 模型名。

`.env.example` 和 README 需要说明新增环境变量、默认回退和有效范围。

## 7. 模型调用与审计数据流

单次调用流程：

```text
加载模板
→ 校验上下文
→ 渲染完整 Prompt
→ 插入 STARTED 审计记录
→ 调用 Provider
→ 保存原始响应
→ 解析和验证结构化结果
→ 更新为 SUCCEEDED 或 FAILED
→ CampaignService 判断通过、重试或结束
```

模型调用异常、无效 JSON、输出字段缺失或审核契约不满足时，审计记录更新为 `FAILED`，并保存能够安全记录的错误类型与错误信息。

### 7.1 自动审核兼容规则

- “禁止自动审核”只跳过 COPY 和 VISUAL；
- BUNDLE Review 始终执行；
- 图片单独重新生成继续跳过 COPY Review；
- 手工保存不触发新的模型审核；
- 审核重试根据 `issue_source` 只重新生成需要修正的部分；
- 达到最大轮数后不创建新草稿；
- 现有版本、父版本和已保存版本指针语义不变。

### 7.2 原始结果保存边界

- 文本生成和审核调用保存模型原始文本以及解析后的 JSON；
- 图片调用不把 Base64 或二进制图片写入 SQLite；
- 图片调用只保存经过清理的响应元数据、最终资产 ID、文件哈希和尺寸；
- 不保存 API Key、Authorization Header、Cookie 或其他认证信息；
- 千问短期图片下载地址不作为长期审计数据保存；
- 审计 Prompt 可以包含产品资料和用户调整要求，这是内部页面预期展示的数据。

## 8. 数据库设计

新增 `prompt_executions` 表：

| 字段 | 作用 |
|---|---|
| `id` | 调用记录 ID |
| `job_id` | 生成任务，可为空 |
| `campaign_id` | 营销活动 |
| `version_id` | 最终内容版本，可在成功创建版本后回填 |
| `review_report_id` | 审核报告，可在报告创建后回填 |
| `stage` | 生成或审核阶段 |
| `attempt` | 当前轮次 |
| `template_name` | 模板名称 |
| `template_version` | 模板版本 |
| `rendered_prompt` | 实际 Prompt |
| `provider` | Provider |
| `model` | 实际模型 |
| `status` | `STARTED`、`SUCCEEDED` 或 `FAILED` |
| `raw_response` | 文本原始响应或清理后的图片响应元数据 |
| `parsed_response_json` | 解析后的结构化结果 |
| `error_type` | 失败类型 |
| `error_message` | 安全的失败信息 |
| `started_at` | 开始时间 |
| `finished_at` | 完成时间 |

新表引用已有记录，不要求修改 `review_reports`、`assets` 和版本表的既有字段。SQLite 初始化使用 `CREATE TABLE IF NOT EXISTS`，旧数据库可以增量获得新表，不删除或重写历史内容。

为 `job_id`、`campaign_id`、`version_id` 和 `started_at` 增加查询索引。

## 9. 内部查询 API 与页面

新增只读接口：

```text
GET /api/internal/jobs/{job_id}/audit
```

接口返回：

- 任务基本信息和最终状态；
- 按时间和轮次排序的模型调用；
- 模板名称与版本；
- 完整 Prompt；
- 原始响应和解析结果；
- 关联审核报告；
- 失败类型和错误信息。

任务不存在时返回 `404`。存在任务但没有调用记录时返回空数组，不伪造审计结果。

新增页面：

```text
/prompt-audit.html?job={job_id}
```

页面按阶段显示状态、轮次、模型、模板版本和审核分数。完整 Prompt、原始响应与解析结果默认折叠。所有模型及用户内容通过 `textContent` 呈现，禁止使用 `innerHTML` 注入不可信内容。

本阶段不把页面加入主导航；可以直接通过任务 URL 访问。统一后台入口留给运营统计模块。

## 10. 错误处理

### 10.1 模板配置错误

包括文件缺失、重复模板、空版本、无效清单、必填变量缺失和未知占位符。此类错误阻止服务启动，并指出模板及问题字段。

### 10.2 模板渲染错误

调用上下文缺少必填值或渲染后仍存在占位符时，不调用模型。已经存在任务时写入失败审计并让任务按现有错误路径结束。

### 10.3 模型及解析错误

网络、超时、无效 JSON、字段缺失和返回契约错误需要保存原始响应或可获得的安全错误信息，再进入现有重试流程。不得在错误信息中记录密钥或请求认证头。

### 10.4 审计持久化错误

无法创建 `STARTED` 记录时禁止模型调用。模型调用已经发生、但无法把结果写回审计记录时，应让任务以“审计持久化失败”结束，不能继续创建草稿或把调用报告为成功；本阶段不引入第二套日志或队列补偿系统。

## 11. 测试设计

### 11.1 模板与渲染单元测试

- Manifest 和全部 Markdown 模板校验；
- 缺失文件、重复名称、空版本和未知变量；
- 必填变量缺失；
- 中文、特殊字符和 JSON 上下文渲染；
- 渲染后不得残留占位符。

### 11.2 配置测试

- 默认阈值和默认模型回退；
- 环境变量覆盖；
- 非法数字、越界分数和越界重试轮数启动失败；
- COPY、VISUAL 和 BUNDLE 阈值边界。

### 11.3 Provider 与审计测试

- Mock、OpenAI 和千问返回统一 `ModelCallResult`；
- 成功调用保存完整审计；
- Provider 失败保存失败审计；
- JSON 解析失败保留原始响应；
- 图片调用不保存 Base64、二进制或短期下载 URL；
- API Key 与认证头不进入数据库。

### 11.4 业务兼容测试

- 最大重试轮数配置生效；
- “禁止自动审核”保持 COPY/VISUAL 跳过、BUNDLE 必执行；
- 图片单独重新生成跳过 COPY；
- 审核失败不创建草稿；
- 生成、重新生成、AI 助手调整、人工保存和导出流程保持兼容。

### 11.5 API 与页面测试

- 任务审计接口的成功、空记录和不存在场景；
- 调用排序、审核报告关联和失败信息；
- 审计页面可由 FastAPI 同源提供；
- 前端使用安全文本渲染，不执行模型返回的 HTML。

常规测试只使用 Mock，不访问网络。OpenAI 和千问冒烟测试继续由现有显式环境开关控制。

## 12. 交付顺序

1. 建立模板目录、Manifest、Registry 和 Renderer，并迁移现有生成模板；
2. 迁移三个 Review Prompt，调整 Provider 输入边界；
3. 配置审核阈值、最大轮数和各阶段模型；
4. 新增 `prompt_executions`、审计 Repository 和模型调用结果契约；
5. 接入文案、图片及三层审核调用；
6. 新增只读审计 API 和最小页面；
7. 更新 README、`.env.example` 和 TODOLIST 状态；
8. 运行全量常规测试和静态语法检查。

## 13. 验收标准

1. `backend/providers.py` 不再包含 COPY、VISUAL、BUNDLE 的完整审核 Prompt 文本。
2. 所有生成及审核模板由 Manifest 统一注册并通过启动校验。
3. 审核阈值和最大轮数不再以魔法数字散落在生成业务代码中。
4. 各调用阶段可以独立配置模型，并保持现有环境变量兼容。
5. 每个模型调用可追溯模板、版本、完整 Prompt、Provider、模型、原始响应和解析结果。
6. 失败任务仍能查询已经产生的模型调用和审核记录。
7. 禁止自动审核、图片单独重新生成、人工保存及版本语义保持不变。
8. 内部审计 API 和只读页面能够查看任务调用链，且安全呈现不可信文本。
9. 常规测试不访问网络或产生模型费用。
10. 现有测试与本模块新增测试全部通过。
