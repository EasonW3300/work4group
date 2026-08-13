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
