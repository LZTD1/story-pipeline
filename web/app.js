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
  audioUrl: new Map(),
  busy: false,
  step: 1,
  settingsDirty: false,
  viewedAnimId: null,
  models: [],
  operations: new Map(),
};

/* ---------------- Сеть ---------------- */
async function api(path, opts = {}) {
  if (opts.method === 'POST' && typeof window.stageModelForPath === 'function') {
    const model = window.stageModelForPath(path);
    if (model) opts = {...opts, body: {...(opts.body || {}), model: opts.body?.model || model}};
  }
  const operation = /\/(?:generate|refine|style|assign|tts)$/.test(path) && opts.method === 'POST';
  const labels = path.includes('/ideas/') ? 'Генерация идей' : path.includes('/script/') ? 'Работа над сценарием' : path.includes('/style') ? 'Генерация стиля' : path.includes('/assign') ? 'Распределение голосов' : path.includes('/tts') ? 'Генерация озвучки' : 'Генерация';
  const token = Symbol();
  if (operation) { S.operations.set(token, labels); status(labels + '…', 'busy'); }
  try {
  const rawBody = opts.raw ? opts.body : null;
  const res = await fetch(path, {
    method: opts.method || 'GET',
    headers: opts.body ? { 'Content-Type': opts.raw ? (opts.body.type || 'application/octet-stream') : 'application/json' } : {},
    body: opts.raw ? rawBody : (opts.body ? JSON.stringify(opts.body) : undefined),
  });
  // сессия истекла или был сброс пароля — возвращаем на страницу входа
  if (res.status === 401 && !path.includes('/login')) {
    location.href = '/login';
    throw new Error('Требуется вход');
  }
  const txt = await res.text();
  let data;
  try { data = txt ? JSON.parse(txt) : {}; } catch { data = { raw: txt }; }
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
  } catch (e) {
    if (operation) status(labels + ': ошибка', 'err');
    throw e;
  } finally {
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
    location.href = '/login';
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

const fmtDate = (iso) => {
  const d = new Date(iso);
  return d.toLocaleDateString('ru-RU', { day: '2-digit', month: 'short' }) + ' ' +
         d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
};

/* ============================================================
   Навигация
   ============================================================ */
function showTab(name) {
  if (name !== 'settings' && S.settingsDirty && !confirm('В настройках есть несохранённые изменения. Перейти без сохранения?')) return;
  $$('.tab').forEach((t) => t.classList.toggle('is-active', t.dataset.tab === name));
  $$('.nav-item').forEach((b) => b.classList.toggle('is-active', b.dataset.tab === name));
  if (name === 'content') showStep(S.step);
  if (name === 'library') renderLibrary();
  if (name === 'settings' && !S.settingsDirty) fillSettings();
  const inProject = name === 'content' && !!S.story;
  $('#projTitle').hidden = !inProject;
  $('#crumbSeparator').hidden = !inProject;
  $('#projectSwitch').hidden = !inProject;
  $('#steps').hidden = !inProject;
  $('#partToolbar').hidden = !inProject || S.step < 3;
  $('#projectBar').hidden = false;
}

function showStep(n) {
  if (typeof moveFinalPlayer === 'function') moveFinalPlayer(n);
  S.step = n;
  localStorage.setItem('storyStep', String(n));
  const order = ['ideas', 'script', 'style', 'anim', 'cues', 'voice', 'render', 'subtitles', 'audio'];
  order.forEach((k, i) => $('[data-panel="' + k + '"]').classList.toggle('is-active', i === n - 1));
  $$('.step').forEach((el) => {
    const i = +el.dataset.step;
    el.classList.toggle('is-active', i === n);
    el.classList.toggle('is-done', i < maxStep());
  });
  $('#projectBar').hidden = false;
  $('#partToolbar').hidden = !S.story || n < 3;
  updatePartContext();
  window.dispatchEvent(new CustomEvent('studio-context'));
  $('.tab[data-tab="content"]').scrollTop = 0;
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
  $('#keysHint').textContent = s.clodexKeySet && s.fishKeySet
    ? 'Оба ключа заданы на сервере и не отправляются в браузер.'
    : 'Задайте ключи — они сохранятся только на сервере.';
  updatePromptPreview();
  updateScriptPromptPreview();
}

async function loadVoices() {
  S.voices = await api('/api/voices');
  renderVoiceEditor();
}

async function loadStories() {
  S.stories = await api('/api/stories');
  $('#projectSwitch').innerHTML = S.stories.map(s => `<option value="${s.id}">${esc(s.title || 'Без названия')}</option>`).join('');
  $('#projectSwitch').value = S.story?.id || '';
  const list = $('#storyList');
  if (!S.stories.length) {
    list.innerHTML = '<p class="muted tiny" style="padding:10px 6px">Пока пусто. Нажмите «Новая история».</p>';
    return;
  }
  list.innerHTML = S.stories.map((s) => `
    <div class="story-item-wrap"><button class="story-item ${S.story?.id === s.id ? 'is-active' : ''}" data-id="${s.id}">
      <div style="min-width:0">
        <div class="si-title">${esc(s.title || 'Без названия')}</div>
        <div class="si-meta">${s.hasAnimation ? 'анимация готова' : s.hasScript ? 'сценарий готов' : s.title ? 'идеи готовы' : 'пусто'}</div>
      </div>
      <span class="si-badge">${s.hasAnimation ? '▶' : s.hasScript ? '✎' : '✦'}</span>
    </button><button class="story-delete" data-delete-story="${s.id}" title="Удалить историю">×</button></div>`).join('');
  $$('.story-item', list).forEach((b) => b.onclick = async () => { await openStory(+b.dataset.id); showTab('content'); });
  $$('.story-delete', list).forEach((b) => b.onclick = async (e) => {
    e.stopPropagation();
    const story = S.stories.find((x) => x.id === +b.dataset.deleteStory);
    if (!story || !confirm(`Удалить историю «${story.title || 'Без названия'}»?`)) return;
    await api(`/api/stories/${story.id}/delete`, { method: 'POST', body: {} });
    if (S.story?.id === story.id) { S.story = null; S.animHtml = ''; S.cues = []; $('#projectBar').hidden = true; }
    await loadStories(); renderLibrary(); toast('История удалена', 'ok');
  });
}

async function openStory(id) {
  if (S.story?.id !== id && $$('#partsWrap textarea').some((t) => t.value !== t.dataset.savedValue) && !confirm('В сценарии есть несохранённый текст. Открыть другую историю?')) return;
  S.story = await api(`/api/stories/${id}`);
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
  $('#previewFrame').removeAttribute('srcdoc');
  $('#previewOverlay').hidden = false;
  renderIdeas();
  renderParts();
  renderAnimSide();
  renderVoiceTable();
  await loadStories();
  refreshSteps();
  renderLibrary();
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
  status('Terra придумывает идеи…', 'busy');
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
function renderParts() {
  const wrap = $('#partsWrap');
  const revs = S.story?.revisions || {};
  const numbers=Object.keys(revs).map(Number).sort((a,b)=>a-b), selectedPart=$('#animPart').value;
  $('#btnGenScript').textContent=numbers.length?'＋ Добавить часть':'Написать часть 1';
  $('#partDescriptionLabel').textContent=numbers.length?`Пожелания к части ${Math.max(...numbers)+1} · необязательно`:'Пожелания к части 1 · необязательно';
  $('#animPart').innerHTML=(numbers.length?numbers:[1]).map(n=>`<option value="${n}">Часть ${n}</option>`).join('');
  if(numbers.includes(+selectedPart))$('#animPart').value=selectedPart;
  if (!Object.keys(revs).length) {
    wrap.innerHTML = '<div class="empty">Сценарий ещё не написан. Вставьте тему и нажмите «Написать сценарий».</div>';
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
        <span class="part-chip src-${cur.source}">${cur.source === 'ai' ? 'из модели' : cur.source === 'edit' ? 'ваша правка' : 'уточнение'}</span>
        <span class="spacer"></span>
        <span class="muted tiny">${cur.wordCount} слов · v${cur.version}</span>
      </header>
      <div class="part-body">
        <textarea data-role="text" data-part="${n}" data-revision="${cur.id}">${esc(cur.body)}</textarea>
        <div class="approval-bar">
          <button class="btn btn-primary btn-sm" data-act="approve" data-part="${n}">${cur.isFinal ? 'К стилю →' : 'Утвердить часть →'}</button>
          <span class="muted tiny">${cur.isFinal ? 'Версия утверждена. Можно перейти к стилю.' : 'Сохранится как финальная. Предыдущие версии останутся.'}</span>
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
  $$('#partsWrap textarea').forEach((ta) => ta.dataset.savedValue = ta.value);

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
    if (!confirm(`Утвердить v${next.version} (${next.wordCount} слов) вместо ${previous ? 'v' + previous.version + ' (' + previous.wordCount + ' слов)' : 'невыбранной версии'}?\n\nНачало новой версии:\n${next.body.slice(0, 350)}\n\nПредыдущая версия останется в истории.`)) return;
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
    }
  });
}

async function partAction(btn) {
  const part = +btn.dataset.part;
  const act = btn.dataset.act;
  const ta = $(`[data-role="text"][data-part="${part}"]`);
  const instr = $(`[data-role="instr"][data-part="${part}"]`)?.value.trim() || '';

  if (act === 'approve') {
    if (!ta.value.trim()) return toast('Сценарий не может быть пустым', 'err');
    const versions = S.story.revisions[String(part)] || [];
    const selected = versions.find((v) => v.id === +ta.dataset.revision);
    const previous = versions.find((v) => v.isFinal);
    if (previous && (previous.id !== selected?.id || ta.value !== selected?.body) && !confirm(`Заменить финальный сценарий Части ${part} текущим текстом? Предыдущая версия сохранится.`)) return;
    busy(btn, true, 'Утверждаю…');
    try {
      let revisionId = selected?.id;
      if (!selected || ta.value !== selected.body) {
        const saved = await api(`/api/stories/${S.story.id}/script/save`, {
          method: 'POST', body: {part, body: ta.value, parentId: selected?.id},
        });
        revisionId = saved.id;
      }
      await api(`/api/stories/${S.story.id}/script/final`, {
        method: 'POST', body: {part, revisionId},
      });
      $('#animPart').value = String(part);
      localStorage.setItem('storyPart', String(part));
      await openStory(S.story.id);
      showStep(3);
      toast(`Часть ${part} утверждена. Теперь можно сгенерировать стиль.`, 'ok');
    } catch (e) { toast(e.message, 'err', 8000); }
    finally { busy(btn, false); }
    return;
  }

  if (act === 'regen') {
    busy(btn, true, 'Пишу…');
    try {
      const topic = $('#topic').value.trim();
      const r = await api(`/api/stories/${S.story.id}/script/refine`, {
        method: 'POST', body: { part, body: ta.value, instruction: 'Полностью перепиши эту часть с нуля, сохранив тему и структуру. Новый вариант.' },
      });
      ta.value = r.body;
      await api(`/api/stories/${S.story.id}/script/save`, { method: 'POST', body: { part, body: r.body } });
      await openStory(S.story.id);
      toast('Часть переписана', 'ok');
    } catch (e) { toast(e.message, 'err'); }
    busy(btn, false);
    return;
  }

  if (act === 'refine') {
    if (!instr) return toast('Напишите уточнение', 'warn');
    busy(btn, true, 'Уточняю…');
    try {
      const r = await api(`/api/stories/${S.story.id}/script/refine`, {
        method: 'POST', body: { part, body: ta.value, instruction: instr },
      });
      ta.value = r.body;
      toast('Готово, проверьте текст и сохраните', 'ok');
    } catch (e) { toast(e.message, 'err'); }
    busy(btn, false);
    return;
  }

  if (act === 'save') {
    busy(btn, true);
    try {
      await api(`/api/stories/${S.story.id}/script/save`, { method: 'POST', body: { part, body: ta.value } });
      await openStory(S.story.id);
       toast(`Новая версия Части ${part} сохранена. Проверьте и утвердите её в списке версий.`, 'ok');
    } catch (e) { toast(e.message, 'err'); }
    busy(btn, false);
  }
}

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
      $('#scriptProgressText').textContent = job.message || 'Модель отвечает…';
      if (job.status === 'done') {
        finished = true;
        await openStory(S.story.id);
        status('Сценарий готов', '');
        $('#scriptDetails').value='';
        toast(`Часть ${targetPart} готова`, 'ok');
      } else if (job.status === 'error') {
        finished = true;
        throw new Error(job.message || 'Ошибка генерации сценария');
      }
    }
  } catch (e) {
    status('Ошибка', 'err');
    toast(e.message, 'err', 8000);
  }
  busy($('#btnGenScript'), false);
  $('#btnGenScript').textContent = Object.keys(S.story?.revisions || {}).length ? '＋ Добавить часть' : 'Написать часть 1';
};

