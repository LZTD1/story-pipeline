/* ============================================================
   Конвейер историй — клиент
   ============================================================ */
'use strict';

const $  = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const VOICE_COLORS = ['#7c5cff', '#2ecc8f', '#ffb020', '#ff6b9d', '#4dc9f6', '#f76b1c'];
const voiceColor = (id) => {
  let h = 0;
  for (const c of id) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return VOICE_COLORS[h % VOICE_COLORS.length];
};

/* ---------------- Состояние ---------------- */
const S = {
  settings: {},
  voices: [],
  stories: [],
  story: null,       // текущая история (payload)
  animHtml: '',
  cues: [],          // [{key,start,end,text}]
  assign: {},        // cueKey -> voiceId
  lang: 'ru',        // язык озвучки и субтитров, который сейчас открыт: 'ru' | 'en'
  audioUrl: new Map(),
  busy: false,
  step: 1,
  settingsFilled: false,   // форма настроек хотя бы раз заполнена данными сервера
  viewedAnimId: null,
  models: [],
  operations: new Map(),
};
// Несохранённые изменения «Сервиса» и «Озвучки». Класс на вкладке показывает панель «Сохранить настройки»
// и в разделах, где сохранять нечего («Компьютер», «Аккаунты»), пока изменения не сохранены или не отменены.
let settingsDirty = false;
Object.defineProperty(S, 'settingsDirty', {
  enumerable: true,
  get: () => settingsDirty,
  set(value) {
    settingsDirty = !!value;
    document.querySelector('.tab[data-tab="settings"]')?.classList.toggle('is-dirty', settingsDirty);
  },
});

/* ---------------- Сеть ---------------- */
let apiTaskSeq = 0;
// После повторного входа вернуться на ту же страницу.
const loginUrl = () => '/login?next=' + encodeURIComponent(location.pathname + location.search);

async function api(path, opts = {}) {
  if (opts.method === 'POST' && typeof window.stageModelForPath === 'function') {
    const model = window.stageModelForPath(path);
    if (model) opts = {...opts, body: {...(opts.body || {}), model: opts.body?.model || model}};
  }
  // Автосохранение стиля — не генерация: без статуса «Генерация стиля…» во вкладке.
  const operation = /\/(?:generate|refine|style|assign|tts)$/.test(path) && opts.method === 'POST' && !(opts.body && 'saveStyle' in opts.body);
  const labels = path.includes('/ideas/') ? 'Генерация идей' : path.includes('/script/') ? 'Работа над сценарием' : path.includes('/style') ? 'Генерация стиля' : path.includes('/assign') ? 'Распределение голосов' : path.includes('/tts') ? 'Генерация озвучки' : 'Генерация';
  const token = Symbol();
  const taskId = 'api-' + (++apiTaskSeq);
  const tabLabel = !operation || path.endsWith('/tts') ? '' : path.includes('/ideas/') ? 'Идеи' : path.includes('/script/') ? 'Сценарий' : path.includes('/style') ? 'Стиль' : path.includes('/assign') ? 'Голоса' : 'Генерация';
  if (operation) { S.operations.set(token, labels); status(labels + '…', 'busy'); if (tabLabel) window.TaskStatus?.progress(taskId, tabLabel, null); }
  try {
  const rawBody = opts.raw ? opts.body : null;
  const res = await fetch(path, {
    method: opts.method || 'GET',
    headers: opts.body ? { 'Content-Type': opts.raw ? (opts.body.type || 'application/octet-stream') : 'application/json' } : {},
    body: opts.raw ? rawBody : (opts.body ? JSON.stringify(opts.body) : undefined),
  });
  // сессия истекла или был сброс пароля — возвращаем на страницу входа
  if (res.status === 401 && !path.includes('/login')) {
    location.href = loginUrl();
    throw new Error('Требуется вход');
  }
  const txt = await res.text();
  let data;
  try { data = txt ? JSON.parse(txt) : {}; } catch { data = { raw: txt }; }
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
  } catch (e) {
    if (operation) status(labels + ': ошибка', 'err');
    if (tabLabel) window.TaskStatus?.fail(taskId, tabLabel + ': ошибка');
    throw e;
  } finally {
    if (tabLabel && window.TaskStatus?.has(taskId)) window.TaskStatus.done(taskId, tabLabel + ': готово');
    if (operation) {
      S.operations.delete(token);
      if (S.operations.size) status([...S.operations.values()].join(' · ') + '…', 'busy');
      else if (!$('#statusBar').classList.contains('err')) status(labels + ': готово', '');
    }
  }
}

async function apiText(path) {
  const res = await fetch(path, { credentials: 'same-origin' });
  if (res.status === 401) {
    location.href = loginUrl();
    throw new Error('Требуется вход');
  }
  const text = await res.text();
  if (!res.ok) {
    let message = text;
    try { message = JSON.parse(text).error || message; } catch {}
    throw new Error(message || `HTTP ${res.status}`);
  }
  return text;
}

async function logout() {
  try { await api('/api/logout', { method: 'POST' }); } catch {}
  location.href = '/login';
}

function status(text, kind = '') {
  const bar = $('#statusBar');
  $('#statusText').textContent = text;
  bar.className = 'status-bar ' + kind;
}

let toastTimer = 0;
let notificationAudio = null, lastCompletionSound = 0;
document.addEventListener('pointerdown', () => {
  try {
    notificationAudio ||= new (window.AudioContext || window.webkitAudioContext)();
    notificationAudio.resume().catch(() => {});
  } catch {}
}, {passive:true});
function completionSound() {
  if (!notificationAudio || notificationAudio.state !== 'running' || performance.now() - lastCompletionSound < 800) return;
  lastCompletionSound = performance.now();
  const ctx = notificationAudio, start = ctx.currentTime;
  const oscillator = ctx.createOscillator(), gain = ctx.createGain();
  oscillator.type = 'sine';
  oscillator.frequency.setValueAtTime(880,start);
  oscillator.frequency.exponentialRampToValueAtTime(1320,start+.065);
  gain.gain.setValueAtTime(.0001,start);
  gain.gain.exponentialRampToValueAtTime(.045,start+.008);
  gain.gain.exponentialRampToValueAtTime(.0001,start+.14);
  oscillator.connect(gain); gain.connect(ctx.destination);
  oscillator.start(start); oscillator.stop(start+.15);
  oscillator.onended = () => { oscillator.disconnect(); gain.disconnect(); };
}
function toast(msg, kind = '', ms = 4200) {
  if (kind === 'ok') completionSound();
  const el = document.createElement('div');
  el.className = 'toast ' + kind;
  el.textContent = msg;
  $('#toasts').appendChild(el);
  setTimeout(() => { el.classList.add('out'); setTimeout(() => el.remove(), 220); }, ms);
}

function busy(btn, on, label) {
  if (!btn) return;
  if (on) {
    btn.dataset.label ??= btn.innerHTML;
    btn.disabled = true;
    btn.classList.add('is-loading');
    btn.innerHTML = `<span class="spin"></span>${label || 'Работаю…'}`;
  } else {
    btn.disabled = false;
    btn.classList.remove('is-loading');
    if (btn.dataset.label) btn.innerHTML = btn.dataset.label;
  }
}

// 63.4 → «1:03»: время реплик и плеера в привычном виде.
// Сообщения старых заданий (сохранены в базе) показываем новыми понятными словами.
const LEGACY_STEP_MESSAGES = {
  'Импортирована, локальная проверка пройдена.': 'Сцена загружена и проверена.',
  'Общий HTML собран, статические проверки пройдены.': 'Ролик собран и проверен.',
};
const friendlyStepMessage = (text) => LEGACY_STEP_MESSAGES[text] || text;

