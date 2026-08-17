from __future__ import annotations

# This snapshot mirrors the three reviewed products shown by the frontend and bounds all generated claims.

PRODUCTS = (
    {
        "id": "baizhi-01",
        "source_id": "baizhi",
        "name": "MonkeyScan",
        "official_url": "https://monkeyscan-ai.com/",
        "summary": "更懂代码上下文的 AI 代码审计与源码漏洞扫描工具。",
        "positioning": "面向独立开发者、研发团队与安全人员的上线前代码安全复查工具，帮助定位真正值得修复的安全漏洞。",
        "function_text": "支持连接 GitHub 仓库或上传 ZIP 源码包，结合传统静态分析、AI 上下文理解与多 Agent 交叉验证，输出漏洞位置、成因、影响范围和修复建议。",
        "target_users": ["独立开发者与小团队", "企业研发与安全团队", "开源维护者与第三方验收人员"],
        "capabilities": ["跨文件理解代码调用关系", "SAST 与 AI 联合分析", "多 Agent 交叉验证", "漏洞成因、影响与修复建议"],
        "theme": {"primary": "#3f46d7", "accent": "#22d3c5", "concept": "代码扫描、风险节点、跨文件关联"},
    },
    {
        "id": "baizhi-02",
        "source_id": "baizhi",
        "name": "MonkeyCode",
        "official_url": "https://monkeycode-ai.com/",
        "summary": "面向真实工程研发的在线 AI 智能开发平台。",
        "positioning": "面向专业开发者与研发团队，让 AI 在独立开发环境中参与需求理解、任务规划、代码实现和验证。",
        "function_text": "用户可通过自然语言描述研发任务并选择目标代码仓库，在隔离环境中查看 AI 的需求拆解、执行计划、文件变更和完整执行过程。",
        "target_users": ["专业开发者", "研发团队", "需要工程级 AI 协作的项目负责人"],
        "capabilities": ["自然语言研发任务输入", "需求理解与任务拆解", "独立开发环境执行", "实时文件变更与过程回溯"],
        "theme": {"primary": "#2563eb", "accent": "#8b5cf6", "concept": "模块化开发环境、任务流、代码协作"},
    },
    {
        "id": "baichuan-01",
        "source_id": "baichuan",
        "name": "雷池 WAF 社区版",
        "official_url": "https://rivers.chaitin.cn/product/co2hvtla60nc73dirk3g",
        "summary": "简单、好用、强大的免费 Web 应用防火墙。",
        "positioning": "面向网站管理员、开发者与中小团队的社区版 WAF，以反向代理方式接入，为 Web 站点提供开箱即用的攻击防护。",
        "function_text": "基于智能语义检测能力识别并拦截 Web 攻击，同时提供 Bot 与恶意采集防护、访问限制、自定义规则和攻击日志等安全能力。",
        "target_users": ["网站管理员", "开发与运维人员", "中小企业和开源项目团队"],
        "capabilities": ["Web 攻击检测与拦截", "Bot 与恶意采集防护", "CC 与访问频率限制", "自定义规则和攻击日志"],
        "theme": {"primary": "#075985", "accent": "#16a56a", "concept": "网关、防护屏障、流量过滤"},
    },
)


def find_product(product_id: str) -> dict | None:
    return next((product for product in PRODUCTS if product["id"] == product_id), None)
