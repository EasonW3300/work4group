# 云产品营销内容工作台

本项目通过 FastAPI 同源托管现有前端，使用 SQLite 保存营销内容版本、生成任务和 AI 助手对话，图片文件保存在 `backend/data/assets/`。

## 本地运行

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn backend.api:app --reload --port 8000
```

然后访问 `http://127.0.0.1:8000/`。将 `CLOUD_MARKETING_PROVIDER` 设为 `mock` 可进行不调用网络的离线演示。

当前推荐配置使用千问：`qwen-flash` 生成和审核文本，`qwen-image-3.0` 生成图片，`qwen3-vl-flash` 执行图片与图文综合审核。只需在工作区 `.env` 的 `DASHSCOPE_API_KEY` 中填写阿里云百炼 API Key；Key 只由后端读取。也可以把 Provider 切换回 `openai` 并配置 `OPENAI_API_KEY`。

常规测试不调用网络：

```bash
.venv/bin/pytest -q
```

真实千问 API 冒烟测试应仅在确认产生费用后显式运行：

```bash
RUN_QWEN_SMOKE=1 .venv/bin/pytest -q tests/test_qwen_smoke.py
```

OpenAI 冒烟测试仍由 `RUN_OPENAI_SMOKE=1` 控制。

生成链路会同时保留最终 PNG 和可审计的 SVG 模板伴随文件；SQLite 记录模型、Prompt、哈希、父版本和质量报告。

所有模型生成与 AI 助手调整都依次经过文案、图片和图文综合审核；任一层最终失败不会创建新草稿。内容库预览右上角“复制”可将两个已保存渠道导出为图片与 Word 素材文件夹，不支持目录选择时自动下载 ZIP。

## Prompt 与审核规则维护

文案、图片和三类审核 Prompt 都位于 `prompts/`，由 `prompts/manifest.json` 统一声明名称、阶段、版本和必填变量。服务启动时会校验全部模板；文件缺失、变量不一致或版本为空都会阻止启动。

修改模板时按以下流程操作：

1. 编辑 `prompts/` 下对应的 Markdown 文件。
2. 如果修改会影响模型语义或输出契约，同时提升 `prompts/manifest.json` 中对应模板的版本。
3. 启动服务前运行 `.venv/bin/pytest -q tests/test_prompt_registry.py`。
4. 任务完成后访问 `/prompt-audit.html?job=<job_id>`，核对实际 Prompt、模型原始响应、解析结果和各层审核报告。

内部审计页面当前没有独立权限控制，只适用于项目现有的单机、单用户运行方式。

## 模型与审核配置

| 环境变量 | 默认值或回退 | 有效范围/用途 |
|---|---|---|
| `CLOUD_MARKETING_TEXT_MODEL` | `gpt-5.6-terra` | 兼容的默认文本模型 |
| `CLOUD_MARKETING_IMAGE_MODEL` | `gpt-image-2` | 图片生成模型 |
| `CLOUD_MARKETING_VISION_MODEL` | `qwen3-vl-flash` | 兼容的默认视觉模型 |
| `CLOUD_MARKETING_COPY_MODEL` | 回退到文本模型 | 文案生成模型 |
| `CLOUD_MARKETING_COPY_REVIEW_MODEL` | 回退到文本模型 | COPY Review 模型 |
| `CLOUD_MARKETING_VISUAL_REVIEW_MODEL` | 千问回退到视觉模型；OpenAI 回退到文本模型 | VISUAL Review 模型 |
| `CLOUD_MARKETING_BUNDLE_REVIEW_MODEL` | 千问回退到视觉模型；OpenAI 回退到文本模型 | BUNDLE Review 模型 |
| `CLOUD_MARKETING_COPY_REVIEW_THRESHOLD` | `80` | `0–100` |
| `CLOUD_MARKETING_VISUAL_COMMERCIAL_THRESHOLD` | `80` | `0–100` |
| `CLOUD_MARKETING_VISUAL_RELEVANCE_THRESHOLD` | `85` | `0–100` |
| `CLOUD_MARKETING_BUNDLE_REVIEW_THRESHOLD` | `80` | `0–100` |
| `CLOUD_MARKETING_MAX_REVIEW_ATTEMPTS` | `3` | `1–5` |

