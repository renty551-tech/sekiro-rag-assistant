const feed = document.getElementById('chat-feed');
const feedInner = document.getElementById('feed-inner');
const form = document.getElementById('chat-form');
const input = document.getElementById('question-input');
const inputCount = document.getElementById('input-count');
const sendButton = document.getElementById('send-button');
const clearButton = document.getElementById('clear-button');
const routeDescription = document.getElementById('route-description');
const composerRoute = document.getElementById('composer-route');
const streamStatus = document.getElementById('stream-status');

const modeDescriptions = {
  auto: '优先 GPT，异常时转入本地千问',
  primary: '固定使用 GPT 主模型',
  local: '固定使用本地千问模型'
};

const composerDescriptions = {
  auto: '自动路由已启用',
  primary: 'GPT 主模型已锁定',
  local: '本地千问已锁定'
};

const routeLabels = {
  auto: '自动路由',
  primary: 'GPT 主模型',
  local: '本地千问'
};

const routeIcons = {
  auto: 'sparkles',
  primary: 'cloud',
  local: 'cpu'
};

const suggestionItems = [
  { icon: 'swords', text: '苇名弦一郎第三阶段怎么打？' },
  { icon: 'map', text: '给我一份新手开荒路线' },
  { icon: 'scroll-text', text: '龙之还乡结局怎么达成？' },
  { icon: 'gem', text: '源之琉璃有哪些获取方式？' }
];

const answerArtOptions = [
  { file: 'flame.jpg', position: 'right bottom', opacity: 0.62 },
  { file: 'wolves.jpg', position: 'right bottom', opacity: 0.54 },
  { file: 'blue-lightning.jpg', position: 'right bottom', opacity: 0.6 },
  { file: 'yellow-lightning.jpg', position: 'right bottom', opacity: 0.58 },
  { file: 'red-warrior.jpg', position: 'right bottom', opacity: 0.56 },
  { file: 'dark-warrior.jpg', position: 'right bottom', opacity: 0.48 },
  { file: 'gold-warrior.jpg', position: 'right bottom', opacity: 0.57 },
  { file: 'prayer.jpg', position: 'right bottom', opacity: 0.56 }
];

let mode = 'auto';
let conversationId = null;
let busy = false;
let activeController = null;

function refreshIcons() {
  if (window.lucide) {
    window.lucide.createIcons();
  }
}

function textHash(value) {
  let hash = 0;
  for (const character of String(value || '')) {
    hash = ((hash * 31) + character.codePointAt(0)) >>> 0;
  }
  return hash;
}

function pickAnswerArt(question) {
  const text = String(question || '');
  const hash = textHash(text);
  if (/火|燃烧|怨恨|赤鬼|火牛/.test(text)) return answerArtOptions[0];
  if (/狼|新手|开荒|路线|地图/.test(text)) return answerArtOptions[1];
  if (/雷|弦一郎|巴之雷/.test(text)) return answerArtOptions[2 + (hash % 2)];
  if (/一心|剑圣|苇名/.test(text)) return answerArtOptions[4 + (hash % 3 === 0 ? 2 : 0)];
  if (/忍技|技能|忍义手|忍者|识破/.test(text)) return answerArtOptions[7];
  if (/佛|不死|仙峰|破戒僧|源之宫/.test(text)) return answerArtOptions[5];
  return answerArtOptions[hash % answerArtOptions.length];
}

function applyAnswerArt(article, question) {
  if (!article) return;
  const art = pickAnswerArt(question);
  article.style.setProperty('--answer-art', `url("/static/answer-assets/${art.file}")`);
  article.style.setProperty('--answer-art-position', art.position);
  article.style.setProperty('--answer-art-opacity', String(art.opacity));
}