const clockTime = (sec) => {
  const t = Math.max(0, Math.floor(Number(sec) || 0));
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}`;
};
const fmtDate = (iso) => {
  const d = new Date(iso);
  return d.toLocaleDateString('ru-RU', { day: '2-digit', month: 'short' }) + ' ' +
         d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
};

/* ============================================================
   Навигация
   ============================================================ */
let leavingSettings = null;
function showTab(name, opts = {}) {
  if (name === 'content' && !S.story) name = 'library';
  if (!opts.force && name !== 'settings' && S.tab === 'settings' && S.settingsDirty) {
    leavingSettings ||= uiConfirm('В настройках есть несохранённые изменения. Перейти без сохранения?', {title: 'Уйти без сохранения?', ok: 'Перейти без сохранения', danger: true})
      .then((ok) => { leavingSettings = null; if (ok) showTab(name, {force: true}); });
    return;
  }
  S.tab = name;
  $$('.tab').forEach((t) => t.classList.toggle('is-active', t.dataset.tab === name));
  $$('.nav-item').forEach((b) => b.classList.toggle('is-active', b.dataset.tab === name));
  if (name === 'content') showStep(S.step);
  if (name === 'library') renderLibrary();
  // Форма ещё не заполнялась: «изменения» могли появиться только от автозаполнения браузера — сбрасываем их.
  if (name === 'settings' && (!S.settingsDirty || !S.settingsFilled)) {
    if (!S.settingsFilled) { S.settingsDirty = false; $('#settingsStatus').textContent = ''; }
    fillSettings();
  }
  if (name !== 'content') moveFinalPlayer(0);
  $('#projectBar').hidden = false;
  window.onNavigate?.();
}

function showStep(n) {
  const changed = S.step !== n;
  if (typeof moveFinalPlayer === 'function') moveFinalPlayer(S.tab === 'content' ? n : 0);
  S.step = n;
  const order = ['ideas', 'script', 'style', 'anim', 'cues', 'voice', 'render', 'subtitles', 'audio', 'publish'];
  order.forEach((k, i) => $('[data-panel="' + k + '"]').classList.toggle('is-active', i === n - 1));
  $('#projectBar').hidden = false;
  updatePartContext();
  window.dispatchEvent(new CustomEvent('studio-context'));
  if (changed) $('.tab[data-tab="content"]').scrollTop = 0;
  window.onNavigate?.();
}

const maxStep = () => {
  if (!S.story) return 1;
  const hasFinal = Object.values(S.story.revisions || {}).some((v) => v.some((r) => r.isFinal));
  const anim = (S.story.animations || []).some((a) => a.isFinal);
  const voiced = (S.story.voiceTracks || []).some((t) => t.ok);
  if (voiced) return 7;
  if (anim) return 6;
  if (hasFinal) return 3;
  return S.story.ideas?.length ? 2 : 1;
};

function refreshSteps() {
  const m = maxStep();
  const fin = S.story ? Object.values(S.story.revisions || {}).find((v) => v.some((r) => r.isFinal)) : null;
  $('#projMeta').textContent = S.story
    ? `${fmtDate(S.story.createdAt)} · ${fin ? fin[0].wordCount + ' слов' : 'сценария нет'}`
    : '';
  showStep(S.step);
}

/* ============================================================
   Загрузка данных
   ============================================================ */
async function loadSettings() {
  S.settings = await api('/api/settings');
  await Promise.all([loadMotionStyles(), loadPromptCatalog()]);
  const s = S.settings;
  $('#ideaCount').value = s.ideaCount;
  $('#genre').value = s.genre;
  $('#scriptWordsHint').textContent = `${s.minWords}–${s.maxWords}`;
  // ключи не приходят из сервера — только признак наличия
  $('#setClodexKey').placeholder = s.clodexKeySet ? 'ключ сохранён на сервере' : 'не задан';
  $('#setFishKey').placeholder = s.fishKeySet ? 'ключ сохранён на сервере' : 'не задан';
  $('#setFreesoundKey').placeholder = s.freesoundKeySet ? 'ключ сохранён на сервере' : 'не задан';
  $('#setTelegramToken').placeholder = s.telegramTokenSet ? 'токен сохранён на сервере' : 'не задан';
  $('#keysHint').textContent = s.clodexKeySet
    ? 'Ключ CLODEX задан. Чтобы заменить его, введите новый и сохраните настройки.'
    : 'Ключ CLODEX не задан — без него не работают идеи, сценарий, стиль и анимация.';
  $('#fishKeyHint').textContent = s.fishKeySet
    ? 'Ключ Fish Audio задан. Чтобы заменить его, введите новый и сохраните настройки.'
    : 'Ключ Fish Audio не задан — без него не работает озвучка. Его можно задать и переменной окружения API_FISH.';
  updateSettingsNav();
  updatePromptPreview();
  updateScriptPromptPreview();
}

/** Голоса категории текущего языка: русские реплики — русскими голосами, английские — английскими. */
function langVoices(lang = S.lang) {
  return S.voices.filter(v => (v.lang === 'en' ? 'en' : 'ru') === lang);
}
/** Ключ словарей истории для языка: русский — «id» (как раньше), английский — «id:en». */
function langKey(id, lang = S.lang) { return lang === 'en' ? `${id}:en` : String(id); }
const trackLang = t => (t?.lang === 'en' ? 'en' : 'ru');
const LANG_TITLE = { ru: 'Русский', en: 'English' };
/** Языки озвучки истории (галочки на шаге «Озвучка»); по умолчанию — только русский. */
function storyLanguages(story = S.story) {
  const list = ['ru', 'en'].filter(l => (story?.speechLanguages || ['ru']).includes(l));
  return list.length ? list : ['ru'];
}
/** Язык, открытый в прошлый раз для этой истории, если он ещё отмечен. */
function pickLanguage(story = S.story) {
  const saved = story ? localStorage.getItem(`speech-lang:${story.id}`) : null;
  const list = storyLanguages(story);
  return list.includes(saved) ? saved : list[0];
}
async function loadVoices() {
  S.voices = await api('/api/voices');
  renderVoiceEditor();
  updateSettingsNav();
}

/** Строки состояния разделов «Сервис» и «Озвучка» в меню настроек: сразу видно, чего не хватает. */
function updateSettingsNav() {
  const s = S.settings, nav = window.SettingsNav;
  if (!nav || !('clodexKeySet' in s)) return;
  nav.status('service', s.clodexKeySet ? 'ключ CLODEX задан' : 'нужен ключ CLODEX', s.clodexKeySet ? 'ok' : 'warn');
  nav.status('voice', s.fishKeySet ? `ключ задан · голосов: ${S.voices.length}` : 'нужен ключ Fish Audio', s.fishKeySet ? 'ok' : 'warn');
}

async function loadStories() {
  S.stories = await api('/api/stories');
}

async function openStory(id, options = {}) {
  if (S.story?.id !== id && $$('#partsWrap textarea').some((t) => t.value !== t.dataset.savedValue) && !(await uiConfirm('В сценарии есть несохранённый текст. Открыть другой проект без сохранения?', {ok: 'Открыть без сохранения'}))) return;
  const story = await api(`/api/stories/${id}`);
  const drafts = S.story?.id === id ? capturePartDrafts() : null;
  S.story = story;
  S.lang = pickLanguage(story);
  window.dispatchEvent(new CustomEvent('speech-language-change'));
  $('#styleText').value = S.story.visualStyle || '';
  $('#styleNotes').value = localStorage.getItem(`styleNotes:${id}`) || '';
  $('#scriptDetails').value = S.story.scriptDetails || '';
  restoreAnimationDetails();
  restoreMotionOptions();
  localStorage.setItem('storyId', String(id));
  S.animHtml = '';
  S.cues = [];
  S.assign = {};
  $('#projTitle').textContent = S.story.title || 'Без названия';
  $('#topic').value = S.story.title || '';
  await loadPreview('');
  renderIdeas();
  renderParts(drafts, options.savedPart);
  renderAnimSide();
  renderVoiceTable();
  await loadStories();
  refreshSteps();
  if (S.tab === 'library') renderLibrary();
  await loadCurrentAnim();
  await refreshJob();
}

async function reloadAll() {
  await loadSettings();
  await loadVoices();
  await loadStories();
  if (S.story) await openStory(S.story.id);
}

/* ============================================================
   ШАГ 1 · Идеи
   ============================================================ */
// Та же подстановка, что и на сервере (prompts.fill): только известные {name}, одна проходка.
function fillPrompt(template, values) {
  return String(template || '').replace(/\{([A-Za-z_][A-Za-z0-9_]*)\}/g, (match, name) =>
    Object.prototype.hasOwnProperty.call(values, name) ? String(values[name]) : match);
}

function updatePromptPreview() {
  const s = S.settings;
  if (!s.ideasPrompt) return;
  const count = $('#ideaCount').value || s.ideaCount;
  const genre = $('#genre').value || s.genre;
  const values = { count, genre, episodes: s.episodes, duration: s.partDurationSec };
  $('#ideasPromptPreview').textContent =
    fillPrompt(s.ideasPrompt, values).trim() + '\n\n' + fillPrompt(s.ideasFormatPrompt, values).trim();
}

function updateScriptPromptPreview() {
  const s = S.settings;
  if (!s.scriptPartPrompt) return;
  $('#scriptPromptPreview').textContent = fillPrompt(s.scriptPartPrompt, {
    part: 1, topic: $('#topic').value.trim() || '[ВСТАВЬТЕ НАЗВАНИЕ ИЛИ ИДЕЮ]',
    min_words: s.minWords, max_words: s.maxWords, part_goal: s.scriptPartGoal1 || '',
    previous: '(это первая часть)', ending: 'Титры: Часть 2 — короткая интрига',
  }).trim();
}

$('#topic').addEventListener('input', updateScriptPromptPreview);

['#ideaCount', '#genre'].forEach((sel) =>
  $(sel).addEventListener('input', () => { updatePromptPreview(); }));

function renderIdeas() {
  const grid = $('#ideasGrid');
  const ideas = S.story?.ideas || [];
  if (!ideas.length) {
    grid.innerHTML = '<div class="empty">Здесь появятся идеи. Задайте параметры и нажмите «Сгенерировать идеи».</div>';
    return;
  }
  grid.innerHTML = ideas.map((i) => `
    <article class="idea-card ${i.chosen ? 'is-picked' : ''}" data-id="${i.id}">
      <div class="idea-num"><span>#${String(i.pos + 1).padStart(2, '0')}</span></div>
      <h4>${esc(i.title)}</h4>
      <div class="idea-foot">
        <span class="pick-tag">✓ выбрано</span>
        <span class="muted tiny">Выбрать →</span>
      </div>
    </article>`).join('');

  $$('.idea-card', grid).forEach((card) => card.onclick = () => {
    const idea = ideas.find((i) => i.id === +card.dataset.id);
    $('#imTitle').textContent = idea.title;
    $('#imBody').textContent = idea.summary || idea.title;
    $('#imPick').dataset.id = idea.id;
    $('#imPick').click();
  });
}

$('#imPick').onclick = async () => {
  const id = $('#imPick').dataset.id;
  $('#ideaModal').hidden = true;
  busy($('#imPick'), true);
  try {
    const r = await api(`/api/stories/${S.story.id}/ideas/${id}/choose`, { method: 'POST' });
    await openStory(S.story.id);
    $('#topic').value = r.title;
    $('#projTitle').textContent = r.title;
    updatePromptPreview();
    toast('Идея выбрана. Теперь можно написать сценарий.', 'ok');
    showStep(2);
  } catch (e) { toast(e.message, 'err'); }
  busy($('#imPick'), false);
};

$('#btnGenIdeas').onclick = async () => {
  if (!S.story) return toast('Сначала создайте историю', 'err');
  busy($('#btnGenIdeas'), true, 'Генерирую…');
  status('ИИ придумывает идеи…', 'busy');
  try {
    await api('/api/settings', {
      method: 'POST',
      body: {
        ideaCount: +$('#ideaCount').value,
        genre: $('#genre').value,
      },
    });
    await loadSettings();
    const r = await api(`/api/stories/${S.story.id}/ideas/generate`, { method: 'POST', body: {} });
    await openStory(S.story.id);
    status(`Готово: ${r.count} идей`, '');
    toast(`Сгенерировано идей: ${r.count}`, 'ok');
  } catch (e) {
    status('Ошибка', 'err');
    toast(e.message, 'err', 8000);
  }
  busy($('#btnGenIdeas'), false);
};

/* ============================================================
   ШАГ 2 · Сценарий
   ============================================================ */
function capturePartDrafts(textareas = $$('#partsWrap [data-role="text"]'), instructions = $$('#partsWrap [data-role="instr"]')) {
  const instructionByPart = new Map(instructions.map((input) => [String(input.dataset.part), input.value]));
  return new Map(textareas.map((ta) => [String(ta.dataset.part), {
    value: ta.value,
    revisionId: String(ta.dataset.revision ?? ''),
    savedValue: String(ta.dataset.savedValue ?? ta.value),
    explicitRevisionSelection: ta.dataset.explicitRevisionSelection === 'true',
    instruction: instructionByPart.get(String(ta.dataset.part)) ?? '',
  }]));
}

function restorePartDrafts(drafts, savedPart = null, textareas = $$('#partsWrap [data-role="text"]'), instructions = $$('#partsWrap [data-role="instr"]')) {
  const instructionByPart = new Map(instructions.map((input) => [String(input.dataset.part), input]));
  for (const ta of textareas) {
    const part = String(ta.dataset.part);
    const draft = drafts?.get(part);
    const saved = savedPart && String(savedPart.part) === part ? savedPart : null;
    let preserved = false;
    if (draft && saved && draft.revisionId === String(saved.requestRevisionId ?? '')) {
      ta.value = draft.value;
      ta.dataset.revision = String(saved.revisionId);
      ta.dataset.savedValue = saved.body;
      ta.dataset.explicitRevisionSelection = 'false';
      preserved = true;
    } else if (draft && (draft.value !== draft.savedValue || draft.explicitRevisionSelection)) {
      ta.value = draft.value;
      ta.dataset.revision = draft.revisionId || ta.dataset.revision;
      ta.dataset.savedValue = draft.savedValue;
      ta.dataset.explicitRevisionSelection = String(draft.explicitRevisionSelection);
      preserved = true;
    }
    const input = instructionByPart.get(part);
    if (draft && input) input.value = draft.instruction;
    if (!preserved) ta.dataset.savedValue = ta.value;
  }
}

function renderParts(drafts = null, savedPart = null) {
  const wrap = $('#partsWrap');
  const revs = S.story?.revisions || {};
  const numbers=Object.keys(revs).map(Number).sort((a,b)=>a-b), selectedPart=String(S.wantPart || $('#animPart').value);
  S.wantPart = null;
  $('#btnGenScript').textContent=numbers.length?'＋ Добавить часть':'Написать часть 1';
  $('#partDescriptionLabel').textContent=numbers.length?`Пожелания к части ${Math.max(...numbers)+1} · необязательно`:'Пожелания к части 1 · необязательно';
  $('#animPart').innerHTML=(numbers.length?numbers:[1]).map(n=>`<option value="${n}">Часть ${n}</option>`).join('');
  if(numbers.includes(+selectedPart))$('#animPart').value=selectedPart;
  if (!Object.keys(revs).length) {
    wrap.innerHTML = '<div class="empty">Сценарий ещё не написан. Укажите тему и нажмите «Написать часть 1».</div>';
    return;
  }
  wrap.innerHTML = Object.keys(revs).map(Number).sort((a,b)=>a-b).map((n) => {
    const list = revs[String(n)] || [];
    if (!list.length) {
      return `<section class="part" data-part="${n}">
        <header class="part-head"><h3>Часть ${n}</h3><span class="muted tiny">пока пусто</span></header>
        <div class="part-body"><p class="muted tiny">Эта часть не была сгенерирована.</p></div></section>`;
    }
    const cur = list[list.length - 1];
    return `<section class="part ${cur.isFinal ? 'is-final' : ''}" data-part="${n}">
      <header class="part-head">
        <h3>Часть ${n}</h3>
        <span class="part-chip ${cur.isFinal ? 'final' : 'src-' + cur.source}">${cur.isFinal ? 'финальная' : 'черновик'}</span>
        <span class="part-chip src-${cur.source}">${cur.source === 'ai' ? 'создано ИИ' : cur.source === 'edit' ? 'изменено вами' : 'уточнено ИИ'}</span>
        <span class="spacer"></span>
        <span class="muted tiny">${cur.wordCount} слов · v${cur.version}</span>
      </header>
      <div class="part-body">
        <textarea data-role="text" data-part="${n}" data-revision="${cur.id}">${esc(cur.body)}</textarea>
        <div class="approval-bar">
          <button class="btn btn-primary btn-sm" data-act="approve" data-part="${n}">${cur.isFinal ? 'Перейти к стилю →' : 'Утвердить и перейти к стилю →'}</button>
          <span class="muted tiny">${cur.isFinal ? 'Версия утверждена.' : 'Станет финальной версией части. Предыдущие версии останутся.'}</span>
        </div>
        <div class="refine-bar">
          <input type="text" data-role="instr" data-part="${n}" placeholder="Уточнение для модели: «сделай концовку страшнее», «убери диалоги»…">
          <button class="btn btn-ghost btn-sm" data-act="refine" data-part="${n}">Уточнить у модели</button>
           <button class="btn btn-ghost btn-sm" data-act="save" data-part="${n}">Сохранить новую версию</button>
          <button class="btn btn-ghost btn-sm" data-act="regen" data-part="${n}">Сгенерировать заново</button>
        </div>
        <details>
          <summary class="muted tiny" style="cursor:pointer">Все версии (${list.length})</summary>
          <div class="vlist" style="margin-top:9px">
            ${list.map((v) => `<div class="vrow ${v.isFinal ? 'is-final' : ''}" data-rev="${v.id}">
                <span class="vn">v${v.version}</span>
                <span class="vt">${esc(v.body.slice(0, 90))}…</span>
                <span class="vw">${v.wordCount} сл.</span>
                ${v.isFinal ? '<span class="part-chip final">финальная</span>' : `<button class="btn btn-ghost btn-sm" data-pick="${v.id}" data-part="${n}">Сделать финальной</button>`}
              </div>`).join('')}
          </div>
        </details>
      </div>
    </section>`;
  }).join('');

  $$('#partsWrap textarea').forEach((ta) => ta.addEventListener('input', () => {
    ta.style.height = 'auto';
    ta.style.height = ta.scrollHeight + 'px';
  }));
  restorePartDrafts(drafts, savedPart);

  $$('#partsWrap [data-act]').forEach((b) => b.onclick = () => partAction(b));
 $$('#partsWrap [data-role="instr"]').forEach((input) => input.onkeydown = (e) => {
 if (e.key === 'Enter') { e.preventDefault(); input.closest('.refine-bar')?.querySelector('[data-act="refine"]')?.click(); }
 });
  $$('#partsWrap [data-pick]').forEach((b) => b.onclick = async (e) => {
    e.stopPropagation();
    const part = +b.dataset.part;
    const versions = S.story.revisions[String(part)] || [];
    const next = versions.find((v) => v.id === +b.dataset.pick);
    const previous = versions.find((v) => v.isFinal);
    if (!(await uiConfirm(`Утвердить v${next.version} (${next.wordCount} слов) вместо ${previous ? 'v' + previous.version + ' (' + previous.wordCount + ' слов)' : 'невыбранной версии'}?\n\nНачало новой версии:\n${next.body.slice(0, 350)}\n\nПредыдущая версия останется в истории.`, {title: 'Утвердить версию?', ok: 'Утвердить'}))) return;
    await api(`/api/stories/${S.story.id}/script/final`, {
      method: 'POST', body: { part: +b.dataset.part, revisionId: +b.dataset.pick },
    });
    await openStory(S.story.id);
    toast('Версия выбрана', 'ok');
  });
  $$('#partsWrap .vrow').forEach((r) => r.onclick = (e) => {
    if (e.target.closest('button')) return;
    const v = (S.story.revisions[r.closest('.part').dataset.part] || []).find((x) => x.id === +r.dataset.rev);
    if (v) {
      const ta = $('[data-role="text"][data-part="' + r.closest('.part').dataset.part + '"]');
      ta.value = v.body;
      ta.dataset.revision = v.id;
      ta.dataset.savedValue = v.body;
      ta.dataset.explicitRevisionSelection = 'true';
    }
  });
}

async function partAction(btn) {
  const part = +btn.dataset.part;
  const act = btn.dataset.act;
  const storyId = S.story.id;
  const ta = $(`[data-role="text"][data-part="${part}"]`);
  const instr = $(`[data-role="instr"][data-part="${part}"]`)?.value.trim() || '';

  if (act === 'approve') {
    if (!ta.value.trim()) return toast('Сценарий не может быть пустым', 'err');
    const versions = S.story.revisions[String(part)] || [];
    const selected = versions.find((v) => v.id === +ta.dataset.revision);
    const previous = versions.find((v) => v.isFinal);
    if (previous && (previous.id !== selected?.id || ta.value !== selected?.body) && !(await uiConfirm(`Заменить финальный сценарий Части ${part} текущим текстом? Предыдущая версия сохранится.`, {title: 'Заменить финальный сценарий?', ok: 'Заменить'}))) return;
    busy(btn, true, 'Утверждаю…');
    try {
      const requestBody = ta.value;
      const requestRevisionId = String(ta.dataset.revision ?? '');
      const requestSelected = versions.find((v) => v.id === +requestRevisionId);
      let revisionId = requestSelected?.id;
      if (!requestSelected || requestBody !== requestSelected.body) {
        const saved = await api(`/api/stories/${storyId}/script/save`, {
          method: 'POST', body: {part, body: requestBody, parentId: requestSelected?.id},
        });
        revisionId = saved.id;
      }
      await api(`/api/stories/${storyId}/script/final`, {
        method: 'POST', body: {part, revisionId},
      });
      if (String(S.story?.id) === String(storyId)) {
        $('#animPart').value = String(part);
        localStorage.setItem('storyPart', String(part));
        await openStory(storyId, {savedPart: {part, body: requestBody, revisionId, requestRevisionId}});
        goToStep(3);
      }
      toast(`Часть ${part} утверждена. Теперь выберите стиль.`, 'ok');
    } catch (e) { toast(e.message, 'err', 8000); }
    finally { busy(btn, false); }
    return;
  }

  if (act === 'regen') {
    const requestBody = ta.value;
    const requestRevisionId = String(ta.dataset.revision ?? '');
    busy(btn, true, 'Пишу…');
    try {
      const r = await api(`/api/stories/${storyId}/script/refine`, {
        method: 'POST', body: { part, body: requestBody, instruction: 'Полностью перепиши эту часть с нуля, сохранив тему и структуру. Новый вариант.' },
      });
      if (ta.value === requestBody && String(ta.dataset.revision ?? '') === requestRevisionId) ta.value = r.body;
      const saved = await api(`/api/stories/${storyId}/script/save`, { method: 'POST', body: { part, body: r.body } });
      if (String(S.story?.id) === String(storyId)) await openStory(storyId, {savedPart: {part, body: r.body, revisionId: saved.id, requestRevisionId}});
      toast('Часть переписана', 'ok');
    } catch (e) { toast(e.message, 'err'); }
    busy(btn, false);
    return;
  }

  if (act === 'refine') {
    if (!instr) return toast('Напишите уточнение', 'warn');
    const requestBody = ta.value;
    const requestRevisionId = String(ta.dataset.revision ?? '');
    busy(btn, true, 'Уточняю…');
    try {
      const r = await api(`/api/stories/${storyId}/script/refine`, {
        method: 'POST', body: { part, body: requestBody, instruction: instr },
      });
      if (ta.value === requestBody && String(ta.dataset.revision ?? '') === requestRevisionId) ta.value = r.body;
      toast('Готово, проверьте текст и сохраните', 'ok');
    } catch (e) { toast(e.message, 'err'); }
    busy(btn, false);
    return;
  }

  if (act === 'save') {
    const requestBody = ta.value;
    const requestRevisionId = String(ta.dataset.revision ?? '');
    busy(btn, true);
    try {
      const saved = await api(`/api/stories/${storyId}/script/save`, { method: 'POST', body: { part, body: requestBody } });
      if (String(S.story?.id) === String(storyId)) await openStory(storyId, {savedPart: {part, body: requestBody, revisionId: saved.id, requestRevisionId}});
       toast(`Новая версия Части ${part} сохранена. Проверьте и утвердите её в списке версий.`, 'ok');
    } catch (e) { toast(e.message, 'err'); }
    busy(btn, false);
  }
}

$('#btnAddScriptManual').onclick = async () => {
  if (!S.story) return toast('Сначала создайте историю', 'err');
  const part = Math.max(0, ...Object.keys(S.story.revisions || {}).map(Number)) + 1;
  const text = await uiDialog({
    title: `Часть ${part} вручную`,
    text: 'Вставьте или напишите текст части. ИИ не используется: текст сохранится как новая версия, затем его можно утвердить.',
    input: {multiline: true, rows: 14, maxLength: 20000, placeholder: 'Текст части сценария…'},
    ok: 'Добавить часть',
    wide: true,
  });
  if (text === null) return;
  if (!text.trim()) return toast('Текст части пустой', 'warn');
  const btn = $('#btnAddScriptManual');
  busy(btn, true, 'Сохраняю…');
  try {
    await api(`/api/stories/${S.story.id}/script/save`, { method: 'POST', body: { part, body: text.trim() } });
    S.wantPart = String(part);
    await openStory(S.story.id);
    toast(`Часть ${part} добавлена. Проверьте текст и утвердите её.`, 'ok');
  } catch (e) { toast(e.message, 'err'); }
  finally { busy(btn, false); }
};

$('#btnGenScript').onclick = async () => {
  if (!S.story) return toast('Сначала создайте историю', 'err');
  const topic = $('#topic').value.trim();
  if (!topic) return toast('Укажите тему или выберите идею', 'warn');
  busy($('#btnGenScript'), true, 'Пишу план…');
  status('Сценарий генерируется по частям…', 'busy');
  try {
    const targetPart = Math.max(0,...Object.keys(S.story.revisions || {}).map(Number)) + 1;
    const created = await api(`/api/stories/${S.story.id}/script/generate`, { method: 'POST', body: { topic, details: $('#scriptDetails').value.trim(), singlePart: targetPart, minWords:+$('#partMinWords').value, maxWords:+$('#partMaxWords').value } });
    const jobId = created.id;
    $('#scriptProgress').hidden = false;
    TaskStatus.progress('script', `Сценарий ч.${targetPart}`, 0);
    let finished = false;
    while (!finished) {
      await new Promise((resolve) => setTimeout(resolve, 1800));
      const data = await api(`/api/stories/${S.story.id}/script/jobs`);
      const job = data.jobs.find((j) => j.id === jobId);
      if (!job) continue;
      const done = job.progress?.completed || 0, total = job.progress?.total || 1;
      $('#scriptProgressTitle').textContent = `Часть ${targetPart}`;
      $('#scriptProgressPercent').textContent = `${Math.floor(done / total * 100)}%`;
      $('#scriptProgressBar').style.width = `${Math.floor(done / total * 100)}%`;
      $('#scriptProgressText').textContent = job.message || 'ИИ пишет текст…';
      TaskStatus.progress('script', `Сценарий ч.${targetPart}`, done / total * 100);
      if (job.status === 'done') {
        finished = true;
        await openStory(S.story.id);
        status(`Сценарий части ${targetPart} готов`, '');
        TaskStatus.done('script', `Сценарий ч.${targetPart} готов`);
        $('#scriptDetails').value='';
        toast(`Часть ${targetPart} готова`, 'ok');
      } else if (job.status === 'error') {
        finished = true;
        throw new Error(job.message || 'Ошибка генерации сценария');
      }
    }
  } catch (e) {
    status('Ошибка сценария', 'err');
    if (TaskStatus.has('script')) TaskStatus.fail('script', 'Сценарий: ошибка');
    toast(e.message, 'err', 8000);
  }
  busy($('#btnGenScript'), false);
  $('#btnGenScript').textContent = Object.keys(S.story?.revisions || {}).length ? '＋ Добавить часть' : 'Написать часть 1';
};

/* ============================================================
   ШАГ 3 · Анимация
   ============================================================ */
const frame = () => $('#previewFrame');
const previewWindow = () => PreviewRuntime.current();
const playerHome = document.createElement('div');
$('.phone').before(playerHome);
const previewAudio = new Map();
function mixKey() { return `mix:${S.story?.id}:${S.viewedAnimId}`; }
function readMix() {
  try { return JSON.parse(localStorage.getItem(mixKey())) || {}; } catch { return {}; }
}
function cueVolume(key) { return readMix().cues?.[key] ?? 1; }
function voiceMasterVolume() { return readMix().voiceMaster ?? 1; }
function effectiveCueVolume(key) { return cueVolume(key) * voiceMasterVolume(); }
$('#voiceMasterVolume').oninput = () => {
  const mix=readMix();mix.voiceMaster=+$('#voiceMasterVolume').value;
  localStorage.setItem(mixKey(),JSON.stringify(mix));
  $('#voiceMasterValue').textContent=Math.round(mix.voiceMaster*100)+'%';
  window.voicePlayback?.setVolumes?.();
  syncPreviewAudio(+$('#seek').value);
};
function saveMix() {
  const mix = readMix();
  mix.music = +$('#musicVolume').value; mix.effects = +$('#effectsVolume').value;
  localStorage.setItem(mixKey(), JSON.stringify(mix));
}
function stopPreviewAudio() { previewAudio.forEach((a) => a.pause()); window.voicePlayback?.pause?.(); }
function syncPreviewAudio(t, force = false) {
  if (window.voicePlayback?.ready()) { window.voicePlayback.sync(t, force); return; }
  const tracks = (S.story?.voiceTracks || []).filter((tr) => tr.ok && tr.animId === S.viewedAnimId && trackLang(tr) === S.lang && S.assign[tr.cueKey] === tr.voiceId);
  for (const tr of tracks) {
    const cue = S.cues.find((c) => c.key === tr.cueKey);
    if (!cue) continue;
    let a = previewAudio.get(tr.id);
    if (!a) { a = new Audio(`/api/stories/${S.story.id}/voices/audio/${tr.id}`); a.preload = 'auto'; previewAudio.set(tr.id, a); }
    a.volume = effectiveCueVolume(cue.key);
    if (!playing || t < cue.start || t >= cue.end) { a.pause(); continue; }
    const rate = 1;
    a.playbackRate = rate;
    const at = (t - cue.start) * rate;
    if (force || Math.abs(a.currentTime - at) > .3) { try { a.currentTime = at; } catch {} }
    if (a.paused) a.play().catch(() => {});
  }
}
function updateSceneAudio() {
  const api = previewWindow()?.STA_AUDIO;
  const supported = typeof api?.setVolumes === 'function';
  $('#musicVolume').disabled = $('#effectsVolume').disabled = !supported;
  $('#sceneAudioHint').textContent = supported ? 'Отдельные каналы сцены доступны.' : 'У этой анимации нет отдельных каналов музыки и эффектов. Они не будут добавлены в экспорт. Озвучку можно настроить ниже.';
  if (supported) api.setVolumes({music:+$('#musicVolume').value,effects:+$('#effectsVolume').value});
}
function renderMixer() {
  const mix = readMix();
  $('#voiceMasterVolume').value=voiceMasterVolume();
  $('#voiceMasterValue').textContent=Math.round(voiceMasterVolume()*100)+'%';
  $('#musicVolume').value = mix.music ?? .25; $('#effectsVolume').value = mix.effects ?? .5;
  $('#cueMixer').innerHTML = S.cues.map((c,i) => `<label class="field mixer-cue"><span>${i+1}. ${esc(plainCue(c.text))} <output>${Math.round(cueVolume(c.key)*100)}%</output></span><input type="range" min="0" max="1" step="0.01" value="${cueVolume(c.key)}" data-mix="${i}"></label>`).join('');
  $$('#cueMixer input').forEach((input) => input.oninput = () => {
    const current = readMix(); current.cues ||= {}; current.cues[S.cues[+input.dataset.mix].key] = +input.value;
    localStorage.setItem(mixKey(),JSON.stringify(current));
    input.previousElementSibling.querySelector('output').textContent = `${Math.round(+input.value*100)}%`;
    syncPreviewAudio(+$('#seek').value);
    window.voicePlayback?.setVolumes?.();
  });
  updateSceneAudio();
}
function moveFinalPlayer(n) {
  if (n === 7 || n === 8 || n === 9) { const slot=$(n === 9 ? '#audioPlayerSlot' : n === 8 ? '#subtitlePlayerSlot' : '#finalPlayerSlot'); if(slot.moveBefore)slot.moveBefore($('.phone'),null);else if($('.phone').parentElement!==slot)slot.append($('.phone')); renderMixer(); }
  else { playerHome.after($('.phone')); stopPreviewAudio(); previewWindow()?.STA_AUDIO?.pause?.(); }
}
$('#musicVolume').oninput = $('#effectsVolume').oninput = () => { saveMix(); updateSceneAudio(); renderMixer(); };
const phonePlayer = $('.phone');
const fullscreenButton = $('#btnFullscreen');
function syncFullscreenButton() {
  const expanded = document.fullscreenElement === phonePlayer || phonePlayer.classList.contains('fullscreen-fallback');
  fullscreenButton.innerHTML = icon(expanded ? 'close' : 'expand');
  fullscreenButton.title = expanded ? 'Выйти из полного экрана' : 'На весь экран';
  fullscreenButton.setAttribute('aria-label', fullscreenButton.title);
  fullscreenButton.setAttribute('aria-pressed', String(expanded));
  requestAnimationFrame(fitPreview);
}
fullscreenButton.onclick = async () => {
  try {
    if (document.fullscreenElement === phonePlayer) {
      await document.exitFullscreen();
    } else if (phonePlayer.classList.contains('fullscreen-fallback')) {
      phonePlayer.classList.remove('fullscreen-fallback');
    } else {
      try {
        if (!phonePlayer.requestFullscreen) throw new Error('Fullscreen unavailable');
        await phonePlayer.requestFullscreen();
      } catch {
        // iPhone и браузеры без Fullscreen API: разворачиваем в пределах окна.
        phonePlayer.classList.add('fullscreen-fallback');
      }
    }
  } finally { syncFullscreenButton(); }
};
document.addEventListener('fullscreenchange', syncFullscreenButton);
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && phonePlayer.classList.contains('fullscreen-fallback')) {
    phonePlayer.classList.remove('fullscreen-fallback');
    syncFullscreenButton();
  }
});
function fitPreview() {
  const screen = $('.phone-screen');
  if (!screen || !frame()) return;
  const width = screen.clientWidth;
  if (!width) return;
  frame().style.transform = `scale(${width / 540})`;
  $('#previewSubtitles').style.transform = frame().style.transform;
}
// ResizeObserver недоступен в некоторых встроенных браузерах. Ошибка здесь
// прерывала выполнение app.js до регистрации обработчиков кнопок панели.
try {
  if (typeof ResizeObserver === 'function') {
    new ResizeObserver(fitPreview).observe($('.phone-screen'));
  } else {
    throw new Error('ResizeObserver unavailable');
  }
} catch {
  window.addEventListener('resize', fitPreview, { passive: true });
}
fitPreview();

let previewRevision = 0;
/* Ошибка показа видна прямо в плеере: раньше она писалась только в статус шага «Видео», и экран оставался чёрным без объяснений. */
function showPreviewError(error) {
  const text = String(error?.message || error || 'неизвестная ошибка');
  $('#previewErrorText').textContent = /не ответила/.test(text)
    ? `${text}. Возможно, ролик слишком тяжёлый для этого устройства или вкладка была в фоне.`
    : text;
  $('#previewError').hidden = false;
  $('#bigPlay').hidden = true;
}
function previewIssues(errors) {
  const numbers = Object.keys(errors || {}).map((k) => +k + 1).sort((a, b) => a - b);
  const note = $('#previewNote');
  note.dataset.issues = numbers.length ? `Сцен${numbers.length > 1 ? 'ы' : 'а'} ${numbers.join(', ')}: ошибка в коде — ${numbers.length > 1 ? 'они показаны' : 'она показана'} заглушкой. Пересоздайте: «Продолжить с места ошибки» или новая генерация.` : '';
  updatePreviewNote();
}
function updatePreviewNote() {
  const note = $('#previewNote'), text = note.dataset.issues || note.dataset.voice || '';
  note.textContent = text; note.hidden = !text;
  note.classList.toggle('is-warn', !!note.dataset.issues);
}
window.setPreviewVoiceNote = (text) => { $('#previewNote').dataset.voice = text || ''; updatePreviewNote(); };
function syncBigPlay() {
  $('#bigPlay').hidden = playing || !S.animHtml || !$('#previewError').hidden || !!audioWait;
}
$('#btnPreviewRetry').onclick = () => { $('#previewError').hidden = true; loadCurrentAnim(S.viewedAnimId).catch((e) => showPreviewError(e)); };
$('#bigPlay').onclick = () => $('#btnPlay').click();
async function loadPreview(html) {
  const revision = ++previewRevision;
  stopPreviewAudio(); previewAudio.clear();
  playing = false; cancelAnimationFrame(rafId); $('#btnPlay').textContent = '▶';
  S.animHtml = html;
  $('#previewError').hidden = true;
  $('#previewNote').dataset.issues = ''; $('#previewNote').dataset.voice = ''; updatePreviewNote();
  if (!html) {
    PreviewRuntime.clear();
    frame().removeAttribute('srcdoc');
    $('#previewOverlay').hidden = false;
    syncBigPlay();
    return;
  }
  $('#previewOverlay').hidden = true;
  fitPreview();
  let w;
  try {
      w = await PreviewRuntime.load(frame(), $('#previewSubtitles'), html, error => {
        $('#renderStatus').textContent = `Ошибка рендера: ${error}`;
        if (revision === previewRevision) showPreviewError(error);
      }, previewIssues);
      if (previewWindow() !== w) return;
      if(window.speechWorkflow?.editing())return;
      if (w.STA_CUES) S.cues = w.STA_CUES();
      // Английская версия ролика хранит свои тексты, голоса и тайминги под ключом «id:en».
      const aid=langKey(S.viewedAnimId),editedTexts=S.story?.cueTexts?.[aid] || {},spoken=S.story?.cueSpeech?.[aid] || {};
      // Новая озвучка перенесена в уже собранный ролик: реплики и тайминги берём из карты времени.
      const plan=S.story?.speechTimelines?.[aid];
      if(plan?.cues?.length)S.cues=plan.cues.map(c=>({...c}));
      S.cues=S.cues.map(c=>{const cue={...c,text:editedTexts[c.key] ?? c.text};delete cue.speech;delete cue.untranslated;
        // Английского текста ещё нет: показываем русский и переводим (language-bar.js).
        if(S.lang==='en'&&editedTexts[c.key]===undefined)cue.untranslated=true;
        if(spoken[c.key])cue.speech=spoken[c.key];return cue;});
      if (!S.cues.length) parseCuesFromHtml(html);
      S.assign = {};
      for (const track of S.story?.voiceTracks || []) {
        if (track.animId === S.viewedAnimId && track.ok && trackLang(track) === S.lang) S.assign[track.cueKey] = track.voiceId;
      }
      Object.assign(S.assign, S.story?.voiceAssignments?.[aid] || {});
      // длительность берём у анимации, иначе из настроек
      const total = w.STA_DURATION || S.settings.partDurationSec || 60;
      $('#seek').max = total;
      const endCue = S.cues.reduce((m, c) => Math.max(m, c.end || 0), 0);
      if (endCue + 1.5 > +$('#seek').max) $('#seek').max = Math.ceil(endCue + 2.5);
      $('#timeLabel').textContent = `0:00 / ${clockTime(+$('#seek').max)}`;
      $('#renderStatus').textContent = 'Проверяем анимацию…';
      $('#seek').value = 0;
      for (const t of [0, Math.min(1, total), Math.max(0, total - 0.01)]) await w.check(t);
      if (previewWindow() !== w) return;
      // Сцена может начинаться с затемнения: на паузе в начале показываем первый содержательный кадр, а не чёрный экран.
      try { w.posterTime = await w.poster(); } catch { w.posterTime = 0; }
      if (previewWindow() !== w) return;
      const render = w.STA_RENDER.bind(w);
      w.STA_RENDER = (time) => render(!playing && !time && w.posterTime ? w.posterTime : time);
      w.STA_RENDER(0);
      window.dispatchEvent(new CustomEvent('studio-player-ready'));
      $('#renderStatus').textContent = 'Всё готово к сборке видео';
    } catch (e) {
      if (revision !== previewRevision) return;
      parseCuesFromHtml(html);
      $('#renderStatus').textContent = `Ошибка рендера: ${e?.name || 'RuntimeError'}: ${e?.message || e}`;
      showPreviewError(e);
      console.error('Animation STA_RENDER failed:', e);
    }
    syncBigPlay();
    syncCues();
    renderCueList();
    renderVoiceTable();
    if (S.step === 7) renderMixer();
}

/* резервный разбор CUES, если iframe недоступен */
function parseCuesFromHtml(html) {
  const out = [];
  const defs = [...html.matchAll(/\b(?:const|let|var)?\s*CUES\s*=\s*\[/g)];
  if (!defs.length) return false;
  const i = defs[defs.length - 1].index;
  const re = /\{\s*key\s*:\s*['"]([^'"]+)['"]\s*,\s*start\s*:\s*([\d.]+)\s*,\s*end\s*:\s*([\d.]+)\s*,\s*text\s*:\s*(['"])([\s\S]*?)\4/g;
  const seg = html.slice(i, i + 40000);
  const begin = html.indexOf('[', i);
  // Generated assemblies use JSON keys, not JavaScript object literals.
  for (let end = html.indexOf(']', begin); end !== -1; end = html.indexOf(']', end + 1)) {
    try {
      const parsed = JSON.parse(html.slice(begin, end + 1));
      if (Array.isArray(parsed) && parsed.length && parsed.every(c => typeof c.key === 'string' && typeof c.text === 'string' && Number.isFinite(c.start) && Number.isFinite(c.end))) {
        S.cues = parsed; return true;
      }
    } catch {}
    if (end - begin > 1000000) break;
  }
  let m;
  while ((m = re.exec(seg))) out.push({ key: m[1], start: +m[2], end: +m[3], text: m[5] });
  if (!out.length) return false;
  S.cues = out;
  return true;
}

function syncCues() {
  for (const c of S.cues) {
    c.text = plainCue(c.text);
    if (!S.assign[c.key]) {
      const narrator = langVoices().find((v) => v.role === 'диктор') || langVoices()[0];
      S.assign[c.key] = narrator?.id || '';
    }
  }
}

function renderCueList() {
  const box = $('#cueList');
  if (!S.cues.length) {
    box.innerHTML = `<p class="muted tiny">${S.story?.workflowMode === 'voice-first' ? 'Реплики появятся из утверждённого сценария этой части.' : 'Реплики появятся после создания анимации.'}</p>`;
    return;
  }
  box.innerHTML = S.cues.map((c, i) => `
    <div class="cue-row">
      <span class="cue-time" title="${c.start.toFixed(1)}–${c.end.toFixed(1)} с">${clockTime(c.start)}–${clockTime(c.end)}</span>
      <textarea class="cue-txt" rows="2" data-edit-cue="${esc(c.key)}" aria-label="Текст реплики"${c.untranslated ? ` placeholder="Нужен перевод · RU: ${esc(plainCue(c.src || c.text))}" title="Впишите английский текст сами или нажмите «Перевести с русского»"` : ''}>${esc(c.untranslated && S.story?.workflowMode !== 'voice-first' ? '' : plainCue(c.text))}</textarea>
      <span class="cue-voice">
        <span class="vdot" style="background:${voiceColor(S.assign[c.key] || '#555')}" title="Цвет голоса: ${esc(S.voices.find((v) => v.id === S.assign[c.key])?.name || 'не назначен')}"></span>
        <select data-cue="${esc(c.key)}">
          ${langVoices().map((v) => `<option value="${v.id}" ${S.assign[c.key] === v.id ? 'selected' : ''}>${esc(v.name)}</option>`).join('')}
        </select>
      </span>
    </div>`).join('');
  $$('#cueList select').forEach((sel) => sel.onchange = () => changeCueVoice(sel.dataset.cue, sel.value));
  $$('#cueList [data-edit-cue]').forEach(input=>input.onchange=()=>saveCueText(input.dataset.editCue,input.value));
}

async function saveCueText(key,text) {
  if(ttsRunning)return toast('Остановите озвучку перед редактированием','warn');
  const cue=S.cues.find(c=>c.key===key);if(!cue || !text.trim())return toast('Реплика не может быть пустой','warn');
  cue.text=text.trim();delete cue.untranslated; // английский текст, вписанный вручную, — это и есть перевод
  try{await saveVoiceAssignments();renderVoiceTable();toast('Реплика сохранена','ok');}catch(error){toast(error.message,'err');}
}

async function saveVoiceAssignments() {
  if(window.speechWorkflow?.editing())return window.speechWorkflow.save();
  if (!S.story || !S.viewedAnimId) throw Error('Сначала откройте сохранённый ролик');
  const sid=S.story.id,aid=S.viewedAnimId,lang=S.lang,key=langKey(aid,lang),assign={...S.assign};
  // Непереведённые английские реплики не сохраняются как текст: они ждут перевода.
  const texts=Object.fromEntries(S.cues.filter(c=>!c.untranslated).map(c=>[c.key,c.text]));
  // Транскрипции для голоса хранятся отдельно: текст реплик и субтитров они не меняют.
  const speech=Object.fromEntries(S.cues.filter(c=>!c.untranslated&&speechText(c)!==c.text).map(c=>[c.key,speechText(c)]));
  await api(`/api/stories/${sid}/voice-assignments/${aid}`,{method:'POST',body:{assign,texts,speech,lang}});
  if(S.story?.id===sid){S.story.cueTexts||={};S.story.cueTexts[key]=texts;S.story.cueSpeech||={};if(Object.keys(speech).length)S.story.cueSpeech[key]=speech;else delete S.story.cueSpeech[key];}
  if(S.story?.id===sid){S.story.voiceAssignments||={};S.story.voiceAssignments[key]=assign;}
}
async function changeCueVoice(key, voice) {
  if(ttsRunning)return toast('Дождитесь завершения текущей озвучки или остановите её','warn');
  stopPreviewAudio();window.voicePlayback?.dispose?.();window.voicePlayback=null;
  S.assign[key]=voice;
  // Retain selection even if saving fails; never restore it from an old track.
  S.story.voiceAssignments||={};S.story.voiceAssignments[langKey(S.viewedAnimId)]={...S.assign};
  renderCueList();renderVoiceTable();
  try{await saveVoiceAssignments();toast('Голос сохранён. Нажмите «Озвучить» для создания новой дорожки.','ok');}
  catch(e){toast('Выбор пока не сохранён: '+e.message,'err');}
}

function plainCue(text) {
  const node = document.createElement('div');
  node.innerHTML = String(text || '');
  return (node.textContent || '').replace(/[А-Яа-яЁё]+/gu, (word) => /[а-яё]/u.test(word) ? word[0] + word.slice(1).toLowerCase() : word);
}
function highlightStress(text) { return esc(plainCue(text)); }
/* Текст, который читает голос: «Текст для озвучки» (транскрипция), если задан, иначе сама реплика.
   Реплика — то, что видит зритель (субтитры); транскрипция на неё не влияет. */
function speechText(c) { const value = typeof c?.speech === 'string' ? c.speech.trim() : ''; return value || c?.text || ''; }

function renderAnimSide() {
  const box = $('#animVersions');
  const part = +($('#animPart')?.value || 1);
  const list = (S.story?.animations || []).filter((a) => a.part === part);
  if (!list.length) {
    box.innerHTML = '<p class="muted tiny">Версий пока нет.</p>';
    return;
  }
  box.innerHTML = list.slice().reverse().map((a) => {
    const error = S.story.speechSyncErrors?.[langKey(a.id)], outdated = (S.lang === 'en' ? S.story.speechOutdatedByLang?.en : S.story.speechOutdated)?.includes(a.id);
    const voiceFirst = S.story.workflowMode === 'voice-first';
    const state = error ? '<span class="vs warn">Новая озвучка не перенесена</span>'
      : outdated ? `<span class="vs" title="Ролик обновится автоматически, как только все реплики будут озвучены">${voiceFirst ? 'Озвучка изменена — озвучьте все реплики, ролик обновится сам' : 'Озвучка изменена на шаге «Озвучка»'}</span>`
      : `<span class="vs">${a.hasAudio ? '● озвучка есть' : 'без озвучки'}</span>`;
    return `
    <div class="ver-row ${a.isFinal ? 'is-final' : ''}" data-anim="${a.id}">
      <span class="vn">v${a.version}</span>
      ${state}
      ${outdated && voiceFirst ? `<button class="btn btn-ghost btn-sm" data-speech-sync="${a.id}" title="Перенести текущую озвучку в эту версию без перегенерации">Обновить озвучку</button>` : ''}
      <button class="btn btn-ghost btn-sm" data-view="${a.id}">Смотреть</button>
      ${a.isFinal ? '<span class="part-chip final">финальная</span>' : `<button class="btn btn-ghost btn-sm" data-final="${a.id}">Утвердить</button>`}
    </div>${error ? `<p class="ver-error tiny">${esc(error)}</p>` : ''}`;
  }).join('');
  $$('#animVersions [data-view]').forEach((b) => b.onclick = () => loadCurrentAnim(+b.dataset.view));
  $$('#animVersions [data-speech-sync]').forEach((b) => b.onclick = () => syncAnimationSpeech(+b.dataset.speechSync, true));
  $$('#animVersions [data-final]').forEach((r) => r.onclick = async () => {
    if (!(await uiConfirm('Сделать эту версию финальной? Предыдущая версия останется в истории.', {title: 'Сделать финальной?', ok: 'Сделать финальной'}))) return;
    await api(`/api/stories/${S.story.id}/anim/${r.dataset.final}/final`, { method: 'POST' });
    await openStory(S.story.id);
    await loadCurrentAnim();
  });
}

const speechSyncTried = new Set();
/* Переносит текущую озвучку черновика («Сначала озвучка») в собранную версию анимации. */
async function syncAnimationSpeech(aid, manual) {
  const anim = (S.story?.animations || []).find((a) => a.id === aid);
  if (!anim) return false;
  if (ttsRunning) { if (manual) toast('Дождитесь окончания озвучки', 'warn'); return false; }
  const sid = S.story.id;
  try {
    const result = await api(`/api/stories/${sid}/speech/sync`, { method: 'POST', body: { part: anim.part, animationId: aid, lang: S.lang } });
    if (S.story?.id !== sid) return false;
    const done = await window.speechWorkflow?.synced?.(result.sync, { reload: manual, quiet: !manual });
    if (manual && !done && !Object.keys(result.sync?.errors || {}).length) toast('Сначала озвучьте все изменённые реплики на шаге «Озвучка» — ролик обновится сам', 'warn', 7000);
    return !!done;
  } catch (e) { if (manual) toast(e.message, 'err'); else console.warn('Перенос озвучки:', e); return false; }
}

async function loadCurrentAnim(id = null) {
  if(window.speechWorkflow?.editing())return window.speechWorkflow.update();
  $('#manualAnimReview').textContent = '';
  const part = +($('#animPart')?.value || 1);
  const list = (S.story?.animations || []).filter((a) => a.part === part);
  const anim = list.find((a) => a.id === id) || list.find((a) => a.isFinal) || list.slice(-1)[0];
  S.viewedAnimId = anim?.id || null;
  updatePartContext();
  if (!anim) {
    S.animHtml = ''; S.cues = [];
    loadPreview('');
    renderCueList();
    return;
  }
  // Ролик собран под озвучку, которая с тех пор изменилась: переносим новую до показа (один раз за сеанс).
  const outdatedIds = S.lang === 'en' ? S.story.speechOutdatedByLang?.en : S.story.speechOutdated;
  if (S.story.workflowMode === 'voice-first' && outdatedIds?.includes(anim.id) && !speechSyncTried.has(langKey(anim.id))) {
    speechSyncTried.add(langKey(anim.id));
    const sid = S.story.id;
    await syncAnimationSpeech(anim.id, false);
    if (S.story?.id !== sid || S.viewedAnimId !== anim.id) return;
  }
  // Эндпоинт анимации отдаёт raw standalone HTML, а не JSON.
  const html = await apiText(`/api/stories/${S.story.id}/animations/${anim.id}`);
  $('#animSourceEditor').value = html;
  loadPreview(html);
}

let motionStyles = [];
const animationDetailsTimers = new Map();
function animationDetailsKey(sid, part) { return `animationDetails:${sid}:${part}`; }
function restoreAnimationDetails() {
  const part = $('#animPart').value;
  const draft = S.story ? localStorage.getItem(animationDetailsKey(S.story.id, part)) : null;
  $('#animationDetails').value = draft ?? S.story?.animationDetails?.[part] ?? '';
  $('#animationDetailsStatus').textContent = draft !== null ? 'Есть локальный черновик пожеланий.' : '';
}
async function saveAnimationDetails(sid, part, details) {
  await api(`/api/stories/${sid}/animation-details/${part}`, { method: 'POST', body: { details } });
  const key = animationDetailsKey(sid, part);
  if (localStorage.getItem(key) === details) localStorage.removeItem(key);
  if (S.story?.id === sid) {
    (S.story.animationDetails ||= {})[part] = details;
    if ($('#animPart').value === String(part) && $('#animationDetails').value === details) {
      $('#animationDetailsStatus').textContent = 'Пожелания сохранены.';
    }
  }
}
$('#animationDetails').oninput = () => {
  if (!S.story) return;
  const sid = S.story.id, part = $('#animPart').value, details = $('#animationDetails').value;
  const key = animationDetailsKey(sid, part);
  localStorage.setItem(key, details);
  $('#animationDetailsStatus').textContent = 'Сохраняю пожелания…';
  clearTimeout(animationDetailsTimers.get(key));
  animationDetailsTimers.set(key, setTimeout(() => saveAnimationDetails(sid, part, details).catch(() => {
    if (S.story?.id === sid && $('#animPart').value === part) {
      $('#animationDetailsStatus').textContent = 'Не удалось сохранить на сервере. Черновик сохранён в браузере.';
    }
  }), 600));
};
/* Визуальный стиль и уровень анимации выбираются в style-picker.js и сохраняются в проекте. */
function motionOptions() {
  return window.stylePicker?.options() || { motionStyle: 'flat', motionDepth: 'web-vector', detailLevel: 'medium' };
}
function restoreMotionOptions() { window.stylePicker?.restore(); }
async function loadMotionStyles() {
  const data = await api('/api/motion/styles');
  motionStyles = data.styles;
  S.motionDetails = data.details || [];
  S.motionCatalog = data;
  $('#motionStyle').innerHTML = motionStyles.map((s) => `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join('');
  window.stylePicker?.catalog(data);
}
$('#styleNotes').oninput = () => { if(S.story)localStorage.setItem(`styleNotes:${S.story.id}`, $('#styleNotes').value); };
$('#btnGenStyle').onclick = async () => {
  if (!S.story) return toast('Сначала откройте историю', 'warn');
  const sid = S.story.id;
  busy($('#btnGenStyle'), true, 'Придумываю три стиля…');
  $('#styleStatus').textContent = 'Модель читает сценарий и готовит три разных визуальных решения. Обычно это занимает до минуты…';
  status('Генерируются варианты стиля…', 'busy');
  try {
    const r = await api(`/api/stories/${sid}/anim/style`, { method: 'POST', body: { part: +$('#animPart').value, direction: $('#styleNotes').value.trim(), variants: true, ...motionOptions() } });
    if (S.story?.id === sid) {
      S.story.styleOptions = r.options;
      window.stylePicker?.renderOptions();
      $('#styleStatus').textContent = `Готово: ${r.options.options.length} варианта. Выберите один — он станет стилем всех частей.`;
    }
    toast('Стили готовы — выберите один из вариантов', 'ok');
    status('Стили готовы', '');
  } catch (e) {
    $('#styleStatus').textContent = `Не удалось создать стили: ${e.message}`;
    status('Ошибка генерации стиля', 'err');
    toast(e.message, 'err', 7000);
  }
  busy($('#btnGenStyle'), false);
};