/* ============================================================
   ШАГ 3 · Анимация
   ============================================================ */
const frame = () => $('#previewFrame');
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
  const tracks = (S.story?.voiceTracks || []).filter((tr) => tr.ok && tr.animId === S.viewedAnimId && S.assign[tr.cueKey] === tr.voiceId);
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
  const api = frame().contentWindow?.STA_AUDIO;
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
  else { playerHome.after($('.phone')); stopPreviewAudio(); frame().contentWindow?.STA_AUDIO?.pause?.(); }
}
$('#musicVolume').oninput = $('#effectsVolume').oninput = () => { saveMix(); updateSceneAudio(); renderMixer(); };
const phonePlayer = $('.phone');
const fullscreenButton = $('#btnFullscreen');
function syncFullscreenButton() {
  const expanded = document.fullscreenElement === phonePlayer || phonePlayer.classList.contains('fullscreen-fallback');
  fullscreenButton.textContent = expanded ? '✕' : '⛶';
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

function loadPreview(html) {
  stopPreviewAudio(); previewAudio.clear();
  playing = false; cancelAnimationFrame(rafId); $('#btnPlay').textContent = '▶';
  S.animHtml = html;
  if (!html) {
    frame().removeAttribute('srcdoc');
    $('#previewOverlay').hidden = false;
    return;
  }
  $('#previewOverlay').hidden = true;
  fitPreview();
  const clockGuard = `<script>window.requestAnimationFrame=()=>0;window.cancelAnimationFrame=()=>{};window.setInterval=()=>0;window.setTimeout=()=>0;<\/script>`;
  frame().srcdoc = /<head\b[^>]*>/i.test(html) ? html.replace(/<head\b[^>]*>/i, (m) => m + clockGuard) : clockGuard + html;
  frame().onload = () => {
    try {
      const w = frame().contentWindow;
      const doc = w.document;
      doc.querySelectorAll('audio,video').forEach((media) => { media.pause(); media.muted = true; media.autoplay = false; });
      doc.getAnimations?.().forEach((animation) => animation.pause());
      const sizing = doc.createElement('style');
      sizing.textContent = 'html,body{width:540px!important;height:960px!important;margin:0!important;padding:0!important;overflow:hidden!important;min-width:0!important;min-height:0!important}';
      doc.head.append(sizing);
      if(window.speechWorkflow?.editing())return;
      if (w.STA_CUES) S.cues = w.STA_CUES();
      const editedTexts=S.story?.cueTexts?.[String(S.viewedAnimId)] || {};
      S.cues=S.cues.map(c=>({...c,text:editedTexts[c.key] ?? c.text}));
      if (!S.cues.length) parseCuesFromHtml(html);
      for (const track of S.story?.voiceTracks || []) {
        if (track.animId === S.viewedAnimId && track.ok) S.assign[track.cueKey] = track.voiceId;
      }
      Object.assign(S.assign, S.story?.voiceAssignments?.[String(S.viewedAnimId)] || {});
      // длительность берём у анимации, иначе из настроек
      const total = w.STA_DURATION || S.settings.partDurationSec || 60;
      $('#seek').max = total;
      const endCue = S.cues.reduce((m, c) => Math.max(m, c.end || 0), 0);
      if (endCue + 1.5 > +$('#seek').max) $('#seek').max = Math.ceil(endCue + 2.5);
      $('#timeLabel').textContent = `0.0 / ${(+$('#seek').max).toFixed(1)}`;
      $('#renderStatus').textContent = 'Готов к серверному экспорту · 1080×1920 · 60 FPS';
      $('#seek').value = 0;
      w.STA_RENDER?.(0);
      window.dispatchEvent(new CustomEvent('studio-player-ready'));
      // Run the same public render contract at representative timestamps.
      // A model can pass static checks but still throw before drawing subtitles.
      for (const t of [0, Math.min(1, total), Math.max(0, total - 0.01)]) w.STA_RENDER?.(t);
      // Runtime diagnostics must not change the frame shown to the user.
      w.STA_RENDER?.(0);
      $('#renderStatus').textContent = 'Готов к серверному экспорту · 1080×1920 · 60 FPS · проверка кадров пройдена';
    } catch (e) {
      parseCuesFromHtml(html);
      $('#renderStatus').textContent = `Ошибка рендера: ${e?.name || 'RuntimeError'}: ${e?.message || e}`;
      console.error('Animation STA_RENDER failed:', e);
    }
    syncCues();
    renderCueList();
    renderVoiceTable();
    if (S.step === 7) renderMixer();
  };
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
      const narrator = S.voices.find((v) => v.role === 'диктор') || S.voices[0];
      S.assign[c.key] = narrator?.id || '';
    }
  }
}

