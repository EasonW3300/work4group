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

function jsonValue(value) {
  return value == null ? '' : JSON.stringify(value, null, 2);
}

function renderExecution(item) {
  const card = document.createElement('article');
  card.append(text('h2', `${item.stage} · 第 ${item.attempt} 次`));
  const meta = document.createElement('div');
  meta.className = 'meta';
  meta.append(
    text('span', item.status, `status ${item.status}`),
    text('span', `模板：${item.template_name}@${item.template_version}`),
    text('span', `模型：${item.provider}/${item.model}`),
    text('span', `开始：${item.started_at}`),
  );
  card.append(meta, detail('渲染后的 Prompt', item.rendered_prompt));
  if (item.raw_response) card.append(detail('模型原始响应', item.raw_response));
  if (item.parsed_response) card.append(detail('解析结果', jsonValue(item.parsed_response)));
  if (item.review) card.append(detail('审核报告', jsonValue(item.review)));
  if (item.error_message) card.append(text('p', `${item.error_type}: ${item.error_message}`, 'error'));
  return card;
}

async function loadAudit() {
  const root = document.querySelector('#audit-root');
  const job = new URLSearchParams(window.location.search).get('job');
  if (!job) {
    root.append(text('p', '缺少任务 ID。请使用 ?job=<job_id> 打开审计记录。', 'error'));
    return;
  }
  root.append(text('p', '正在加载审计记录…', 'muted'));
  try {
    const response = await fetch(`/api/internal/jobs/${encodeURIComponent(job)}/audit`);
    if (!response.ok) throw new Error(`请求失败（HTTP ${response.status}）`);
    const payload = await response.json();
    const summary = document.createElement('section');
    summary.className = 'summary';
    summary.append(
      text('h2', `任务 ${payload.job.id}`),
      text('p', `状态：${payload.job.status} · 类型：${payload.job.job_type}`),
      text('p', `调用记录：${payload.executions.length} 条`, 'muted'),
    );
    root.replaceChildren(summary, ...payload.executions.map(renderExecution));
  } catch (error) {
    root.replaceChildren(text('p', error.message || '无法加载审计记录', 'error'));
  }
}

loadAudit();