async function revealAnswerArt(article, question) {
  if (!article) return;
  const art = pickAnswerArt(question);
  const source = `/static/answer-assets/${art.file}`;
  const preload = new Image();
  preload.src = source;

  try {
    await preload.decode();
  } catch (_) {
    return;
  }

  if (!article.isConnected || article.classList.contains('error-message')) return;
  article.style.setProperty('--answer-art', `url("${source}")`);
  article.style.setProperty('--answer-art-position', art.position);
  article.style.setProperty('--answer-art-opacity', String(art.opacity));
  window.requestAnimationFrame(() => {
    if (article.isConnected && !article.classList.contains('error-message')) {
      article.classList.remove('art-pending');
      article.classList.add('art-ready');
    }
  });
}

function clearAnswerArt(article) {
  if (!article) return;
  article.classList.remove('art-ready');
  article.style.removeProperty('--answer-art');
  article.style.removeProperty('--answer-art-position');
  article.style.removeProperty('--answer-art-opacity');
}

function escapeHtml(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#039;');
}

function safeUrl(value) {
  if (!value) return null;
  try {
    const url = new URL(value, window.location.origin);
    return ['http:', 'https:'].includes(url.protocol) ? url.href : null;
  } catch (_) {
    return null;
  }
}

function renderInline(value) {
  return escapeHtml(value)
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/`([^`]+)`/g, '<code>$1</code>');
}

function renderMarkdown(value) {
  const lines = String(value ?? '').replace(/\r/g, '').split('\n');
  const output = [];
  let listType = null;

  const closeList = () => {
    if (listType) {
      output.push(`</${listType}>`);
      listType = null;
    }
  };

  for (const sourceLine of lines) {
    const line = sourceLine.trim();
    const heading = line.match(/^#{1,4}\s+(.+)$/);
    const ordered = line.match(/^\d+[.、]\s*(.+)$/);
    const unordered = line.match(/^[-*•]\s+(.+)$/);

    if (!line) {
      closeList();
      continue;
    }
    if (heading) {
      closeList();
      output.push(`<h3>${renderInline(heading[1])}</h3>`);
      continue;
    }
    if (ordered || unordered) {
      const nextType = ordered ? 'ol' : 'ul';
      if (listType !== nextType) {
        closeList();
        listType = nextType;
        output.push(`<${listType}>`);
      }
      output.push(`<li>${renderInline((ordered || unordered)[1])}</li>`);
      continue;
    }
    closeList();
    output.push(`<p>${renderInline(line)}</p>`);
  }
  closeList();
  return output.join('') || '<p>没有生成有效回答。</p>';
}

function renderStreamingMarkdown(value) {
  return `${renderMarkdown(value)}<span class="stream-caret" aria-hidden="true"></span>`;
}

function scrollToBottom() {
  feed.scrollTop = feed.scrollHeight;
}

function setStreamState(text, state = 'idle') {
  streamStatus.className = `stream-status ${state}`;
  streamStatus.innerHTML = `<span class="status-dot ${state === 'idle' ? 'online' : ''}"></span>${escapeHtml(text)}`;
}

function setBusy(value) {
  busy = value;
  sendButton.disabled = value;
  sendButton.classList.toggle('is-loading', value);
  sendButton.innerHTML = `<i data-lucide="${value ? 'loader-circle' : 'send-horizontal'}"></i>`;
  document.querySelectorAll('.mode-button').forEach((button) => {
    button.disabled = value;
  });
  refreshIcons();
}

function updateInputState() {
  inputCount.textContent = `${input.value.length} / 2000`;
  input.style.height = 'auto';
  input.style.height = `${Math.min(input.scrollHeight, 142)}px`;
}

function addUserMessage(question) {
  const article = document.createElement('article');
  article.className = 'message user-message';
  article.innerHTML = `
    <div class="message-identity">
      <div><strong>你</strong><span>当前问题</span></div>
      <span class="identity-icon"><i data-lucide="user-round"></i></span>
    </div>
    <div class="message-content"><p>${escapeHtml(question)}</p></div>
  `;
  feedInner.appendChild(article);
  refreshIcons();
  scrollToBottom();
}

function createAssistantMessage(question) {
  const article = document.createElement('article');
  article.className = 'message assistant-message art-pending';
  article.innerHTML = `
    <div class="message-identity">
      <span class="identity-icon"><i data-lucide="swords"></i></span>
      <div><strong>只狼百科 AI</strong><span class="answer-state">正在准备</span></div>
    </div>
    <div class="message-content streaming-content">
      <span class="thinking-line"><i data-lucide="loader-circle"></i>正在连接知识库</span>
    </div>
  `;
  feedInner.appendChild(article);
  refreshIcons();
  scrollToBottom();
  return article;
}

function displayDocumentName(value) {
  return String(value || '知识片段')
    .replace(/\.md$/i, '')
    .replace(/^\d+_/, '');
}

function formatLatency(value) {
  const latency = Number(value || 0);
  if (!latency) return '--';
  if (latency < 1000) return `${Math.round(latency)} ms`;
  return `${(latency / 1000).toFixed(1)} s`;
}

function citationMarkup(sources) {
  if (!sources?.length) return '';
  return `
    <div class="citation-strip" aria-label="回答引用">
      ${sources.slice(0, 5).map((source, index) => {
        const label = escapeHtml(displayDocumentName(source.document_name));
        const url = safeUrl(source.source_url);
        if (url) {
          return `<a class="citation-link" href="${escapeHtml(url)}" target="_blank" rel="noreferrer"><span>[${index + 1}] ${label}</span><i data-lucide="external-link"></i></a>`;
        }
        return `<span class="citation-label">[${index + 1}] ${label}</span>`;
      }).join('')}
    </div>
  `;
}

function warningMarkup(warnings) {
  if (!warnings?.length) return '';
  const message = warnings.map((item) => escapeHtml(item.message || item.claim || '已执行事实校验')).join('；');
  return `<div class="message-warning"><i data-lucide="triangle-alert"></i><span>${message}</span></div>`;
}

function finalizeAssistant(article, data, question) {
  const content = article.querySelector('.message-content');
  const answerState = article.querySelector('.answer-state');
  content.classList.remove('streaming-content');
  content.innerHTML = renderMarkdown(data.answer);
  answerState.textContent = data.fallback_used ? '本地模型接管' : '回答完成';
  article.dataset.messageId = data.message_id || '';

  const routeLabel = routeLabels[data.model_route] || data.model_route || '未知模型';
  const fallbackLabel = data.fallback_used ? ' · 自动降级' : '';
  article.insertAdjacentHTML('beforeend', `
    <div class="message-meta">
      <span><i data-lucide="${routeIcons[data.model_route] || 'cpu'}"></i>${escapeHtml(routeLabel)}${fallbackLabel}</span>
      <span><i data-lucide="timer"></i>${formatLatency(data.latency_ms)}</span>
      <span><i data-lucide="book-open-text"></i>${data.sources?.length || 0} 条引用</span>
    </div>
    ${citationMarkup(data.sources)}
    ${warningMarkup(data.grounding_warnings)}
    <div class="message-actions" aria-label="评价本次回答">
      <button type="button" class="feedback-button" data-rating="1" title="有帮助" aria-label="有帮助"><i data-lucide="thumbs-up"></i></button>
      <button type="button" class="feedback-button" data-rating="-1" title="需改进" aria-label="需改进"><i data-lucide="thumbs-down"></i></button>
    </div>
  `);

  article.querySelectorAll('[data-rating]').forEach((button) => {
    button.addEventListener('click', async () => {
      await submitFeedback({
        message_id: data.message_id,
        question,
        answer: data.answer,
        rating: Number(button.dataset.rating),
        comment: '',
        model_route: data.model_route
      });
      article.querySelectorAll('[data-rating]').forEach((item) => {
        item.disabled = true;
      });
      button.classList.add('selected');
    });
  });

  renderEvidence(data);
  void revealAnswerArt(article, question);
  refreshIcons();
  scrollToBottom();
}

function showError(article, message, question) {
  article.classList.add('error-message');
  clearAnswerArt(article);
  article.classList.add('art-pending');
  const content = article.querySelector('.message-content');
  const answerState = article.querySelector('.answer-state');
  answerState.textContent = '请求中断';
  content.classList.remove('streaming-content');
  content.innerHTML = `
    <p>${escapeHtml(message || '服务暂时不可用，请稍后重试。')}</p>
    <button type="button" class="retry-button"><i data-lucide="rotate-ccw"></i><span>重新尝试</span></button>
  `;
  content.querySelector('.retry-button').addEventListener('click', () => {
    article.remove();
    ask(question, false);
  });
  setRetrievalState('检索失败', 'failed');
  setStreamState('服务异常', 'error');
  refreshIcons();
  scrollToBottom();
}

function setRetrievalState(text, state) {
  const element = document.getElementById('retrieval-state');
  element.textContent = text;
  element.className = `evidence-state ${state}`;
}

function setActiveRoute(route, fallback = false) {
  const resolved = routeLabels[route] || route || '自动路由';
  document.getElementById('active-route').textContent = fallback ? `${resolved} · 接管` : resolved;
  document.getElementById('active-route-icon').innerHTML = `<i data-lucide="${routeIcons[route] || 'sparkles'}"></i>`;
  refreshIcons();
}

function renderEvidence(data) {
  const sources = data.sources || [];
  const warnings = data.grounding_warnings || [];
  setRetrievalState('检索完成', 'done');
  setActiveRoute(data.model_route, data.fallback_used);
  document.getElementById('latest-latency').textContent = formatLatency(data.latency_ms);
  document.getElementById('latest-source-count').textContent = `${sources.length} 条`;
  document.getElementById('source-count-label').textContent = `${sources.length} 条`;

  const sourceRoot = document.getElementById('evidence-sources');
  if (!sources.length) {
    sourceRoot.className = 'evidence-sources empty-state';
    sourceRoot.innerHTML = '<i data-lucide="book-x"></i><p>本轮未返回可展示的知识片段</p>';
  } else {
    sourceRoot.className = 'evidence-sources';
    sourceRoot.innerHTML = sources.slice(0, 6).map((source, index) => {
      const name = escapeHtml(displayDocumentName(source.document_name));
      const articleId = source.article_id ? `词条 ${escapeHtml(source.article_id)}` : '知识库片段';
      const score = typeof source.score === 'number' ? ` · 相关度 ${Math.round(source.score * 100)}%` : '';
      const url = safeUrl(source.source_url);
      const link = url
        ? `<a class="source-open" href="${escapeHtml(url)}" target="_blank" rel="noreferrer" title="打开来源" aria-label="打开来源"><i data-lucide="external-link"></i></a>`
        : '<span></span>';
      return `
        <div class="evidence-source">
          <span class="source-index">${index + 1}</span>
          <div class="source-copy"><strong>${name}</strong><span>${articleId}${score}</span></div>
          ${link}
        </div>
      `;
    }).join('');
  }

  const guardState = document.getElementById('guard-state');
  const guardContent = document.getElementById('guard-content');
  if (warnings.length) {
    guardState.textContent = data.answer_postprocessed ? '已修正' : '需留意';
    guardState.className = 'guard-state adjusted';
    guardContent.className = 'guard-content warning';
    guardContent.innerHTML = `<i data-lucide="triangle-alert"></i><p>${warnings.map((item) => escapeHtml(item.message || item.claim)).join('<br>')}</p>`;
  } else {
    guardState.textContent = '通过';
    guardState.className = 'guard-state passed';
    guardContent.className = 'guard-content';
    guardContent.innerHTML = '<i data-lucide="shield-check"></i><p>本轮未触发事实修正规则</p>';
  }
  refreshIcons();
}

async function readEventStream(response, onEvent) {
  if (!response.body) {
    throw new Error('浏览器未收到流式响应。');
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  const parseFrame = (frame) => {
    const payload = frame
      .split(/\r?\n/)
      .filter((line) => line.startsWith('data:'))
      .map((line) => line.slice(5).trimStart())
      .join('\n');
    if (!payload) return;
    try {
      onEvent(JSON.parse(payload));
    } catch (_) {
      // Ignore malformed transport frames without interrupting a valid answer.
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
    const frames = buffer.split(/\r?\n\r?\n/);
    buffer = frames.pop() || '';
    frames.forEach(parseFrame);
    if (done) break;
  }
  if (buffer.trim()) parseFrame(buffer);
}

async function ask(question, appendUser = true) {
  if (busy || !question.trim()) return;
  if (appendUser) addUserMessage(question);
  document.getElementById('suggestions')?.remove();

  const article = createAssistantMessage(question);
  const content = article.querySelector('.message-content');
  const answerState = article.querySelector('.answer-state');
  let streamedAnswer = '';
  let completePayload = null;
  let terminalError = '';
  let routeError = '';

  setBusy(true);
  setStreamState('正在检索', 'busy');
  setRetrievalState('正在检索', 'searching');
  document.getElementById('latest-latency').textContent = '--';
  document.getElementById('latest-source-count').textContent = '--';
  activeController = new AbortController();

  try {
    const response = await fetch('/api/chat/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        question,
        mode,
        conversation_id: conversationId,
        user: 'web-demo'
      }),
      signal: activeController.signal
    });

    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new Error(payload.detail || `请求失败：HTTP ${response.status}`);
    }

    await readEventStream(response, (event) => {
      if (event.event === 'route') {
        streamedAnswer = '';
        routeError = '';
        setActiveRoute(event.model_route, event.fallback_used);
        answerState.textContent = event.fallback_used ? '本地模型接管' : '正在检索';
        content.classList.add('streaming-content');
        content.innerHTML = `<span class="thinking-line"><i data-lucide="loader-circle"></i>${event.fallback_used ? '正在切换本地知识模型' : '正在检索相关知识片段'}</span>`;
        refreshIcons();
        return;
      }

      if (event.event === 'message' || event.event === 'agent_message') {
        const chunk = String(event.answer || '');
        if (!chunk) return;
        streamedAnswer += chunk;
        answerState.textContent = '正在生成';
        content.classList.add('streaming-content');
        content.innerHTML = renderStreamingMarkdown(streamedAnswer);
        scrollToBottom();
        return;
      }

      if (event.event === 'route_error') {
        routeError = event.message || '模型路由不可用';
        if (mode === 'auto' && event.model_route === 'primary') {
          answerState.textContent = '正在降级';
          content.innerHTML = '<span class="thinking-line"><i data-lucide="loader-circle"></i>主模型暂不可用，正在转入本地千问</span>';
          refreshIcons();
        }
        return;
      }

      if (event.event === 'complete') {
        completePayload = event;
        return;
      }

      if (event.event === 'error') {
        terminalError = event.message || '没有可用的模型路由';
      }
    });

    if (!completePayload) {
      throw new Error(terminalError || routeError || '回答流提前结束。');
    }

    conversationId = completePayload.conversation_id || conversationId;
    finalizeAssistant(article, completePayload, question);
    setStreamState('回答完成', 'idle');
    window.setTimeout(() => {
      if (!busy) setStreamState('待命', 'idle');
    }, 1800);
  } catch (error) {
    if (error.name !== 'AbortError') {
      showError(article, error.message || String(error), question);
    }
  } finally {
    activeController = null;
    setBusy(false);
    input.focus();
  }
}

async function submitFeedback(payload) {
  try {
    await fetch('/api/feedback', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    await refreshStats();
  } catch (_) {
    // Feedback must never interrupt the chat flow.
  }
}

function bindSuggestions() {
  document.querySelectorAll('#suggestions button').forEach((button) => {
    button.addEventListener('click', () => ask(button.textContent.trim()));
  });
}

function restoreSuggestions() {
  if (document.getElementById('suggestions')) return;
  const root = document.createElement('div');
  root.id = 'suggestions';
  root.className = 'suggestions';
  root.setAttribute('aria-label', '常用问题');
  root.innerHTML = suggestionItems.map((item) => `
    <button type="button"><i data-lucide="${item.icon}"></i><span>${escapeHtml(item.text)}</span></button>
  `).join('');
  feedInner.appendChild(root);
  bindSuggestions();
  refreshIcons();
}

form.addEventListener('submit', (event) => {
  event.preventDefault();
  const question = input.value.trim();
  if (!question || busy) return;
  input.value = '';
  updateInputState();
  ask(question);
});

input.addEventListener('input', updateInputState);

input.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault();
    form.requestSubmit();
  }
});

document.querySelectorAll('.mode-button').forEach((button) => {
  button.addEventListener('click', () => {
    mode = button.dataset.mode;
    conversationId = null;
    document.querySelectorAll('.mode-button').forEach((item) => {
      const selected = item === button;
      item.classList.toggle('active', selected);
      item.setAttribute('aria-pressed', String(selected));
    });
    routeDescription.textContent = modeDescriptions[mode];
    composerRoute.innerHTML = `<i data-lucide="shield-check"></i><span>${composerDescriptions[mode]}</span>`;
    setActiveRoute(mode);
    refreshIcons();
  });
});

clearButton.addEventListener('click', () => {
  activeController?.abort();
  conversationId = null;
  feedInner.querySelectorAll('.message:not(.welcome-message)').forEach((item) => item.remove());
  restoreSuggestions();
  renderEvidence({ sources: [], grounding_warnings: [], model_route: mode, latency_ms: 0 });
  setRetrievalState('等待提问', 'idle');
  document.getElementById('latest-latency').textContent = '--';
  document.getElementById('latest-source-count').textContent = '--';
  document.getElementById('source-count-label').textContent = '0 条';
  setStreamState('待命', 'idle');
  scrollToBottom();
});

function setServiceStatus(name, online) {
  const element = document.getElementById(`${name}-status`);
  element.className = `status-badge ${online ? 'online' : 'offline'}`;
  element.innerHTML = `<span id="${name}-dot" class="status-dot"></span>${online ? '正常' : '离线'}`;
}

async function refreshHealth() {
  try {
    const response = await fetch('/health', { cache: 'no-store' });
    const data = await response.json();
    setServiceStatus('dify', Boolean(data.dify));
    setServiceStatus('ollama', Boolean(data.ollama));
  } catch (_) {
    setServiceStatus('dify', false);
    setServiceStatus('ollama', false);
  }
}

function formatPercent(value) {
  return typeof value === 'number' ? `${Math.round(value * 100)}%` : '--';
}

async function refreshStats() {
  try {
    const response = await fetch('/api/stats', { cache: 'no-store' });
    const data = await response.json();
    document.getElementById('entry-count').textContent = data.knowledge_entries ?? '--';
    document.getElementById('document-count').textContent = data.knowledge_documents ?? '--';
    document.getElementById('feedback-count').textContent = data.feedback_count ?? '--';

    const evaluation = data.latest_evaluation;
    if (evaluation) {
      document.getElementById('evaluation-cases').textContent = `${evaluation.case_count ?? 0} 题`;
      document.getElementById('retrieval-rate').textContent = formatPercent(
        evaluation.retrieval_document_hit_rate ?? evaluation.retrieval_success_rate
      );
      document.getElementById('answer-coverage').textContent = formatPercent(evaluation.answer_term_coverage);
    }
  } catch (_) {
    // Static defaults remain visible if metrics are unavailable.
  }
}

bindSuggestions();
updateInputState();
const welcomeMessage = document.querySelector('.welcome-message');
applyAnswerArt(welcomeMessage, '狼 新手 开荒 路线');
welcomeMessage?.classList.add('art-ready');
refreshIcons();
refreshHealth();
refreshStats();
window.setInterval(refreshHealth, 30000);