function renderCueList() {
  const box = $('#cueList');
  if (!S.cues.length) {
    box.innerHTML = '<p class="muted tiny">Реплики появятся после генерации анимации.</p>';
    return;
  }
  box.innerHTML = S.cues.map((c, i) => `
    <div class="cue-row">
      <span class="cue-time">${c.start.toFixed(1)}–${c.end.toFixed(1)}</span>
      <textarea class="cue-txt" rows="2" data-edit-cue="${esc(c.key)}" aria-label="Текст реплики">${esc(plainCue(c.text))}</textarea>
      <span class="cue-voice">
        <span class="vdot" style="background:${voiceColor(S.assign[c.key] || '#555')}"></span>
        <select data-cue="${esc(c.key)}">
          ${S.voices.map((v) => `<option value="${v.id}" ${S.assign[c.key] === v.id ? 'selected' : ''}>${esc(v.name)}</option>`).join('')}
        </select>
      </span>
    </div>`).join('');
  $$('#cueList select').forEach((sel) => sel.onchange = () => changeCueVoice(sel.dataset.cue, sel.value));
  $$('#cueList [data-edit-cue]').forEach(input=>input.onchange=()=>saveCueText(input.dataset.editCue,input.value));
}

async function saveCueText(key,text) {
  if(ttsRunning)return toast('Остановите озвучку перед редактированием','warn');
  const cue=S.cues.find(c=>c.key===key);if(!cue || !text.trim())return toast('Реплика не может быть пустой','warn');
  cue.text=text.trim();
  try{await saveVoiceAssignments();renderVoiceTable();toast('Реплика сохранена','ok');}catch(error){toast(error.message,'err');}
}

