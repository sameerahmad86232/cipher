const STORAGE_THREADS = 'uqab_chat_threads_v1';
const STORAGE_MODEL = 'uqab_chat_model_v1';
const STORAGE_THEME = 'uqab_chat_theme_v1';
const STORAGE_FONT = 'uqab_chat_font_v1';
const STORAGE_REPLY_MODE = 'uqab_chat_reply_mode_v1';
const ARABIC_RE = /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]/;

const MAX_AUDIO_BYTES = 2_800_000;
const MAX_RECORD_MS = 29_000;

const state = {
  modelId: localStorage.getItem(STORAGE_MODEL) || 'uqab-1.1',
  replyMode: localStorage.getItem(STORAGE_REPLY_MODE) === 'auto' ? 'auto' : 'ks_json',
  threads: loadThreads(),
  activeThreadId: null,
  sending: false,
  recording: false,
  transcribing: false,
  recorder: null,
  micStream: null,
  recordTimer: null,
  recordTick: null,
  recordStartedAt: 0,
  quota: {
    limit: 3,
    used: 0,
    remaining: 3,
    resetAt: null,
    backend: 'memory',
  },
  countdownTimer: null,
  coldStartTimer: null,
};

const el = {
  sidebar: document.getElementById('sidebar'),
  backdrop: document.getElementById('backdrop'),
  menuToggle: document.getElementById('menu-toggle'),
  sidebarClose: document.getElementById('sidebar-close'),
  newChatBtn: document.getElementById('new-chat-btn'),
  quotaCard: document.getElementById('quota-card'),
  quotaCountText: document.getElementById('quota-count-text'),
  quotaSlots: document.getElementById('quota-slots'),
  quotaSub: document.getElementById('quota-sub'),
  topbarQuotaPill: document.getElementById('topbar-quota-pill'),
  topbarQuotaNum: document.getElementById('topbar-quota-num'),
  composerQuotaNote: document.getElementById('composer-quota-note'),
  modelButtons: Array.from(document.querySelectorAll('.model-option')),
  topbarModelName: document.getElementById('topbar-model-name'),
  historyList: document.getElementById('history-list'),
  historyEmpty: document.getElementById('history-empty'),
  clearHistoryBtn: document.getElementById('clear-history-btn'),
  welcomeView: document.getElementById('welcome-view'),
  messageList: document.getElementById('message-list'),
  chatScroll: document.getElementById('chat-scroll'),
  limitBanner: document.getElementById('limit-banner'),
  limitCountdown: document.getElementById('limit-countdown'),
  errorBanner: document.getElementById('error-banner'),
  errorText: document.getElementById('error-text'),
  errorDismiss: document.getElementById('error-dismiss'),
  form: document.getElementById('chat-form'),
  input: document.getElementById('prompt-input'),
  charCounter: document.getElementById('char-counter'),
  sendBtn: document.getElementById('send-btn'),
  micBtn: document.getElementById('mic-btn'),
  micBtnLabel: document.getElementById('mic-btn-label'),
  audioUploadLabel: document.getElementById('audio-upload-label'),
  audioFileInput: document.getElementById('audio-file-input'),
  sttStatus: document.getElementById('stt-status'),
  sttStatusText: document.getElementById('stt-status-text'),
  sttStopBtn: document.getElementById('stt-stop-btn'),
  modeToggle: document.getElementById('mode-toggle'),
  modeToggleLabel: document.getElementById('mode-toggle-label'),
  themeToggle: document.getElementById('theme-toggle'),
  fontToggle: document.getElementById('font-toggle'),
  fontToggleLabel: document.getElementById('font-toggle-label'),
  toast: document.getElementById('toast'),
  mobChat: document.getElementById('mob-chat'),
  mobNew: document.getElementById('mob-new'),
  mobModels: document.getElementById('mob-models'),
};

function loadThreads() {
  try {
    const raw = localStorage.getItem(STORAGE_THREADS);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.slice(0, 24) : [];
  } catch {
    return [];
  }
}

function saveThreads() {
  try {
    localStorage.setItem(STORAGE_THREADS, JSON.stringify(state.threads.slice(0, 24)));
  } catch {
    // Ignore storage quota errors.
  }
}

function getActiveThread() {
  return state.threads.find((t) => t.id === state.activeThreadId) || null;
}