$('#btnUseReference').onclick = () => {
  const enabled = $('#btnUseReference').getAttribute('aria-pressed') !== 'true';
  $('#btnUseReference').setAttribute('aria-pressed', String(enabled));
  $('#animationReferenceField').hidden = !enabled;
  $('#btnUseReference').textContent = enabled ? 'Не использовать референс' : 'Использовать референс';
  $('#animationReferenceHint').textContent = enabled
    ? 'Берём технику движения и детализацию из примера, сюжет не копируем.'
    : '';
};
function animationRequestBody(part, direction) {
  return { part, direction, style: $('#styleText').value.trim(), styleNotes: $('#styleNotes').value.trim(), ...motionOptions(),
    animationReference: $('#btnUseReference').getAttribute('aria-pressed') === 'true' ? $('#animationReference').value : '' };
}
/* Делегирование: экспорт задания для другой нейросети и импорт её «Пакета анимации». */
function updateDelegateHint() {
  const voiceFirst = S.story?.workflowMode === 'voice-first';
  $('#delegateHint').dataset.tip = voiceFirst
    ? '«Экспорт» скачивает задание для другой нейросети, «Импорт» загружает её ответ. Сейчас сначала озвучка: задание включает готовые тайминги реплик, поэтому сначала озвучьте все реплики.'
    : '«Экспорт» скачивает задание для другой нейросети, «Импорт» загружает её ответ. Сейчас сначала анимация: тайминги реплик примерные, озвучку можно сделать после импорта.';
}
window.addEventListener('studio-context', updateDelegateHint);
$('#steps')?.addEventListener('stage-order-change', () => setTimeout(updateDelegateHint, 0));
$('#btnExportTask').onclick = async () => {
  if (!S.story) return toast('Сначала создайте историю', 'err');
  const sid = S.story.id, part = +$('#animPart').value, direction = $('#animationDetails').value;
  busy($('#btnExportTask'), true, 'Готовлю…');
  try {
    await saveAnimationDetails(sid, part, direction);
    const result = await api(`/api/stories/${sid}/anim/export`, { method: 'POST', body: animationRequestBody(part, direction) });
    const text = typeof result.raw === 'string' ? result.raw : JSON.stringify(result);
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([text], { type: 'text/markdown;charset=utf-8' }));
    link.download = `animation-task-${sid}-part${part}.md`;
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 5000);
    toast('Задание скачано. Передайте файл другой нейросети, затем импортируйте её ответ.', 'ok', 7000);
  } catch (e) { toast(e.message, 'err', 9000); }
  busy($('#btnExportTask'), false);
};
$('#btnImportTask').onclick = () => {
  if (!S.story) return toast('Сначала создайте историю', 'err');
  if (activeJob && ['queued', 'running'].includes(activeJob.status)) return toast('Дождитесь окончания текущей генерации или отмените её', 'warn');
  $('#importWarning').hidden = true;
  $('#importTaskDialog').showModal();
};
$('#btnImportTaskFile').onclick = () => $('#importTaskFile').click();
$('#importTaskFile').onchange = async (e) => {
  const file = e.target.files?.[0]; e.target.value = '';
  if (!file) return;
  if (file.size > 5 * 1024 * 1024) return toast('Файл больше 5 МБ', 'err');
  $('#importTaskText').value = await file.text();
};
$('#btnImportTaskRun').onclick = async () => {
  const text = $('#importTaskText').value;
  if (!text.trim()) return toast('Вставьте пакет или выберите файл', 'warn');
  const sid = S.story.id, part = +$('#animPart').value;
  busy($('#btnImportTaskRun'), true, 'Импортирую…');
  try {
    const job = await api(`/api/stories/${sid}/anim/import`, { method: 'POST', body: { ...animationRequestBody(part, $('#animationDetails').value), text } });
    $('#importTaskDialog').close(); $('#importTaskText').value = '';
    $('#importWarning').textContent = job.importWarning || '';
    $('#importWarning').hidden = !job.importWarning;
    toast(job.status === 'error' ? 'Пакет загружен частично: проверьте шаги с ошибкой' : 'Пакет импортирован, собираем ролик', job.status === 'error' ? 'warn' : 'ok', 7000);
    await refreshJob();
  } catch (e) { toast(e.message, 'err', 10000); }
  busy($('#btnImportTaskRun'), false);
};