async function saveVoiceAssignments() {
  if(window.speechWorkflow?.editing())return window.speechWorkflow.save();
  if (!S.story || !S.viewedAnimId) throw Error('Сначала откройте сохранённый ролик');
  const sid=S.story.id,aid=S.viewedAnimId,assign={...S.assign};
  const texts=Object.fromEntries(S.cues.map(c=>[c.key,c.text]));
  await api(`/api/stories/${sid}/voice-assignments/${aid}`,{method:'POST',body:{assign,texts}});
  if(S.story?.id===sid){S.story.cueTexts||={};S.story.cueTexts[String(aid)]=texts;}
  if(S.story?.id===sid){S.story.voiceAssignments||={};S.story.voiceAssignments[String(aid)]=assign;}
}
async function changeCueVoice(key, voice) {
  if(ttsRunning)return toast('Дождитесь завершения текущей озвучки или остановите её','warn');
  stopPreviewAudio();window.voicePlayback?.dispose?.();window.voicePlayback=null;
  S.assign[key]=voice;
  // Retain selection even if saving fails; never restore it from an old track.
  S.story.voiceAssignments||={};S.story.voiceAssignments[String(S.viewedAnimId)]={...S.assign};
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

function renderAnimSide() {
  const box = $('#animVersions');
  const part = +($('#animPart')?.value || 1);
  const list = (S.story?.animations || []).filter((a) => a.part === part);
  if (!list.length) {
    box.innerHTML = '<p class="muted tiny">Версий пока нет.</p>';
    return;
  }
  box.innerHTML = list.slice().reverse().map((a) => `
    <div class="ver-row ${a.isFinal ? 'is-final' : ''}" data-anim="${a.id}">
      <span class="vn">v${a.version}</span>
      <span class="vs">${S.story.speechOutdated?.includes(a.id) ? 'Изменена озвучка — обновите анимацию' : a.hasAudio ? '● озвучка есть' : 'без озвучки'}</span>
      <button class="btn btn-ghost btn-sm" data-view="${a.id}">Смотреть</button>
      ${a.isFinal ? '<span class="part-chip final">финальная</span>' : `<button class="btn btn-ghost btn-sm" data-final="${a.id}">Утвердить</button>`}
    </div>`).join('');
  $$('#animVersions [data-view]').forEach((b) => b.onclick = () => loadCurrentAnim(+b.dataset.view));
  $$('#animVersions [data-final]').forEach((r) => r.onclick = async () => {
    if (!confirm('Сделать эту версию финальной? Предыдущая версия останется в истории.')) return;
    await api(`/api/stories/${S.story.id}/anim/${r.dataset.final}/final`, { method: 'POST' });
    await openStory(S.story.id);
    await loadCurrentAnim();
  });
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
function motionStorageKey() { return `motion:${S.story?.id || 'new'}:${$('#animPart').value}`; }
function motionOptions() {
  // Не используем устаревшие значения из localStorage/старого DOM.
  // Сервер поддерживает один актуальный стиль и одну глубину сцены.
  const style = motionStyles.some((item) => item.id === $('#motionStyle').value)
    ? $('#motionStyle').value
    : 'vector-cinematic';
  return { motionStyle: style, motionDepth: 'web-vector' };
}
function updateMotionHint() {
  $('#motionStyleHint').textContent = motionStyles.find((s) => s.id === $('#motionStyle').value)?.description || '';
}
function restoreMotionOptions() {
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(motionStorageKey())) || {}; } catch {}
  $('#motionStyle').value = 'vector-cinematic';
  updateMotionHint();
}
async function loadMotionStyles() {
  const data = await api('/api/motion/styles');
  motionStyles = data.styles;
  $('#motionStyle').innerHTML = motionStyles.map((s) => `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join('');
  $('#motionStyle').value = motionStyles.some((item) => item.id === 'vector-cinematic')
    ? 'vector-cinematic'
    : motionStyles[0]?.id || '';
  restoreMotionOptions();
}
$('#motionStyle').onchange = () => {
  localStorage.setItem(motionStorageKey(), JSON.stringify(motionOptions()));
  updateMotionHint();
};
$('#styleNotes').oninput = () => { if(S.story)localStorage.setItem(`styleNotes:${S.story.id}`, $('#styleNotes').value); };
$('#btnGenStyle').onclick = async () => {
  if (!S.story) return toast('Сначала откройте историю', 'warn');
  busy($('#btnGenStyle'), true, 'Думаю…');
  $('#styleStatus').textContent = 'Модель создаёт стиль. Дождитесь ответа…';
  status('Генерируется визуальный стиль…', 'busy');
  try {
    const r = await api(`/api/stories/${S.story.id}/anim/style`, { method: 'POST', body: { part: +$('#animPart').value, direction: $('#styleNotes').value.trim(), regenerate: true, ...motionOptions() } });
    $('#styleText').value = r.style;
    S.story.visualStyle = r.style;
    $('#styleStatus').textContent = r.warnings?.length
      ? `Стиль получен. Рекомендации: ${r.warnings.join('; ')}. Можно отредактировать текст или продолжить.`
      : 'Общий стиль сохранён для всех частей. После ручной правки нажмите «Сохранить стиль для всех частей».';
    toast('Стиль готов — поправьте, если нужно', 'ok');
    status('Стиль готов', '');
  } catch (e) {
    $('#styleStatus').textContent = `Не удалось создать стиль: ${e.message}`;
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
    ? '«Голос из поезда»: техника движения и визуальная детализация, без копирования сюжета. Применяется к новой генерации.'
    : 'Без референса — анимация по сценарию и выбранному стилю.';
};
function animationRequestBody(part, direction) {
  return { part, direction, style: $('#styleText').value.trim(), styleNotes: $('#styleNotes').value.trim(), ...motionOptions(),
    animationReference: $('#btnUseReference').getAttribute('aria-pressed') === 'true' ? $('#animationReference').value : '' };
}
/* Делегирование: экспорт задания для другой нейросети и импорт её «Пакета анимации». */
function updateDelegateHint() {
  const voiceFirst = S.story?.workflowMode === 'voice-first';
  $('#delegateHint').textContent = voiceFirst
    ? 'Экспорт/импорт · порядок «сначала озвучка»: задание включает готовые тайминги реплик, поэтому сначала озвучьте все реплики.'
    : 'Экспорт/импорт · порядок «сначала анимация»: тайминги реплик ориентировочные, озвучку можно сделать после импорта.';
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
    const cues = frame().contentWindow?.STA_CUES?.();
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
  if (t >= +seek.max) { playing = false; $('#btnPlay').textContent = '▶'; frame().contentWindow?.STA_AUDIO?.pause?.(); }
  seek.value = t;
  $('#timeLabel').textContent = `${t.toFixed(1)} / ${(+seek.max).toFixed(1)}`;
  try { frame().contentWindow?.STA_RENDER?.(t); } catch {}
  try { syncPreviewAudio(t); } catch (e) { console.warn('Preview audio:', e); }
  rafId = requestAnimationFrame(tick);
}
let audioWait = null;
$('#btnPlay').onclick = async () => {
  if (audioWait) { audioWait.cancelled = true; audioWait = null; $('#btnPlay').textContent = '▶'; return; }
  if (frame().contentWindow?.STA_TIMELINE_PENDING) return toast('Озвучка загружается и синхронизируется — дождитесь завершения', 'warn');
  if (frame().contentWindow?.STA_TIMELINE_ERROR) return toast('Синхронизация озвучки не выполнена. Перезагрузите ролик перед воспроизведением.', 'err');
  const waitingAudio = frame().contentWindow?.STA_AUDIO;
  if (!playing && waitingAudio?.pending?.()) {
    // Start video only together with the music: otherwise the first seconds
    // play silently and it looks as if the track is missing.
    const wait = audioWait = {cancelled: false};
    waitingAudio.unlock?.();
    $('#btnPlay').textContent = '⏳';
    toast('Музыка ещё загружается — ролик запустится, как только она будет готова. Повторное нажатие отменит запуск.', 'warn');
    try { await waitingAudio.ready(); }
    catch (e) { toast('Музыка не загрузилась: ' + e.message + '. Ролик играет без неё.', 'err'); }
    if (audioWait === wait) audioWait = null;
    $('#btnPlay').textContent = playing ? '❚❚' : '▶';
    if (wait.cancelled || playing || frame().contentWindow?.STA_AUDIO !== waitingAudio) return;
  }
  playing = !playing;
  if (playing) $$('audio[data-stem-volume]').forEach((a) => a.pause());
  if (playing && +$('#seek').value >= +$('#seek').max) $('#seek').value = 0;
  lastTick = 0;
  const sceneAudio = frame().contentWindow?.STA_AUDIO;
  try {
    const result = playing ? sceneAudio?.play?.(+$('#seek').value) : sceneAudio?.pause?.();
    result?.catch?.((e) => console.warn('Scene audio:', e));
  } catch (e) { console.warn('Scene audio:', e); }
  if (playing && +$('#seek').value >= +$('#seek').max) $('#seek').value = 0;
  playPosition = +$('#seek').value;
  $('#btnPlay').textContent = playing ? '❚❚' : '▶';
  if (playing) { try { syncPreviewAudio(+$('#seek').value, true); } catch {} tick(); } else { cancelAnimationFrame(rafId); stopPreviewAudio(); }
};
$('#seek').addEventListener('input', (e) => {
  const t = parseFloat(e.target.value);
  playPosition = t; lastTick = performance.now();
  frame().contentWindow?.STA_AUDIO?.seek?.(t);
  $('#timeLabel').textContent = `${t.toFixed(1)} / ${(+$('#seek').max).toFixed(1)}`;
  try { frame().contentWindow?.STA_RENDER?.(t); } catch {}
  syncPreviewAudio(t, true);
});

/* ============================================================
   ШАГ 4 · Озвучка
   ============================================================ */
/* Скорость речи всех реплик: от 1× до 2× с шагом 0,05, применяется сразу после отпускания ползунка. */
const speedLabel=v=>`${String(+(+v).toFixed(2)).replace('.',',')}×`;
function voiceSpeedContext(){
  const part=+($('#animPart')?.value||1);
  if(window.speechWorkflow?.editing())return {part,speed:+(S.story?.speechDrafts?.[String(part)]?.speed||1)};
  const aid=S.viewedAnimId;
  return {part,animationId:aid,speed:+(S.story?.voiceSpeeds?.[String(aid)]||1),locked:!!(aid&&S.story?.speechSnapshots?.[String(aid)])};
}
function voiceSpeedControl(){
  return '<label class="field voice-speed"><span>Скорость речи <b data-voice-speed-label>1×</b></span><input type="range" min="1" max="2" step="0.05" value="1" data-voice-speed aria-label="Скорость всех реплик"><span class="voice-speed-scale"><i>1×</i><i>1,5×</i><i>2×</i></span></label>';
}
let voiceSpeedBusy=false;
function syncVoiceSpeed(value){
  const ctx=voiceSpeedContext(),speed=value??ctx.speed;
  document.querySelectorAll('[data-voice-speed]').forEach(input=>{
    input.value=speed;input.disabled=voiceSpeedBusy||!!ctx.locked;
    input.title=ctx.locked?'Ролик собран под готовую озвучку: скорость меняется на этапе озвучки до создания анимации':'';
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
    const body={part:ctx.part,speed};if(ctx.animationId!==undefined)body.animationId=ctx.animationId;
    const result=await api(`/api/stories/${sid}/voice-speed`,{method:'POST',body});
    if(S.story?.id!==sid)return;
    S.story.voiceSpeeds=result.voiceSpeeds||{};
    if(result.draft){S.story.speechDrafts||={};S.story.speechDrafts[String(ctx.part)]=result.draft;window.speechWorkflow?.apply?.(result.draft,result.fingerprint);}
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
  narrator.innerHTML=`<label class="field"><span>Один голос для всех реплик</span><select id="allNarrator">${S.voices.map(v=>`<option value="${esc(v.id)}">${esc(v.name)}</option>`).join('')}</select></label><button type="button" class="btn btn-ghost" id="applyNarrator">Применить ко всем</button>${voiceSpeedControl()}`;
  syncVoiceSpeed();
  $('#applyNarrator').onclick=async()=>{if(ttsRunning)return toast('Остановите озвучку перед сменой голоса','warn');const voice=$('#allNarrator').value;if(!voice)return;S.assign=Object.fromEntries(S.cues.map(c=>[c.key,voice]));try{await saveVoiceAssignments();renderCueList();renderVoiceTable();toast('Голос применён ко всем репликам','ok');}catch(e){toast(e.message,'err');}};
  const box = $('#voiceTable');
  if (!S.cues.length) {
    box.innerHTML = '<div class="empty">Сначала сгенерируйте анимацию — из неё берутся реплики для озвучки.</div>';
    $('#voiceSummary').textContent = '';
    return;
  }
  const tracks = window.speechWorkflow?.editing() ? window.speechWorkflow.tracks() : (S.story?.voiceTracks || []).filter((t) => t.animId === S.viewedAnimId);
  const currentTracks=S.cues.map(c=>tracks.find(t=>t.ok&&t.cueKey===c.key&&t.voiceId===S.assign[c.key]&&plainCue(t.stressed||'')===plainCue(c.text))).filter(Boolean);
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
  box.innerHTML = S.cues.map((c, i) => {
    const vid = S.assign[c.key] || '';
    const normalizeText=text=>plainCue(text).replace(/\b[А-Яа-яЁё]+\b/g,w=>w[0]+w.slice(1).toLowerCase());
    const tr = tracks.find((t) => t.cueKey === c.key && t.voiceId === vid && t.ok && normalizeText(t.stressed||'')===normalizeText(c.text));
    const err = tracks.find((t) => t.cueKey === c.key && !t.ok);
    const state = tr ? '<span class="state ok">готово</span>'
      : err ? `<span class="state err" title="${esc(err.error)}">ошибка</span>`
      : '<span class="state wait">ждёт</span>';
    const url = tr ? `/api/stories/${S.story.id}/voices/audio/${tr.id}` : '';
    return `<div class="vt-row">
      <span class="vt-idx">${c.start.toFixed(1)}–${c.end.toFixed(1)}</span>
      <span class="vt-text">
        <textarea rows="2" data-edit-cue="${esc(c.key)}" aria-label="Текст реплики ${i+1}">${esc(c.text)}</textarea>
      </span>
      <span class="vt-audio">
        ${tr ? `<audio controls preload="none" src="${url}"></audio>` : '<span class="muted tiny">аудио ещё нет</span>'}
      </span>
      <span style="display:flex;align-items:center;gap:8px;justify-content:flex-end">
        <select data-voice-cue="${esc(c.key)}" aria-label="Голос реплики ${i+1}">${S.voices.map(v=>`<option value="${v.id}" ${vid===v.id?'selected':''}>${esc(v.name)}</option>`).join('')}</select>
        <span class="vdot" style="background:${voiceColor(vid)}"></span>${state}
        <button class="btn btn-ghost btn-sm" data-tts-cue="${i}">${tr ? '↻ Заново' : 'Озвучить'}</button>
      </span>
    </div>`;
  }).join('');
  $$('[data-tts-cue]', box).forEach((b) => b.onclick = () => runTts([S.cues[+b.dataset.ttsCue]], true));
  $$('[data-voice-cue]', box).forEach(sel=>sel.onchange=()=>changeCueVoice(sel.dataset.voiceCue,sel.value));
  $$('[data-edit-cue]',box).forEach(input=>input.onchange=()=>saveCueText(input.dataset.editCue,input.value));
  const done = S.cues.filter((c) => tracks.some((t) => t.ok && t.cueKey === c.key && t.voiceId === S.assign[c.key])).length;
  $('#voiceSummary').textContent = `Реплик: ${S.cues.length} · готово: ${done}`;
}

const stripStress = plainCue;

$('#btnAssign').onclick = async () => {
  if (!S.story || !S.cues.length) return toast('Сначала создайте анимацию', 'warn');
  busy($('#btnAssign'), true, 'Распределяю…');
  try {
    const r = await api(`/api/stories/${S.story.id}/voices/assign`, {
      method: 'POST',
      body: { cues: S.cues.map((c) => ({ key: c.key, text: c.text, stressed: c.text })) },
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
  busy($('#btnTts'), true, 'Синтезирую…');
  status('Fish Audio синтезирует реплики…', 'busy');
  const payload = {
    animationId: anim?.id,
    part: +($('#animPart')?.value || 1),
    model: window.stageModel?.('tts') || S.settings.fishModel,
    assign: S.assign,
    force,
  };
  let failed = 0, done = 0;
  try {
    await saveVoiceAssignments();
    for (const cue of cues) {
      if (ttsStop || S.story?.id !== sid || S.viewedAnimId !== anim?.id) break;
      status(`Озвучка: ${done + failed + 1}/${cues.length}…`, 'busy');
      const r = await api(`/api/stories/${sid}/voices/tts`, { method: 'POST', body: {...payload, cues: [{key:cue.key,text:plainCue(cue.text)}]} });
      done += r.done.length; failed += r.failed.length;
      const story = await api(`/api/stories/${sid}`);
      if (S.story?.id === sid) { S.story.voiceTracks = story.voiceTracks; renderVoiceTable(); }
    }
    status(`${ttsStop ? 'Остановлено' : 'Озвучка завершена'} · готово ${done} · ошибок ${failed}`, failed ? 'err' : '');
    toast('Готовые реплики сохранены. Повторный запуск пропустит их и продолжит недостающие.', 'ok', 7000);
  } catch (e) {
    status('Ошибка', 'err');
    toast(e.message, 'err', 9000);
  }
  busy($('#btnTts'), false);
  if (S.story?.id === sid && S.viewedAnimId === anim?.id && done) await loadCurrentAnim(anim.id);
  ttsRunning = false; $('#btnCancelTts').hidden = true;
}
$('#btnTts').onclick = () => runTts([...S.cues]);
$('#btnCancelTts').onclick = () => { ttsStop = true; status('Остановка после текущей реплики…', 'busy'); };

/* ============================================================
   ШАГ 5 · Рендер
   Поддерживает и canvas-, и SVG-анимацию: кадр всегда
   приводится к одному offscreen-канвасу 540x960.
   ============================================================ */
let recorder = null, chunks = [], rafRender = 0, audioCtx = null;

// Retired real-time recorder, retained for reference only. The export-client.js
// module owns the export controls; it never falls back to MediaRecorder.
async function legacyBrowserRecording() {
  if (!S.animHtml) return toast('Сначала сгенерируйте анимацию', 'warn');
  if (!window.MediaRecorder || !HTMLCanvasElement.prototype.captureStream) return toast('Этот браузер не поддерживает запись видео. Используйте актуальный Chrome или Safari.', 'err');
  playing = false; cancelAnimationFrame(rafId); $('#btnPlay').textContent = '▶';
  stopPreviewAudio();
  const f = frame();
  const w = f.contentWindow;
  if (w?.STA_TIMELINE_PENDING) return toast('Дождитесь измерения озвучки и подстройки сцен', 'warn');
  if (w?.STA_TIMELINE_ERROR) return toast('Не удалось синхронизировать озвучку. Перезагрузите ролик перед экспортом.', 'err');
  const doc = f.contentDocument;
  if (!doc || !w) return toast('Превью не загрузилось', 'err');
 if (typeof w.STA_RENDER !== 'function') return toast('В ролике нет функции отрисовки кадров STA_RENDER. Перегенерируйте анимацию — иначе видео будет статичным.', 'err');

  const cw = S.settings.canvasWidth || 540;
  const ch = S.settings.canvasHeight || 960;

  // --- определяем источник кадров: canvas или svg
  const srcCanvas = doc.querySelector('canvas');
  const srcSvg = doc.querySelector('svg');
  if (!srcCanvas && !srcSvg) return toast('В анимации нет ни canvas, ни svg', 'err');
  const kind = srcCanvas ? 'canvas' : 'svg';

  // --- offscreen-канвас для записи
  const out = document.createElement('canvas');
  out.width = cw; out.height = ch;
  const octx = out.getContext('2d', { alpha: false });

  // --- прячем элементы управления внутри анимации
  const hidden = [];
  doc.querySelectorAll('input,select,button').forEach((n) => {
    if (n.style.display !== 'none') { hidden.push([n, n.style.display]); n.style.display = 'none'; }
  });

  // --- приводим исходник к полному кадру
  if (kind === 'canvas') {
    srcCanvas.style.cssText += ';width:100%;height:100%;display:block;margin:auto;';
    doc.body.style.cssText += ';margin:0;background:#000;overflow:hidden;';
  } else {
    srcSvg.setAttribute('width', cw);
    srcSvg.setAttribute('height', ch);
    srcSvg.setAttribute('viewBox', `0 0 ${cw} ${ch}`);
    srcSvg.style.cssText = 'position:fixed;inset:0;width:100vw;height:100vh;z-index:10000;background:#000';
  }

  const total = +$('#seek').max || S.settings.partDurationSec || 60;

  // --- один аудиоконтекст на весь экспорт.
 // Создаём его прямо в обработчике клика, до любых await: после ожидания
 // браузер уже не считает это пользовательским жестом и может навсегда
 // оставить контекст suspended. Из-за этого запись замирала на первом кадре.
 let exportCtx = null;
 try { exportCtx = new (window.AudioContext || window.webkitAudioContext)(); } catch (e) { console.warn('AudioContext:', e); }
 audioCtx = exportCtx;
 exportCtx?.resume?.().catch((e) => console.warn('Audio resume:', e));

 let audio = null;
 const tracks = (S.story?.voiceTracks || []).filter((t) => t.ok && t.animId === S.viewedAnimId && S.assign[t.cueKey] === t.voiceId);
 if (exportCtx) {
 const dest = exportCtx.createMediaStreamDestination();
 const master = exportCtx.createGain();
 master.connect(dest);
 audio = { ctx: exportCtx, dest, master, pending: [] };
 for (const t of tracks) {
 const cue = S.cues.find((c) => c.key === t.cueKey);
 if (!cue) continue;
 try {
 const res = await fetch(`/api/stories/${S.story.id}/voices/audio/${t.id}`);
 if (!res.ok) throw new Error(`Не удалось загрузить реплику ${t.cueKey}: HTTP ${res.status}`);
 const buf = await exportCtx.decodeAudioData(await res.arrayBuffer());
 const srcNode = exportCtx.createBufferSource();
 srcNode.buffer = buf;
 // Речь всегда звучит с исходной скоростью; таймлайн подстроен под аудио.
 srcNode.playbackRate.value =1;
 const gain = exportCtx.createGain(); gain.gain.value = effectiveCueVolume(cue.key);
 srcNode.connect(gain); gain.connect(master);
 audio.pending.push({ node: srcNode, start: cue.start });
 } catch (e) {
 console.warn('Не удалось подмешать озвучку:', e);
 try { await exportCtx.close(); } catch {}
 audioCtx = null;
 hidden.forEach(([n, d]) => (n.style.display = d));
 return toast('Экспорт остановлен: не удалось загрузить озвучку. ' + e.message, 'err');
 }
 }
 }

 // Stop monitoring before export: one mix, one clock, no doubled preview.
 playing=false;cancelAnimationFrame(rafId);stopPreviewAudio();$('#btnPlay').textContent='▶';
 const sceneAudio = w.STA_AUDIO;
 updateSceneAudio();

 // Музыка и эффекты подключаются к тому же MediaStreamDestination, что и речь.
 if (exportCtx && typeof sceneAudio?.prepareExport === 'function') {
 try {
 await sceneAudio.prepareExport(exportCtx, audio.dest);
 } catch (e) {
 console.warn('Не удалось подключить музыку и эффекты:', e);
 sceneAudio?.finishExport?.();
 try { await exportCtx.close(); } catch {}
 audioCtx = null;
 hidden.forEach(([n, d]) => (n.style.display = d));
 return toast('Экспорт остановлен: не удалось подключить музыку и эффекты. ' + e.message, 'err');
 }
 }

 // --- MediaRecorder
  const exportFps = 60;
  const stream = out.captureStream(exportFps);
 const videoTrack = stream.getVideoTracks()[0];
 // Явно просим кадр после каждой отрисовки. В Chrome это надёжнее
 // автоматического захвата: статичный первый кадр больше не залипает.
 const pushFrame = () => { try { videoTrack?.requestFrame?.(); } catch {} };
 if (audio) audio.dest.stream.getAudioTracks().forEach((tr) => stream.addTrack(tr));

 const mime = [
    'video/mp4;codecs=avc1.42E01E,mp4a.40.2',
    'video/mp4;codecs=avc1.640028,mp4a.40.2',
    'video/mp4',
    'video/webm;codecs=vp8,opus',
    'video/webm',
  ].find((m) => window.MediaRecorder?.isTypeSupported(m)) || '';
 try {
 recorder = new MediaRecorder(stream, mime ? { mimeType: mime, videoBitsPerSecond:8e6 } : undefined);
 } catch (e) {
 sceneAudio?.pause?.();
 sceneAudio?.finishExport?.();
 try { await exportCtx?.close(); } catch {}
 audioCtx = null;
 hidden.forEach(([n, d]) => (n.style.display = d));
 return toast('Браузер не поддерживает запись: ' + e.message, 'err');
 }
 chunks = [];
  recorder.ondataavailable = (e) => e.data.size && chunks.push(e.data);
  recorder.onstop = async () => {
 try { sceneAudio?.pause?.(); sceneAudio?.finishExport?.(); } catch {}
 try { audioCtx?.close(); audioCtx = null; } catch {}
 hidden.forEach(([n, d]) => (n.style.display = d));
    const blob = new Blob(chunks, { type: recorder.mimeType });
    if (!blob.size) { toast('Запись пустая. Видео не сохранено.', 'err'); $('#btnRender').disabled = false; return; }
    $('#renderStatus').textContent = 'Конвертирую запись в MP4 · 60 fps…';
    status('FFmpeg конвертирует видео в MP4…', 'busy');
    let converted;
    try {
      const token = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
      converted = await api(`/api/exports/${token}`, { method: 'POST', body: blob, raw: true });
    } catch (e) {
      $('#btnRender').disabled = false;
      return toast('Не удалось получить MP4: ' + e.message, 'err', 9000);
    }
    const url = converted.url;
    const ext = 'mp4';
    const a = document.createElement('a');
    a.href = url;
    a.download = `${(S.story.title || 'story').replace(/[^\wа-яё]+/gi, '_').slice(0, 40)}.mp4`;
    document.body.append(a); a.click(); a.remove();
    const preview = $('#exportPreview');
    if (preview.dataset.url) URL.revokeObjectURL(preview.dataset.url);
    preview.dataset.url = url; preview.src = url; preview.hidden = false;
    $('#exportDownload').href = url; $('#exportDownload').download = a.download; $('#exportDownload').hidden = false;
    $('#renderStatus').textContent = `Готово · ${converted.fps} fps · MP4 · скачивается`;
    $('#renderBar').style.width = '100%';
    $('#btnStopRender').disabled = true;
    $('#btnRender').disabled = false;
    toast(`Видео готово (${ext.toUpperCase()}, ${(blob.size / 1048576).toFixed(1)} МБ)`, 'ok', 6000);
  };

  w.STA_RENDER?.(0);
  if (kind === 'canvas') octx.drawImage(srcCanvas, 0, 0, cw, ch);
  recorder.onerror = (event) => { toast('Ошибка записи: ' + (event.error?.message || 'браузер прервал экспорт'), 'err'); $('#btnStopRender').click(); };
  recorder.start();
 const lead =0.2;
 const audioStart = exportCtx ? exportCtx.currentTime + lead : null;
 // Звук планируем по аудиочасам, но не ждём его: видеоряд идёт по
 // performance.now. Иначе suspended AudioContext замораживал запись.
 try {
 if (sceneAudio?.prepareExport) sceneAudio.play(0, { startAt: audioStart });
 if (audio) for (const item of audio.pending) item.node.start(audioStart + item.start);
 exportCtx?.resume?.().catch((e) => console.warn('Audio resume during export:', e));
 } catch (e) { console.warn('Audio schedule:', e); }
 $('#btnStopRender').disabled = false;
 $('#btnRender').disabled = true;
  $('#renderStatus').textContent = `Запись ${kind.toUpperCase()} · ${exportFps} fps · ${audio ? 'со звуком' : 'без звука'} — не переключайте вкладку…`;
 status('Идёт запись…', 'busy');

 const start = performance.now() + lead *1000;
 let lastSvg =0, frameErrors =0;
 const loop = () => {
 const t = Math.max(0, (performance.now() - start) /1000);
 if (t >= total) { $('#btnStopRender').click(); return; }
 // SVG растеризуем не чаще30 раз в секунду, иначе запись тормозит
 const needSvg = kind === 'svg' && performance.now() - lastSvg >30;
 try {
 w.STA_RENDER?.(t);
 if (kind === 'canvas') {
 octx.drawImage(srcCanvas,0,0, cw, ch); pushFrame();
 } else if (needSvg) {
 lastSvg = performance.now();
 const markup = new XMLSerializer().serializeToString(srcSvg);
 const img = new Image();
 img.onload = () => { try { octx.drawImage(img,0,0, cw, ch); pushFrame(); } catch {} };
 img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(markup);
 }
 frameErrors =0;
 } catch (e) {
 frameErrors +=1;
 if (frameErrors ===1) console.warn('Export frame:', e);
 if (frameErrors >45) { clearTimeout(rafRender); $('#btnStopRender').click(); toast('Кадры не отрисовываются: '+e.message,'err'); return; }
 }
 $('#renderBar').style.width = `${(t / total *100).toFixed(1)}%`;
 $('#timeLabel').textContent = `${t.toFixed(1)} / ${total.toFixed(1)}`;
 $('#renderStatus').textContent = `Запись · ${t.toFixed(1)} / ${total.toFixed(1)} с`;
  rafRender = setTimeout(loop,1000 /exportFps);
 };
 loop();
};

function stopLegacyBrowserRecording() {
  frame().contentWindow?.STA_AUDIO?.pause?.();
 clearTimeout(rafRender); cancelAnimationFrame(rafRender);
  if (recorder && recorder.state !== 'inactive') recorder.stop();
  else { $('#btnRender').disabled = false; }
  status('Готов', '');
};

/* ============================================================
   Библиотека
   ============================================================ */
function renderLibrary() {
  const grid = $('#libGrid');
  if (!S.stories.length) {
    grid.innerHTML = '<div class="empty">История пока нет.</div>';
    return;
  }
  const filter = $('#libraryFilter').value;
  const query = $('#librarySearch').value.toLocaleLowerCase();
  const stories = S.stories.filter((s) => (s.title || '').toLocaleLowerCase().includes(query) && (filter === 'all' || filter === 'script' && s.hasScript || filter === 'anim' && s.hasAnimation || filter === 'voice' && s.hasVoice || filter === 'unfinished' && !s.hasVoice));
  grid.innerHTML = stories.map((s) => `
    <article class="lib-card" data-id="${s.id}">
      <h4>${esc(s.title || 'Без названия')}</h4>
      <span class="lc-meta">Создано ${fmtDate(s.createdAt)} · обновлено ${fmtDate(s.updatedAt)}</span>
      <div class="lib-stats">
        <span class="lib-stat ${s.hasScript ? 'on' : ''}">сценарий ${s.words ? s.words + ' сл.' : '—'}</span>
        <span class="lib-stat ${s.hasAnimation ? 'on' : ''}">анимация</span>
        <span class="lib-stat">Сценарии: ${(s.scriptParts || []).join(', ') || '—'} · Анимации: ${(s.animationParts || []).join(', ') || '—'} · Озвучка: ${s.hasVoice ? 'есть' : 'нет'}</span>
        <span class="lib-stat">${({ draft: 'идеи', scripted: 'сценарий', voiced: 'озвучка', rendered: 'рендер' })[s.status] || s.status}</span>
      </div>
      <div class="row-btns"><button class="btn btn-primary btn-sm" data-action="continue">Продолжить</button><button class="btn btn-ghost btn-sm" data-action="rename">Переименовать</button><button class="btn btn-ghost btn-sm" data-action="delete">Удалить</button></div>
    </article>`).join('');
  if (!stories.length) grid.innerHTML = '<div class="empty">По этому фильтру историй нет.</div>';
  $$('.lib-card', grid).forEach((c) => c.onclick = async (e) => {
    const action = e.target.closest('[data-action]')?.dataset.action || 'continue';
    const id = +c.dataset.id;
    try {
      if (action === 'rename') {
        const title = prompt('Название истории', S.stories.find((s) => s.id === id).title);
        if (!title?.trim()) return;
        await api(`/api/stories/${id}`, { method: 'POST', body: {title: title.trim()} });
      } else if (action === 'delete') {
        if (!confirm('Удалить историю и все её версии без возможности восстановления?')) return;
        await api(`/api/stories/${id}/delete`, { method: 'POST' });
        if (S.story?.id === id) { S.story = null; loadPreview(''); $('#projectBar').hidden = true; }
      } else { await openStory(id); showTab('content'); showStep(maxStep()); return; }
      await loadStories(); renderLibrary();
    } catch (err) { toast(err.message, 'err'); }
  });
}

/* ============================================================
   Настройки
   ============================================================ */
function fillSettings() {
  const s = S.settings;
  $('#setClodexKey').value = '';
  $('#setFishKey').value = '';
  $('#setClodexKey').placeholder = s.clodexKeySet ? 'ключ сохранён на сервере' : 'не задан';
  $('#setFishKey').placeholder = s.fishKeySet ? 'ключ сохранён на сервере' : 'не задан';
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
}

function updateRatioHint() {
  const w = +$('#setCW').value, h = +$('#setCH').value;
  $('#ratioHint').textContent = `Соотношение ${(w / h).toFixed(3)} · 9:16 = ${(9 / 16).toFixed(3)} ${Math.abs(w / h - 9 / 16) < 0.01 ? '✓' : '— измените'}`;
}
$('#setCW').oninput = $('#setCH').oninput = updateRatioHint;

$('#btnSaveSettings').onclick = async () => {
  busy($('#btnSaveSettings'), true, 'Сохраняю…');
  try {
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
      ...collectPrompts(),
    };
    if ($('#setClodexKey').value.trim()) body.clodexApiKey = $('#setClodexKey').value.trim();
    if ($('#setFishKey').value.trim()) body.fishApiKey = $('#setFishKey').value.trim();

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
  if(!confirm('Очистить все журналы сервера и экспорта?'))return;
  try{await api('/api/logs/clear',{method:'POST',body:{}});toast('Журналы очищены','ok');}
  catch(error){toast(error.message,'err');}
};

async function saveVoices() {
  const rows = $$('#voiceList .voice-edit');
  const ids = new Set(S.voices.map(v => v.id));
  for (const r of rows.filter(row => row.dataset.draft === 'true')) {
    const input = $('[data-f=id]', r), id = input.value.trim();
    if (!/^[A-Za-z0-9_-]+$/.test(id)) { input.focus(); throw Error('Введите корректный Fish Audio Voice ID: латинские буквы, цифры, дефис или подчёркивание'); }
    if (ids.has(id)) { input.focus(); throw Error('Голос с таким ID уже добавлен'); }
    ids.add(id);
  }
  for (const r of rows) {
    const isDraft = r.dataset.draft === 'true';
    const id = isDraft ? $('[data-f=id]', r).value.trim() : r.dataset.id;
    if (!id) continue;
    await api(isDraft ? '/api/voices' : `/api/voices/${encodeURIComponent(id)}`, { method: 'POST', body: {
      ...(isDraft ? { id } : {}),
      name: $('[data-f=name]', r).value,
      gender: $('[data-f=gender]', r).value,
      role: $('[data-f=role]', r).value,
    }});
    if (isDraft) { r.dataset.id = id; delete r.dataset.draft; $('[data-f=id]', r).readOnly = true; S.voices.push({ id, name: $('[data-f=name]', r).value, gender: $('[data-f=gender]', r).value, role: $('[data-f=role]', r).value }); }
  }
}

function renderVoiceEditor() {
  const box = $('#voiceList');
  box.innerHTML = S.voices.map((v) => `
    <div class="voice-edit" data-id="${v.id}">
      <input data-f="id" value="${esc(v.id)}" readonly title="${esc(v.id)}" aria-label="Fish Audio Voice ID">
      <input data-f="name" value="${esc(v.name)}" placeholder="Название">
      <input data-f="gender" value="${esc(v.gender)}" placeholder="пол">
      <input data-f="role" value="${esc(v.role)}" placeholder="роль">
      <button class="icon-btn" data-del="${v.id}" title="Удалить">🗑</button>
    </div>`).join('');
  $$('#voiceList [data-del]').forEach((b) => b.onclick = async () => {
    await api(`/api/voices/${b.dataset.del}`, { method: 'DELETE' });
    await loadVoices();
  });
}
$('#btnAddVoice').onclick = () => {
  const row = document.createElement('div');
  row.className = 'voice-edit'; row.dataset.draft = 'true';
  row.innerHTML = '<input data-f="id" placeholder="Fish Audio Voice ID" aria-label="Fish Audio Voice ID" autocomplete="off"><input data-f="name" placeholder="Название"><input data-f="gender" placeholder="пол"><input data-f="role" placeholder="роль"><button type="button" class="icon-btn" title="Удалить">🗑</button>';
  row.querySelector('button').onclick = () => row.remove();
  $('#voiceList').append(row); S.settingsDirty = true;
  $('#settingsStatus').textContent = 'Введите ID голоса Fish Audio и сохраните настройки';
  $('[data-f=id]', row).focus();
};

$('#btnTestKeys').onclick = async () => {
  busy($('#btnTestKeys'), true, 'Проверяю…');
  $('#keysStatus').textContent = 'Проверяю ключи…';
  try {
    const r = await api('/api/settings/test', { method: 'POST' });
    $('#keysStatus').textContent = `CLODEX: ${r.clodex}\nFISH: ${r.fish}`;
    toast(r.clodex.startsWith('ok') && r.fish.startsWith('ok') ? 'Все ключи рабочие' : 'Есть проблемы с ключами', r.fish.startsWith('ok') ? 'ok' : 'warn', 7000);
  } catch (e) { $('#keysStatus').textContent = e.message; }
  busy($('#btnTestKeys'), false);
};

$('#btnResetSettings').onclick = async () => {
  if (!confirm('Сбросить все настройки и промпты к значениям по умолчанию?')) return;
  await api('/api/settings/reset', { method: 'POST' });
  await loadSettings();
  toast('Настройки сброшены', 'ok');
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
$('#promptGroups').addEventListener('click', (event) => {
  const button = event.target.closest('[data-reset]');
  if (!button) return;
  const area = button.closest('.prompt-item').querySelector('textarea');
  const prompt = S.promptCatalog.prompts.find((p) => p.key === area.dataset.promptKey);
  if (!prompt || !confirm('Заменить текст этого промпта исходным? Изменение вступит в силу после сохранения настроек.')) return;
  area.value = prompt.default;
  updatePromptBadges();
  S.settingsDirty = true; $('#settingsStatus').textContent = 'Исходный промпт восстановлен. Сохраните настройки.';
});
$('#btnProjects').onclick = () => showTab('library');
$('#topSettings').onclick = () => showTab('settings');
$('#projectSwitch').onchange = async e => { try { await openStory(+e.target.value); showTab('content'); } catch(error) { toast(error.message,'err'); } };
function fillModelSelects(preserve = false) {
  window.dispatchEvent(new CustomEvent('studio-models'));
  for (const [id, key] of [['setChatModel','chatModel'], ['setAnimModel','animModel']]) {
    const select = $('#' + id);
    const value = preserve && select.value ? select.value : S.settings[key];
    const models = [...new Set([value, 'claude-sonnet-5-5', 'claude-opus-5-5', S.settings.chatModel, S.settings.animModel, ...S.models].filter(Boolean))];
    select.innerHTML = models.map((m) => `<option value="${esc(m)}">${esc(m)}</option>`).join('');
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
    $('#modelsStatus').textContent = e.message + ' Текущие модели доступны в списках.';
  } finally { busy($('#btnRefreshModels'), false); }
}
$('#btnRefreshModels').onclick = loadModels;
$('#styleEditor').append($('#styleNotes').closest('label'), $('#btnGenStyle'), $('#styleText').closest('label'));
$('#partSelector').append($('#animPart').closest('label'));
$('#animPart').value = ['1','2','3'].includes(localStorage.getItem('storyPart')) ? localStorage.getItem('storyPart') : '1';
$('#cuesEditor').append($('#cuesCard'));
$('#btnToAnimation').onclick = () => showStep(4);
$('#btnBackToScript').onclick = () => {
  showStep(2);
  const part = $('#animPart').value;
  $(`#partsWrap .part[data-part="${part}"]`)?.scrollIntoView({behavior: 'smooth', block: 'start'});
};
$('#librarySearch').oninput = $('#libraryFilter').onchange = renderLibrary;

function updatePartContext() {
  if (!S.story) return;
  const part = +$('#animPart').value;
  const final = (S.story.revisions[String(part)] || []).find((r) => r.isFinal);
  const anim = (S.story.animations || []).find((a) => a.id === S.viewedAnimId);
  $('#partContext').textContent = `Часть ${part} · Сценарий: ${final ? 'финальная v' + final.version + ', ' + final.wordCount + ' слов' : 'финальная версия не выбрана'} · Анимация: ${anim ? 'v' + anim.version + (anim.isFinal ? ' — финальная' : ' — просмотр черновика') : 'нет'} · Стиль: ${anim?.brief ? anim.brief.slice(0, 100) : 'не указан в версии'}`;
}

let activeJob = null, jobPollBusy = false;
const seenJobs = new Set();
let previewSceneCount = 0;
async function loadJobPreview(force = false) {
  if (!activeJob?.id || !activeJob.sceneResults || !Object.keys(activeJob.sceneResults).length) return;
  const count = Object.keys(activeJob.sceneResults).length;
  if (!force && count <= previewSceneCount) return;
  try {
    const html = await apiText(`/api/stories/${S.story.id}/anim/jobs/${activeJob.id}/preview`);
    loadPreview(html);
    previewSceneCount = count;
    $('#previewJobStatus').textContent = `Предпросмотр: готово сцен ${count} из ${activeJob.plan?.scenes?.length || '?'}`;
  } catch (e) { $('#previewJobStatus').textContent = `Предпросмотр пока недоступен: ${e.message}`; }
}
async function refreshJob() {
  if (!S.story || jobPollBusy) return;
  const sid = S.story.id, part = +$('#animPart').value;
  jobPollBusy = true;
  try {
    const jobs = await api(`/api/stories/${sid}/anim/jobs`);
    if (S.story?.id !== sid || +$('#animPart').value !== part) return;
    activeJob = jobs.filter((j) => j.part === part).slice(-1)[0] || null;
    $('#animProgress').hidden = !activeJob;
    const running = activeJob && ['queued', 'running'].includes(activeJob.status);
    if (!S.operations.size && activeJob) {
      status(running ? `Генерируется анимация · Часть ${part}…` : activeJob.status === 'error' ? 'Ошибка генерации анимации' : activeJob.status === 'done' ? 'Анимация готова' : 'Генерация отменена', running ? 'busy' : activeJob.status === 'error' ? 'err' : '');
    }
    busy($('#btnGenAnim'), !!running, 'Генерируется…');
    $('#btnCancelJob').hidden = !running;
    $('#btnRetryJob').hidden = !activeJob || !['error', 'cancelled'].includes(activeJob.status);
    $('#btnPreviewJob').hidden = !activeJob || !activeJob.sceneResults || !Object.keys(activeJob.sceneResults).length;
    if (!activeJob) return;
    await loadJobPreview();
    $('#btnRetryJob').textContent = activeJob.pipeline === 'scenes-v1' ? 'Продолжить с места ошибки' : 'Создать заново';
    $('#animProgressTitle').textContent = `Часть ${part} · ${{queued:'В очереди',running:'Генерация',done:'Готово',error:'Ошибка',cancelled:'Отменено'}[activeJob.status]}`;
    $('#animProgressText').textContent = activeJob.message;
    $('#animPromptText').value = [activeJob.systemPrompt && 'SYSTEM:\n' + activeJob.systemPrompt,
      activeJob.planningPrompt && 'ПЛАНИРОВАНИЕ:\n' + activeJob.planningPrompt,
      activeJob.prompt && 'HTML-ГЕНЕРАЦИЯ:\n' + activeJob.prompt,
      activeJob.reviewPrompt && 'КОД-РЕВЬЮ:\n' + activeJob.reviewPrompt,
      activeJob.repairPrompt && 'ИСПРАВЛЕНИЕ:\n' + activeJob.repairPrompt].filter(Boolean).join('\n\n');
    $('#motionStoryboard').textContent = activeJob.storyboard || 'План пока не получен.';
    $('#motionReview').textContent = activeJob.review ? JSON.stringify(activeJob.review, null, 2) : 'Код-ревью пока не выполнено. Просмотр движения и прослушивание не подтверждены.';
    const end = running ? Date.now() : Date.parse(activeJob.updatedAt || activeJob.startedAt);
    const sec = Math.max(0, Math.floor((end - Date.parse(activeJob.startedAt)) / 1000));
    if (running && sec > 7200) {
      $('#animProgressText').textContent = 'Motion-конвейер выполняется больше 120 минут. Можно отменить задачу.';
      $('#btnCancelJob').hidden = false;
    }
    $('#animProgressTime').textContent = `${Math.floor(sec/60)}:${String(sec%60).padStart(2,'0')}`;
    const progress = activeJob.progress;
    const percent = activeJob.status === 'done' ? 100 : progress?.total ? Math.floor(100 * progress.completed / progress.total) : 0;
    $('#animProgressBar').classList.remove('indeterminate');
    $('#animProgressBar').style.width = `${percent}%`;
    $('#animProgressTitle').textContent += progress?.total ? ` · ${progress.completed}/${progress.total} шагов · ${percent}%` : ' · составление плана';
    $('#animStepList').innerHTML = (activeJob.steps || []).map((step) => `<li class="step-${esc(step.status)}"><span>${({done:'✓',running:'▶',error:'✕',pending:'○'})[step.status] || '○'}</span> ${esc(step.title)}${step.message ? `<div class="muted tiny">${esc(step.message)}</div>` : ''}</li>`).join('');
    const transcript = JSON.stringify(activeJob.dialogue || []);
    if ($('#animDialogue').dataset.transcript !== transcript) {
      $('#animDialogue').dataset.transcript = transcript;
      $('#animDialogue').innerHTML = (activeJob.dialogue || []).map((turn, i) => `<details><summary>${Math.floor(i/2)+1} · ${turn.role === 'user' ? 'Задание модели' : 'Ответ модели'}</summary><pre class="prompt-box">${esc(turn.content)}</pre></details>`).join('');
    }
    if (activeJob.status === 'done' && !seenJobs.has(activeJob.id)) {
      seenJobs.add(activeJob.id);
      completionSound();
      S.story = await api(`/api/stories/${sid}`);
      renderAnimSide(); await loadCurrentAnim(activeJob.result.id);
    }
  } catch (e) {
    $('#animProgressText').textContent = `Не удалось проверить статус: ${e.message}. Проверка повторится автоматически.`;
  } finally { jobPollBusy = false; }
}
$('#btnPreviewJob').onclick = () => loadJobPreview(true);
setInterval(refreshJob, 2500);
$('#btnCancelJob').onclick = async () => {
  if (!activeJob || !confirm('Отменить сохранение результата? Запрос у провайдера может продолжаться и оплачиваться.')) return;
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
$('.tab[data-tab="settings"]').addEventListener('input', (event) => {
  if (event.target.id === 'promptFilter') return;
  S.settingsDirty = true; $('#settingsStatus').textContent = 'Есть несохранённые изменения';
});
$('#btnDiscardSettings').onclick = () => {
  if (S.settingsDirty && !confirm('Отменить несохранённые изменения настроек и промптов?')) return;
  S.settingsDirty = false; fillSettings(); renderVoiceEditor(); $('#settingsStatus').textContent = 'Изменения отменены';
};
window.addEventListener('beforeunload', (e) => { if (S.settingsDirty || $$('#partsWrap textarea').some((t) => t.value !== t.dataset.savedValue)) { e.preventDefault(); e.returnValue = ''; } });

$('#btnNewStory').onclick = async () => {
  const r = await api('/api/stories', { method: 'POST', body: { title: 'Новая история' } });
  await openStory(r.id);
  showTab('content');
  showStep(2);
  $('#projTitle').textContent = 'Новая история';
  toast('Проект создан', 'ok');
};

$('#btnReloadStories').onclick = () => loadStories();

$$('.nav-item').forEach((b) => b.onclick = () => showTab(b.dataset.tab));
  $$('.step').forEach((b) => b.onclick = () => { if (!S.story) return showTab('library'); showTab('content'); showStep(+b.dataset.step); });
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
    await reloadAll();
    fillModelSelects();
    loadModels();
    const saved = +localStorage.getItem('storyId');
    if (S.stories.some((s) => s.id === saved)) {
      S.step = Math.max(1, Math.min(9, +localStorage.getItem('storyStep') || 1));
      await openStory(saved);
    }
    await loadCurrentAnim();
    showTab('library');
    status('Готов');
  } catch (e) {
    status('Ошибка', 'err');
    toast('Не удалось загрузить данные: ' + e.message, 'err', 9000);
  }
})();