分数或轮数无法解析、或超出有效范围时，服务会在启动阶段直接报错。“禁止自动审核”仍只跳过 COPY Review 和 VISUAL Review，BUNDLE Review 始终执行。

## 手机号统计与二维码入口

跟踪链路支持三个内置产品以及 `xiaohongshu`、`wechat` 两个平台。SQLite 是手机号统计的唯一真源；`backend/data/leads.xlsx` 是每次有效提交后从 SQLite 全量重建的派生文件。Excel 正被占用或写入失败时，手机号记录仍会保留，接口返回 `excel_synced: false`，下一次提交或服务启动会再次尝试重建。

本地开发沿用默认地址即可：

```dotenv
CLOUD_MARKETING_PUBLIC_BASE_URL=http://127.0.0.1:8000
CLOUD_MARKETING_QR_CODE_DIR=backend/data/qrcodes
CLOUD_MARKETING_LEAD_EXPORT_PATH=backend/data/leads.xlsx
```

`CLOUD_MARKETING_PUBLIC_BASE_URL` 会写入二维码。除 `localhost`、`127.0.0.1` 和 `::1` 外，其他地址必须使用 HTTPS；正式扫码验收前应将其设为手机可访问的公网 HTTPS 地址并重启服务。二维码和已有记录按照生成时的 URL 保持不变，如需切换域名，应使用新的 `source` 生成新记录。

### 创建与使用二维码

创建二维码：

```bash
curl -X POST http://127.0.0.1:8000/api/tracking/qrcodes \
  -H 'Content-Type: application/json' \
  -d '{"product_id":"baizhi-01","platform_id":"xiaohongshu","source":"pub_demo_001"}'
```

同一 `product_id + platform_id + source` 会始终返回同一条记录。`source` 必须匹配 `^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$`，建议使用第二部分发布记录 ID；在发布模块尚未落表时也可以使用稳定、唯一的来源字符串。HTTP 响应只包含二维码的 `image_url`，不会暴露服务器文件路径。

手机扫码后进入 `/lead.html`。页面会根据 `qr`、`product`、`platform`、`source` 四个参数向后端复核上下文，合法手机号提交成功后跳转到产品快照中的官方地址。相同二维码和手机号重复提交返回 `duplicate`，不会增加统计行。接口和页面响应只显示类似 `138****8000` 的脱敏号码。

Excel 固定列为：`手机号｜产品名｜社交平台名｜来源｜提交时间`。提交时间使用 SQLite 中的 UTC ISO 8601 时间。

### 与第二、第四部分交接

第二部分在生成发布记录后，向二维码接口传递以下稳定字段：

```json
{
  "product_id": "baizhi-01",
  "platform_id": "xiaohongshu",
  "source": "pub_demo_001"
}
```

第四部分需要把二维码文件合入发布素材时，直接调用 Python 内部接口；它返回二维码文件 `Path`、落地 URL 和二维码记录 ID：

```python
qr_path, landing_url, qr_id = tracking_service.get_publish_asset(
    product_id="baizhi-01",
    platform_id="xiaohongshu",
    source="pub_demo_001",
)
```

跳转官网地址由后端产品白名单决定，不接受客户端传入 URL。当前模块不包含二维码叠图、真实社交平台发布、权限体系或正式公网部署。

### 测试

核心模块测试：

```bash
.venv/bin/pytest -q tests/test_lead_tracking.py tests/test_api_integration.py
```

测试覆盖手机号校验与脱敏、上下文防篡改、二维码幂等和 ZXing 反向解码、PNG 尺寸与静区、SQLite 去重、Excel 内容、同步失败恢复以及落地页安全渲染。完整回归仍使用：

```bash
.venv/bin/pytest -q tests
```