$('#btnGenAnim').onclick = async () => {
  if (!S.story) return toast('Сначала создайте историю', 'err');
  const sid = S.story.id;
  const part = +$('#animPart').value;
  const direction = $('#animationDetails').value;
  clearTimeout(animationDetailsTimers.get(animationDetailsKey(sid, part)));
  localStorage.setItem('storyPart', String(part));
  busy($('#btnGenAnim'), true, 'Генерирую…');
  try {
    await saveAnimationDetails(sid, part, direction);
    await api(`/api/stories/${sid}/anim/start`, { method: 'POST', body: animationRequestBody(part, direction) });
    await refreshJob();
  } catch (e) {
    status('Ошибка', 'err');
    toast(e.message, 'err', 9000);
  }
  if (!activeJob || !['queued', 'running'].includes(activeJob.status)) busy($('#btnGenAnim'), false);
};

$('#animPart').onchange = async () => {
  localStorage.setItem('storyPart', $('#animPart').value);
  restoreAnimationDetails();
  restoreMotionOptions();
  if (!S.story) return;
  $('#animProgress').hidden = true;
  renderAnimSide();
  await loadCurrentAnim();
  await refreshJob();
};

$('#btnRelink').onclick = async () => {
  if (!S.story) return;
  try {
    const cues = previewWindow()?.STA_CUES?.();
    if (Array.isArray(cues) && cues.length && cues.every(c => typeof c.text === 'string' && typeof c.key === 'string' && Number.isFinite(c.start) && Number.isFinite(c.end))) {
      S.cues = cues.map(c => ({...c}));
    } else if (!parseCuesFromHtml(S.animHtml || '')) {
      return toast('В текущем HTML не удалось найти реплики. Существующий список оставлен без изменений.', 'warn');
    }
    syncCues(); renderCueList(); renderVoiceTable();
    toast(`Прочитано ${S.cues.length} реплик из текущего плеера`, 'ok');
  } catch (e) { toast('Не удалось прочитать реплики. Список сохранён: ' + e.message, 'err'); }
};

