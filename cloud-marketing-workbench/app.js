(function exposeApplication(window, document) {
  'use strict';

  const Data = window.CloudMarketingData;
  const State = window.CloudMarketingState;
  let state;
  let activeModal = null;
  let activeModalTrigger = null;
  let modalKeyHandler = null;

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (typeof text === 'string') node.textContent = text;
    return node;
  }

  function getQuery(name) {
    return new URLSearchParams(window.location.search).get(name);
  }

  function navigate(path) {
    window.location.href = path;
  }

  function persist(nextState) {
    state = State.saveState(window.localStorage, nextState);
    return state;
  }

  // API requests are same-origin; normalized errors keep UI feedback consistent across all workflow actions.
  async function api(path, options = {}) {
    const response = await window.fetch(path, {
      headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
      ...options
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || '请求失败，请稍后重试');
    return payload;
  }

  async function pollJob(jobId, onProgress) {
    for (;;) {
      const job = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
      onProgress?.(job);
      if (job.status === 'SUCCEEDED') return job;
      if (job.status.startsWith('FAILED')) throw new Error(job.error || '生成任务失败');
      await new Promise((resolve) => window.setTimeout(resolve, 1000));
    }
  }

  function createDemoSeedState(now) {
    let seed = State.createDefaultState();
    ['baizhi-01', 'baichuan-01'].forEach((productId) => {
      const content = Data.createGeneratedContent(productId, 1);
      seed = State.generateForProduct(seed, productId, content, now);
    });
    return seed;
  }

  function showToast(message) {
    const region = document.querySelector('[data-toast-region]');
    if (!region) return;
    const toast = element('div', 'toast');
    toast.setAttribute('role', 'status');
    const copy = element('p', '', message);
    const close = element('button', 'toast-close', '×');
    close.type = 'button';
    close.setAttribute('aria-label', '关闭提示');
    toast.append(copy, close);
    region.append(toast);

    let timer = window.setTimeout(remove, 3000);
    function remove() {
      window.clearTimeout(timer);
      timer = null;
      toast.remove();
    }
    close.addEventListener('click', remove);
  }

  // Generation can take over a minute, so a persistent status layer prevents repeated submissions and premature navigation.
  function showGenerationLoading(message, autoReviewDisabled = false) {
    const existing = document.querySelector('[data-generation-loading]');
    if (existing) existing.remove();
    const backdrop = element('div', 'generation-loading-backdrop');
    backdrop.dataset.generationLoading = '';
    const panel = element('section', 'generation-loading-panel');
    panel.setAttribute('role', 'status');
    panel.setAttribute('aria-live', 'polite');
    panel.setAttribute('aria-busy', 'true');
    const spinner = element('span', 'generation-spinner');
    spinner.setAttribute('aria-hidden', 'true');
    const title = element('h2', '', '正在生成营销素材');
    const copy = element('p', '', message);
    panel.append(spinner, title, copy);
    if (autoReviewDisabled) panel.append(element('p', 'generation-review-note', '已跳过文案与图片自动审核，仍保留技术检查和图文综合审核。'));
    backdrop.append(panel);
    document.body.append(backdrop);
    return () => backdrop.remove();
  }

  function generationMessage(targets = ['image', 'title', 'copy'], channel = null) {
    const includesImage = targets.includes('image');
    const includesCopy = targets.includes('title') || targets.includes('copy');
    const imageLabel = channel === 'xiaohongshu' ? '小红书海报' : channel === 'general' ? '通用介绍图' : '海报以及介绍图';
    if (includesImage && includesCopy) return `${imageLabel}和文案正在生成，请喝杯咖啡耐心等待....`;
    if (includesImage) return `${imageLabel}正在生成，请喝杯咖啡耐心等待....`;
    return '文案正在生成，请喝杯咖啡耐心等待....';
  }

  function autoReviewDisabled() {
    return Boolean(document.querySelector('[data-disable-auto-review]')?.checked);
  }

  function getFocusable(container) {
    return Array.from(container.querySelectorAll('button:not([disabled]), a[href], input:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'));
  }

  function closeModal() {
    if (!activeModal) return;
    if (modalKeyHandler) document.removeEventListener('keydown', modalKeyHandler);
    activeModal.remove();
    activeModal = null;
    modalKeyHandler = null;
    if (activeModalTrigger && document.contains(activeModalTrigger)) activeModalTrigger.focus();
    activeModalTrigger = null;
  }

  function openModal(options) {
    closeModal();
    const root = document.querySelector('[data-modal-root]');
    if (!root) return;
    activeModalTrigger = options.trigger || document.activeElement;

    const backdrop = element('div', 'modal-backdrop');
    const panel = element('section', 'modal-panel');
    if (options.panelClass) panel.classList.add(options.panelClass);
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-modal', 'true');
    const titleId = `modal-title-${Date.now()}`;
    panel.setAttribute('aria-labelledby', titleId);

    const head = element('header', 'modal-head');
    const title = element('h2', 'modal-title', options.title);
    title.id = titleId;
    title.dataset.odId = 'modal-title';
    const close = element('button', 'icon-button', '×');
    close.type = 'button';
    close.dataset.odId = 'close-modal';
    close.setAttribute('aria-label', '关闭弹窗');
    const headActions = element('div', 'modal-head-actions');
    if (options.headerAction) headActions.append(options.headerAction);
    headActions.append(close);
    head.append(title, headActions);

    const body = element('div', 'modal-body');
    if (typeof options.content === 'string') body.textContent = options.content;
    else if (options.content) body.append(options.content);
    panel.append(head, body);
    backdrop.append(panel);
    root.append(backdrop);
    activeModal = backdrop;

    close.addEventListener('click', closeModal);
    backdrop.addEventListener('click', (event) => {
      if (event.target === backdrop) closeModal();
    });
    modalKeyHandler = (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        closeModal();
        return;
      }
      if (event.key !== 'Tab' || !activeModal) return;
      const focusable = getFocusable(panel);
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', modalKeyHandler);
    close.focus();
  }

  function activeSection(page) {
    if (page === 'home' || page === 'products' || page === 'overview') return 'products';
    if (page === 'editor' || page === 'library') return 'library';
    return 'publish';
  }

  function renderSidebar() {
    const host = document.querySelector('[data-sidebar-host]');
    if (!host) return;
    const page = document.body.dataset.page;
    const sidebar = element('aside', 'sidebar');
    sidebar.dataset.odId = 'application-sidebar';

    const brand = element('a', 'sidebar-brand');
    brand.href = 'home.html';
    brand.dataset.odId = 'sidebar-brand';
    const mark = element('span', 'sidebar-mark', 'CM');
    mark.setAttribute('aria-hidden', 'true');
    brand.append(mark, document.createTextNode('云营销工作台'));

    const nav = element('nav', 'sidebar-nav');
    nav.setAttribute('aria-label', '主导航');
    const links = [
      ['products', 'home.html', '产品中心'],
      ['library', 'content-library.html', '营销内容'],
      ['publish', 'publish.html', '社交发布']
    ];
    links.forEach(([id, href, label]) => {
      const link = element('a', `nav-link${activeSection(page) === id ? ' is-active' : ''}`, label);
      link.href = href;
      link.dataset.odId = `nav-${id}`;
      if (activeSection(page) === id) link.setAttribute('aria-current', 'page');
      nav.append(link);
    });

    const foot = element('div', 'sidebar-foot', '本地演示 · SQLite 持久化');
    foot.dataset.odId = 'prototype-label';
    sidebar.append(brand, nav, foot);
    host.replaceChildren(sidebar);
  }

  function closeMobileNavigation() {
    document.body.classList.remove('nav-open');
    const toggle = document.querySelector('[data-mobile-nav-toggle]');
    if (toggle) toggle.setAttribute('aria-expanded', 'false');
  }

  function bindMobileNavigation() {
    const toggle = document.querySelector('[data-mobile-nav-toggle]');
    const backdrop = document.querySelector('[data-mobile-nav-backdrop]');
    if (!toggle) return;
    toggle.addEventListener('click', () => {
      const open = !document.body.classList.contains('nav-open');
      document.body.classList.toggle('nav-open', open);
      toggle.setAttribute('aria-expanded', String(open));
    });
    backdrop?.addEventListener('click', closeMobileNavigation);
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && document.body.classList.contains('nav-open')) closeMobileNavigation();
    });
  }

  function initOverview() {}

  function initHome() {
    document.querySelectorAll('[data-source-id]').forEach((control) => {
      control.addEventListener('click', () => navigate(`products.html?source=${encodeURIComponent(control.dataset.sourceId)}`));
    });
    document.querySelector('[data-home-publish]')?.addEventListener('click', () => navigate('publish.html'));
  }

  function productDetails(product, trigger) {
    const content = element('div', 'product-detail-content');

    // 详情以面向用户的结构化信息呈现，不再展示内部技术架构流程图。
    const detailSections = [
      ['产品定位', product.positioning],
      ['产品功能', product.functionText],
      ['适用对象', product.targetUsers],
      ['核心能力', product.capabilities],
      ['典型场景', product.scenarios],
      ['产品亮点', product.highlights]
    ];
    detailSections.forEach(([label, value]) => {
      const section = element('section', 'product-detail-section');
      section.append(element('h3', '', label));
      if (Array.isArray(value)) {
        const list = element('ul', 'product-detail-list');
        value.forEach((item) => list.append(element('li', '', item)));
        section.append(list);
      } else {
        section.append(element('p', 'product-detail-copy', value));
      }
      content.append(section);
    });
    if (product.sourceUrl) {
      const source = element('a', 'btn btn-text', '查看资料来源');
      source.href = product.sourceUrl;
      source.target = '_blank';
      source.rel = 'noopener noreferrer';
      content.append(source);
    }
    content.append(element('p', 'demo-note', '当前内容为公开产品资料经提炼后的固定快照，正式使用前请再次核对来源。'));
    openModal({ title: product.name, content, trigger });
  }

  function initProducts() {
    const sourceId = getQuery('source');
    const source = Data.SOURCES.find((item) => item.id === sourceId);
    const grid = document.querySelector('[data-products-grid]');
    const empty = document.querySelector('[data-empty-state]');
    const sourceLabel = document.querySelector('[data-source-label]');
    if (!source || !grid) {
      if (grid) grid.hidden = true;
      if (empty) {
        empty.hidden = false;
        empty.querySelector('h2').textContent = '请选择有效的产品来源';
      }
      return;
    }

    persist({ ...state, lastVisitedSource: sourceId });
    if (sourceLabel) sourceLabel.textContent = source.name;

    async function campaignExists(productId) {
      try {
        const campaign = await api(`/api/campaigns/by-product/${encodeURIComponent(productId)}`);
        return Boolean(campaign.channels.xiaohongshu.draft && campaign.channels.general.draft);
      } catch (_error) {
        return false;
      }
    }

    async function renderProducts() {
      grid.replaceChildren();
      for (const product of Data.getProductsBySource(sourceId)) {
        const card = element('article', 'card product-card');
        card.dataset.productCard = product.id;
        card.dataset.odId = `product-card-${product.id}`;
        const badge = element('span', 'badge', '已提炼资料');
        const title = element('h3', '', product.name);
        title.dataset.odId = `product-title-${product.id}`;
        const summary = element('p', 'product-summary', product.summary);
        const positioning = element('p', 'product-positioning', product.positioning);
        const capabilities = element('ul', 'product-card-capabilities');
        product.capabilities.slice(0, 3).forEach((capability) => capabilities.append(element('li', '', capability)));
        const details = element('button', 'btn btn-text', '预览该商品详情信息');
        details.type = 'button';
        details.dataset.action = 'details';
        details.dataset.odId = `details-${product.id}`;
        details.addEventListener('click', () => productDetails(product, details));

        const actions = element('div', 'card-actions');
        const generate = element('button', 'btn btn-secondary', '生成营销内容');
        generate.type = 'button';
        generate.dataset.action = 'generate';
        generate.dataset.odId = `generate-${product.id}`;
        const preview = element('button', 'btn btn-secondary', '预览营销内容');
        preview.type = 'button';
        preview.dataset.action = 'preview';
        preview.dataset.odId = `preview-${product.id}`;
        preview.disabled = !(await campaignExists(product.id));

        generate.addEventListener('click', async () => {
          generate.disabled = true;
          preview.disabled = true;
          generate.textContent = '生成中…';
          const disableAutoReview = autoReviewDisabled();
          const hideLoading = showGenerationLoading(generationMessage(), disableAutoReview);
          try {
            const result = await api(`/api/products/${encodeURIComponent(product.id)}/campaigns`, {
              method: 'POST',
              body: JSON.stringify({ disable_auto_review: disableAutoReview })
            });
            if (result.job_id) await pollJob(result.job_id);
            hideLoading();
            showToast(`产品［${product.name}］的营销内容已生成`);
            navigate(`marketing-editor.html?product=${encodeURIComponent(product.id)}`);
          } catch (error) {
            hideLoading();
            generate.disabled = false;
            generate.textContent = '生成营销内容';
            showToast(error.message);
          }
        });
        preview.addEventListener('click', () => navigate(`marketing-editor.html?product=${encodeURIComponent(product.id)}`));
        actions.append(generate, preview);
        card.append(badge, title, summary, positioning, capabilities, details, actions);
        grid.append(card);
      }
    }
    renderProducts().catch((error) => showToast(error.message));
  }

  function channelName(channel) {
    return channel === 'xiaohongshu' ? '小红书' : '通用社交平台';
  }

  function updateEditorStatus(record) {
    const status = document.querySelector('[data-save-status]');
    if (!status) return;
    status.textContent = record?.saved_at ? `最近保存：${new Date(record.saved_at).toLocaleString('zh-CN')}` : '当前为未保存草稿';
  }

  async function renderEditorChannel(panel, channel, campaign) {
    const channelState = campaign.channels[channel].draft;
    if (!channelState) return;
    const title = panel.querySelector('[data-title-input]');
    const copy = panel.querySelector('[data-copy-input]');
    title.value = channelState.title;
    copy.value = channelState.copy;
    panel.dataset.versionId = channelState.id;
    const visualHost = panel.querySelector('[data-visual-host]');
    visualHost.replaceChildren();
    if (channelState.asset) {
      const image = element('img', 'generated-visual');
      image.src = `${channelState.asset.url}?v=${encodeURIComponent(channelState.asset.sha256)}`;
      image.alt = `${campaign.product.name}${channel === 'xiaohongshu' ? '营销海报' : '产品介绍图'}`;
      image.dataset.odId = `${channel}-image`;
      visualHost.append(image);
      try {
        await image.decode();
      } catch (_error) {
        throw new Error('新图片加载失败，请刷新页面后重试');
      }
    } else {
      visualHost.append(element('div', 'demo-visual', '当前草稿暂未生成图片'));
    }
    updateEditorStatus(campaign.channels[channel].saved);
  }

  async function initEditor() {
    const productId = getQuery('product');
    const product = Data.findProduct(productId);
    const editor = document.querySelector('[data-editor-content]');
    const empty = document.querySelector('[data-empty-state]');
    if (!product) {
      if (editor) editor.hidden = true;
      if (empty) {
        empty.hidden = false;
        empty.querySelector('h2').textContent = '未找到对应演示产品';
      }
      return;
    }
    let campaign;
    try {
      campaign = await api(`/api/campaigns/by-product/${encodeURIComponent(productId)}`);
    } catch (_error) {
      if (editor) editor.hidden = true;
      if (empty) {
        empty.hidden = false;
        empty.querySelector('h2').textContent = '请先生成该产品的营销内容';
        const link = empty.querySelector('a');
        link.href = `products.html?source=${encodeURIComponent(product.sourceId)}`;
      }
      return;
    }

    document.querySelector('[data-product-name]').textContent = product.name;
    document.querySelector('[data-back-products]').href = `products.html?source=${encodeURIComponent(product.sourceId)}`;
    document.querySelector('[data-ai-assistant]')?.addEventListener('click', (event) => openAssistant(campaign, event.currentTarget));
    document.querySelectorAll('[data-channel]').forEach((panel) => {
      const channel = panel.dataset.channel;
      const titleInput = panel.querySelector('[data-title-input]');
      const copyInput = panel.querySelector('[data-copy-input]');
      const buttons = Array.from(panel.querySelectorAll('[data-action]'));
      function setBusy(busy, label) {
        buttons.forEach((button) => { button.disabled = busy; });
        panel.classList.toggle('is-busy', busy);
        panel.dataset.busyLabel = label || '';
      }
      panel.querySelector('[data-action="save"]').addEventListener('click', async () => {
        setBusy(true, '正在保存…');
        try {
          await api(`/api/campaigns/${campaign.id}/channels/${channel}/save`, {
            method: 'PUT',
            body: JSON.stringify({ base_version_id: panel.dataset.versionId, title: titleInput.value, copy: copyInput.value })
          });
          campaign = await api(`/api/campaigns/${campaign.id}`);
          await renderEditorChannel(panel, channel, campaign);
          showToast(`［${product.name}］${channelName(channel)}营销内容已保存`);
        } catch (error) {
          showToast(error.message);
        } finally {
          setBusy(false);
        }
      });
      panel.querySelector('[data-action="regenerate-images"]').addEventListener('click', async () => {
        setBusy(true, '正在重新生成图片…');
        const disableAutoReview = autoReviewDisabled();
        const hideLoading = showGenerationLoading(generationMessage(['image'], channel), disableAutoReview);
        try {
          const result = await api(`/api/campaigns/${campaign.id}/channels/${channel}/regenerate-images`, {
            method: 'POST',
            body: JSON.stringify({ base_version_id: panel.dataset.versionId, title: titleInput.value, copy: copyInput.value, disable_auto_review: disableAutoReview })
          });
          await pollJob(result.job_id);
          campaign = await api(`/api/campaigns/${campaign.id}`);
          await renderEditorChannel(panel, channel, campaign);
          showToast(`［${product.name}］${channelName(channel)}图片已重新生成，文案保持不变`);
        } catch (error) {
          showToast(error.message);
        } finally {
          hideLoading();
          setBusy(false);
        }
      });
      panel.querySelector('[data-action="regenerate"]').addEventListener('click', async () => {
        const draft = campaign.channels[channel].draft;
        if (titleInput.value !== draft.title || copyInput.value !== draft.copy) {
          showToast('当前未保存编辑不会作为重新生成的文案输入');
        }
        setBusy(true, '正在重新生成图文…');
        const disableAutoReview = autoReviewDisabled();
        const hideLoading = showGenerationLoading(generationMessage(['image', 'title', 'copy'], channel), disableAutoReview);
        try {
          const result = await api(`/api/campaigns/${campaign.id}/channels/${channel}/regenerate`, {
            method: 'POST',
            body: JSON.stringify({ base_version_id: panel.dataset.versionId, disable_auto_review: disableAutoReview })
          });
          await pollJob(result.job_id);
          campaign = await api(`/api/campaigns/${campaign.id}`);
          await renderEditorChannel(panel, channel, campaign);
          showToast(`［${product.name}］${channelName(channel)}营销内容已重新生成`);
        } catch (error) {
          showToast(error.message);
        } finally {
          hideLoading();
          setBusy(false);
        }
      });
      renderEditorChannel(panel, channel, campaign).catch((error) => showToast(error.message));
    });
  }

  async function openAssistant(campaign, trigger) {
    const content = element('div', 'assistant-dialog');
    const messages = element('div', 'assistant-messages');
    const composer = element('form', 'assistant-composer');
    const input = element('textarea', 'assistant-input');
    input.placeholder = '例如：把小红书海报改得更克制，文案突出上线前安全复查';
    input.setAttribute('aria-label', '向 AI 调整助手发送消息');
    const send = element('button', 'btn btn-primary', '发送');
    send.type = 'submit';
    composer.append(input, send);
    content.append(messages, composer);

    function appendMessage(role, text) {
      const message = element('div', `assistant-message is-${role}`);
      message.append(element('p', '', text));
      messages.append(message);
      messages.scrollTop = messages.scrollHeight;
    }

    function appendAction(action) {
      if (!action) return;
      const card = element('section', 'assistant-action card');
      card.append(
        element('p', 'eyebrow', '待确认操作'),
        element('h3', '', `${channelName(action.channel)} · ${action.action_type}`),
        element('p', 'text-muted', action.payload.instruction),
        element('p', 'text-meta', `调整对象：${(action.payload.targets || []).join('、')}`),
        element('p', 'text-meta', `保留项：${(action.payload.preserve_fields || []).join('、') || '无'}`)
      );
      const actions = element('div', 'action-row');
      const confirm = element('button', 'btn btn-primary', '确认执行');
      const cancel = element('button', 'btn btn-secondary', '取消');
      confirm.type = cancel.type = 'button';
      confirm.addEventListener('click', async () => {
        confirm.disabled = cancel.disabled = true;
        let hideLoading = null;
        try {
          const disableAutoReview = autoReviewDisabled();
          const result = await api(`/api/chat/actions/${action.id}/confirm`, {
            method: 'POST',
            body: JSON.stringify({ disable_auto_review: disableAutoReview })
          });
          appendMessage('assistant', '已开始执行调整，完成后页面将自动刷新。');
          if (result.job_id) {
            hideLoading = showGenerationLoading(generationMessage(action.payload.targets || [], action.channel), disableAutoReview);
            await pollJob(result.job_id);
          }
          hideLoading?.();
          window.location.reload();
        } catch (error) {
          hideLoading?.();
          appendMessage('assistant', error.message);
          confirm.disabled = cancel.disabled = false;
        }
      });
      cancel.addEventListener('click', async () => {
        await api(`/api/chat/actions/${action.id}/cancel`, { method: 'POST' });
        card.remove();
        appendMessage('assistant', '已取消，本次不会修改任何内容。');
      });
      actions.append(confirm, cancel);
      card.append(actions);
      messages.append(card);
    }

    try {
      const session = await api(`/api/campaigns/${campaign.id}/chat/sessions`, { method: 'POST' });
      session.messages.forEach((message) => appendMessage(message.role, message.content));
      session.actions.filter((action) => action.status === 'PENDING').forEach(appendAction);
      composer.addEventListener('submit', async (event) => {
        event.preventDefault();
        const message = input.value.trim();
        if (!message) return;
        input.value = '';
        send.disabled = true;
        appendMessage('user', message);
        try {
          const response = await api(`/api/chat/sessions/${session.id}/messages`, { method: 'POST', body: JSON.stringify({ message }) });
          appendMessage('assistant', response.reply);
          appendAction(response.action);
        } catch (error) {
          appendMessage('assistant', error.message);
        } finally {
          send.disabled = false;
          input.focus();
        }
      });
      openModal({ title: 'AI 调整助手', content, trigger, panelClass: 'assistant-modal-panel' });
      input.focus();
    } catch (error) {
      showToast(error.message);
    }
  }

  function contentPreview(product, record, trigger) {
    const content = element('div', 'content-preview-modal');
    ['xiaohongshu', 'general'].forEach((channel) => {
      const section = element('section', 'content-preview-section');
      const title = element('h3', '', `${channelName(channel)} · 已保存版本`);
      const versionRecord = record.channels[channel].saved;
      const visualHost = element('div', 'preview-visual-host');
      if (versionRecord.asset) {
        const image = element('img', 'generated-visual');
        image.src = `${versionRecord.asset.url}?v=${encodeURIComponent(versionRecord.asset.sha256)}`;
        image.alt = `${product.name}${channelName(channel)}营销图片`;
        visualHost.append(image);
      }
      const contentTitle = element('p', 'preview-content-title', versionRecord.title);
      const copy = element('p', 'channel-copy-preview', versionRecord.copy);
      const version = element('p', 'text-meta', `保存时间：${new Date(versionRecord.saved_at).toLocaleString('zh-CN')}`);
      section.append(title, visualHost, contentTitle, copy, version);
      content.append(section);
    });
    const exportButton = element('button', 'btn btn-secondary', '复制');
    exportButton.type = 'button';
    exportButton.dataset.odId = `export-${product.id}`;
    exportButton.addEventListener('click', async () => {
      exportButton.disabled = true;
      exportButton.textContent = '准备素材…';
      try {
        let selectedDirectory = null;
        if (typeof window.showDirectoryPicker === 'function') {
          try {
            // Directory permission must be requested directly from the user's click gesture.
            selectedDirectory = await window.showDirectoryPicker({ mode: 'readwrite' });
          } catch (error) {
            if (error.name !== 'AbortError' && error.name !== 'NotAllowedError') throw error;
            showToast(error.name === 'AbortError' ? '已取消路径选择，改为下载 ZIP' : '无法写入所选目录，改为下载 ZIP');
          }
        }
        const manifest = await api(`/api/campaigns/${encodeURIComponent(record.id)}/exports`, { method: 'POST' });
        if (selectedDirectory) {
          try {
            const root = selectedDirectory;
            const now = new Date();
            const pad = (value) => String(value).padStart(2, '0');
            const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
            const grouped = Object.groupBy ? Object.groupBy(manifest.files, (item) => item.folder) : manifest.files.reduce((result, item) => {
              (result[item.folder] ||= []).push(item);
              return result;
            }, {});
            for (const [baseFolder, files] of Object.entries(grouped)) {
              let folderName = baseFolder;
              try {
                await root.getDirectoryHandle(folderName, { create: false });
                folderName = `${baseFolder}-${stamp}`;
              } catch (_missing) {
                // The preferred folder name is unused.
              }
              const folder = await root.getDirectoryHandle(folderName, { create: true });
              for (const file of files) {
                const response = await window.fetch(`/api/exports/${encodeURIComponent(manifest.id)}/files/${encodeURIComponent(file.id)}`);
                if (!response.ok) throw new Error('素材文件下载失败');
                const handle = await folder.getFileHandle(file.name, { create: true });
                const writable = await handle.createWritable();
                await writable.write(await response.blob());
                await writable.close();
              }
            }
            showToast('营销素材包已保存到所选路径');
            return;
          } catch (error) {
            showToast('目录写入失败，改为下载 ZIP');
          }
        }
        const anchor = document.createElement('a');
        anchor.href = `/api/exports/${encodeURIComponent(manifest.id)}/archive`;
        anchor.download = manifest.archive_name;
        document.body.append(anchor);
        anchor.click();
        anchor.remove();
        showToast('营销素材 ZIP 已开始下载');
      } catch (error) {
        showToast(`复制失败：${error.message}`);
      } finally {
        exportButton.disabled = false;
        exportButton.textContent = '复制';
      }
    });
    openModal({ title: `${product.name} · 营销内容预览`, content, trigger, headerAction: exportButton });
  }

  async function initLibrary() {
    const grid = document.querySelector('[data-content-grid]');
    const empty = document.querySelector('[data-empty-state]');
    const records = [];
    await Promise.all(Data.PRODUCTS.map(async (product) => {
      try {
        const campaign = await api(`/api/campaigns/by-product/${encodeURIComponent(product.id)}`);
        if (campaign.channels.xiaohongshu.saved && campaign.channels.general.saved) records.push([product.id, campaign]);
      } catch (_error) {
        // A product without two explicitly saved channels is intentionally absent from the library.
      }
    }));
    if (!records.length) {
      if (grid) grid.hidden = true;
      if (empty) empty.hidden = false;
      return;
    }
    empty.hidden = true;
    grid.hidden = false;
    grid.replaceChildren();
    records.forEach(([productId, record]) => {
      const product = Data.findProduct(productId);
      const source = Data.SOURCES.find((item) => item.id === product.sourceId);
      const card = element('article', 'card content-card');
      card.dataset.contentCard = productId;
      card.dataset.odId = `content-card-${productId}`;
      const badge = element('span', 'badge', source.name);
      const title = element('h3', '', product.name);
      const meta = element('ul', 'meta-list');
      const channelState = element('li', '', '小红书与通用社交平台内容均已生成');
      const savedTimes = ['xiaohongshu', 'general'].map((channel) => record.channels[channel].saved.saved_at);
      const saved = element('li', '', `最近保存：${new Date(savedTimes.sort().at(-1)).toLocaleString('zh-CN')}`);
      meta.append(channelState, saved);
      const actions = element('div', 'card-actions');
      const preview = element('button', 'btn btn-secondary', '预览');
      preview.type = 'button';
      preview.dataset.action = 'content-preview';
      preview.dataset.odId = `content-preview-${productId}`;
      const edit = element('button', 'btn btn-secondary', '编辑');
      edit.type = 'button';
      edit.dataset.action = 'content-edit';
      edit.dataset.odId = `content-edit-${productId}`;
      const publish = element('button', 'btn btn-secondary', '发布');
      publish.type = 'button';
      publish.dataset.action = 'content-publish';
      publish.dataset.odId = `content-publish-${productId}`;
      preview.addEventListener('click', async () => {
        preview.disabled = true;
        try {
          // Fetch at click time so a recently saved image is not hidden by the card's initial snapshot.
          const latest = await api(`/api/campaigns/${encodeURIComponent(record.id)}`);
          contentPreview(product, latest, preview);
        } catch (error) {
          showToast(error.message);
        } finally {
          preview.disabled = false;
        }
      });
      edit.addEventListener('click', () => navigate(`marketing-editor.html?product=${encodeURIComponent(productId)}`));
      publish.addEventListener('click', () => navigate(`publish.html?product=${encodeURIComponent(productId)}`));
      actions.append(preview, edit, publish);
      card.append(badge, title, meta, actions);
      grid.append(card);
    });
  }

  async function initPublish() {
    const requested = getQuery('product');
    let product = null;
    let campaign = null;
    const candidates = requested ? [Data.findProduct(requested)].filter(Boolean) : Data.PRODUCTS;
    for (const candidate of candidates) {
      try {
        const fetchedCampaign = await api(`/api/campaigns/by-product/${encodeURIComponent(candidate.id)}`);
        if (fetchedCampaign.channels.xiaohongshu.saved || fetchedCampaign.channels.general.saved) {
          product = candidate;
          campaign = fetchedCampaign;
          break;
        }
      } catch (_error) {
        // Continue until a product with persisted saved content is found.
      }
    }
    const productHost = document.querySelector('[data-publish-product]');
    const empty = document.querySelector('[data-empty-state]');
    const grid = document.querySelector('[data-platform-grid]');
    const publishSelected = document.querySelector('[data-action="publish-selected"]');
    const platformSnapshot = await api('/api/publish/platforms');
    const platformAuth = { ...state.platformAuth };
    platformSnapshot.platforms.forEach((platform) => {
      platformAuth[platform.id] = Boolean(platform.authenticated);
    });
    persist({ ...state, platformAuth });

    if (product) {
      productHost.textContent = product.name;
      empty.hidden = true;
    } else {
      productHost.textContent = '尚无可发布的营销内容';
      empty.hidden = false;
    }

    function platformCanPublish(platformId) {
      if (!campaign) return false;
      if (platformId === 'xiaohongshu') return Boolean(campaign.channels.xiaohongshu.saved);
      return Boolean(campaign.channels.general.saved);
    }

    function showPublishSummary(result) {
      const content = element('div', 'publish-result');
      content.append(element('p', 'text-meta', `本次生成 ${result.results.length} 个平台发布副本。`));
      result.results.forEach((item) => {
        const block = element('section', 'publish-result-item');
        block.append(
          element('h3', '', item.platform_name || item.platform_id),
          element('p', 'text-meta', `状态：${item.status}`),
          element('p', 'text-meta', `发布记录：${item.id}`),
          element('p', 'text-meta', `二维码记录：${item.qr_record_id || '无'}`)
        );
        if (item.status === 'SUCCEEDED' && item.qr_payload) {
          const target = element('a', 'btn btn-text', '查看二维码目标');
          target.href = item.qr_payload;
          target.target = '_blank';
          target.rel = 'noopener noreferrer';
          block.append(target);
        }
        if (item.status === 'SUCCEEDED' && item.image_url) {
          const imageLink = element('a', 'btn btn-text', '查看发布图');
          imageLink.href = item.image_url;
          imageLink.target = '_blank';
          imageLink.rel = 'noopener noreferrer';
          block.append(imageLink);
        }
        if (item.error) block.append(element('p', 'text-danger', item.error));
        content.append(block);
      });
      openModal({ title: `${product.name} 发布副本生成结果`, content });
    }

    async function publishPlatforms(targetPlatformIds) {
      if (!product || !campaign) return;
      const uniqueIds = [...new Set(targetPlatformIds)].filter((platformId) => state.platformAuth[platformId] && platformCanPublish(platformId));
      if (!uniqueIds.length) return;
      const hideLoading = showGenerationLoading('正在复制原图并叠加平台二维码…');
      try {
        const result = await api(`/api/publish/campaigns/${campaign.id}`, {
          method: 'POST',
          body: JSON.stringify({ platform_ids: uniqueIds })
        });
        showPublishSummary(result);
      } catch (error) {
        showToast(error.message);
      } finally {
        hideLoading();
      }
    }

    function renderPlatforms() {
      grid.replaceChildren();
      Data.PLATFORMS.forEach((platform) => {
        const authenticated = state.platformAuth[platform.id];
        const selected = state.selectedPlatforms.includes(platform.id);
        const available = platformCanPublish(platform.id);
        const card = element('article', `card platform-card${selected ? ' is-selected' : ''}`);
        card.dataset.platformCard = platform.id;
        card.dataset.odId = `platform-card-${platform.id}`;
        const head = element('div', 'platform-card-head');
        const selectWrap = element('label', 'platform-select-wrap');
        const select = element('input', 'platform-select');
        select.type = 'checkbox';
        select.checked = selected;
        select.disabled = !authenticated || !available;
        select.dataset.platformSelect = platform.id;
        select.dataset.odId = `platform-select-${platform.id}`;
        select.setAttribute('aria-label', `选择${platform.name}`);
        selectWrap.append(select);
        const identity = element('div');
        const title = element('h3', '', platform.name);
        const status = element('p', 'text-meta', authenticated ? (available ? '已登录' : '缺少已保存素材') : '未登录');
        identity.append(title, status);
        const login = element('button', 'btn btn-secondary', authenticated ? '退出登录' : '登录');
        login.type = 'button';
        login.dataset.action = 'login';
        login.dataset.odId = `login-${platform.id}`;
        head.append(selectWrap, identity, login);
        const publish = element('button', 'btn btn-secondary', '生成发布副本');
        publish.type = 'button';
        publish.dataset.action = 'publish-one';
        publish.dataset.odId = `publish-${platform.id}`;
        publish.disabled = !authenticated || !product || !available || (selected && state.selectedPlatforms.length >= 2);

        login.addEventListener('click', async () => {
          try {
            const next = await api(`/api/publish/platforms/${encodeURIComponent(platform.id)}/${authenticated ? 'logout' : 'login'}`, { method: 'POST' });
            persist({
              ...state,
              platformAuth: { ...state.platformAuth, [platform.id]: next.authenticated },
              selectedPlatforms: next.authenticated ? state.selectedPlatforms : state.selectedPlatforms.filter((id) => id !== platform.id)
            });
            showToast(`${platform.name}${next.authenticated ? '已完成模拟登录' : '已退出模拟登录'}`);
            renderPlatforms();
          } catch (error) {
            showToast(error.message);
          }
        });
        select.addEventListener('change', () => {
          persist(State.togglePlatformSelection(state, platform.id));
          renderPlatforms();
        });
        publish.addEventListener('click', () => publishPlatforms([platform.id]));
        card.append(head, publish);
        grid.append(card);
      });
      publishSelected.disabled = !product || state.selectedPlatforms.filter((id) => state.platformAuth[id] && platformCanPublish(id)).length === 0;
    }

    publishSelected.addEventListener('click', () => {
      if (!product) return;
      publishPlatforms(state.selectedPlatforms);
    });
    renderPlatforms();
  }


  const initializers = {
    overview: initOverview,
    home: initHome,
    products: initProducts,
    editor: initEditor,
    library: initLibrary,
    publish: initPublish
  };

  function init() {
    if (!Data || !State) return;
    state = State.initializeState(
      window.localStorage,
      createDemoSeedState(new Date().toISOString())
    );
    renderSidebar();
    bindMobileNavigation();
    if (state.recoveredFromInvalid) showToast('本地演示状态已恢复为默认值');
    const page = document.body.dataset.page;
    if (initializers[page]) initializers[page]();
  }

  window.CloudMarketingApp = {
    init,
    showToast,
    openModal,
    closeModal,
    getQuery,
    navigate,
    persist,
    createDemoSeedState
  };
  document.addEventListener('DOMContentLoaded', init);
})(window, document);
