'use strict';
/* Навигация: адреса страниц (/projects, /settings/accounts, /p/12/voice?part=2), кнопки браузера «назад/вперёд»,
   место в каждом проекте, сквозная нумерация шагов по их текущему порядку, кнопки «Перейти к …»,
   галочки готовности, плашки части и заголовок вкладки. Подключается последним. */
(() => {
  const SLUG = {1: 'ideas', 2: 'script', 3: 'style', 4: 'animation', 5: 'lines', 6: 'voice', 9: 'music', 8: 'subtitles', 7: 'video', 10: 'publish'};
  const STEP = Object.fromEntries(Object.entries(SLUG).map(([n, slug]) => [slug, +n]));
  const NAME = {1: 'Идеи', 2: 'Сценарий', 3: 'Стиль', 4: 'Анимация', 5: 'Реплики', 6: 'Озвучка', 9: 'Музыка и эффекты', 8: 'Субтитры', 7: 'Видео', 10: 'Публикация'};
  const DATIVE = {1: 'идеям', 2: 'сценарию', 3: 'стилю', 4: 'анимации', 5: 'репликам', 6: 'озвучке', 9: 'музыке и эффектам', 8: 'субтитрам', 7: 'видео', 10: 'публикации'};
  const PANEL = {ideas: 1, script: 2, style: 3, anim: 4, cues: 5, voice: 6, render: 7, subtitles: 8, audio: 9, publish: 10};
  const PART_STEPS = new Set([4, 5, 6, 7, 8, 9, 10]);
  const steps = $('#steps');
  let booting = true, applying = 0, pending = false, pendingReplace = true;

  const order = () => $$('#steps .step').map(el => +el.dataset.step);
  const nextOf = n => { const list = order(), i = list.indexOf(n); return i >= 0 ? list[i + 1] : undefined; };
  const part = () => +($('#animPart').value || 1);
  const partCount = () => Math.max(1, Object.keys(S.story?.revisions || {}).length);
  Object.assign(window, {STEP_NAMES: NAME, stepDative: DATIVE, stepOrder: order, nextStepOf: nextOf});

  /* ---------- адреса ---------- */
  function parseRoute(loc = location) {
    const path = loc.pathname.replace(/\/+$/, '') || '/';
    // /settings — раздел, открытый в прошлый раз; /settings/<раздел> — конкретный (service, voice, computer, accounts).
    const settings = path.match(/^\/settings(?:\/([a-z-]+))?$/);
    if (settings) return {tab: 'settings', section: window.SettingsNav?.valid(settings[1]) ? settings[1] : null};
    const m = path.match(/^\/p\/(\d+)(?:\/([a-z-]+))?$/);
    if (m) return {tab: 'content', id: +m[1], step: STEP[m[2]] || null, part: +new URLSearchParams(loc.search).get('part') || null};
    return {tab: 'library'};
  }
  function routeFor() {
    if (S.tab === 'settings') return '/settings/' + (window.SettingsNav?.current() || 'service');
    if (S.tab !== 'content' || !S.story) return '/projects';
    const step = SLUG[S.step] ? S.step : 2;
    return `/p/${S.story.id}/${SLUG[step]}` + (PART_STEPS.has(step) && part() > 1 ? `?part=${part()}` : '');
  }
  // Несколько вызовов подряд (showTab + showStep) дают одну запись в истории.
  function syncUrl(replace = false) {
    if (booting || applying) return;
    pendingReplace = pending ? pendingReplace && replace : replace;
    if (pending) return;
    pending = true;
    queueMicrotask(() => {
      pending = false;
      const url = routeFor();
      if (location.pathname + location.search !== url) history[pendingReplace ? 'replaceState' : 'pushState']({}, '', url);
    });
  }
  async function batch(fn, replace = false) {
    applying++;
    try { return await fn(); }
    finally { applying--; if (!applying) { syncUrl(replace); update(); } }
  }

  /* ---------- место в проекте ---------- */
  const placeKey = id => `projectPlace:${id}`;
  function place(id) {
    try { const value = JSON.parse(localStorage.getItem(placeKey(id)) || 'null'); if (value && SLUG[value.step]) return value; } catch {}
    return null;
  }
  function remember() {
    if (booting || S.tab !== 'content' || !S.story) return;
    try { localStorage.setItem(placeKey(S.story.id), JSON.stringify({step: S.step, part: part()})); } catch {}
  }
  window.forgetProjectPlace = id => { try { localStorage.removeItem(placeKey(id)); } catch {} };

  async function openAt(id, where = {}) {
    const saved = place(id) || {};
    const target = {step: where.step || saved.step || null, part: where.part || saved.part || null};
    if (S.story?.id !== id) {
      if (target.part) S.wantPart = String(target.part);
      await openStory(id);
      if (S.story?.id !== id) return false;
    } else if (target.part && String(target.part) !== $('#animPart').value && [...$('#animPart').options].some(o => o.value === String(target.part))) {
      $('#animPart').value = String(target.part);
      $('#animPart').dispatchEvent(new Event('change'));
    }
    S.step = target.step || maxStep();
    showTab('content');
    return true;
  }
  async function apply(route) {
    if (route.tab === 'settings') {
      if (route.section) window.SettingsNav?.show(route.section);
      // Уже в настройках — меняется только раздел: форму не перезаполняем, раскрытые блоки не сворачиваем.
      return S.tab === 'settings' ? undefined : showTab('settings');
    }
    if (route.tab !== 'content') return showTab(route.tab);
    if (!S.stories.some(s => s.id === route.id)) {
      toast('Проект не найден — возможно, он удалён', 'warn');
      return showTab('library');
    }
    await openAt(route.id, route);
  }
  window.openProjectAt = (id, where = {}) => batch(() => openAt(id, where));
  window.goToStep = n => batch(async () => { if (!S.story) return showTab('library'); S.step = n; showTab('content'); });
  window.goRoute = href => batch(() => apply(parseRoute(new URL(href, location.origin))));

  window.addEventListener('popstate', () => batch(() => apply(parseRoute()), true));
  document.addEventListener('click', e => {
    const link = e.target.closest('a[data-route]');
    if (!link || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    window.goRoute(link.getAttribute('href'));
  });

  window.initialRoute = async () => {
    const route = parseRoute();
    try {
      if (route.tab === 'content' && S.stories.some(s => s.id === route.id)) await openAt(route.id, route);
      else {
        // На «Проектах» последний проект открыт в фоне, чтобы к нему можно было вернуться из меню.
        const last = +localStorage.getItem('storyId');
        if (S.stories.some(s => s.id === last)) {
          const saved = place(last);
          if (saved?.part) S.wantPart = String(saved.part);
          if (saved?.step) S.step = saved.step;
          await openStory(last);
        }
        if (route.tab === 'settings' && route.section) window.SettingsNav?.show(route.section);
        showTab(route.tab === 'settings' ? 'settings' : 'library');
        if (route.tab === 'content') toast('Проект не найден — возможно, он удалён', 'warn');
      }
    } finally { booting = false; syncUrl(true); update(); }
  };

  /* ---------- шаги ---------- */
  function renumber() {
    $$('#steps .step').forEach((el, i) => {
      const badge = el.querySelector('i');
      if (badge && badge.textContent !== String(i + 1)) badge.textContent = String(i + 1);
      const label = `Шаг ${i + 1}: ${NAME[+el.dataset.step] || el.textContent.trim()}`;
      if (el.getAttribute('aria-label') !== label) el.setAttribute('aria-label', label);
    });
  }
  for (const el of $$('#steps .step')) {
    if (el.tagName !== 'BUTTON') { el.tabIndex = 0; el.setAttribute('role', 'button'); }
    if (+el.dataset.step === 9) { el.innerHTML = '<i>9</i>Музыка и эффекты'; el.onclick = null; }
  }
  steps.setAttribute('aria-label', 'Шаги проекта');
  steps.addEventListener('click', e => {
    const el = e.target.closest('.step');
    if (!el || e.target.closest('.stage-drag-grip')) return;
    e.preventDefault(); e.stopPropagation();
    window.goToStep(+el.dataset.step);
  }, true);
  steps.addEventListener('keydown', e => {
    const el = e.target.closest('.step');
    if (!el || e.target !== el || !['Enter', ' '].includes(e.key)) return;
    e.preventDefault();
    window.goToStep(+el.dataset.step);
  });
  new MutationObserver(() => { renumber(); nextButtons(); }).observe(steps, {childList: true, subtree: true});
  // На телефоне список шагов прокручивается вбок: тень справа подсказывает, что там есть ещё.
  const edge = () => steps.classList.toggle('at-end', steps.scrollLeft + steps.clientWidth >= steps.scrollWidth - 4);
  steps.addEventListener('scroll', edge, {passive: true});
  window.addEventListener('resize', edge);

  /* ---------- готовность шагов ---------- */
  function voiceState(lang = S.lang) {
    const story = S.story, p = String(part()), key = langKey(p, lang);
    if (story?.workflowMode === 'voice-first' && !S.viewedAnimId) {
      const draft = story.speechDrafts?.[key] || {}, cues = draft.cues || [];
      return {total: cues.length, ok: cues.filter(c => { const t = draft.tracks?.[c.key]; return !c.untranslated && t && t.text === speechText(c) && t.voice === draft.assign?.[c.key]; }).length};
    }
    const tracks = (story?.voiceTracks || []).filter(t => t.ok && t.animId === S.viewedAnimId && trackLang(t) === lang);
    // Для другого языка голоса берём из его сохранённых назначений.
    const assign = lang === S.lang ? S.assign : (story?.voiceAssignments?.[langKey(S.viewedAnimId, lang)] || {});
    return {total: S.cues.length, ok: S.cues.filter(c => tracks.some(t => t.cueKey === c.key && t.voiceId === assign[c.key])).length};
  }
  window.voiceReadiness = voiceState;
  function videoDone() {
    const job = window.exportState?.();
    if (job && job.animationId === S.viewedAnimId) return job.status === 'done';
    return !!S.stories.find(s => s.id === S.story?.id)?.videoParts?.includes(part());
  }
  function stepDone(n) {
    const story = S.story;
    if (!story) return false;
    const p = String(part());
    switch (n) {
      case 1: return (story.ideas || []).some(i => i.chosen) || Object.keys(story.revisions || {}).length > 0;
      case 2: return (story.revisions?.[p] || []).some(r => r.isFinal);
      case 3: return !!story.visualStyle;
      case 4: return (story.animations || []).some(a => a.part === +p);
      case 5: { const d = story.speechDrafts?.[langKey(p)], cues = S.cues.length ? S.cues : d?.cues || []; return cues.length > 0 && cues.every(c => S.assign[c.key] || d?.assign?.[c.key]); }
      case 6: return storyLanguages(story).every(lang => { const v = voiceState(lang); return v.total > 0 && v.ok === v.total; });
      case 9: { const audio = story.audioProjects?.[p]; return !!(audio && (audio.selected || audio.effects?.length)); }
      case 8: return !!(window.subtitleStatus?.().loaded && window.subtitleStatus().enabled);
      case 7: return videoDone();
      case 10: return !!window.publishDone?.(); // необязательный шаг
      default: return false;
    }
  }
  window.stepDone = stepDone;
  function marks() {
    for (const el of $$('#steps .step')) {
      const done = stepDone(+el.dataset.step);
      el.classList.toggle('is-done', done);
      el.title = done ? 'Готово' : '';
    }
  }

  /* ---------- «Перейти к …» ---------- */
  for (const panel of $$('.panel[data-panel]')) {
    const n = PANEL[panel.dataset.panel];
    if (!n || n === 3) continue;
    const bar = document.createElement('div'); bar.className = 'step-next';
    const button = document.createElement('button'); button.type = 'button'; button.className = 'btn btn-ghost'; button.dataset.nextFrom = String(n);
    bar.append(button); panel.append(bar);
  }
  $('#btnToAnimation').dataset.nextFrom = '3';
  document.addEventListener('click', e => {
    const button = e.target.closest('[data-next-from]');
    if (!button) return;
    e.preventDefault(); e.stopImmediatePropagation();
    const next = nextOf(+button.dataset.nextFrom);
    if (next) window.goToStep(next);
  }, true);
  function nextButtons() {
    for (const button of $$('[data-next-from]')) {
      const next = nextOf(+button.dataset.nextFrom);
      const text = next ? `Перейти к ${DATIVE[next]} →` : '';
      if (button.textContent !== text) button.textContent = text;
      (button.closest('.step-next') || button).hidden = !next;
    }
  }
  window.nextStepLabel = n => { const next = nextOf(n); return next ? `Перейти к ${DATIVE[next]} →` : ''; };

  /* ---------- плашки части в шапке ---------- */
  function chips() {
    const box = $('#partContext');
    if (!S.story) { box.replaceChildren(); return; }
    const p = String(part());
    const final = (S.story.revisions?.[p] || []).find(r => r.isFinal);
    const anim = (S.story.animations || []).find(a => a.id === S.viewedAnimId);
    const voice = voiceState();
    const items = [
      [2, final ? `Сценарий v${final.version} ✓` : 'Сценарий не утверждён', final ? 'ok' : 'warn'],
      [3, S.story.visualStyle ? 'Стиль ✓' : anim ? 'Стиль по умолчанию' : 'Стиль не выбран', S.story.visualStyle ? 'ok' : anim ? '' : 'warn'],
      [4, anim ? `Анимация v${anim.version} · ${anim.isFinal ? 'финальная' : 'черновик'}` : 'Анимации нет', anim ? (anim.isFinal ? 'ok' : '') : 'warn'],
      [6, voice.total ? `Озвучка ${voice.ok}/${voice.total}${voice.ok === voice.total ? ' ✓' : ''}` : 'Озвучки нет', voice.total && voice.ok === voice.total ? 'ok' : ''],
    ];
    const html = items.map(([step, text, kind]) => `<button type="button" class="ctx-chip ${kind}" data-go-step="${step}" title="Перейти к ${DATIVE[step]}">${esc(text)}</button>`).join('');
    if (box.innerHTML !== html) box.innerHTML = html;
  }
  window.renderPartChips = chips;
  $('#partContext').addEventListener('click', e => { const chip = e.target.closest('[data-go-step]'); if (chip) window.goToStep(+chip.dataset.goStep); });

  /* ---------- общее обновление ---------- */
  function update() {
    renumber();
    const story = S.story, inProject = S.tab === 'content' && !!story;
    // Блок проекта в меню — только внутри проекта, на «Проектах» и «Настройках» его нет.
    steps.hidden = !inProject;
    $('#sideProject').hidden = !inProject;
    const order = document.querySelector('.speech-workflow-status');
    if (order) order.hidden = !inProject;
    if (story) {
      const link = $('#sideProjectTitle');
      link.textContent = story.title || 'Без названия';
      link.title = 'Открыть проект «' + (story.title || 'Без названия') + '»';
      link.href = `/p/${story.id}/${SLUG[S.step] || 'script'}`;
      link.classList.toggle('is-active', inProject);
    }
    for (const el of $$('#steps .step')) {
      const current = inProject && +el.dataset.step === S.step;
      el.classList.toggle('is-active', current);
      if (current) el.setAttribute('aria-current', 'step'); else el.removeAttribute('aria-current');
    }
    $$('.nav-item').forEach(b => b.classList.toggle('is-active', b.dataset.tab === S.tab));
    $('#projTitle').hidden = $('#crumbSeparator').hidden = !inProject;
    $('#crumbStep').hidden = $('#crumbStepSeparator').hidden = !inProject;
    if (inProject) { $('#projTitle').textContent = story.title || 'Без названия'; $('#crumbStep').textContent = NAME[S.step] || ''; }
    $('#btnProjects').classList.toggle('is-current', S.tab === 'library');
    $('#partToolbar').hidden = !inProject || !PART_STEPS.has(S.step);
    marks(); chips(); nextButtons(); edge();
    const where = S.tab === 'settings' ? `Настройки · ${window.SettingsNav?.title() || ''}`.replace(/ · $/, '')
      : inProject ? `${story.title || 'Без названия'} · ${NAME[S.step] || ''}${PART_STEPS.has(S.step) && partCount() > 1 ? ' ч.' + part() : ''}`
      : 'Проекты';
    TaskStatus.setBase(`${where} — Story Studio`);
    remember();
  }
  window.onNavigate = (replace = false) => { update(); syncUrl(replace); };
  $('#animPart').addEventListener('change', () => window.onNavigate());
  for (const name of ['studio-context', 'studio-player-ready', 'subtitles-status', 'audio-timeline-ready', 'scene-audio-status', 'export-status', 'voice-status', 'publish-status'])
    window.addEventListener(name, () => { marks(); chips(); });
  steps.addEventListener('stage-order-change', () => setTimeout(() => { renumber(); nextButtons(); }, 0));
  setInterval(() => { if (S.story) { marks(); chips(); } }, 3000);
  renumber(); nextButtons();
})();