/* ---- плеер превью ---- */
let playing = false, rafId = 0, lastTick = 0, playPosition = 0;
function tick(now = performance.now()) {
  if (!playing) return;
  const seek = $('#seek');
  if (!lastTick) lastTick = now;
  let t = Math.min(+seek.max, playPosition + (now - lastTick) / 1000);
  if (window.voicePlayback?.time?.() != null) t = Math.min(+seek.max, window.voicePlayback.time());
  if (t >= +seek.max) { playing = false; $('#btnPlay').textContent = '▶'; previewWindow()?.STA_AUDIO?.pause?.(); syncBigPlay(); }
  seek.value = t;
  $('#timeLabel').textContent = `${clockTime(t)} / ${clockTime(+seek.max)}`;
  try { previewWindow()?.STA_RENDER?.(t); } catch {}
  try { syncPreviewAudio(t); } catch (e) { console.warn('Preview audio:', e); }
  rafId = requestAnimationFrame(tick);
}
let audioWait = null;
$('#btnPlay').onclick = async () => {
  if (audioWait) { audioWait.cancelled = true; audioWait = null; $('#btnPlay').textContent = '▶'; syncBigPlay(); return; }
  const player = previewWindow();
  if (!player && S.animHtml) { $('#previewError').hidden ? loadCurrentAnim(S.viewedAnimId).catch((e) => showPreviewError(e)) : $('#btnPreviewRetry').click(); return; }
  if (!playing && player?.STA_TIMELINE_PENDING) {
    // Озвучка ещё загружается: не отказываем, а запускаем ролик сразу, как только она будет готова.
    const wait = audioWait = {cancelled: false};
    $('#btnPlay').textContent = '⏳'; syncBigPlay();
    toast('Озвучка загружается — ролик запустится сам. Повторное нажатие отменит запуск.', 'warn');
    try { await player.STA_TIMELINE_READY; } catch {}
    if (audioWait === wait) audioWait = null;
    $('#btnPlay').textContent = playing ? '❚❚' : '▶'; syncBigPlay();
    if (wait.cancelled || playing || previewWindow() !== player) return;
  }
  if (!playing && player?.STA_TIMELINE_ERROR) {
    // Озвучку не удалось загрузить: пробуем ещё раз; если снова нет — ролик всё равно играет, без звука.
    let ok = false;
    try { ok = await player.STA_TIMELINE_RETRY?.(); } catch {}
    if (previewWindow() !== player) return;
    if (!ok) toast('Озвучка не загрузилась (' + (player.STA_TIMELINE_ERROR_TEXT || 'ошибка сети') + '). Ролик играет без неё — проверьте соединение и нажмите ▶ ещё раз.', 'warn', 8000);
  }
  const waitingAudio = previewWindow()?.STA_AUDIO;
  if (!playing && waitingAudio?.pending?.()) {
    // Start video only together with the music: otherwise the first seconds
    // play silently and it looks as if the track is missing.
    const wait = audioWait = {cancelled: false};
    waitingAudio.unlock?.();
    $('#btnPlay').textContent = '⏳'; syncBigPlay();
    toast('Музыка ещё загружается — ролик запустится, как только она будет готова. Повторное нажатие отменит запуск.', 'warn');
    try { await waitingAudio.ready(); }
    catch (e) { toast('Музыка не загрузилась: ' + e.message + '. Ролик играет без неё.', 'err'); }
    if (audioWait === wait) audioWait = null;
    $('#btnPlay').textContent = playing ? '❚❚' : '▶';
    if (wait.cancelled || playing || previewWindow()?.STA_AUDIO !== waitingAudio) return;
  }
  playing = !playing;
  if (playing) $$('audio[data-stem-volume]').forEach((a) => a.pause());
  if (playing && +$('#seek').value >= +$('#seek').max) $('#seek').value = 0;
  lastTick = 0;
  const sceneAudio = previewWindow()?.STA_AUDIO;
  try {
    const result = playing ? sceneAudio?.play?.(+$('#seek').value) : sceneAudio?.pause?.();
    result?.catch?.((e) => console.warn('Scene audio:', e));
  } catch (e) { console.warn('Scene audio:', e); }
  if (playing && +$('#seek').value >= +$('#seek').max) $('#seek').value = 0;
  playPosition = +$('#seek').value;
  $('#btnPlay').textContent = playing ? '❚❚' : '▶';
  syncBigPlay();
  if (playing) { try { syncPreviewAudio(+$('#seek').value, true); } catch {} tick(); } else { cancelAnimationFrame(rafId); stopPreviewAudio(); }
};
$('#seek').addEventListener('input', (e) => {
  const t = parseFloat(e.target.value);
  playPosition = t; lastTick = performance.now();
  previewWindow()?.STA_AUDIO?.seek?.(t);
  $('#timeLabel').textContent = `${clockTime(t)} / ${clockTime(+$('#seek').max)}`;
  try { previewWindow()?.STA_RENDER?.(t); } catch {}
  syncPreviewAudio(t, true);
});

/* ============================================================
   ШАГ 4 · Озвучка
   ============================================================ */
/* Скорость речи всех реплик: от 1× до 2× с шагом 0,05, применяется сразу после отпускания ползунка. */
const speedLabel=v=>`${String(+(+v).toFixed(2)).replace('.',',')}×`;
function voiceSpeedContext(){
  const part=+($('#animPart')?.value||1);
  if(window.speechWorkflow?.editing())return {part,speed:+(S.story?.speechDrafts?.[langKey(part)]?.speed||1)};
  const aid=S.viewedAnimId;
  return {part,animationId:aid,speed:+(S.story?.voiceSpeeds?.[langKey(aid)]||1),locked:!!(aid&&(S.story?.speechSnapshots?.[langKey(aid,'ru')]||S.story?.speechSnapshots?.[langKey(aid,'en')]))};
}
function voiceSpeedControl(){
  return '<label class="field voice-speed"><span>Скорость речи <b data-voice-speed-label>1×</b></span><input type="range" min="1" max="2" step="0.05" value="1" data-voice-speed aria-label="Скорость всех реплик"><span class="voice-speed-scale"><i>1×</i><i>1,5×</i><i>2×</i></span></label>';
}
let voiceSpeedBusy=false;
function syncVoiceSpeed(value){
  const ctx=voiceSpeedContext(),speed=value??ctx.speed;
  document.querySelectorAll('[data-voice-speed]').forEach(input=>{
    input.value=speed;input.disabled=voiceSpeedBusy||!!ctx.locked;
    input.title=ctx.locked?'Ролик собран под готовую озвучку: меняйте скорость на шаге «Озвучка» — ролик подстроится сам':'';
    input.closest('.voice-speed')?.querySelector('[data-voice-speed-label]')?.replaceChildren(speedLabel(speed));
  });
}
async function applyVoiceSpeed(speed){
  const ctx=voiceSpeedContext();
  if(!S.story)return syncVoiceSpeed();
  if(ttsRunning){toast('Дождитесь окончания озвучки','warn');return syncVoiceSpeed();}
  if(ctx.locked)return syncVoiceSpeed();
  if(ctx.animationId===null){toast('Сначала откройте сохранённый ролик','warn');return syncVoiceSpeed();}
  if(speed===ctx.speed)return syncVoiceSpeed();
  const sid=S.story.id;
  stopPreviewAudio();previewAudio.clear();window.voicePlayback?.dispose?.();window.voicePlayback=null;
  voiceSpeedBusy=true;syncVoiceSpeed(speed);
  try{
    const body={part:ctx.part,speed,lang:S.lang};if(ctx.animationId!==undefined)body.animationId=ctx.animationId;
    const result=await api(`/api/stories/${sid}/voice-speed`,{method:'POST',body});
    if(S.story?.id!==sid)return;
    S.story.voiceSpeeds=result.voiceSpeeds||{};
    if(result.draft){S.story.speechDrafts||={};S.story.speechDrafts[langKey(ctx.part)]=result.draft;window.speechWorkflow?.apply?.(result.draft,result.fingerprint);await window.speechWorkflow?.synced?.(result.sync);}
    else{renderVoiceTable();await loadCurrentAnim(ctx.animationId);}
    if(result.applied)toast(`Скорость речи ${speedLabel(speed)} применена ко всем репликам`,'ok');
  }catch(e){toast(e.message,'err');}
  finally{voiceSpeedBusy=false;syncVoiceSpeed();}
}
document.addEventListener('input',e=>{if(e.target.matches?.('[data-voice-speed]'))e.target.closest('.voice-speed')?.querySelector('[data-voice-speed-label]')?.replaceChildren(speedLabel(+e.target.value));});
let voiceSpeedTimer=0;
document.addEventListener('change',e=>{if(!e.target.matches?.('[data-voice-speed]'))return;const value=+(+e.target.value).toFixed(2);clearTimeout(voiceSpeedTimer);voiceSpeedTimer=setTimeout(()=>applyVoiceSpeed(value),350);});
window.addEventListener('studio-context',()=>syncVoiceSpeed());

