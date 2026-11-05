'use strict';
// Шаг «Аудио»: звуковые эффекты v2 (лист эффектов → реальные звуки Freesound / встроенного синтеза)
// и фоновая музыка из Suno. Эффекты и музыка — отдельные каналы; время эффектов — по итоговому таймлайну после озвучки.
(() => {
  const step = document.createElement('button');
  step.type = 'button'; step.className = 'step'; step.dataset.step = '9'; step.innerHTML = '<i>♫</i>Аудио';
  step.onclick = () => { if (!S.story) return showTab('library'); showTab('content'); showStep(9); };
  $('.step[data-step="8"]').before(step);

  const KINDS = {oneshot: 'Событие', ambience: 'Фон', transition: 'Переход'};
  const ENGINES = {freesound: 'Freesound', procedural: 'Синтез'};
  const MAX_LENGTH = {oneshot: 15, transition: 8, ambience: 600};
  const panel = document.createElement('div');
  panel.className = 'panel'; panel.dataset.panel = 'audio';
  panel.innerHTML = `<div class="panel-head"><h2>Музыка и эффекты</h2><p>Эффекты — реалистичные звуки на таймлайне ролика. Лист эффектов составляет ИИ (или внешняя нейросеть через «Экспорт» и «Импорт»), а звук находит Freesound среди настоящих записей или, без ключа, создаёт встроенный синтез. Музыку создайте в Suno по готовому промпту и загрузите MP3. Музыка и эффекты остаются отдельными каналами.</p></div>
  <div class="audio-workspace"><div class="audio-preview"><div id="audioPlayerSlot"></div></div><div class="audio-controls">
    <section class="studio-guide sfx-section">
      <h3>1. Звуковые эффекты</h3>
      <div class="sfx-options">
        <label class="field sfx-model"><span>ИИ эффектов</span><select id="audioAiModel"></select></label>
        <label class="field"><span>Насыщенность</span><select id="effectsLevel" title="Сколько звуков ставить: только главное, среда и действия или подробный foley"><option value="low">Низкая</option><option value="medium" selected>Средняя</option><option value="high">Высокая</option></select></label>
        <label class="field"><span>Источник звука</span><select id="sfxEngine" title="Freesound находит реальную запись, встроенный синтез работает без сети"><option value="auto">Авто</option><option value="freesound">Freesound</option><option value="procedural">Встроенный синтез</option></select></label>
      </div>
      <label class="field"><span>Пожелания к эффектам</span><textarea id="audioAiDirection" rows="2" placeholder="Например: тихий дождь за окном всю первую сцену, скрип двери на словах «дверь открылась», без ударов под речь."></textarea></label>
      <div class="row-btns sfx-actions">
        <button class="btn btn-primary" id="audioVariants" type="button">ИИ: подобрать эффекты</button>
        <button class="btn btn-ghost btn-sm" id="sfxExport" type="button" title="Скачать Markdown-задание для ChatGPT, Claude, Gemini и других нейросетей">Экспорт</button>
        <button class="btn btn-ghost btn-sm" id="sfxImport" type="button" title="Вставить ответ внешней нейросети — звуки создаст встроенный движок">Импорт</button>
        <button class="btn btn-ghost btn-sm" id="sfxRefresh" type="button" title="Создать недостающие звуки и повторить заменённые">Обновить звуки</button>
      </div>
      <p id="sfxEngineHint" class="muted tiny"></p>
      <p id="sfxStatus" class="muted tiny" role="status"></p>
      <div id="audioEffectsList"></div>
      <div id="sfxCredits" hidden></div>
    </section>
    <section class="studio-guide suno-section">
      <h3>2. Фоновая музыка из Suno</h3>
      <label class="field"><span>ИИ для Suno</span><select id="sunoModel"></select></label>
      <label class="field"><span>Пожелания к музыке</span><textarea id="sunoDirection" rows="2" placeholder="Например: немного юмора и загадки, спокойный темп, без хоррора"></textarea></label>
      <button id="sunoGenerate" class="btn btn-primary" type="button">Создать промпт музыки по сюжету</button>
      <label class="field"><span>Промпт музыки</span><textarea id="sunoPrompt" rows="5" maxlength="1000" placeholder="Здесь появится промпт для Suno. Его можно отредактировать."></textarea></label>
      <div class="row-btns">
        <button class="btn btn-ghost btn-sm" type="button" data-copy="#sunoPrompt">Скопировать промпт</button>
        <a class="btn btn-ghost btn-sm" href="https://suno.com/create" target="_blank" rel="noopener noreferrer">Открыть Suno</a>
        <label class="btn btn-primary btn-sm">Загрузить MP3<input id="sunoUpload" type="file" accept=".mp3,audio/mpeg" hidden></label>
      </div>
      <p id="sunoStatus" role="status"></p>
      <div id="audioVariantList"></div>
      <button class="btn btn-ghost btn-sm" id="audioSilence" type="button">Без музыки</button>
    </section>
    <button class="btn btn-primary" id="audioSave" type="button" hidden>Сохранить аудио для этой части</button>
    <p id="audioEditorStatus" role="status"></p>
  </div></div>`;
  $('[data-panel="subtitles"]').after(panel);
  const list = $('#audioEffectsList');

  function fillAudioModels() { const select = $('#audioAiModel'), saved = select.value || localStorage.getItem('audio-ai-model') || S.settings.animModel; select.innerHTML = [...new Set([saved, ...S.models, S.settings.animModel, S.settings.chatModel].filter(Boolean))].map(m => modelOption(m, S.settings.animModel)).join(''); select.value = saved; select.onchange = () => localStorage.setItem('audio-ai-model', select.value); }
  function fillSunoModels() { const select = $('#sunoModel'), saved = select.value || localStorage.getItem('suno-prompt-model') || S.settings.chatModel; select.innerHTML = [...new Set([saved, ...S.models, S.settings.chatModel].filter(Boolean))].map(m => modelOption(m, S.settings.chatModel)).join(''); select.value = saved; select.onchange = () => localStorage.setItem('suno-prompt-model', select.value); }
  window.addEventListener('studio-models', () => { fillAudioModels(); fillSunoModels(); engineHint(); }); fillAudioModels(); fillSunoModels();

  // ---------- состояние ----------
  const blank = () => ({variants: [], selected: null, effects: [], effectsEngine: 'sfx-v2', sfxEngine: 'auto', stems: {}});
  let config = blank(), key = '', dirty = false, pending = null, renderTimer = 0, renderSeq = 0, busy = false;
  const open = new Set(), retried = new Set();
  window.audioProject = () => config;
  const isLegacy = e => !!(e && (e.layers || e.type));
  const round = (v, n = 3) => Math.round(v * 10 ** n) / 10 ** n;
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const newId = () => (crypto.randomUUID?.() || Math.random().toString(16).slice(2) + Date.now().toString(16)).replace(/-/g, '').slice(0, 12);
  const genKey = e => JSON.stringify([e.prompt || '', e.search || '', e.kind || 'oneshot', e.variant || 0, e.name || '']);
  const total = () => +$('#seek').max || 0;
  const part = () => $('#animPart').value;
  const clock = t => { const v = Math.max(0, +t || 0); return `${Math.floor(v / 60)}:${(v % 60).toFixed(1).padStart(4, '0')}`; };
  // Реплики можно отдавать серверу для привязки эффектов, только когда таймлайн уже подогнан под озвучку.
  const settled = () => !!frame().contentWindow?.STA_TIMELINE_FINAL && !frame().contentWindow?.STA_TIMELINE_PENDING;
  const base = () => ({animationId: S.viewedAnimId, duration: total(), cues: settled() ? S.cues : [], timeMap: frame().contentWindow?.STA_TIME_MAP || []});
  const needsRender = e => !isLegacy(e) && !!(e.prompt || e.search) && (e.stale || !e.source) && e.failed !== genKey(e);
  const sfxStatus = text => { $('#sfxStatus').textContent = text; };
  const warn = w => w?.length ? ` Предупреждения: ${w.slice(0, 3).join('; ')}${w.length > 3 ? ` и ещё ${w.length - 3}` : ''}.` : '';

  function load() {
    const current = `${S.story?.id}:${part()}`;
    if (current === key) return;
    if (pending) flush();
    audioSaved?.('');
    frame().contentWindow?.STA_AUDIO?.pause?.();
    stopAudition(); clearTimeout(renderTimer); renderSeq++;
    key = current;
    config = Object.assign(blank(), structuredClone(S.story?.audioProjects?.[part()] || {}));
    if (!Array.isArray(config.effects)) config.effects = [];
    for (const e of config.effects) if (!isLegacy(e) && !/^[A-Za-z0-9_-]{1,40}$/.test(String(e.id ?? ''))) e.id = newId();
    $('#sfxEngine').value = ENGINES[config.sfxEngine] ? config.sfxEngine : 'auto';
    if (config.effectsLevel) $('#effectsLevel').value = config.effectsLevel;
    $('#sunoPrompt').value = config.suno?.style || config.musicPrompt || '';
    sfxStatus(''); $('#sunoStatus').textContent = '';
    dirty = false; open.clear();
    render();
    scheduleRender(2500);
  }
  function preloadSelected() { frame().contentWindow?.STA_AUDIO?.preload?.().catch(e => console.warn('Audio preload:', e)); }

  // Автосохранение: каждое изменение сохраняется само через мгновение.
  function changed(structural = false) {
    dirty = true;
    if (!config.effects.some(isLegacy)) { config.effectsEngine = 'sfx-v2'; config.stems = {}; }
    if (structural) render(); else { renderCredits(); preloadSelected(); }
    if (!S.story) return;
    clearTimeout(pending?.timer);
    pending = {sid: S.story.id, part: part(), timer: setTimeout(() => flush(), 700)};
    audioSaved('saving');
  }
  async function flush() {
    if (!pending) return;
    const {sid, part: p} = pending; clearTimeout(pending.timer); pending = null;
    try { await save(sid, p); if (key === `${sid}:${p}` && !pending) audioSaved('saved'); }
    catch (e) { if (key === `${sid}:${p}`) audioSaved('error', e.message); }
  }
  window.addEventListener('pagehide', () => { if (!pending) return; const {sid, part: p} = pending; pending = null;
    fetch(`/api/stories/${sid}/audio-project/${p}`, {method: 'POST', keepalive: true, headers: {'Content-Type': 'application/json'}, body: JSON.stringify({project: config})}).catch(() => {}); });
  async function save(sid = S.story?.id, p = part()) {
    if (!sid) return;
    if (pending && pending.sid === sid && pending.part === p) { clearTimeout(pending.timer); pending = null; }
    const snapshot = structuredClone(config);
    for (const e of snapshot.effects || []) delete e.failed;
    await api(`/api/stories/${sid}/audio-project/${p}`, {method: 'POST', body: {project: snapshot}});
    if (S.story?.id === sid) { S.story.audioProjects ||= {}; S.story.audioProjects[p] = snapshot; }
    if (key === `${sid}:${p}`) dirty = false;
  }

  // ---------- отрисовка ----------
  function render() {
    $('#audioVariantList').innerHTML = config.variants.map((v, i) => `<div class="row-btns"><b>${config.selected === v.id ? '✓ ' : ''}Вариант ${i + 1} · ${esc(v.name || v.mood)}</b>${v.audioUrl ? `<audio controls preload="none" data-stem-volume="music" src="${esc(v.previewUrl || v.audioUrl)}"></audio>` : `<button class="btn btn-ghost btn-sm" data-listen="${esc(v.id)}">Слушать</button>`}<button class="btn btn-primary btn-sm" data-select="${esc(v.id)}">Выбрать</button></div>`).join('') + (config.variants.some(v => v.audioUrl) ? '<p class="muted tiny">Мини-плеер — прослушать трек отдельно. В ролике звучит трек с ✓; громкость — в микшере шага «Видео».</p>' : '') || '<p class="muted tiny">Музыка не добавлена.</p>';
    $$('[data-select]', panel).forEach(b => b.onclick = () => { config.selected = b.dataset.select; changed(true); });
    $$('[data-listen]', panel).forEach(b => b.onclick = async () => { const saved = config.selected; config.selected = b.dataset.listen; await frame().contentWindow?.STA_AUDIO?.play?.(+$('#seek').value); config.selected = saved; $('#audioEditorStatus').textContent = 'Прослушивание варианта. Для добавления в ролик нажмите «Выбрать».'; });
    $$('[data-stem-volume]', panel).forEach(a => { a.volume = +(a.dataset.stemVolume === 'music' ? $('#musicVolume').value : $('#effectsVolume').value); a.onplay = () => { $$('audio[data-stem-volume]').forEach(o => { if (o !== a) o.pause(); }); if (playing) $('#btnPlay').click(); }; });
    renderEffects(); engineHint(); preloadSelected();
  }
  function badge(e) {
    if (isLegacy(e)) return '<span class="sfx-badge">старый синтез</span>';
    const s = e.source;
    if (!s) return `<span class="sfx-badge is-warn">${e.failed === genKey(e) ? '⚠ нет звука' : e.prompt || e.search ? '⏳ создаётся' : 'опишите звук'}</span>`;
    const title = [s.title, s.author && `автор: ${s.author}`, s.license, s.error && `⚠ ${s.error}`].filter(Boolean).join(' · ');
    const label = (ENGINES[s.engine] || s.engine) + (s.engine === 'freesound' && s.license ? ` · ${s.license}` : '') + (s.fallback ? ' · замена' : '') + (e.stale ? ' · ⏳' : '');
    return `<span class="sfx-badge${s.fallback ? ' is-warn' : ''}" title="${esc(title)}">${esc(label)}</span>`;
  }
  function sourceInfo(e) {
    const s = e.source;
    if (!s) return '<p class="muted tiny sfx-source"></p>';
    const bits = [s.engine === 'freesound' ? `Запись «${esc(s.title || '')}»${s.author ? `, автор ${esc(s.author)}` : ''} · ${esc(s.license || '')}${s.link ? ` · <a href="${esc(s.link)}" target="_blank" rel="noopener noreferrer">страница звука</a>` : ''}`
      : `Встроенный синтез: ${esc(s.title || 'звук события')}`];
    if (s.error) bits.push(`⚠ ${esc(s.error)}`);
    return `<p class="muted tiny sfx-source">${bits.join('<br>')}</p>`;
  }
  function card(e) {
    const id = esc(e.id ?? '');
    if (isLegacy(e)) return `<article class="effect-card sfx-card" data-id="${id}"><div class="sfx-head"><button type="button" class="sfx-time" data-act="seek">${clock(e.time)}</button><b class="sfx-title">${esc(String(e.name || 'Звук события').slice(0, 80))}</b>${badge(e)}<div class="effect-actions"><button type="button" class="icon-btn" data-act="remove" aria-label="Удалить эффект">×</button></div></div></article>`;
    const num = (f, label, stepValue, min, max) => `<label class="sfx-field"><span>${label}</span><input type="number" data-f="${f}" step="${stepValue}" min="${min}"${max != null ? ` max="${max}"` : ''} value="${esc(e[f] ?? '')}"></label>`;
    return `<article class="effect-card sfx-card" data-id="${id}">
      <div class="sfx-head"><button type="button" class="sfx-time" data-act="seek" title="Перейти к этому моменту">${clock(e.time)}</button><input class="sfx-title" data-f="name" maxlength="80" value="${esc(e.name || '')}" aria-label="Название эффекта">${badge(e)}
        <div class="effect-actions"><button type="button" class="icon-btn" data-act="play" aria-label="Прослушать звук" title="Прослушать только этот звук">▶</button><button type="button" class="icon-btn" data-act="variant" aria-label="Другой вариант звука" title="Другой вариант звука"><svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9"/><path d="M13.6 2.2v3.3h-3.3"/></svg></button><button type="button" class="icon-btn" data-act="remove" aria-label="Удалить эффект">×</button></div></div>
      <div class="sfx-row">${num('time', 'Начало, с', .1, 0)}${num('duration', 'Длительность, с', .1, .1, MAX_LENGTH[e.kind] || 15)}
        <label class="sfx-field"><span>Тип</span><select data-f="kind">${Object.entries(KINDS).map(([k, v]) => `<option value="${k}"${(e.kind || 'oneshot') === k ? ' selected' : ''}>${v}</option>`).join('')}</select></label>
        <label class="sfx-field sfx-volume"><span>Громкость <output>${Math.round((e.volume ?? .5) * 100)}%</output></span><input type="range" data-f="volume" min="0" max="1" step="0.01" value="${e.volume ?? .5}"></label></div>
      <details data-details${open.has(e.id) ? ' open' : ''}><summary>Описание звука${e.reason ? ` · ${esc(e.reason)}` : ''}</summary>
        <label class="field"><span>Prompt — английское описание для генератора</span><textarea data-f="prompt" rows="2" maxlength="450" placeholder="heavy wooden door slowly creaking open, small room">${esc(e.prompt || '')}</textarea></label>
        <label class="field"><span>Поиск Freesound — 2–4 английских слова</span><input data-f="search" maxlength="100" value="${esc(e.search || '')}" placeholder="door creak"></label>
        <div class="sfx-row">${num('fadeIn', 'Вход, с', .1, 0, 10)}${num('fadeOut', 'Выход, с', .1, 0, 10)}<label class="sfx-field"><span>Панорама</span><input type="range" data-f="pan" min="-1" max="1" step="0.1" value="${e.pan ?? 0}"></label></div>
        ${sourceInfo(e)}</details>
    </article>`;
  }
  function renderEffects() {
    config.effects.sort((a, b) => (+a.time || 0) - (+b.time || 0));
    const legacy = config.effects.some(isLegacy);
    list.innerHTML = !config.effects.length ? '<p class="muted tiny">Эффектов пока нет: нажмите «ИИ: подобрать эффекты» или импортируйте ответ внешней нейросети.</p>'
      : (legacy ? '<p class="sfx-note">Это эффекты старого синтеза. Нажмите «ИИ: подобрать эффекты», чтобы заменить их реалистичными звуками.</p>' : '') + config.effects.map(card).join('');
    renderCredits();
  }
  function refreshCard(e) {
    const node = list.querySelector(`[data-id="${CSS.escape(String(e.id))}"]`);
    if (!node) return;
    node.querySelector('.sfx-badge')?.replaceWith(document.createRange().createContextualFragment(badge(e)));
    node.querySelector('.sfx-source')?.replaceWith(document.createRange().createContextualFragment(sourceInfo(e)));
  }
  function engineHint() {
    const fs = (S.settings || {}).freesoundKeySet, pref = $('#sfxEngine').value;
    $('#sfxEngineHint').textContent = pref === 'freesound' && !fs ? '⚠ Ключ Freesound не задан — звуки создаст встроенный синтез. Добавьте ключ во вкладке «Настройки».'
      : pref === 'procedural' ? 'Встроенный синтез: без сети и ключей, но звучит проще настоящих записей.'
      : pref === 'freesound' ? 'Freesound находит реальные записи с лицензией CC0 или CC BY (для CC BY укажите автора в описании видео).'
      : fs ? 'Авто: реальные записи Freesound (CC0 / CC BY); если запись не нашлась — встроенный синтез.'
      : 'Ключ Freesound не задан — звуки создаёт встроенный синтез. Для реалистичных записей добавьте бесплатный ключ Freesound во вкладке «Настройки».';
  }
  function credits() {
    const seen = new Set(), out = [];
    for (const e of config.effects) { const s = e.source; if (s?.engine !== 'freesound' || !s.link || seen.has(s.link)) continue; seen.add(s.link); out.push(s); }
    return out;
  }
  function renderCredits() {
    const box = $('#sfxCredits'), items = credits();
    box.hidden = !items.length;
    if (!items.length) { box.innerHTML = ''; return; }
    const text = items.map(s => `"${s.title || 'sound'}" by ${s.author || 'unknown'} (${s.link}) — ${s.license || ''}`).join('\n');
    box.innerHTML = `<p class="muted tiny">${items.some(s => s.attribution) ? 'Записи Freesound с лицензией CC BY: укажите авторов в описании видео.' : 'Записи Freesound под CC0: указывать авторов не обязательно.'}</p><textarea readonly rows="${Math.min(6, items.length + 1)}">${esc(text)}</textarea><div class="row-btns"><button type="button" class="btn btn-ghost btn-sm" data-copy-credits>Скопировать список</button></div>`;
    box.querySelector('[data-copy-credits]').onclick = () => copyText(text, 'Список авторов скопирован', box.querySelector('textarea'));
  }
  async function copyText(text, message, input) {
    try { if (!navigator.clipboard?.writeText) throw Error('clipboard'); await navigator.clipboard.writeText(text); toast(message, 'ok'); }
    catch { if (input) { input.focus(); input.select(); } toast('Не удалось скопировать автоматически — текст выделен, скопируйте его вручную', 'warn'); }
  }

  // ---------- карточки эффектов ----------
  const find = el => config.effects.find(e => String(e.id) === el.closest('[data-id]')?.dataset.id);
  list.addEventListener('click', ev => {
    const button = ev.target.closest('[data-act]'); if (!button) return;
    const e = find(button); if (!e) return;
    const act = button.dataset.act;
    if (act === 'seek') { $('#seek').value = e.time; $('#seek').dispatchEvent(new Event('input')); }
    else if (act === 'play') audition(e);
    else if (act === 'variant') { if (!e.prompt && !e.search) return toast('Сначала опишите звук', 'warn'); e.variant = (e.variant || 0) + 1; e.stale = true; delete e.failed; changed(); refreshCard(e); renderNow(); }
    else if (act === 'remove') { config.effects.splice(config.effects.indexOf(e), 1); open.delete(e.id); changed(true); }
  });
  list.addEventListener('toggle', ev => { const d = ev.target; if (!d.matches?.('[data-details]')) return; const e = find(d); if (e) d.open ? open.add(e.id) : open.delete(e.id); }, true);
  list.addEventListener('input', ev => {
    const input = ev.target; if (input.type !== 'range') return;
    const e = find(input); if (!e) return;
    e[input.dataset.f] = +input.value;
    const out = input.closest('label')?.querySelector('output'); if (out) out.textContent = `${Math.round(+input.value * 100)}%`;
    changed();
  });
  list.addEventListener('change', ev => {
    const input = ev.target, field = input.dataset.f;
    if (!field || input.type === 'range') return;
    const e = find(input); if (e) applyField(e, field, input.value);
  });
  function anchorOne(e) {
    if (!e.cue || !settled()) return;
    const cue = S.cues.find(c => c.key === e.cue);
    if (cue) e.offset = round(e.time - cue.start);
  }
  function applyField(e, field, raw) {
    const before = genKey(e), src = e.source;
    if (['name', 'prompt', 'search'].includes(field)) e[field] = String(raw).replace(/\s+/g, ' ').trim();
    else if (field === 'kind') { e.kind = KINDS[raw] ? raw : 'oneshot'; e.duration = round(clamp(+e.duration || 1, .1, MAX_LENGTH[e.kind])); }
    else {
      let v = parseFloat(String(raw).replace(',', '.'));
      if (!Number.isFinite(v)) v = field === 'duration' ? 1 : 0;
      if (field === 'time') { e.time = round(clamp(v, 0, Math.max(0, total() - .1))); delete e.offset; anchorOne(e); }
      else if (field === 'duration') e.duration = round(clamp(v, .1, Math.max(.1, Math.min(MAX_LENGTH[e.kind] || 15, total() - (+e.time || 0)))));
      else if (field === 'fadeIn' || field === 'fadeOut') e[field] = round(clamp(v, 0, 10));
    }
    if (genKey(e) !== before) { e.stale = true; delete e.failed; }
    if (field === 'duration' && src && src.engine === 'procedural') e.stale = true;
    if (field === 'time' || field === 'kind') changed(true); else { changed(); refreshCard(e); }
    if (e.stale) scheduleRender();
  }
  let auditionAudio = null, auditionTimer = 0;
  function stopAudition() { clearTimeout(auditionTimer); auditionAudio?.pause(); auditionAudio = null; }
  function audition(e) {
    stopAudition();
    const url = e.source?.preview || e.source?.clip;
    if (!url) return toast(e.prompt || e.search ? 'Звук ещё создаётся — подождите пару секунд' : 'Сначала опишите звук (prompt)', 'warn');
    if (playing) $('#btnPlay').click();
    const audio = new Audio(url);
    audio.loop = e.kind === 'ambience';
    audio.volume = clamp((+e.source.gain || 1) * (e.volume ?? .5), .15, 1);
    audio.play().catch(error => toast('Не удалось проиграть звук: ' + error.message, 'err'));
    auditionAudio = audio;
    auditionTimer = setTimeout(stopAudition, Math.min(+e.duration || 1, 12) * 1000 + 150);
  }

  // ---------- задачи сервера ----------
  async function poll(sid, job, onMessage) {
    while (['queued', 'running'].includes(job.status)) {
      onMessage?.(job.message);
      await new Promise(resolve => setTimeout(resolve, 1500));
      job = await api(`/api/stories/${sid}/audio-jobs/${job.id}`);
    }
    if (job.status === 'error') throw Error(job.message);
    return job.status === 'cancelled' ? null : job;
  }
  function scheduleRender(delay = 1200) {
    clearTimeout(renderTimer);
    if (config.effects.some(needsRender)) renderTimer = setTimeout(() => renderNow(), delay);
  }
  // Звуки создаются только для эффектов с новым описанием, движком или вариантом; время, громкость и фейды — без пересоздания.
  async function renderNow(all = false) {
    clearTimeout(renderTimer);
    if (!S.story || !S.viewedAnimId || busy) return;
    const effects = config.effects.filter(e => !isLegacy(e) && (e.prompt || e.search));
    if (!effects.length || (!all && !effects.some(needsRender))) return;
    if (all) for (const e of effects) delete e.failed;
    const sid = S.story.id, p = part(), context = key, token = ++renderSeq;
    const sent = new Map(effects.map(e => [String(e.id), genKey(e)]));
    sfxStatus('Создаём звуки…');
    try {
      const job = await api(`/api/stories/${sid}/audio-sfx/${p}/render`, {method: 'POST', body: {...base(), engine: config.sfxEngine || 'auto', effects}});
      const done = await poll(sid, job, m => { if (token === renderSeq && key === context) sfxStatus(m); });
      if (!done || token !== renderSeq || key !== context) return;
      merge(done.result, sent);
      sfxStatus(done.message + '.' + warn(done.result.warnings));
    } catch (e) { if (token === renderSeq && key === context) sfxStatus('Звуки не созданы: ' + e.message); }
  }
  function merge(result, sent) {
    const byId = new Map((result.effects || []).map(r => [String(r.id), r]));
    for (const e of config.effects) {
      const id = String(e.id);
      if (isLegacy(e) || !sent.has(id)) continue;
      const r = byId.get(id), same = genKey(e) === sent.get(id);
      if (!same) { if (r?.source && !e.source) e.source = r.source; continue; }
      if (r) for (const f of ['name', 'prompt', 'search', 'kind', 'variant', 'category']) if (r[f] != null) e[f] = r[f];
      if (r?.offset != null && e.offset == null && e.cue === r.cue) e.offset = r.offset;
      if (r?.source) { e.source = r.source; delete e.stale; delete e.failed; } else { e.failed = genKey(e); delete e.stale; }
    }
    changed();
    if (list.contains(document.activeElement) && /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) config.effects.forEach(refreshCard);
    else renderEffects();
  }
  function setBusy(on) { busy = on; for (const id of ['#audioVariants', '#sfxImport', '#sfxRefresh']) $(id).disabled = on; }
  async function runJob(action, extra, label) {
    setBusy(true); clearTimeout(renderTimer); renderSeq++;
    const sid = S.story.id, p = part(), anim = S.viewedAnimId, context = key;
    TaskStatus.progress('audio-fx', `Эффекты ч.${p}`, null);
    let ok = false;
    try {
      sfxStatus(label + '…');
      const job = await api(`/api/stories/${sid}/audio-sfx/${p}/${action}`, {method: 'POST', body: {...base(), engine: config.sfxEngine || 'auto', ...extra}});
      const done = await poll(sid, job, m => { if (key === context) sfxStatus(m + (job.model ? ` · ${job.model}` : '')); });
      if (!done) { ok = true; return; }
      if (key !== context || S.viewedAnimId !== anim) { ok = true; return toast('Эффекты готовы для другого ролика: откройте его и повторите', 'warn'); }
      renderSeq++;
      const r = done.result;
      Object.assign(config, {effects: r.effects, effectsEngine: 'sfx-v2', stems: {}, duration: r.duration, animationId: anim});
      if (r.effectsLevel) config.effectsLevel = r.effectsLevel;
      open.clear(); changed(true); await save();
      sfxStatus(done.message + '. Лист сохранён: время, громкость и описание можно поправить в карточках.' + warn(r.warnings));
      ok = true;
    } catch (e) {
      if (key === context) sfxStatus((action === 'import' ? 'Импорт не выполнен: ' : 'Эффекты не созданы: ') + e.message + ' Прежний лист эффектов не изменён.');
    } finally {
      setBusy(false);
      if (ok) TaskStatus.done('audio-fx', `Эффекты ч.${p} готовы`); else TaskStatus.fail('audio-fx', `Эффекты ч.${p}: ошибка`);
    }
  }
  function ready() {
    if (!S.story || !S.viewedAnimId) { toast('Откройте сохранённый ролик этой части', 'warn'); return false; }
    if (frame().contentWindow?.STA_TIMELINE_PENDING) { toast('Дождитесь синхронизации озвучки', 'warn'); return false; }
    return true;
  }
  const replace = async what => !config.effects.length || await uiConfirm(`Текущие эффекты (${config.effects.length}) будут заменены ${what}.`, {title: 'Заменить лист эффектов?', ok: 'Заменить'});
  $('#audioVariants').onclick = async () => {
    if (busy || !ready() || !(await replace('новым листом от ИИ'))) return;
    await runJob('plan', {effectsLevel: $('#effectsLevel').value, model: $('#audioAiModel').value, direction: $('#audioAiDirection').value}, 'ИИ подбирает эффекты');
  };
  $('#sfxExport').onclick = async () => {
    if (!ready()) return;
    try {
      const res = await api(`/api/stories/${S.story.id}/audio-sfx/${part()}/export`, {method: 'POST', body: {...base(), effectsLevel: $('#effectsLevel').value, direction: $('#audioAiDirection').value}});
      const url = URL.createObjectURL(new Blob([res.markdown], {type: 'text/markdown;charset=utf-8'}));
      const link = document.createElement('a'); link.href = url; link.download = res.filename; document.body.append(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      let copied = false;
      try { await navigator.clipboard.writeText(res.markdown); copied = true; } catch {}
      sfxStatus(`Задание ${res.filename} скачано${copied ? ' и скопировано в буфер' : ''}. Отправьте его ChatGPT, Claude или Gemini, а ответ вставьте через «Импорт» — звуки создаст встроенный движок.`);
    } catch (e) { sfxStatus('Экспорт не выполнен: ' + e.message); }
  };
  $('#sfxImport').onclick = async () => {
    if (busy || !ready()) return;
    const asked = uiDialog({title: 'Импорт звуковых эффектов', wide: true, ok: 'Импортировать',
      html: '<p class="muted tiny">Вставьте ответ нейросети на задание «Экспорт» (Markdown), JSON или строки вида «0:12.4 — Скрип двери (1.5 с): old wooden door creaking open». Можно выбрать файл .md, .txt или .json.</p><input type="file" class="sfx-import-file" accept=".md,.markdown,.txt,.json,text/plain,text/markdown,application/json">',
      input: {multiline: true, rows: 14, maxLength: 400000, placeholder: '# SFX\n## SFX 1\n- name: Треск костра\n- time: 12.4\n- duration: 6\n- kind: ambience\n- prompt: dry wood campfire crackling and popping, close'}});
    const file = document.querySelector('dialog .sfx-import-file'), area = file?.closest('dialog')?.querySelector('textarea');
    if (file && area) file.onchange = async () => { const f = file.files[0]; if (!f) return; if (f.size > 2_000_000) return toast('Файл слишком большой: максимум 2 МБ', 'err'); area.value = (await f.text()).slice(0, 400000); };
    const text = await asked;
    if (!text?.trim() || !(await replace('импортированными'))) return;
    await runJob('import', {text}, 'Импортируем эффекты и создаём звуки');
  };
  $('#sfxRefresh').onclick = () => { if (!config.effects.some(e => !isLegacy(e) && (e.prompt || e.search))) return toast('Нет эффектов с описанием звука', 'warn'); renderNow(true); };
  $('#sfxEngine').onchange = () => {
    config.sfxEngine = $('#sfxEngine').value; engineHint();
    for (const e of config.effects) if (!isLegacy(e)) { e.stale = true; delete e.failed; }
    changed(true); scheduleRender(300);
  };
  $('#effectsLevel').onchange = () => { config.effectsLevel = $('#effectsLevel').value; changed(); };
  // После переозвучки эффекты, привязанные к репликам (cue + offset), переезжают вместе с ними.
  window.addEventListener('audio-timeline-ready', () => {
    if (key !== `${S.story?.id}:${part()}`) load();
    const starts = new Map(S.cues.map(c => [c.key, +c.start]));
    let moved = false;
    for (const e of config.effects) {
      if (isLegacy(e) || !e.cue || !starts.has(e.cue)) continue;
      if (e.offset == null) { e.offset = round(e.time - starts.get(e.cue)); moved = true; continue; }
      const t = round(clamp(starts.get(e.cue) + e.offset, 0, Math.max(0, total() - .1)));
      if (Math.abs(t - e.time) > .0005) { e.time = t; moved = true; }
    }
    if (moved) changed(true);
  });
  // Клип пропал из кэша сервера (404) — пересоздаём его один раз.
  window.addEventListener('scene-audio-status', () => {
    const cache = window.__studioClipCache;
    if (!cache) return;
    let found = false;
    for (const e of config.effects) {
      const url = window.sfxClipUrl ? window.sfxClipUrl(e) : e.source?.preview || e.source?.clip, entry = url && cache.get(url);
      if (entry?.state === 'error' && /HTTP 404/.test(entry.error) && !retried.has(url)) { retried.add(url); e.stale = true; delete e.failed; found = true; }
    }
    if (found) scheduleRender(500);
  });

  // ---------- музыка ----------
  $('#audioSilence').onclick = () => { config.selected = null; frame().contentWindow?.STA_AUDIO?.pause?.(); changed(true); };
  const audioSaved = saveIndicator($('#audioSave'), 'audioSaved');
  function sunoChanged() {
    config.suno = {style: $('#sunoPrompt').value.trim()};
    config.musicPrompt = config.suno.style;
    changed();
  }
  $('#sunoPrompt').oninput = sunoChanged;
  $$('[data-copy]', panel).forEach(b => b.onclick = () => {
    const input = $(b.dataset.copy), value = input.value.trim();
    if (!value) return toast('Поле пустое — сначала создайте промпт музыки', 'warn');
    copyText(value, 'Скопировано — вставьте в Suno', input);
  });
  $('#sunoGenerate').onclick = async () => {
    if (!S.story || !S.viewedAnimId) return toast('Откройте сохранённый ролик', 'warn');
    const context = key, sid = S.story.id, p = part();
    $('#sunoGenerate').disabled = true;
    try {
      let job = await api(`/api/stories/${sid}/audio-generate/${p}`, {method: 'POST', body: {mode: 'music-prompt', animationId: S.viewedAnimId, duration: total(), model: $('#sunoModel').value, direction: $('#sunoDirection').value}});
      job = await poll(sid, job, m => { if (key === context) $('#sunoStatus').textContent = m; });
      if (!job || key !== context) return;
      const text = job.result.musicPrompt || job.result.suno?.style || '';
      if (!text) throw Error('Модель не вернула промпт музыки — повторите');
      $('#sunoPrompt').value = text;
      sunoChanged(); await save();
      $('#sunoStatus').textContent = 'Промпт готов и сохранён.';
    } catch (e) { $('#sunoStatus').textContent = e.message; }
    finally { $('#sunoGenerate').disabled = false; }
  };
  $('#sunoUpload').onchange = async () => {
    const file = $('#sunoUpload').files[0]; if (!file || !S.story) return;
    const context = key, sid = S.story.id, p = part();
    try {
      if (file.size > 50 * 1024 * 1024) throw Error('Максимальный размер MP3 — 50 МБ');
      $('#sunoStatus').textContent = 'Загружаем и проверяем MP3…';
      const result = await api(`/api/stories/${sid}/music-upload/${p}`, {method: 'POST', body: file, raw: true});
      if (key !== context) return;
      config.variants.push({...result.variant, name: file.name}); config.selected = result.variant.id;
      changed(true); await save();
      $('#sunoStatus').textContent = 'MP3 загружен, выбран и сохранён. Музыка добавлена на задний фон.';
    } catch (e) { $('#sunoStatus').textContent = e.message; }
    finally { $('#sunoUpload').value = ''; }
  };
  window.addEventListener('studio-context', load); window.addEventListener('studio-player-ready', load); $('#animPart').addEventListener('change', load);
  window.addEventListener('beforeunload', e => { if (dirty && !pending) { e.preventDefault(); e.returnValue = ''; } });
  load();
})();