function modelLabel(id) {
  if (id === 'uqab-0.1') return 'Uqab 0.1';
  if (id === 'uqab-1.0') return 'Uqab 1.0';
  return 'Uqab 1.1';
}

function showToast(msg) {
  el.toast.textContent = msg;
  el.toast.classList.add('show');
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.toast.classList.remove('show'), 2400);
}

function showError(msg) {
  el.errorText.textContent = msg;
  el.errorBanner.hidden = false;
  scrollBottom();
}

function clearError() {
  el.errorBanner.hidden = true;
  el.errorText.textContent = '';
}

function setSidebarOpen(open) {
  el.sidebar.classList.toggle('open', open);
  el.backdrop.hidden = !open;
  el.menuToggle.setAttribute('aria-expanded', String(open));
}

function scrollBottom() {
  requestAnimationFrame(() => {
    el.chatScroll.scrollTop = el.chatScroll.scrollHeight;
  });
}

function autoResizeInput() {
  el.input.style.height = 'auto';
  el.input.style.height = `${Math.min(el.input.scrollHeight, 180)}px`;
  el.charCounter.textContent = `${el.input.value.length} / 2000`;
}

function formatCountdown(isoTarget) {
  if (!isoTarget) return '00:00 IST';
  const diffMs = Math.max(0, Date.parse(isoTarget) - Date.now());
  if (diffMs <= 0) return 'momentarily';
  const totalSec = Math.floor(diffMs / 1000);
  const h = Math.floor(totalSec / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  return h > 0 ? `${h}h ${String(m).padStart(2, '0')}m` : `${m}m ${String(s).padStart(2, '0')}s`;
}

function startCountdownLoop() {
  clearInterval(state.countdownTimer);
  const tick = () => {
    const label = formatCountdown(state.quota.resetAt);
    el.limitCountdown.textContent = label;
    if (state.quota.remaining <= 0) {
      el.quotaSub.textContent = `Resets in ${label} (midnight IST).`;
      el.composerQuotaNote.textContent = `Daily limit reached · Resets in ${label}`;
      if (state.quota.resetAt && Date.now() >= Date.parse(state.quota.resetAt)) {
        clearInterval(state.countdownTimer);
        syncQuota();
      }
    }
  };
  tick();
  state.countdownTimer = setInterval(tick, 1000);
}

function applyQuota(quota) {
  if (!quota || typeof quota !== 'object') return;
  state.quota = {
    limit: Number(quota.limit || 3),
    used: Number(quota.used || 0),
    remaining: Math.max(0, Number(quota.remaining ?? 3)),
    resetAt: quota.resetAt || state.quota.resetAt,
    backend: quota.backend || state.quota.backend,
  };

  const { limit, remaining } = state.quota;
  const exhausted = remaining <= 0;

  el.quotaCountText.textContent = `${remaining} / ${limit}`;
  el.topbarQuotaNum.textContent = String(remaining);
  el.quotaCard.classList.toggle('exhausted', exhausted);
  el.topbarQuotaPill.classList.toggle('exhausted', exhausted);

  el.quotaSlots.innerHTML = '';
  for (let i = 0; i < limit; i += 1) {
    const dot = document.createElement('span');
    dot.className = `quota-slot${i < remaining ? ' filled' : ''}`;
    el.quotaSlots.appendChild(dot);
  }

  if (exhausted) {
    el.limitBanner.hidden = false;
    el.sendBtn.disabled = true;
    el.input.disabled = true;
    el.micBtn.disabled = true;
    el.audioFileInput.disabled = true;
    el.audioUploadLabel.classList.add('is-disabled');
    el.input.placeholder = 'Daily limit reached — resets at midnight IST';
    startCountdownLoop();
  } else {
    clearInterval(state.countdownTimer);
    el.limitBanner.hidden = true;
    const busy = state.sending || state.transcribing;
    el.sendBtn.disabled = busy || state.recording;
    el.input.disabled = busy;
    el.micBtn.disabled = busy;
    el.audioFileInput.disabled = busy || state.recording;
    el.audioUploadLabel.classList.toggle('is-disabled', busy || state.recording);
    el.input.placeholder = 'Write or speak in Kashmiri (کٲشُر) or English…';
    const resetText = state.quota.resetAt ? `Resets in ${formatCountdown(state.quota.resetAt)}` : 'Resets 00:00 IST';
    el.quotaSub.textContent = `${remaining} ${remaining === 1 ? 'chat' : 'chats'} left today · ${resetText}`;
    el.composerQuotaNote.textContent = `${remaining} of ${limit} chats left today · Resets 00:00 IST`;
  }
}

function applyModel(modelId) {
  state.modelId = ['uqab-1.1', 'uqab-1.0', 'uqab-0.1'].includes(modelId) ? modelId : 'uqab-1.1';
  localStorage.setItem(STORAGE_MODEL, state.modelId);
  el.topbarModelName.textContent = modelLabel(state.modelId);
  const heroModelName = document.getElementById('hero-model-name');
  const emblemTag = document.getElementById('emblem-model-tag');
  const params = state.modelId === 'uqab-0.1' ? '4B' : '9B';
  if (heroModelName) {
    heroModelName.textContent = `${modelLabel(state.modelId)} (${params})`;
  }
  if (emblemTag) {
    emblemTag.textContent = `${modelLabel(state.modelId).toUpperCase()} · ${params}`;
  }
  for (const btn of el.modelButtons) {
    const active = btn.dataset.model === state.modelId;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-checked', String(active));
  }
}

function applyTheme(dark) {
  document.body.classList.toggle('dark', dark);
  localStorage.setItem(STORAGE_THEME, dark ? 'dark' : 'light');
}

function applyScriptFont(font) {
  const mode = font === 'nastaliq' ? 'nastaliq' : 'naskh';
  document.body.dataset.scriptFont = mode;
  localStorage.setItem(STORAGE_FONT, mode);
  el.fontToggleLabel.textContent = mode === 'nastaliq' ? 'نستعلیق' : 'نسخ';
}

function renderHistory() {
  const items = state.threads;
  el.clearHistoryBtn.hidden = items.length === 0;
  el.historyList.innerHTML = '';
  if (items.length === 0) {
    el.historyList.appendChild(el.historyEmpty);
    el.historyEmpty.hidden = false;
    return;
  }
  el.historyEmpty.hidden = true;
  for (const thread of items) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `history-item${thread.id === state.activeThreadId ? ' active' : ''}`;
    btn.textContent = thread.title || 'New conversation';
    btn.title = thread.title || 'New conversation';
    btn.addEventListener('click', () => {
      state.activeThreadId = thread.id;
      clearError();
      renderHistory();
      renderMessages();
      setSidebarOpen(false);
    });
    el.historyList.appendChild(btn);
  }
}