function renderVoiceTable() {
  const durationBadge=$('#voiceDuration');
  const durationToken=String(Date.now())+Math.random();durationBadge.dataset.token=durationToken;durationBadge.hidden=true;
  const narrator=$('#narratorControls');
  const custom=S.cues.filter(c=>speechText(c)!==c.text).length;
  narrator.innerHTML=`<label class="field"><span>Один голос для всех реплик</span><select id="allNarrator">${langVoices().map(v=>`<option value="${esc(v.id)}">${esc(v.name)}</option>`).join('')}</select></label><button type="button" class="btn btn-ghost" id="applyNarrator">Применить ко всем</button>${voiceSpeedControl()}<button type="button" class="btn btn-ghost" id="resetSpeech" ${custom?'':'disabled'} title="Голос снова прочитает тексты реплик. Реплики и субтитры не меняются">Сбросить озвучку к репликам${custom?` (${custom})`:''}</button>`;
  syncVoiceSpeed();
  $('#applyNarrator').onclick=async()=>{if(ttsRunning)return toast('Остановите озвучку перед сменой голоса','warn');const voice=$('#allNarrator').value;if(!voice)return;S.assign=Object.fromEntries(S.cues.map(c=>[c.key,voice]));try{await saveVoiceAssignments();renderCueList();renderVoiceTable();toast('Голос применён ко всем репликам','ok');}catch(e){toast(e.message,'err');}};
  $('#resetSpeech').onclick=async()=>{
    if(!(await uiConfirm('Голос снова будет читать тексты реплик: ваши транскрипции удалятся. Тексты реплик и субтитры не изменятся. Если реплику уже озвучивали в исходном виде, прежняя дорожка вернётся без новой генерации.',{title:'Сбросить озвучку к репликам?',ok:'Сбросить'})))return;
    resetSpeech(null);
  };
  const box = $('#voiceTable');
  if (!S.cues.length) {
    box.innerHTML = `<div class="empty">${S.story?.workflowMode === 'voice-first' ? 'Реплики берутся из утверждённого сценария этой части. Откройте шаг «Реплики».' : 'Сначала создайте анимацию — из неё берутся реплики для озвучки.'}</div>`;
    $('#voiceSummary').textContent = '';
    return;
  }
  const tracks = window.speechWorkflow?.editing() ? window.speechWorkflow.tracks() : (S.story?.voiceTracks || []).filter((t) => t.animId === S.viewedAnimId && trackLang(t) === S.lang);
  const normalizeText=text=>plainCue(text).replace(/\s+/g,' ').trim();
  // Дорожка актуальна, только если записана нужным голосом по текущему тексту для озвучки.
  const rows=S.cues.map(c=>{const vid=S.assign[c.key]||'';return {c,vid,tr:tracks.find(t=>t.ok&&t.cueKey===c.key&&t.voiceId===vid&&normalizeText(t.stressed||'')===normalizeText(speechText(c))),err:tracks.find(t=>t.cueKey===c.key&&!t.ok)};});
  const currentTracks=rows.map(r=>r.tr).filter(Boolean);
  if(currentTracks.length){
    const sid=S.story.id;
    Promise.all(currentTracks.map(t=>Number.isFinite(t.duration)?Promise.resolve(t.duration):new Promise(resolve=>{
      const audio=new Audio();const timer=setTimeout(()=>resolve(0),15000);audio.preload='metadata';audio.onloadedmetadata=()=>{clearTimeout(timer);resolve(Number.isFinite(audio.duration)?audio.duration:0);};audio.onerror=()=>{clearTimeout(timer);resolve(0);};audio.src=`/api/stories/${sid}/voices/audio/${t.id}`;
    }))).then(lengths=>{
      if(durationBadge.dataset.token!==durationToken||S.story?.id!==sid)return;
      const total=lengths.reduce((a,b)=>a+b,0);if(!total)return;
      const seconds=Math.round(total),minutes=Math.floor(seconds/60);
      const measured=lengths.filter(n=>n>0).length;
      durationBadge.textContent=`Озвучено: ${minutes} мин ${String(seconds%60).padStart(2,'0')} с · измерено ${measured}/${S.cues.length} реплик`;
      durationBadge.className='voice-duration '+(total>=240?'danger':total>=180?'warning':'success');durationBadge.hidden=false;
    });
  }
  box.innerHTML = rows.map(({c,vid,tr,err}, i) => {
    const own = speechText(c) !== c.text;
    const state = c.untranslated ? '<span class="state wait" title="Английский текст ещё не готов: реплика переводится с русского">нужен перевод</span>'
      : tr ? '<span class="state ok" title="Дорожка готова и звучит в плеере">озвучено</span>'
      : err ? `<span class="state err" title="${esc(err.error)}">ошибка</span>`
      : '<span class="state wait" title="Нажмите «Озвучить», чтобы создать дорожку">не озвучено</span>';
    const url = tr ? `/api/stories/${S.story.id}/voices/audio/${tr.id}` : '';
    return `<div class="vt-row">
      <span class="vt-idx" title="${c.start.toFixed(1)}–${c.end.toFixed(1)} с">${clockTime(c.start)}–${clockTime(c.end)}</span>
      <span class="vt-text">
        <label class="vt-speech"><span>Текст для озвучки · ${own ? '<b>своя транскрипция</b>' : 'как в реплике'}</span>
          <textarea rows="2" data-speech-cue="${esc(c.key)}" aria-label="Текст для озвучки реплики ${i+1}"${c.untranslated ? ` placeholder="Нужен перевод · RU: ${esc(plainCue(c.src || c.text))}"` : ''}>${esc(c.untranslated && S.story?.workflowMode !== 'voice-first' ? '' : speechText(c))}</textarea></label>
        ${own ? `<button type="button" class="btn btn-ghost btn-sm vt-speech-reset" data-speech-reset="${esc(c.key)}" title="Голос снова прочитает текст реплики">↺ Как в реплике</button>` : ''}
      </span>
      <span class="vt-audio">
        ${tr ? `<audio controls preload="none" src="${url}"></audio>` : '<span class="muted tiny">аудио ещё нет</span>'}
      </span>
      <span style="display:flex;align-items:center;gap:8px;justify-content:flex-end">
        <select data-voice-cue="${esc(c.key)}" aria-label="Голос реплики ${i+1}">${langVoices().map(v=>`<option value="${v.id}" ${vid===v.id?'selected':''}>${esc(v.name)}</option>`).join('')}</select>
        <span class="vdot" style="background:${voiceColor(vid)}" title="Цвет голоса: ${esc(S.voices.find((v) => v.id === vid)?.name || 'не назначен')}"></span>${state}
        <button class="btn btn-ghost btn-sm" data-tts-cue="${i}"${c.untranslated ? ' disabled title="Сначала переведите реплику"' : ''}>${tr ? icon('redo') + ' Заново' : 'Озвучить'}</button>
      </span>
    </div>`;
  }).join('');
  $$('[data-tts-cue]', box).forEach((b) => b.onclick = () => runTts([S.cues[+b.dataset.ttsCue]], true));
  $$('[data-voice-cue]', box).forEach(sel=>sel.onchange=()=>changeCueVoice(sel.dataset.voiceCue,sel.value));
  $$('[data-speech-cue]',box).forEach(input=>input.onchange=()=>saveSpeechText(input.dataset.speechCue,input.value));
  $$('[data-speech-reset]',box).forEach(b=>b.onclick=()=>resetSpeech([b.dataset.speechReset]));
  const done = rows.filter(r=>r.tr).length;
  $('#voiceSummary').textContent = `Реплик: ${S.cues.length} · озвучено: ${done}${custom ? ` · своя транскрипция: ${custom}` : ''}`;
  box.insertAdjacentHTML('afterbegin', '<p class="voice-legend muted tiny"><span class="vdot legend-dot"></span> цвет — голос реплики · <span class="state ok">озвучено</span> дорожка готова · <span class="state wait">не озвучено</span> нажмите «Озвучить» · <span class="state err">ошибка</span> наведите, чтобы увидеть причину</p>');
  window.dispatchEvent(new CustomEvent('voice-status'));
}

/* «Текст для озвучки»: транскрипция только для голоса. Пустое поле или текст реплики — без транскрипции. */
async function saveSpeechText(key, value) {
  const cue = S.cues.find((c) => c.key === key);
  if (!cue) return;
  if (ttsRunning) { renderVoiceTable(); return toast('Остановите озвучку перед редактированием', 'warn'); }
  if (cue.untranslated) { if (String(value || '').trim()) await saveCueText(key, value); return; } // перевод, вписанный вручную
  const text = String(value || '').trim();
  if (!text || text === cue.text || text === plainCue(cue.text)) {
    if (cue.speech !== undefined) return resetSpeech([key]);
    return renderVoiceTable();
  }
  if (cue.speech === text) return;
  const previous = cue.speech;
  cue.speech = text;
  try {
    await saveVoiceAssignments();
    renderVoiceTable();
    toast('Текст для озвучки сохранён. Нажмите «Заново» у реплики — голос прочитает его, а субтитры останутся прежними.', 'ok', 7000);
  } catch (e) {
    if (previous === undefined) delete cue.speech; else cue.speech = previous;
    renderVoiceTable();
    toast(e.message, 'err');
  }
}

/* Сбрасывает транскрипции (keys=null — все): голос снова читает тексты реплик. */
async function resetSpeech(keys) {
  if (ttsRunning) return toast('Остановите озвучку перед сбросом', 'warn');
  if (window.speechWorkflow?.editing()) return window.speechWorkflow.reset(keys);
  const targets = S.cues.filter((c) => c.speech !== undefined && (!keys || keys.includes(c.key)));
  if (!targets.length) return renderVoiceTable();
  const saved = targets.map((c) => [c, c.speech]);
  for (const c of targets) delete c.speech;
  try {
    await saveVoiceAssignments();
    renderVoiceTable();
    toast(`Текст озвучки сброшен к репликам: ${targets.length}. Нажмите «Озвучить недостающие» — голос прочитает тексты реплик.`, 'ok', 7000);
  } catch (e) {
    for (const [c, value] of saved) c.speech = value;
    renderVoiceTable();
    toast(e.message, 'err');
  }
}

const stripStress = plainCue;

$('#btnAssign').onclick = async () => {
  if (!S.story || !S.cues.length) return toast('Сначала создайте анимацию', 'warn');
  busy($('#btnAssign'), true, 'Распределяю…');
  try {
    const r = await api(`/api/stories/${S.story.id}/voices/assign`, {
      method: 'POST',
      body: { cues: S.cues.map((c) => ({ key: c.key, text: c.text, stressed: c.text })), lang: S.lang },
    });
    S.assign = { ...S.assign, ...r.assign };
    await saveVoiceAssignments();
    renderCueList();
    renderVoiceTable();
    toast(r.model ? `Голоса распределены по ${Object.keys(r.assign).length} репликам` : 'Распределил эвристикой — проверьте', r.model ? 'ok' : 'warn');
  } catch (e) { toast(e.message, 'err'); }
  busy($('#btnAssign'), false);
};

let ttsRunning = false, ttsStop = false;
async function runTts(cues, force = false) {
  if(window.speechWorkflow?.editing())return window.speechWorkflow.tts(cues,force);
  if (!S.story || !S.cues.length) return toast('Сначала создайте анимацию', 'warn');
  if (ttsRunning) return toast('Остановите текущую очередь и дождитесь завершения реплики', 'warn');
  ttsRunning = true; ttsStop = false;
  $('#btnCancelTts').hidden = false;
  const sid = S.story.id;
  const anim = (S.story.animations || []).find((a) => a.id === S.viewedAnimId);
  const payload0 = () => +($('#animPart')?.value || 1);
  busy($('#btnTts'), true, 'Озвучиваю…');
  status(`Озвучка части ${payload0()}…`, 'busy');
  TaskStatus.progress('tts', `Озвучка ч.${payload0()}`, 0);
  const payload = {
    animationId: anim?.id,
    part: +($('#animPart')?.value || 1),
    model: window.stageModel?.('tts') || S.settings.fishModel,
    assign: S.assign,
    lang: S.lang,
    force,
  };
  const lang = S.lang;
  let failed = 0, done = 0;
  try {
    await saveVoiceAssignments();
    for (const cue of cues) {
      if (ttsStop || S.story?.id !== sid || S.viewedAnimId !== anim?.id || S.lang !== lang) break;
      if (cue.untranslated) { failed++; continue; } // английский текст ещё не готов
      status(`Озвучка части ${payload.part}: ${done + failed + 1}/${cues.length}…`, 'busy');
      TaskStatus.progress('tts', `Озвучка ч.${payload.part} ${done + failed + 1}/${cues.length}`, (done + failed) / cues.length * 100);
      // Своя транскрипция уходит в синтез как есть; текст реплики — без «ударений прописными».
      const own = speechText(cue) !== cue.text;
      const r = await api(`/api/stories/${sid}/voices/tts`, { method: 'POST', body: {...payload, cues: [{key:cue.key,text:own?speechText(cue):plainCue(cue.text),verbatim:own}]} });
      done += r.done.length; failed += r.failed.length;
      const story = await api(`/api/stories/${sid}`);
      if (S.story?.id === sid) { S.story.voiceTracks = story.voiceTracks; renderVoiceTable(); }
    }
    status(`${ttsStop ? 'Озвучка остановлена' : 'Озвучка завершена'} · часть ${payload.part} · готово ${done}${failed ? ' · ошибок ' + failed : ''}`, failed ? 'err' : '');
    if (failed) TaskStatus.fail('tts', `Озвучка ч.${payload.part}: ошибок ${failed}`);
    else if (ttsStop) TaskStatus.clear('tts');
    else TaskStatus.done('tts', `Озвучка ч.${payload.part} готова`);
    toast('Готовые реплики сохранены. Повторный запуск пропустит их и продолжит недостающие.', 'ok', 7000);
  } catch (e) {
    status('Ошибка озвучки', 'err');
    TaskStatus.fail('tts', `Озвучка ч.${payload.part}: ошибка`);
    toast(e.message, 'err', 9000);
  }
  busy($('#btnTts'), false);
  ttsRunning = false; $('#btnCancelTts').hidden = true;
  if (S.story?.id === sid && S.viewedAnimId === anim?.id && S.lang === lang && done) await loadCurrentAnim(anim.id);
}
$('#btnTts').onclick = () => runTts([...S.cues]);
$('#btnCancelTts').onclick = () => { ttsStop = true; status('Остановка после текущей реплики…', 'busy'); };

/* ============================================================
   Настройки
   ============================================================ */
function fillSettings() {
  const s = S.settings;
  $('#setClodexKey').value = '';
  $('#setFishKey').value = '';
  $('#setFreesoundKey').value = '';
  $('#setTelegramToken').value = '';
  $('#setTelegramToken').placeholder = s.telegramTokenSet ? 'токен сохранён на сервере' : 'не задан';
  $('#setTelegramUserId').value = s.telegramUserId || '';
  $('#setCaptchaPublicUrl').value = s.captchaPublicUrl || '';
  $('#setClodexKey').placeholder = s.clodexKeySet ? 'ключ сохранён на сервере' : 'не задан';
  $('#setFishKey').placeholder = s.fishKeySet ? 'ключ сохранён на сервере' : 'не задан';
  $('#setFreesoundKey').placeholder = s.freesoundKeySet ? 'ключ сохранён на сервере' : 'не задан';
  $('#setChatModel').value = s.chatModel;
  $('#setAnimModel').value = s.animModel;
  fillModelSelects();
  $('#setTemp').value = s.temperature;
  $('#setTtsConc').value = s.ttsConcurrency;
  $('#setEpisodes').value = s.episodes;
  $('#setDuration').value = s.partDurationSec;
  $('#setSceneMaxDuration').value = s.sceneMaxDurationSec;
  $('#setSceneMinCount').value = s.sceneMinCount;
  $('#setSceneMaxCount').value = s.sceneMaxCount;
  $('#setScenePlanAttempts').value = s.scenePlanAttempts;
  $('#setIdeaCount').value = s.ideaCount;
  $('#setMinWords').value = s.minWords;
  $('#setMaxWords').value = s.maxWords;
  $('#setCW').value = s.canvasWidth;
  $('#setCH').value = s.canvasHeight;
  renderPromptEditor();
  const sel = $('#setFishModel');
  sel.innerHTML = (s.fishModels || []).map((m) => `<option ${m === s.fishModel ? 'selected' : ''}>${m}</option>`).join('');
  updateRatioHint();
  S.settingsFilled = true;
}

function updateRatioHint() {
  const w = +$('#setCW').value, h = +$('#setCH').value;
  $('#ratioHint').textContent = `Это размер холста, на котором ИИ рисует анимацию (${w}×${h}, ${Math.abs(w / h - 9 / 16) < 0.01 ? 'пропорции 9:16 ✓' : 'нужны пропорции 9:16'}). Готовое видео всегда собирается в 1080×1920.`;
}
$('#setCW').oninput = $('#setCH').oninput = updateRatioHint;

// Ошибка в поле другого раздела настроек: открываем раздел (и его адрес), чтобы поле было видно.
function openSettingsSection(name) {
  if (window.SettingsNav?.show(name) === name) window.onNavigate?.(true);
}

// Поля свёрнутого блока «Анимация · ограничения и повторы»: при ошибке раскрываем блок и ставим курсор в поле.
function checkSceneLimits() {
  for (const [id, lo, hi, label] of [['setSceneMaxDuration', 3, 120, 'Максимум секунд на сцену'], ['setSceneMinCount', 1, 100, 'Минимум сцен'],
    ['setSceneMaxCount', 1, 200, 'Обычный максимум сцен'], ['setScenePlanAttempts', 1, 5, 'Попыток исправления плана']]) {
    const input = $('#' + id), raw = input.value.trim(), value = Number(raw);
    if (raw && Number.isInteger(value) && value >= lo && value <= hi) continue;
    const box = input.closest('details'); if (box) box.open = true;
    openSettingsSection('service');
    input.focus(); input.scrollIntoView({block: 'center'});
    throw Error(`«${label}» (блок «Анимация · ограничения и повторы»): нужно целое число от ${lo} до ${hi}${raw ? `, сейчас ${raw}` : ', поле пустое'}`);
  }
}

