'use strict';
/* Список проектов: миниатюра, понятная полоска этапов, «Дальше: …», меню «⋯», сортировка и фильтры. */
const LIBRARY_STAGES = {
  script: {label: 'Сценарий', key: 'finalParts', todo: p => `утвердить сценарий части ${p}`, step: 2},
  anim: {label: 'Анимация', key: 'animationParts', todo: p => `создать анимацию части ${p}`, step: 4},
  voice: {label: 'Озвучка', key: 'voiceParts', todo: p => `озвучить часть ${p}`, step: 6},
  video: {label: 'Видео', key: 'videoParts', todo: p => `собрать видео части ${p}`, step: 7},
};
function plural(n, one, few, many) {
  const m = n % 10, h = n % 100;
  return m === 1 && h !== 11 ? one : m >= 2 && m <= 4 && (h < 10 || h >= 20) ? few : many;
}
// «только что», «5 мин назад», «2 ч назад», «вчера», «3 дня назад», дальше — дата.
function timeAgo(iso) {
  const date = new Date(/Z|[+-]\d\d:?\d\d$/.test(iso || '') ? iso : String(iso || '').replace(' ', 'T') + 'Z');
  if (Number.isNaN(+date)) return '';
  const minutes = Math.round((Date.now() - date) / 60000);
  if (minutes < 1) return 'только что';
  if (minutes < 60) return `${minutes} мин назад`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} ч назад`;
  const days = Math.round(hours / 24);
  if (days === 1) return 'вчера';
  if (days < 7) return `${days} ${plural(days, 'день', 'дня', 'дней')} назад`;
  return date.toLocaleDateString('ru-RU', {day: 'numeric', month: 'short', year: date.getFullYear() === new Date().getFullYear() ? undefined : 'numeric'});
}
function libraryProgress(story) {
  const parts = [...new Set([...(story.scriptParts || []), ...(story.finalParts || [])])].sort((a, b) => a - b);
  const all = parts.length ? parts : [1];
  const order = story.workflowMode === 'voice-first' ? ['script', 'voice', 'anim', 'video'] : ['script', 'anim', 'voice', 'video'];
  const stages = order.map(id => {
    const stage = LIBRARY_STAGES[id], done = all.filter(p => (story[stage.key] || []).includes(p));
    return {id, ...stage, done, state: !done.length ? 'off' : done.length === all.length ? 'on' : 'part',
      title: `${stage.label}: ${done.length ? (all.length > 1 ? `готово ${done.length} из ${all.length}` : 'готово') : 'ещё нет'}`};
  });
  let next = '', nextStep = 1;
  if (!story.hasScript) { next = story.hasIdea ? 'написать сценарий' : 'выбрать идею или написать сценарий'; nextStep = story.hasIdea ? 2 : 1; }
  else {
    for (const part of all) {
      const stage = stages.find(s => !s.done.includes(part));
      if (stage) { next = stage.todo(part); nextStep = stage.step; break; }
    }
  }
  return {stages, next, nextStep, parts: all.length};
}
function libraryThumb(id) {
  try { return localStorage.getItem(`thumb:${id}`) || ''; } catch { return ''; }
}
function libraryPrefs() {
  return {filter: localStorage.getItem('library-filter') || 'all', sort: localStorage.getItem('library-sort') || 'updated'};
}
function renderLibrary() {
  const grid = $('#libGrid');
  const {filter, sort} = libraryPrefs();
  $('#librarySort').value = sort;
  $$('#libraryChips [data-filter]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.filter === filter)));
  if (!S.stories.length) {
    grid.innerHTML = '<div class="empty">Проектов пока нет. Нажмите «Новый проект».</div>';
    return;
  }
  const query = $('#librarySearch').value.trim().toLocaleLowerCase();
  const rows = S.stories.map(s => ({story: s, progress: libraryProgress(s)}))
    .filter(({story, progress}) => (story.title || '').toLocaleLowerCase().includes(query)
      && (filter === 'all' || (filter === 'video' ? progress.stages.at(-1).state !== 'off' : progress.stages.some(x => x.state !== 'on'))));
  const key = {updated: r => -Date.parse(r.story.updatedAt || 0), created: r => -Date.parse(r.story.createdAt || 0), title: r => (r.story.title || '').toLocaleLowerCase()}[sort];
  rows.sort((a, b) => { const x = key(a), y = key(b); return typeof x === 'string' ? x.localeCompare(y, 'ru') : x - y; });
  grid.innerHTML = rows.map(({story: s, progress}) => {
    const thumb = libraryThumb(s.id);
    const title = esc(s.title || 'Без названия');
    return `<article class="lib-card" data-id="${s.id}">
      <a class="lib-thumb" href="/p/${s.id}" data-route tabindex="-1" aria-hidden="true">${thumb ? `<img src="${esc(thumb)}" alt="">` : `<span class="lib-thumb-empty">${icon('brand')}</span>`}</a>
      <div class="lib-body">
        <div class="lib-head">
          <h4 title="${title}">${title}</h4>
          <button type="button" class="icon-btn lib-more" data-menu="${s.id}" aria-label="Действия с проектом" aria-haspopup="menu" aria-expanded="false">${icon('more')}</button>
          <div class="lib-menu" role="menu" hidden>
            <button type="button" role="menuitem" data-action="rename">Переименовать</button>
            <button type="button" role="menuitem" data-action="delete" class="danger">Удалить</button>
          </div>
        </div>
        <span class="lc-meta">Изменён ${esc(timeAgo(s.updatedAt))}${progress.parts > 1 ? ` · ${progress.parts} ${plural(progress.parts, 'часть', 'части', 'частей')}` : ''}</span>
        <ol class="stage-strip" aria-label="Готовность">${progress.stages.map(x => `<li class="${x.state}" title="${esc(x.title)}">${x.label}</li>`).join('')}</ol>
        <p class="lib-next">${progress.next ? `Дальше: ${esc(progress.next)}` : 'Все части готовы ✓'}</p>
        <div class="lib-actions"><a class="btn btn-primary btn-sm" href="/p/${s.id}" data-route>Открыть</a></div>
      </div>
    </article>`;
  }).join('') || '<div class="empty">Под этот фильтр проектов нет.</div>';
}
(() => {
  const grid = $('#libGrid');
  const closeMenus = except => $$('.lib-menu', grid).forEach(menu => {
    if (menu === except) return;
    menu.hidden = true;
    menu.previousElementSibling?.setAttribute('aria-expanded', 'false');
  });
  grid.addEventListener('click', async e => {
    const more = e.target.closest('[data-menu]');
    if (more) {
      const menu = more.nextElementSibling;
      closeMenus(menu);
      menu.hidden = !menu.hidden;
      more.setAttribute('aria-expanded', String(!menu.hidden));
      if (!menu.hidden) menu.querySelector('button')?.focus();
      return;
    }
    const action = e.target.closest('[data-action]')?.dataset.action;
    const card = e.target.closest('.lib-card');
    if (!card) return;
    const id = +card.dataset.id, story = S.stories.find(s => s.id === id);
    if (!action) {
      if (!e.target.closest('a, button')) window.goRoute(`/p/${id}`);
      return;
    }
    closeMenus();
    try {
      if (action === 'rename') {
        const title = await uiPrompt('Переименовать проект', story?.title || '', {label: 'Название', ok: 'Сохранить'});
        if (!title?.trim() || title.trim() === story?.title) return;
        await api(`/api/stories/${id}`, {method: 'POST', body: {title: title.trim()}});
        if (S.story?.id === id) S.story.title = title.trim();
        toast('Проект переименован', 'ok');
      } else if (action === 'delete') {
        const ok = await uiConfirm(`Проект «${story?.title || 'Без названия'}» и все его версии, озвучка и видео будут удалены без возможности восстановления.`, {title: 'Удалить проект?', ok: 'Удалить', danger: true});
        if (!ok) return;
        await api(`/api/stories/${id}/delete`, {method: 'POST', body: {}});
        try { localStorage.removeItem(`thumb:${id}`); } catch {}
        window.forgetProjectPlace?.(id);
        if (S.story?.id === id) {
          S.story = null; S.animHtml = ''; S.cues = []; S.viewedAnimId = null;
          loadPreview('');
          localStorage.removeItem('storyId');
        }
        toast('Проект удалён', 'ok');
      }
      await loadStories();
      renderLibrary();
      window.onNavigate?.(true);
    } catch (err) { toast(err.message, 'err'); }
  });
  document.addEventListener('pointerdown', e => { if (!e.target.closest('.lib-head')) closeMenus(); });
  grid.addEventListener('keydown', e => { if (e.key === 'Escape') { closeMenus(); e.target.closest('.lib-head')?.querySelector('[data-menu]')?.focus(); } });
  $('#librarySearch').addEventListener('input', renderLibrary);
  $('#librarySort').addEventListener('change', () => { localStorage.setItem('library-sort', $('#librarySort').value); renderLibrary(); });
  $('#libraryChips').addEventListener('click', e => {
    const chip = e.target.closest('[data-filter]');
    if (!chip) return;
    localStorage.setItem('library-filter', chip.dataset.filter);
    renderLibrary();
  });
  $('#btnNewStoryLibrary').addEventListener('click', () => $('#btnNewStory').click());

  // Миниатюра проекта — кадр из готовой анимации (1 с от начала), хранится в браузере.
  async function captureThumb() {
    const sid = S.story?.id, w = previewWindow();
    const canvas = w?.canvas;
    if (!sid || !canvas || !w.STA_RENDER || playing) return;
    const back = +$('#seek').value || 0;
    try {
      const t = Math.min(1, +$('#seek').max || 1);
      w.STA_RENDER(t);
      const thumb = document.createElement('canvas'); thumb.width = 180; thumb.height = 320;
      const overlay = document.createElement('canvas'); overlay.width = 540; overlay.height = 960;
      overlay.getContext('2d').drawImage(canvas, 0, 0);
      const bitmap = await w.snapshot();
      thumb.getContext('2d').drawImage(bitmap, 0, 0, 180, 320);
      bitmap.close();
      thumb.getContext('2d').drawImage(overlay, 0, 0, 180, 320);
      if (previewWindow() !== w || playing) return;
      localStorage.setItem(`thumb:${sid}`, thumb.toDataURL('image/jpeg', 0.72));
    } catch (e) { console.warn('Миниатюра проекта:', e); }
    finally { if (previewWindow() === w && !playing) w.STA_RENDER(back); }
  }
  window.addEventListener('studio-player-ready', () => setTimeout(captureThumb, 400));
})();
