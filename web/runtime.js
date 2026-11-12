'use strict';
/* Браузер для экспорта, публикации и прогрева: готов ли он на сервере и на ПК.
   «Настройки» → «Сервис» → «Браузер на сервере»: состояние, «Проверить и установить», команды для исправления.
   «Настройки» → «Компьютер» → «Браузер на ПК»: что сообщил агент.
   На шаге «Видео» — предупреждение, если выбранное место сборки не готово. */
(() => {
  const serverCard = document.querySelector('#runtimeServerCard');
  const pcCard = document.querySelector('#runtimePcCard');
  let state = null, timer = 0;
  const yes = (flag, text) => `<span class="rt-flag ${flag ? 'ok' : 'no'}">${flag ? '✓' : '—'} ${text}</span>`;
  const fixHtml = fix => (fix || []).length ? `<div class="rt-fix"><span class="muted tiny">Как исправить:</span>${fix.map(cmd => `<span class="cmd-row"><code>${esc(cmd)}</code><button type="button" class="icon-btn" data-copy="${esc(cmd)}" aria-label="Скопировать команду">${icon('copy')}</button></span>`).join('')}</div>` : '';
  const chip = status => ({ ok: '<span class="pub-chip ok">готов</span>', installing: '<span class="pub-chip run">устанавливаем…</span>',
    checking: '<span class="pub-chip run">проверяем…</span>', error: '<span class="pub-chip err">не готов</span>' }[status] || '<span class="pub-chip none">не проверялся</span>');
  const BUSY = { warmup: 'прогрев', publish: 'публикация', check: 'проверка сессии' };
  const put = (card, html) => { if (card && card.dataset.html !== html) { card.innerHTML = html; card.dataset.html = html; } };

  function renderServer() {
    const server = state?.server;
    put(serverCard, `
      <header class="rt-head"><h3>Браузер на сервере <span class="muted tiny">сборка видео на сервере, публикация и прогрев без ПК</span></h3>${server ? chip(server.status) : '<span class="muted tiny">загрузка…</span>'}</header>
      ${server ? `<div class="rt-flags">${yes(server.playwright, 'Playwright ' + (server.playwright || ''))}${yes(server.chromium, 'Chromium')}${yes(server.chrome, 'Google Chrome (видео TikTok при прогреве)')}${yes(server.ffmpeg, 'FFmpeg')}${yes(server.runner?.display, 'виртуальный экран Xvfb')}</div>
        ${server.message ? `<p class="tiny ${server.status === 'error' ? 'rt-err' : 'muted'}">${esc(server.message)}</p>` : ''}${fixHtml(server.fix)}
        ${server.runner?.busy ? `<p class="muted tiny">Браузер сервера сейчас занят: ${BUSY[server.runner.busy] || 'задание'}.</p>` : ''}
        <p class="muted tiny">Playwright и Chromium сервер проверяет перед каждым действием и ставит сам. Без Google Chrome прогрев идёт в Chromium, где ролики TikTok могут не воспроизводиться; Chrome ставится автоматически, если сервер запущен от root или с sudo без пароля. Без Xvfb браузер сервера работает без окна (headless).</p>
        <div class="row-btns"><button type="button" class="btn btn-ghost btn-sm" data-runtime-check${['installing', 'checking'].includes(server.status) ? ' disabled' : ''}>Проверить и установить</button></div>` : ''}`);
  }

  function renderPc() {
    const pc = state?.pc, deps = pc?.deps;
    put(pcCard, `
      <header class="rt-head"><h3>Браузер на ПК${pc?.name ? ' · ' + esc(pc.name) : ''} <span class="muted tiny">сборка «Мой ПК», вход в аккаунты, публикация и прогрев на ПК</span></h3>${!pc ? '<span class="muted tiny">загрузка…</span>' : !pc.online ? '<span class="pub-chip none">ПК не в сети</span>' : deps ? chip(deps.status || (deps.ok ? 'ok' : 'error')) : '<span class="pub-chip run">агент обновляется…</span>'}</header>
      ${pc?.online && deps ? `<div class="rt-flags">${yes(deps.playwright, 'Playwright ' + (deps.playwright || ''))}${yes(deps.chromium, 'Chromium')}${yes(deps.chrome, 'Google Chrome')}</div>
        ${deps.message ? `<p class="tiny ${deps.ok ? 'muted' : 'rt-err'}">${esc(deps.message)}</p>` : ''}${fixHtml(deps.fix)}` : ''}
      <p class="muted tiny">${pc && !pc.online ? 'Состояние браузера появится, когда агент на ПК будет запущен. ' : ''}Агент проверяет браузер при запуске и перед каждым заданием и сам доустанавливает недостающее в свою папку (.venv). Если что-то не ставится — здесь будет причина и команда.</p>`);
  }

  function render() {
    renderServer();
    renderPc();
    renderHint();
  }

  /* Шаг «Видео»: выбранное место сборки не готово — говорим сразу, а не ошибкой посреди сборки. */
  const hint = document.createElement('p');
  hint.className = 'rt-hint tiny'; hint.hidden = true;
  document.querySelector('.render-target')?.after(hint);
  function renderHint() {
    const pc = localStorage.getItem('export-target') === 'pc';
    const server = state?.server, deps = state?.pc?.deps;
    let text = '';
    if (!pc && server?.status === 'installing') text = 'Сервер устанавливает браузер для сборки: ' + (server.message || '') + ' Сборка начнётся, когда установка закончится.';
    else if (!pc && server?.status === 'error') text = 'На сервере не готов браузер для сборки: ' + server.message + (server.fix?.length ? ' Как исправить: ' + server.fix.join(' ; ') : '') + ' Перед сборкой сервер попробует установить его ещё раз; можно собрать на ПК.';
    else if (pc && state?.pc?.online && deps && !deps.ok && deps.status === 'error') text = 'На ПК не готов браузер для сборки: ' + deps.message + (deps.fix?.length ? ' Как исправить: ' + deps.fix.join(' ; ') : '');
    hint.textContent = text;
    hint.hidden = !text;
  }

  async function load() {
    try { state = await api('/api/runtime'); } catch { /* оставляем прежнее состояние */ }
    render();
    window.dispatchEvent(new CustomEvent('runtime-status'));
    clearTimeout(timer);
    const busy = ['installing', 'checking'].includes(state?.server?.status);
    timer = setTimeout(load, busy ? 3000 : (S.tab === 'settings' || S.step === 7) ? 15000 : 60000);
  }

  serverCard?.addEventListener('click', async e => {
    if (!e.target.closest('[data-runtime-check]')) return;
    try { state = await api('/api/runtime/browser', { method: 'POST', body: {} }); toast('Сервер проверяет браузер и ставит недостающее — это может занять несколько минут', 'ok', 7000); }
    catch (error) { toast(error.message, 'err'); }
    render(); load();
  });
  document.addEventListener('click', e => { if (e.target.closest('.render-target [data-target]')) setTimeout(renderHint, 0); });
  window.addEventListener('studio-context', () => { if (S.step === 7) load(); });
  window.addEventListener('settings-section', () => { if (S.tab === 'settings') load(); });
  window.runtimeState = () => state;
  load();
})();