function buildCopyButton(text) {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'copy-btn';
  btn.innerHTML =
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg><span>Copy</span>';
  btn.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(text);
      showToast('Reply copied');
    } catch {
      showToast('Could not copy text');
    }
  });
  return btn;
}

function applyReplyMode(mode) {
  state.replyMode = mode === 'auto' ? 'auto' : 'ks_json';
  localStorage.setItem(STORAGE_REPLY_MODE, state.replyMode);
  if (el.modeToggle) {
    const isCard = state.replyMode === 'ks_json';
    el.modeToggle.classList.toggle('active', isCard);
    el.modeToggle.setAttribute('aria-pressed', String(isCard));
    el.modeToggleLabel.textContent = isCard ? 'کٲشُر Card' : 'Auto Plain';
  }
}

function buildJsonCardElement(card) {
  const wrap = document.createElement('div');
  wrap.className = 'json-card';

  if (card.ks) {
    const ksEl = document.createElement('div');
    ksEl.className = 'json-card-ks';
    ksEl.setAttribute('dir', 'rtl');
    ksEl.setAttribute('lang', 'ks');
    ksEl.textContent = card.ks;
    wrap.appendChild(ksEl);
  }
  if (card.rom) {
    const romEl = document.createElement('div');
    romEl.className = 'json-card-rom';
    const lbl = document.createElement('span');
    lbl.className = 'json-card-label';
    lbl.textContent = 'Transliteration';
    romEl.appendChild(lbl);
    romEl.appendChild(document.createTextNode(card.rom));
    wrap.appendChild(romEl);
  }
  if (card.en) {
    const enEl = document.createElement('div');
    enEl.className = 'json-card-en';
    const lbl = document.createElement('span');
    lbl.className = 'json-card-label';
    lbl.textContent = card.ks ? 'English Meaning' : 'Answer';
    enEl.appendChild(lbl);
    enEl.appendChild(document.createTextNode(card.en));
    wrap.appendChild(enEl);
  }
  if (Array.isArray(card.facts) && card.facts.length > 0) {
    const dl = document.createElement('dl');
    dl.className = 'json-card-facts';
    for (const f of card.facts) {
      const box = document.createElement('div');
      box.className = 'json-fact-item';
      const dt = document.createElement('dt');
      dt.textContent = String(f.k || '');
      const dd = document.createElement('dd');
      dd.setAttribute('dir', 'auto');
      dd.textContent = String(f.v || '');
      box.appendChild(dt);
      box.appendChild(dd);
      dl.appendChild(box);
    }
    wrap.appendChild(dl);
  }
  return wrap;
}

