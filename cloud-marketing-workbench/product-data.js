(function exposeProductData(root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.CloudMarketingData = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function createProductData() {
  const SOURCES = Object.freeze([
    { id: 'baizhi', name: '百智云', description: '百智云产品目录' },
    { id: 'baichuan', name: '百川云', description: '百川云产品目录' }
  ]);

  // 第一批爬取资料以结构化快照展示；稳定 ID 用于兼容既有生成内容与页面跳转状态。
  const PRODUCTS = Object.freeze([
    {
      id: 'baizhi-01',
      sourceId: 'baizhi',
      name: 'MonkeyScan',
      summary: '更懂代码上下文的 AI 代码审计与源码漏洞扫描工具。',
      positioning: '面向独立开发者、研发团队与安全人员的上线前代码安全复查工具，帮助定位真正值得修复的安全漏洞。',
      functionText: '支持连接 GitHub 仓库或上传 ZIP 源码包，结合传统静态分析、AI 上下文理解与多 Agent 交叉验证，输出漏洞位置、成因、影响范围和修复建议。',
      targetUsers: ['独立开发者与小团队', '企业研发与安全团队', '开源维护者与第三方验收人员'],
      capabilities: ['跨文件理解代码调用关系', 'SAST 与 AI 联合分析', '多 Agent 交叉验证', '漏洞成因、影响与修复建议'],
      scenarios: ['AI 代码上线前复查', '开源组件引入评估', '陌生代码库接手', '第三方源码安全验收'],
      highlights: ['无需本地部署', '支持 GitHub 仓库和 ZIP 源码包', '扫描任务在独立环境中执行'],
      sourceUrl: 'https://monkeyscan-ai.com/'
    },
    {
      id: 'baizhi-02',
      sourceId: 'baizhi',
      name: 'MonkeyCode',
      summary: '面向真实工程研发的在线 AI 智能开发平台。',
      positioning: '面向专业开发者与研发团队，让 AI 在独立开发环境中参与需求理解、任务规划、代码实现和验证。',
      functionText: '用户可通过自然语言描述研发任务并选择目标代码仓库，在隔离环境中查看 AI 的需求拆解、执行计划、文件变更和完整执行过程。',
      targetUsers: ['专业开发者', '研发团队', '需要工程级 AI 协作的项目负责人'],
      capabilities: ['自然语言研发任务输入', '需求理解与任务拆解', '独立开发环境执行', '实时文件变更与过程回溯'],
      scenarios: ['工程需求实现', '代码修改与验证', '项目调研与原型开发', '多任务并行研发'],
      highlights: ['任务环境相互隔离', '执行过程透明可介入', '支持代码仓库和开发配置接入'],
      sourceUrl: 'https://monkeycode-ai.com/'
    },
    {
      id: 'baichuan-01',
      sourceId: 'baichuan',
      name: '雷池 WAF 社区版',
      summary: '简单、好用、强大的免费 Web 应用防火墙。',
      positioning: '面向网站管理员、开发者与中小团队的社区版 WAF，以反向代理方式接入，为 Web 站点提供开箱即用的攻击防护。',
      functionText: '基于智能语义检测能力识别并拦截 Web 攻击，同时提供 Bot 与恶意采集防护、访问限制、自定义规则和攻击日志等安全能力。',
      targetUsers: ['网站管理员', '开发与运维人员', '中小企业和开源项目团队'],
      capabilities: ['Web 攻击检测与拦截', 'Bot 与恶意采集防护', 'CC 与访问频率限制', '自定义规则和攻击日志'],
      scenarios: ['公网网站安全防护', 'API 接口防护', '反爬虫与自动化攻击防护', '中小团队低成本安全建设'],
      highlights: ['社区版免费使用', '反向代理方式接入', '智能语义检测', '开箱即用并支持灵活配置'],
      sourceUrl: 'https://rivers.chaitin.cn/product/co2hvtla60nc73dirk3g'
    }
  ]);

  const PLATFORMS = Object.freeze([
    { id: 'xiaohongshu', name: '小红书' },
    { id: 'wechat', name: '微信公众号' },
    { id: 'bilibili', name: 'BiliBili' },
    { id: 'zhihu', name: '知乎' }
  ]);

  function findProduct(productId) {
    return PRODUCTS.find((product) => product.id === productId) || null;
  }

  function getProductsBySource(sourceId) {
    return PRODUCTS.filter((product) => product.sourceId === sourceId);
  }

  function createGeneratedContent(productId, revision) {
    const product = findProduct(productId);
    if (!product) throw new Error('未知演示产品');
    const version = Number.isInteger(revision) && revision > 0 ? revision : 1;
    return {
      xiaohongshu: {
        title: `${product.name}上手指南`.slice(0, 20),
        copy: `${product.name}是一项演示产品。本条演示文案围绕“${product.functionText}”展开，说明使用场景、核心流程和内容价值。界面中的文字仅用于验证营销内容生成、编辑、保存和再次生成等交互，不代表真实产品承诺。使用者可在此基础上替换为经过业务、法务与品牌审核的正式材料，再进入实际发布流程。发布前请核对标题、产品功能、适用范围和视觉素材，并针对目标渠道调整表达方式，确保信息清楚、准确且可追溯。`,
        imageVersion: version
      },
      general: {
        title: `${product.name}能力概览`.slice(0, 20),
        copy: `${product.name}用于演示云产品营销内容的完整工作流。其产品定位为：${product.positioning}核心能力包括${product.capabilities.join('、')}。本段内容用于验证长文案编辑、保存、重新生成和图片版本更新，不构成正式产品承诺。正式使用时，应由产品负责人补充准确能力边界，由市场团队统一品牌表达，并由合规人员确认对外信息。发布前还需根据小红书、微信公众号、BiliBili 和知乎的内容规范分别调整标题、段落结构、图片比例和链接策略。当前原型不会调用真实生成服务，也不会向任何外部平台提交数据。在演示流程中，用户先从产品中心选择百智云或百川云，再查看经提炼的产品资料，随后生成小红书与通用平台两套内容。标题需保持在二十字以内，正文允许按渠道语境编辑，图片仅用于展示版本变化。保存后，内容会进入统一资产列表，并可选择小红书、微信公众号、BiliBili 或知乎进行模拟发布。平台在登录前不可选择，登录后可单独发布或多选后一键提交。所有状态仅保存在当前浏览器，不会上传。正式接入动态资料时应保留产品 ID 的稳定性，并逐项核验产品定位、能力描述、品牌语气、法律声明和渠道格式，确保不同页面引用同一份经审核资料。`,
        imageVersion: version,
        imageCount: 3
      }
    };
  }

  return { SOURCES, PRODUCTS, PLATFORMS, findProduct, getProductsBySource, createGeneratedContent };
});