$('#btnSaveSettings').onclick = async () => {
  busy($('#btnSaveSettings'), true, 'Сохраняю…');
  try {
    checkSceneLimits();
    const body = {
      chatModel: $('#setChatModel').value.trim(),
      animModel: $('#setAnimModel').value.trim(),
      fishModel: $('#setFishModel').value,
      temperature: +$('#setTemp').value,
      ttsConcurrency: +$('#setTtsConc').value,
      episodes: +$('#setEpisodes').value,
      partDurationSec: +$('#setDuration').value,
      sceneMaxDurationSec: +$('#setSceneMaxDuration').value,
      sceneMinCount: +$('#setSceneMinCount').value,
      sceneMaxCount: +$('#setSceneMaxCount').value,
      scenePlanAttempts: +$('#setScenePlanAttempts').value,
      ideaCount: +$('#setIdeaCount').value,
      minWords: +$('#setMinWords').value,
      maxWords: +$('#setMaxWords').value,
      canvasWidth: +$('#setCW').value,
      canvasHeight: +$('#setCH').value,
      telegramUserId: $('#setTelegramUserId').value.trim(),
      captchaPublicUrl: $('#setCaptchaPublicUrl').value.trim(),
      ...collectPrompts(),
    };
    if ($('#setClodexKey').value.trim()) body.clodexApiKey = $('#setClodexKey').value.trim();
    if ($('#setFishKey').value.trim()) body.fishApiKey = $('#setFishKey').value.trim();
    if ($('#setFreesoundKey').value.trim()) body.freesoundApiKey = $('#setFreesoundKey').value.trim();
    if ($('#setTelegramToken').value.trim()) body.telegramBotToken = $('#setTelegramToken').value.trim();

    await api('/api/settings', { method: 'POST', body });
    await saveVoices();
    S.settingsDirty = false;
    $('#settingsStatus').textContent = 'Все изменения сохранены';
    await loadSettings();
    await loadVoices();
    status('Настройки сохранены', '');
    toast('Настройки сохранены', 'ok');
  } catch (e) { toast(e.message, 'err', 8000); }
  busy($('#btnSaveSettings'), false);
};

$('#btnClearLogs').onclick = async () => {
  if(!(await uiConfirm('Очистить все журналы сервера и экспорта?', {title: 'Очистить журналы?', ok: 'Очистить', danger: true})))return;
  try{await api('/api/logs/clear',{method:'POST',body:{}});toast('Журналы очищены','ok');}
  catch(error){toast(error.message,'err');}
};

$('#btnTestTelegram').onclick = async () => {
  busy($('#btnTestTelegram'), true);
  try {
    if (S.settingsDirty) throw Error('Сначала сохраните настройки Telegram');
    await api('/api/settings/telegram/test', {method: 'POST', body: {}});
    $('#telegramStatus').textContent = 'Тестовое уведомление отправлено в Telegram';
  } catch (error) { $('#telegramStatus').textContent = error.message; }
  busy($('#btnTestTelegram'), false);
};

/* Голоса разделены на две категории: «Русский» и «English». Реплики каждого языка озвучиваются голосами своей категории. */
const VOICE_LANGS = [['ru', 'Русский', 'Русские голоса озвучивают русские реплики.'], ['en', 'English', 'Английские голоса озвучивают английские реплики. Встроенные — те же голоса Fish Audio (модели многоязычные); добавьте свои по Voice ID.']];
const voiceLang = v => v?.lang === 'en' ? 'en' : 'ru';
async function saveVoices() {
  const rows = $$('#voiceList .voice-edit');
  const ids = new Set(S.voices.map(v => `${voiceLang(v)}:${v.ref || v.id}`));
  for (const r of rows.filter(row => row.dataset.draft === 'true')) {
    const input = $('[data-f=id]', r), id = input.value.trim();
    if (!/^[A-Za-z0-9_-]+$/.test(id)) { openSettingsSection('voice'); input.focus(); throw Error('Введите корректный Fish Audio Voice ID: латинские буквы, цифры, дефис или подчёркивание'); }
    if (ids.has(`${r.dataset.lang}:${id}`)) { openSettingsSection('voice'); input.focus(); throw Error('Голос с таким ID уже есть в этой категории'); }
    ids.add(`${r.dataset.lang}:${id}`);
  }
  for (const r of rows) {
    const isDraft = r.dataset.draft === 'true';
    const id = isDraft ? $('[data-f=id]', r).value.trim() : r.dataset.id;
    if (!id) continue;
    const saved = await api(isDraft ? '/api/voices' : `/api/voices/${encodeURIComponent(id)}`, { method: 'POST', body: {
      ...(isDraft ? { id, lang: r.dataset.lang } : {}),
      name: $('[data-f=name]', r).value,
      gender: $('[data-f=gender]', r).value,
      role: $('[data-f=role]', r).value,
    }});
    if (isDraft) {
      const sid = saved?.id || id;
      r.dataset.id = sid; delete r.dataset.draft; $('[data-f=id]', r).readOnly = true;
      S.voices.push({ id: sid, ref: sid !== id ? id : '', lang: r.dataset.lang, name: $('[data-f=name]', r).value, gender: $('[data-f=gender]', r).value, role: $('[data-f=role]', r).value });
    }
  }
}

function voiceRow(v) {
  const fish = v.ref || v.id;
  return `
    <div class="voice-edit" data-id="${esc(v.id)}" data-lang="${voiceLang(v)}">
      <input data-f="id" value="${esc(fish)}" readonly title="Fish Audio Voice ID: ${esc(fish)}" aria-label="Fish Audio Voice ID">
      <input data-f="name" value="${esc(v.name)}" placeholder="Название">
      <input data-f="gender" value="${esc(v.gender)}" placeholder="пол">
      <input data-f="role" value="${esc(v.role)}" placeholder="роль">
      <button class="icon-btn" data-del="${esc(v.id)}" title="Удалить">🗑</button>
    </div>`;
}

function renderVoiceEditor() {
  const box = $('#voiceList');
  box.innerHTML = VOICE_LANGS.map(([lang, title, hint]) => {
    const list = S.voices.filter(v => voiceLang(v) === lang);
    return `<section class="voice-group" data-voice-lang="${lang}">
      <h4>${title} <span class="muted tiny">${list.length}</span></h4>
      <p class="muted tiny">${hint}</p>
      ${list.length ? '<div class="voice-cols" aria-hidden="true"><span>Voice ID</span><span>Название</span><span>Пол</span><span>Роль</span><span></span></div>' : ''}
      <div class="voice-group-list">${list.map(voiceRow).join('') || '<p class="muted tiny voice-empty">Нет голосов — добавьте хотя бы один.</p>'}</div>
      <button type="button" class="btn btn-ghost btn-sm" data-add-voice="${lang}">＋ Добавить голос (${title})</button>
    </section>`;
  }).join('');
  $$('#voiceList [data-del]').forEach((b) => b.onclick = async () => {
    await api(`/api/voices/${encodeURIComponent(b.dataset.del)}`, { method: 'DELETE' });
    await loadVoices();
  });
  $$('#voiceList [data-add-voice]').forEach((b) => b.onclick = () => addVoiceRow(b.dataset.addVoice));
}
function addVoiceRow(lang) {
  const row = document.createElement('div');
  row.className = 'voice-edit'; row.dataset.draft = 'true'; row.dataset.lang = lang;
  row.innerHTML = '<input data-f="id" placeholder="Fish Audio Voice ID" aria-label="Fish Audio Voice ID" autocomplete="off"><input data-f="name" placeholder="Название"><input data-f="gender" placeholder="пол"><input data-f="role" placeholder="роль: диктор, герой или второй"><button type="button" class="icon-btn" title="Удалить">🗑</button>';
  row.querySelector('button').onclick = () => row.remove();
  const group = $(`#voiceList [data-voice-lang="${lang}"] .voice-group-list`);
  group.querySelector('.voice-empty')?.remove();
  group.append(row); S.settingsDirty = true;
  $('#settingsStatus').textContent = 'Введите ID голоса Fish Audio и сохраните настройки';
  $('[data-f=id]', row).focus();
}

// Проверка ключей: сервер проверяет сохранённые ключи обоих сервисов одним запросом;
// кнопка раздела «Сервис» сообщает про CLODEX, кнопка раздела «Озвучка» — про Fish Audio.
async function testKeys(button, which) {
  const name = {clodex: 'CLODEX', fish: 'Fish Audio'};
  const show = (key, text) => { $(key === 'clodex' ? '#keysStatus' : '#fishKeyStatus').textContent = text; };
  if (S.settingsDirty) toast('Проверяются сохранённые ключи. Новый ключ сначала сохраните.', 'warn', 6000);
  busy(button, true, 'Проверяю…');
  show(which, `Проверяем ключ ${name[which]}…`);
  try {
    const r = await api('/api/settings/test', { method: 'POST' });
    for (const key of ['clodex', 'fish']) show(key, `${name[key]}: ${r[key] === 'ok' ? 'ключ работает' : r[key]}`);
    toast(r[which] === 'ok' ? `Ключ ${name[which]} работает` : `Ключ ${name[which]}: ${r[which]}`, r[which] === 'ok' ? 'ok' : 'warn', 7000);
  } catch (e) { show(which, e.message); }
  busy(button, false);
}
$('#btnTestKeys').onclick = () => testKeys($('#btnTestKeys'), 'clodex');
$('#btnTestFishKey').onclick = () => testKeys($('#btnTestFishKey'), 'fish');

$('#btnResetSettings').onclick = async () => {
  if (!(await uiConfirm('Модели, параметры и промпты вернутся к значениям по умолчанию, а ключи, введённые на этой странице, будут стёрты (ключи из переменных окружения останутся). Проекты, голоса и аккаунты не затрагиваются.', {title: 'Сбросить настройки?', ok: 'Сбросить', danger: true}))) return;
  try {
    await api('/api/settings/reset', { method: 'POST' });
    await loadSettings();
    S.settingsDirty = false; fillSettings(); renderVoiceEditor();
    $('#settingsStatus').textContent = 'Настройки сброшены';
    toast('Настройки сброшены', 'ok');
  } catch (e) { toast(e.message, 'err', 8000); }
};

/* ============================================================
   Глобальные обработчики
   ============================================================ */
$('#btnLogout').onclick = logout;
/* ============================================================
   Промпты в настройках: список и стандартные тексты приходят с сервера
   ============================================================ */
async function loadPromptCatalog() {
  if (!S.promptCatalog) S.promptCatalog = await api('/api/prompts');
  return S.promptCatalog;
}

function promptRows(text) {
  return Math.max(3, Math.min(18, String(text || '').split('\n').length + Math.ceil(String(text || '').length / 140)));
}

function renderPromptEditor() {
  const box = $('#promptGroups');
  const catalog = S.promptCatalog;
  if (!box || !catalog) return;
  const s = S.settings || {};
  box.innerHTML = catalog.groups.map((group) => {
    const items = catalog.prompts.filter((p) => p.group === group.id);
    if (!items.length) return '';
    return `<details class="prompt-group" data-group="${esc(group.id)}"><summary>${esc(group.title)} <span class="muted tiny">· ${items.length}</span><span class="prompt-badge" data-group-badge></span></summary><div class="prompt-group-body">` +
      items.map((p) => {
        const value = typeof s[p.key] === 'string' && s[p.key].trim() ? s[p.key] : p.default;
        return `<details class="prompt-item" data-prompt="${esc(p.key)}"><summary>${esc(p.title)}<span class="prompt-badge" data-badge></span></summary><div class="prompt-item-body">` +
          `<div class="prompt-item-head"><span class="muted tiny">${p.hint ? 'Переменные: ' + esc(p.hint) : 'Без переменных'} · <code>${esc(p.key)}</code></span>` +
          `<button type="button" class="btn btn-ghost btn-sm" data-reset title="Вернуть стандартный промпт">Исходник</button></div>` +
          `<textarea class="mono-area" rows="${promptRows(value)}" data-prompt-key="${esc(p.key)}">${esc(value)}</textarea></div></details>`;
      }).join('') + '</div></details>';
  }).join('');
  updatePromptBadges();
  filterPrompts();
}

function updatePromptBadges() {
  const defaults = Object.fromEntries((S.promptCatalog?.prompts || []).map((p) => [p.key, p.default]));
  $$('#promptGroups .prompt-group').forEach((group) => {
    let changed = 0;
    group.querySelectorAll('textarea[data-prompt-key]').forEach((area) => {
      const isChanged = area.value.trim() !== '' && area.value !== defaults[area.dataset.promptKey];
      changed += isChanged ? 1 : 0;
      area.closest('.prompt-item').querySelector('[data-badge]').textContent = isChanged ? 'изменён' : '';
    });
    group.querySelector('[data-group-badge]').textContent = changed ? `изменено: ${changed}` : '';
  });
}

function filterPrompts() {
  const query = ($('#promptFilter')?.value || '').trim().toLowerCase();
  $$('#promptGroups .prompt-group').forEach((group) => {
    let visible = 0;
    group.querySelectorAll('.prompt-item').forEach((item) => {
      const area = item.querySelector('textarea');
      const match = !query || (item.querySelector('summary').textContent + ' ' + item.dataset.prompt + ' ' + area.value).toLowerCase().includes(query);
      item.hidden = !match; visible += match ? 1 : 0;
    });
    group.hidden = !visible;
    if (query) group.open = true;
  });
}

function collectPrompts() {
  return Object.fromEntries($$('#promptGroups textarea[data-prompt-key]').map((area) => [area.dataset.promptKey, area.value]));
}

$('#promptFilter').addEventListener('input', filterPrompts);
$('#promptGroups').addEventListener('input', (event) => { if (event.target.matches('textarea[data-prompt-key]')) updatePromptBadges(); });
$('#promptGroups').addEventListener('click', async (event) => {
  const button = event.target.closest('[data-reset]');
  if (!button) return;
  const area = button.closest('.prompt-item').querySelector('textarea');
  const prompt = S.promptCatalog.prompts.find((p) => p.key === area.dataset.promptKey);
  if (!prompt || !(await uiConfirm('Заменить текст этого промпта исходным? Изменение вступит в силу после сохранения настроек.', {title: 'Вернуть исходный промпт?', ok: 'Вернуть'}))) return;
  area.value = prompt.default;
  updatePromptBadges();
  S.settingsDirty = true; $('#settingsStatus').textContent = 'Исходный промпт восстановлен. Сохраните настройки.';
});
// Понятное имя для технического названия модели: «claude-sonnet-5-5» → «Claude Sonnet 5.5».
function modelLabel(id) {
  const value = String(id || '');
  const known = {'s2.1-pro-free': 'Fish S2.1 Pro (бесплатная)', 's2.1-pro': 'Fish S2.1 Pro'};
  if (known[value]) return known[value];
  const words = value.split(/[-_]/).filter(Boolean);
  const out = [];
  for (let i = 0; i < words.length; i++) {
    const w = words[i];
    if (/^\d+$/.test(w) && /^\d+$/.test(words[i + 1] || '') && out.length && /\d$/.test(out[out.length - 1]) === false) { out.push(w + '.' + words[++i]); continue; }
    out.push(/^gpt$/i.test(w) ? 'GPT' : /^\d/.test(w) ? w : w[0].toUpperCase() + w.slice(1));
  }
  return out.join(' ').replace(/^GPT (\d)/, 'GPT-$1') || value;
}
window.modelLabel = modelLabel;
function modelOption(id, fallback) {
  return `<option value="${esc(id)}">${esc(modelLabel(id))}${id === fallback ? ' · по умолчанию' : ''}</option>`;
}
window.modelOption = modelOption;
function fillModelSelects(preserve = false) {
  window.dispatchEvent(new CustomEvent('studio-models'));
  for (const [id, key] of [['setChatModel','chatModel'], ['setAnimModel','animModel']]) {
    const select = $('#' + id);
    const value = preserve && select.value ? select.value : S.settings[key];
    const models = [...new Set([value, 'claude-sonnet-5-5', 'claude-opus-5-5', S.settings.chatModel, S.settings.animModel, ...S.models].filter(Boolean))];
    select.innerHTML = models.map((m) => `<option value="${esc(m)}">${esc(modelLabel(m))} — ${esc(m)}</option>`).join('');
    select.value = value;
  }
}
async function loadModels() {
  busy($('#btnRefreshModels'), true, 'Загрузка…');
  $('#modelsStatus').textContent = 'Получаем доступные модели…';
  try {
    const r = await api('/api/models');
    S.models = r.models;
    fillModelSelects(true);
    $('#modelsStatus').textContent = `Получено моделей: ${r.models.length}. Выбор применяется после сохранения настроек.`;
  } catch (e) {
    fillModelSelects(true);
    const message = /CLODEX/i.test(e.message) && !S.settings.clodexKeySet ? 'Список моделей не получен: введите CLODEX API ключ в карточке «Ключи доступа» и сохраните настройки.' : `Список моделей не получен: ${e.message.replace(/[.\s]+$/, '')}.`;
    $('#modelsStatus').textContent = message + ' Пока доступны модели из текущих настроек.';
  } finally { busy($('#btnRefreshModels'), false); }
}
$('#btnRefreshModels').onclick = loadModels;
$('#styleEditor').append($('#styleNotes').closest('label'), $('#btnGenStyle'), $('#styleText').closest('label'));
$('#partSelector').append($('#animPart').closest('label'));
S.wantPart = localStorage.getItem('storyPart') || '1';
$('#cuesEditor').append($('#cuesCard'));
$('#btnBackToScript').onclick = () => {
  goToStep(2);
  const part = $('#animPart').value;
  $(`#partsWrap .part[data-part="${part}"]`)?.scrollIntoView({behavior: 'smooth', block: 'start'});
};