function renderMessages() {
  const thread = getActiveThread();
  const messages = thread?.messages || [];
  if (messages.length === 0 && !state.sending) {
    el.welcomeView.hidden = false;
    el.messageList.hidden = true;
    el.messageList.innerHTML = '';
    return;
  }

  el.welcomeView.hidden = true;
  el.messageList.hidden = false;
  el.messageList.innerHTML = '';

  for (const msg of messages) {
    const article = document.createElement('article');
    article.className = `msg msg-${msg.role}`;

    if (msg.role === 'assistant') {
      const header = document.createElement('div');
      header.className = 'msg-header';
      header.innerHTML = `<span class="msg-avatar" aria-hidden="true">ع</span><span>${modelLabel(msg.modelId || state.modelId)}</span>`;
      article.appendChild(header);
    }

    let rawPre = null;
    if (msg.role === 'assistant' && msg.uiCard && (msg.uiCard.ks || msg.uiCard.rom || msg.uiCard.en || msg.uiCard.facts?.length)) {
      const cardEl = buildJsonCardElement(msg.uiCard);
      rawPre = document.createElement('pre');
      rawPre.className = 'json-raw-view';
      rawPre.hidden = true;
      rawPre.textContent = JSON.stringify(
        {
          ks: msg.uiCard.ks || undefined,
          rom: msg.uiCard.rom || undefined,
          en: msg.uiCard.en || undefined,
          facts: msg.uiCard.facts?.length ? msg.uiCard.facts : undefined,
        },
        null,
        2,
      );
      cardEl.appendChild(rawPre);
      article.appendChild(cardEl);
    } else {
      const bubble = document.createElement('div');
      const hasArabic = ARABIC_RE.test(msg.content);
      bubble.className = `msg-bubble${hasArabic ? ' has-ks' : ''}`;
      bubble.setAttribute('dir', 'auto');
      bubble.textContent = msg.content;
      article.appendChild(bubble);
    }

    if (msg.role === 'assistant') {
      if (Array.isArray(msg.sources) && msg.sources.length > 0) {
        const chips = document.createElement('div');
        chips.className = 'source-chips';
        chips.setAttribute('aria-label', 'Verified reference sources');
        for (const s of msg.sources) {
          const chip = document.createElement('span');
          chip.className = 'source-chip';
          chip.textContent = String(s?.src || s?.title || 'Verified source');
          chips.appendChild(chip);
        }
        article.appendChild(chips);
      }
      const meta = document.createElement('div');
      meta.className = 'msg-meta';
      const parts = [];
      if (msg.genSec) parts.push(`${msg.genSec.toFixed(1)}s`);
      if (msg.tokPerSec) parts.push(`${msg.tokPerSec.toFixed(1)} tok/s`);
      if (parts.length > 0) {
        const span = document.createElement('span');
        span.textContent = parts.join(' · ');
        meta.appendChild(span);
      }
      if (rawPre) {
        const jsonToggle = document.createElement('button');
        jsonToggle.type = 'button';
        jsonToggle.className = 'copy-btn';
        jsonToggle.textContent = 'JSON';
        jsonToggle.addEventListener('click', () => {
          rawPre.hidden = !rawPre.hidden;
          jsonToggle.textContent = rawPre.hidden ? 'JSON' : 'Hide JSON';
        });
        meta.appendChild(jsonToggle);
      }
      meta.appendChild(buildCopyButton(msg.content));
      article.appendChild(meta);
    }

    el.messageList.appendChild(article);
  }

  if (state.sending) {
    const thinking = document.createElement('div');
    thinking.className = 'msg msg-assistant';
    thinking.id = 'thinking-row';
    thinking.innerHTML = `
      <div class="msg-header"><span class="msg-avatar" aria-hidden="true">ع</span><span>${modelLabel(state.modelId)}</span></div>
      <div class="thinking-bubble">
        <span class="thinking-spinner" aria-hidden="true"></span>
        <span id="thinking-text">Thinking…</span>
      </div>`;
    el.messageList.appendChild(thinking);
  }

  scrollBottom();
}

function startNewChat() {
  if (state.sending) return;
  state.activeThreadId = null;
  clearError();
  renderHistory();
  renderMessages();
  setSidebarOpen(false);
  el.input.focus();
}

async function syncQuota() {
  try {
    const resp = await fetch('/api/chat', { method: 'GET', cache: 'no-store' });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    if (data?.quota) applyQuota(data.quota);
  } catch {
    el.quotaSub.textContent = '3 chats daily · Resets 00:00 IST';
  }
}

async function handleSubmit(event) {
  event.preventDefault();
  if (state.sending || state.quota.remaining <= 0) return;

  const text = el.input.value.trim();
  if (!text) return;

  clearError();
  let thread = getActiveThread();
  if (!thread) {
    thread = {
      id: `t_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
      title: text.slice(0, 46),
      modelId: state.modelId,
      createdAt: new Date().toISOString(),
      messages: [],
    };
    state.threads.unshift(thread);
    state.activeThreadId = thread.id;
  }

  const userMsg = { role: 'user', content: text };
  thread.messages.push(userMsg);
  saveThreads();

  el.input.value = '';
  autoResizeInput();
  state.sending = true;
  el.sendBtn.disabled = true;
  el.input.disabled = true;
  renderHistory();
  renderMessages();

  clearTimeout(state.coldStartTimer);
  state.coldStartTimer = setTimeout(() => {
    const t = document.getElementById('thinking-text');
    if (t) t.textContent = 'Waking GPU for first reply… (~30–45s)';
  }, 4500);

  try {
    const payloadMessages = thread.messages.slice(-6).map(({ role, content }) => ({ role, content }));
    const resp = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        model: state.modelId,
        replyMode: state.replyMode,
        messages: payloadMessages,
        temperature: 0,
        max_new_tokens: state.replyMode === 'ks_json' ? 560 : 280,
      }),
    });

    const data = await resp.json().catch(() => ({}));
    if (data?.quota) applyQuota(data.quota);

    if (!resp.ok) {
      // Remove unsent user turn on failure so the user can edit & retry cleanly.
      thread.messages.pop();
      saveThreads();
      el.input.value = text;
      autoResizeInput();
      showError(data?.error || 'Could not get a reply right now. Please try again.');
      return;
    }

    thread.messages.push({
      role: 'assistant',
      content: String(data.reply || '').trim(),
      uiCard: data.uiCard || null,
      modelId: data.modelId || state.modelId,
      sources: Array.isArray(data.sources) ? data.sources.slice(0, 4) : [],
      genSec: Number(data.gen_sec || 0),
      tokPerSec: Number(data.tok_per_sec || 0),
    });
    saveThreads();
  } catch {
    thread.messages.pop();
    saveThreads();
    el.input.value = text;
    autoResizeInput();
    showError('Network error while contacting the server. Your daily chat was not deducted.');
  } finally {
    clearTimeout(state.coldStartTimer);
    state.sending = false;
    renderHistory();
    renderMessages();
    applyQuota(state.quota);
    if (state.quota.remaining > 0) el.input.focus();
  }
}

function setSttStatus(text, mode = 'idle') {
  if (!text || mode === 'hidden') {
    el.sttStatus.hidden = true;
    el.sttStatus.className = 'stt-status';
    el.sttStopBtn.hidden = true;
    return;
  }
  el.sttStatus.hidden = false;
  el.sttStatus.className = `stt-status${mode === 'recording' ? ' is-recording' : mode === 'busy' ? ' is-busy' : mode === 'error' ? ' is-error' : ''}`;
  el.sttStatusText.textContent = text;
  el.sttStopBtn.hidden = mode !== 'recording';
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result || '');
      const idx = result.indexOf(',');
      resolve(idx >= 0 ? result.slice(idx + 1) : result);
    };
    reader.onerror = () => reject(new Error('Could not read audio file.'));
    reader.readAsDataURL(file);
  });
}

function stopMicStream() {
  clearTimeout(state.recordTimer);
  clearInterval(state.recordTick);
  if (state.micStream) {
    for (const track of state.micStream.getTracks()) track.stop();
    state.micStream = null;
  }
}

function stopRecording() {
  clearTimeout(state.recordTimer);
  clearInterval(state.recordTick);
  if (state.recorder && state.recorder.state === 'recording') {
    state.recorder.stop();
  } else {
    stopMicStream();
    state.recording = false;
    el.micBtn.classList.remove('recording');
    el.micBtn.setAttribute('aria-pressed', 'false');
    el.micBtnLabel.textContent = 'Voice';
    applyQuota(state.quota);
  }
}

async function transcribeAudioFile(file) {
  if (!file || !file.size) {
    setSttStatus('Empty audio clip. Please try again.', 'error');
    return;
  }
  if (file.size > MAX_AUDIO_BYTES) {
    setSttStatus('Audio must be under 2.8 MB (about 30 seconds max).', 'error');
    return;
  }
  if (!file.type.startsWith('audio/') && !/\.(wav|mp3|m4a|ogg|webm|opus|flac|aac|mp4)$/i.test(file.name)) {
    setSttStatus('Please choose a WAV, MP3, M4A, OGG, or WebM audio file.', 'error');
    return;
  }

  state.transcribing = true;
  applyQuota(state.quota);
  setSttStatus('Transcribing Kashmiri speech (IndicConformer 600M)…', 'busy');

  try {
    const audioBase64 = await fileToBase64(file);
    const extMatch = file.name.match(/\.([a-z0-9]{1,5})$/i);
    const resp = await fetch('/api/stt', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        audioBase64,
        mimeType: file.type || 'audio/webm',
        fileName: `kashmiri.${extMatch ? extMatch[1] : 'webm'}`,
      }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      setSttStatus(data?.error || 'Speech-to-text failed. Please try again.', 'error');
      return;
    }

    const transcript = String(data?.text || '').trim();
    if (!transcript) {
      setSttStatus(data?.warning || 'No speech recognized. Try a clearer Kashmiri recording.', 'error');
      return;
    }

    const existing = el.input.value.trim();
    el.input.value = existing ? `${existing} ${transcript}`.slice(0, 2000) : transcript.slice(0, 2000);
    autoResizeInput();
    setSttStatus('Transcript added — review and press Send.', 'idle');
    showToast('Kashmiri transcript ready');
    setTimeout(() => {
      if (!state.recording && !state.transcribing) setSttStatus('', 'hidden');
    }, 4500);
  } catch {
    setSttStatus('Could not reach the Kashmiri speech service. Please retry.', 'error');
  } finally {
    state.transcribing = false;
    applyQuota(state.quota);
    if (state.quota.remaining > 0) el.input.focus();
  }
}

async function toggleRecording() {
  if (state.sending || state.transcribing || state.quota.remaining <= 0) return;
  if (state.recording) {
    stopRecording();
    return;
  }

  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
    setSttStatus('Microphone recording is not supported here. Use the Audio upload button.', 'error');
    return;
  }

  try {
    setSttStatus('Waiting for microphone permission…', 'busy');
    const incoming = await navigator.mediaDevices.getUserMedia({ audio: true });
    state.micStream = incoming;
    const preferredMime = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg;codecs=opus'].find((m) =>
      MediaRecorder.isTypeSupported(m),
    );
    const recorder = new MediaRecorder(incoming, preferredMime ? { mimeType: preferredMime } : undefined);
    const chunks = [];
    state.recorder = recorder;

    recorder.ondataavailable = (e) => {
      if (e.data && e.data.size > 0) chunks.push(e.data);
    };
    recorder.onerror = () => {
      stopMicStream();
      state.recording = false;
      el.micBtn.classList.remove('recording');
      el.micBtn.setAttribute('aria-pressed', 'false');
      el.micBtnLabel.textContent = 'Voice';
      setSttStatus('Recording failed. Try uploading an audio clip instead.', 'error');
      applyQuota(state.quota);
    };
    recorder.onstop = () => {
      stopMicStream();
      state.recording = false;
      el.micBtn.classList.remove('recording');
      el.micBtn.setAttribute('aria-pressed', 'false');
      el.micBtnLabel.textContent = 'Voice';
      const mimeType = recorder.mimeType || chunks[0]?.type || 'audio/webm';
      const ext = mimeType.includes('mp4') ? 'm4a' : mimeType.includes('ogg') ? 'ogg' : 'webm';
      const file = new File(chunks, `kashmiri-voice.${ext}`, { type: mimeType });
      transcribeAudioFile(file);
    };

    recorder.start();
    state.recording = true;
    state.recordStartedAt = Date.now();
    el.micBtn.classList.add('recording');
    el.micBtn.setAttribute('aria-pressed', 'true');
    el.micBtnLabel.textContent = 'Stop';
    applyQuota(state.quota);
    setSttStatus('Recording Kashmiri · 0 / 30s', 'recording');

    state.recordTick = setInterval(() => {
      const elapsed = Math.min(30, Math.floor((Date.now() - state.recordStartedAt) / 1000));
      setSttStatus(`Recording Kashmiri · ${elapsed} / 30s`, 'recording');
    }, 250);
    state.recordTimer = setTimeout(stopRecording, MAX_RECORD_MS);
  } catch {
    stopMicStream();
    state.recording = false;
    setSttStatus('Microphone permission denied or unavailable. You can upload an audio clip.', 'error');
    applyQuota(state.quota);
  }
}

function init() {
  const savedTheme = localStorage.getItem(STORAGE_THEME);
  const prefersDark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
  applyTheme(savedTheme ? savedTheme === 'dark' : prefersDark);
  applyScriptFont(localStorage.getItem(STORAGE_FONT) || 'naskh');
  applyReplyMode(state.replyMode);
  applyModel(state.modelId);
  renderHistory();
  renderMessages();
  autoResizeInput();
  syncQuota();

  el.menuToggle.addEventListener('click', () => setSidebarOpen(true));
  el.sidebarClose.addEventListener('click', () => setSidebarOpen(false));
  el.backdrop.addEventListener('click', () => setSidebarOpen(false));
  el.newChatBtn.addEventListener('click', startNewChat);
  el.mobNew.addEventListener('click', startNewChat);
  el.mobChat.addEventListener('click', () => {
    setSidebarOpen(false);
    el.input.focus();
  });
  el.mobModels.addEventListener('click', () => setSidebarOpen(true));

  if (el.modeToggle) {
    el.modeToggle.addEventListener('click', () => {
      const next = state.replyMode === 'ks_json' ? 'auto' : 'ks_json';
      applyReplyMode(next);
      showToast(next === 'ks_json' ? 'Kashmiri JSON Card mode (with transliteration)' : 'Auto bilingual plain chat');
    });
  }
  el.themeToggle.addEventListener('click', () => applyTheme(!document.body.classList.contains('dark')));
  el.fontToggle.addEventListener('click', () => {
    const next = document.body.dataset.scriptFont === 'naskh' ? 'nastaliq' : 'naskh';
    applyScriptFont(next);
    showToast(next === 'nastaliq' ? 'Kashmiri script: Nastaliq' : 'Kashmiri script: Naskh');
  });

  for (const btn of el.modelButtons) {
    btn.addEventListener('click', () => {
      applyModel(btn.dataset.model);
      setSidebarOpen(false);
      showToast(`Switched to ${modelLabel(state.modelId)}`);
    });
  }

  for (const card of document.querySelectorAll('.starter-card')) {
    card.addEventListener('click', () => {
      if (state.quota.remaining <= 0) {
        showToast('Daily limit reached — resets midnight IST');
        return;
      }
      el.input.value = card.dataset.prompt || '';
      autoResizeInput();
      el.input.focus();
    });
  }

  el.clearHistoryBtn.addEventListener('click', () => {
    state.threads = [];
    state.activeThreadId = null;
    saveThreads();
    renderHistory();
    renderMessages();
    showToast('Saved browser chats cleared');
  });

  el.micBtn.addEventListener('click', toggleRecording);
  el.sttStopBtn.addEventListener('click', stopRecording);
  el.audioFileInput.addEventListener('change', () => {
    const file = el.audioFileInput.files?.[0];
    el.audioFileInput.value = '';
    if (file) transcribeAudioFile(file);
  });

  el.errorDismiss.addEventListener('click', clearError);
  el.input.addEventListener('input', autoResizeInput);
  el.input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      el.form.requestSubmit();
    }
  });
  el.form.addEventListener('submit', handleSubmit);
}

init();