function updatePartContext() {
  if (!S.story) return;
  // «← К сценарию» нужна, только пока у части нет утверждённой версии.
  const final = (S.story.revisions?.[String($('#animPart').value)] || []).some((r) => r.isFinal);
  $('#btnBackToScript').hidden = final;
  window.renderPartChips?.();
}

let activeJob = null, jobPollBusy = false;
const watchedJobs = new Set();
const seenJobs = new Set();
const primedStories = new Set();
let previewSceneCount = 0, jobDetailsKey = '';
const jobRunning = (job) => !!job && ['queued', 'running'].includes(job.status);
async function loadJobPreview(force = false) {
  const count = activeJob?.scenesDone || 0;
  if (!activeJob?.id || !count) return;
  // Черновик из готовых сцен подгружается сам только во время генерации: у завершённой задачи уже есть сохранённая версия.
  if (!force && (!jobRunning(activeJob) || count <= previewSceneCount)) return;
  try {
    const html = await apiText(`/api/stories/${S.story.id}/anim/jobs/${activeJob.id}/preview`);
    loadPreview(html);
    previewSceneCount = count;
    $('#previewJobStatus').textContent = `Предпросмотр: готово сцен ${count} из ${activeJob.sceneCount || '?'}`;
  } catch (e) { $('#previewJobStatus').textContent = `Предпросмотр пока недоступен: ${e.message}`; }
}
/* Промпты, диалог с моделью и план весят мегабайты, поэтому загружаются только когда их раскрыли. */
async function refreshJobDetails(force = false) {
  if (!activeJob || !S.story || !$$('#animProgress details').some((d) => d.open)) return;
  const key = `${activeJob.id}:${activeJob.updatedAt || ''}:${activeJob.status}`;
  if (!force && key === jobDetailsKey) return;
  jobDetailsKey = key;
  try {
    const job = await api(`/api/stories/${S.story.id}/anim/jobs/${activeJob.id}`);
    if (activeJob?.id !== job.id) return;
    $('#animPromptText').value = [job.systemPrompt && 'SYSTEM:\n' + job.systemPrompt,
      job.planningPrompt && 'ПЛАНИРОВАНИЕ:\n' + job.planningPrompt,
      job.prompt && 'ПОСЛЕДНИЙ ЗАПРОС:\n' + job.prompt].filter(Boolean).join('\n\n');
    $('#motionStoryboard').textContent = job.storyboard || 'План пока не получен.';
    $('#motionReview').textContent = job.review ? JSON.stringify(job.review, null, 2) : 'Код-ревью пока не выполнено. Просмотр движения и прослушивание не подтверждены.';
    const dialogue = job.dialogue || [], stamp = `${job.id}:${dialogue.length}:${dialogue.length ? dialogue[dialogue.length - 1].content.length : 0}`;
    if ($('#animDialogue').dataset.transcript !== stamp) {
      $('#animDialogue').dataset.transcript = stamp;
      $('#animDialogue').innerHTML = dialogue.map((turn, i) => `<details><summary>${Math.floor(i/2)+1} · ${turn.role === 'user' ? 'Задание модели' : 'Ответ модели'}</summary><pre class="prompt-box">${esc(turn.content)}</pre></details>`).join('');
    }
  } catch (e) { jobDetailsKey = ''; $('#motionStoryboard').textContent = `Не удалось загрузить детали задачи: ${e.message}`; }
}
$$('#animProgress details').forEach((d) => d.addEventListener('toggle', () => { if (d.open) refreshJobDetails(true); }));
async function refreshJob() {
  if (!S.story || jobPollBusy) return;
  // Вкладка в фоне не опрашивает сервер: статус обновится, когда к ней вернутся.
  if (document.hidden && !jobRunning(activeJob)) return;
  const sid = S.story.id, part = +$('#animPart').value;
  jobPollBusy = true;
  try {
    const jobs = await api(`/api/stories/${sid}/anim/jobs`);
    if (S.story?.id !== sid || +$('#animPart').value !== part) return;
    if (!primedStories.has(sid)) {
      // Задачи, завершённые до открытия проекта, уже отражены в списке версий: не перезагружаем плеер и не подаём сигнал.
      primedStories.add(sid);
      for (const job of jobs) if (job.status === 'done' && (S.story.animations || []).some((a) => a.id === job.result?.id)) seenJobs.add(job.id);
    }
    const previous = activeJob?.id;
    activeJob = jobs.filter((j) => j.part === part).slice(-1)[0] || null;
    if (activeJob?.id !== previous) { previewSceneCount = 0; jobDetailsKey = ''; }
    $('#animProgress').hidden = !activeJob;
    const running = jobRunning(activeJob);
    if (!S.operations.size && activeJob) {
      status(running ? `Создаётся анимация части ${part}…` : activeJob.status === 'error' ? `Ошибка анимации части ${part}` : activeJob.status === 'done' ? `Анимация части ${part} готова` : `Анимация части ${part} отменена`, running ? 'busy' : activeJob.status === 'error' ? 'err' : '');
      $('#statusText').title = `${S.story.title || 'Без названия'} · часть ${part}`;
    }
    const taskKey = `anim-${sid}-${part}`;
    if (running) {
      const p = activeJob.progress;
      TaskStatus.progress(taskKey, `Анимация ч.${part}`, p?.total ? 100 * p.completed / p.total : null);
      watchedJobs.add(activeJob.id);
    } else if (activeJob && watchedJobs.delete(activeJob.id)) {
      if (activeJob.status === 'done') TaskStatus.done(taskKey, `Анимация ч.${part} готова`);
      else if (activeJob.status === 'error') TaskStatus.fail(taskKey, `Анимация ч.${part}: ошибка`);
      else TaskStatus.clear(taskKey);
    }
    busy($('#btnGenAnim'), !!running, 'Генерируется…');
    $('#btnCancelJob').hidden = !running;
    $('#btnRetryJob').hidden = !activeJob || !['error', 'cancelled'].includes(activeJob.status);
    $('#btnPreviewJob').hidden = !activeJob || !activeJob.scenesDone;
    if (!activeJob) return;
    await loadJobPreview();
    $('#btnRetryJob').textContent = activeJob.pipeline === 'scenes-v1' ? 'Продолжить с места ошибки' : 'Создать заново';
    const technique = motionStyles.find((s) => s.id === activeJob.motionStyle)?.name;
    $('#animProgressTitle').textContent = `Часть ${part} · ${{queued:'В очереди',running:'Создаётся',done:'Готово',error:'Ошибка',cancelled:'Отменено'}[activeJob.status]}`;
    $('#animProgressText').textContent = activeJob.message + (technique ? ` · ${technique}${activeJob.detailLevel === 'high' ? ', высокий уровень' : ''}` : '');
    const end = running ? Date.now() : Date.parse(activeJob.updatedAt || activeJob.startedAt);
    const sec = Math.max(0, Math.floor((end - Date.parse(activeJob.startedAt)) / 1000));
    if (running && sec > 7200) {
      $('#animProgressText').textContent = 'Анимация создаётся больше двух часов. Задачу можно отменить.';
      $('#btnCancelJob').hidden = false;
    }
    $('#animProgressTime').textContent = `${Math.floor(sec/60)}:${String(sec%60).padStart(2,'0')}`;
    const progress = activeJob.progress;
    const percent = activeJob.status === 'done' ? 100 : progress?.total ? Math.floor(100 * progress.completed / progress.total) : 0;
    $('#animProgressBar').classList.remove('indeterminate');
    $('#animProgressBar').style.width = `${percent}%`;
    $('#animProgressTitle').textContent += progress?.total ? ` · ${progress.completed}/${progress.total} шагов · ${percent}%` : ' · составляем план';
    $('#animStepList').innerHTML = (activeJob.steps || []).map((step) => `<li class="step-${esc(step.status)}"><span>${({done:'✓',running:'▶',error:'✕',pending:'○'})[step.status] || '○'}</span> ${esc(step.title)}${step.message ? `<div class="muted tiny">${esc(friendlyStepMessage(step.message))}</div>` : ''}</li>`).join('');
    refreshJobDetails();
    if (activeJob.status === 'done' && !seenJobs.has(activeJob.id)) {
      seenJobs.add(activeJob.id);
      completionSound();
      S.story = await api(`/api/stories/${sid}`);
      window.stylePicker?.restore();
      renderAnimSide(); await loadCurrentAnim(activeJob.result.id);
    }
  } catch (e) {
    $('#animProgressText').textContent = `Не удалось проверить статус: ${e.message}. Проверка повторится автоматически.`;
  } finally { jobPollBusy = false; }
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshJob(); });
$('#btnPreviewJob').onclick = () => loadJobPreview(true);
setInterval(refreshJob, 2500);
$('#btnCancelJob').onclick = async () => {
  if (!activeJob || !(await uiConfirm('Запрос у провайдера может продолжаться и оплачиваться, но результат не сохранится.', {title: 'Отменить создание анимации?', ok: 'Отменить задачу', danger: true}))) return;
  try { await api(`/api/stories/${S.story.id}/anim/jobs/${activeJob.id}/cancel`, {method:'POST'}); await refreshJob(); }
  catch (e) { toast(e.message, 'err'); }
};
$('#btnRetryJob').onclick = async () => {
  if (activeJob?.pipeline !== 'scenes-v1') return $('#btnGenAnim').click();
  try {
    await api(`/api/stories/${S.story.id}/anim/jobs/${activeJob.id}/resume`, {method:'POST'});
    await refreshJob();
  } catch (e) { toast(e.message, 'err'); }
};
$('#btnCopyAnimPrompt').onclick = async () => {
  const text = $('#animPromptText').value;
  try { await navigator.clipboard.writeText(text); toast('Промпт скопирован', 'ok'); }
  catch { $('#animPromptText').select(); document.execCommand('copy'); toast('Промпт скопирован', 'ok'); }
};
$('#btnLoadAnimSource').onclick = async () => {
  try { $('#animSourceEditor').value = await apiText(`/api/stories/${S.story.id}/animations/${S.viewedAnimId}`); $('#animEditStatus').textContent = 'Исходник загружен.'; }
  catch (e) { $('#animEditStatus').textContent = e.message; }
};
$('#btnReviewAnim').onclick = async () => {
  if (!S.story || !S.viewedAnimId) return toast('Сначала выберите готовую версию анимации', 'warn');
  const sid = S.story.id, aid = S.viewedAnimId;
  const output = $('#manualAnimReview');
  busy($('#btnReviewAnim'), true, 'Ревью всей анимации…');
  output.textContent = 'Проверяется код выбранной версии. Ожидаем ответ модели…';
  try {
    const data = await api(`/api/stories/${sid}/anim/${aid}/review`, {method: 'POST'});
    if (S.story?.id === sid && S.viewedAnimId === aid) {
      output.textContent = data.review.summary + '\n\n' + (data.review.issues.length
        ? data.review.issues.map((issue) => '• ' + issue).join('\n') : 'Замечаний по коду нет.')
        + '\n\nЭто проверка кода, не просмотр видео. Исходник не изменён.';
    }
  } catch (e) {
    if (S.story?.id === sid && S.viewedAnimId === aid) output.textContent = 'Ошибка ревью: ' + e.message;
  } finally { busy($('#btnReviewAnim'), false); }
};
$('#btnSaveAnimSource').onclick = async () => {
  if (!S.story || !S.viewedAnimId) return toast('Сначала выберите версию анимации', 'warn');
  busy($('#btnSaveAnimSource'), true, 'Проверяю…');
  try {
    const r = await api(`/api/stories/${S.story.id}/anim/${S.viewedAnimId}/edit`, {method:'POST', body:{html:$('#animSourceEditor').value}});
    await openStory(S.story.id); await loadCurrentAnim(r.id); renderAnimSide();
    $('#animEditStatus').textContent = `Сохранено как новая версия v${r.version}.`;
    toast('Изменённая анимация сохранена новой версией', 'ok');
  } catch (e) { $('#animEditStatus').textContent = e.message; toast(e.message, 'err', 9000); }
  finally { busy($('#btnSaveAnimSource'), false); }
};
/* Ссылки «… — в «Настройках»» открывают нужный раздел (адрес /settings/<раздел>) и прокручивают к карточке. */
document.addEventListener('click', (event) => {
  const link = event.target.closest('[data-scroll]');
  if (!link) return;
  const id = link.dataset.scroll;
  setTimeout(() => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 300);
});
$('.tab[data-tab="settings"]').addEventListener('input', (event) => {
  if (event.target.id === 'promptFilter' || event.target.id === 'setAdvanced') return;
  if (event.target.closest('[data-autosave]')) return;   // «Компьютер», «Аккаунты», прогрев TikTok: всё применяется сразу
  if (!S.settingsFilled) return;   // автозаполнение до заполнения формы не считается изменением
  S.settingsDirty = true; $('#settingsStatus').textContent = 'Есть несохранённые изменения';
});
$('#btnDiscardSettings').onclick = async () => {
  if (S.settingsDirty && !(await uiConfirm('Отменить несохранённые изменения настроек и промптов?', {title: 'Отменить изменения?', ok: 'Отменить изменения', danger: true}))) return;
  S.settingsDirty = false; fillSettings(); renderVoiceEditor(); $('#settingsStatus').textContent = 'Изменения отменены';
};
window.addEventListener('beforeunload', (e) => { if (S.settingsDirty || $$('#partsWrap textarea').some((t) => t.value !== t.dataset.savedValue)) { e.preventDefault(); e.returnValue = ''; } });

$('#btnNewStory').onclick = async () => {
  const title = await uiDialog({
    title: 'Новый проект',
    text: 'Оставьте поле пустым, чтобы начать с идей: название появится после выбора идеи.',
    input: {label: 'Название или тема', placeholder: 'Например: Если бы время останавливалось на секунду', maxLength: 200},
    ok: 'Создать',
  });
  if (title === null) return;
  try {
    const name = title.trim();
    const r = await api('/api/stories', { method: 'POST', body: { title: name || 'Новая история' } });
    await loadStories();
    await openProjectAt(r.id, {step: name ? 2 : 1});
    toast(name ? 'Проект создан. Напишите первую часть сценария.' : 'Проект создан. Начните с идей.', 'ok');
  } catch (e) { toast(e.message, 'err'); }
};

$$('[data-close]').forEach((b) => b.onclick = () => b.closest('.modal').hidden = true);
$$('.modal').forEach((m) => m.onclick = (e) => { if (e.target === m) m.hidden = true; });

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') $$('.modal').forEach((m) => (m.hidden = true));
});

/* ============================================================
   Старт
   ============================================================ */
(async function init() {
  try {
    // Все модули подключаются до DOMContentLoaded; ждём их, чтобы маршрут видел все шаги.
    if (document.readyState === 'loading') await new Promise((resolve) => document.addEventListener('DOMContentLoaded', resolve, {once: true}));
    await reloadAll();
    fillModelSelects();
    loadModels();
    await window.initialRoute();
    status('Готов');
  } catch (e) {
    status('Ошибка', 'err');
    toast('Не удалось загрузить данные: ' + e.message, 'err', 9000);
  }
})();
