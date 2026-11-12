'use strict';
/* Браузер для экспорта, публикации и прогрева: готов ли он на сервере и на ПК.
   «Настройки» → карточка с состоянием, кнопкой «Проверить и установить» и командами для исправления;
   на шаге «Видео» — предупреждение, если выбранное место сборки не готово. */
(() => {
  const card = document.querySelector('#runtimeCard');
  let state = null, timer = 0;
  const yes = (flag, text) => `<span class="rt-flag ${flag ? 'ok' : 'no'}">${flag ? '✓' : '—'} ${text}</span>`;
  const fixHtml = fix => (fix || []).length ? `<div class="rt-fix"><span class="muted tiny">Как исправить:</span>${fix.map(cmd => `<span class="cmd-row"><code>${esc(cmd)}</code><button type="button" class="icon-btn" data-copy="${esc(cmd)}" aria-label="Скопировать команду">${icon('copy')}</button></span>`).join('')}</div>` : '';
  const chip = status => ({ ok: '<span class="pub-chip ok">готов</span>', installing: '<span class="pub-chip run">устанавливаем…</span>',
    checking: '<span class="pub-chip run">проверяем…</span>', error: '<span class="pub-chip err">не готов</span>' }[status] || '<span class="pub-chip none">не проверялся</span>');

  function render() {
    if (card) {
      const server = state?.server, pc = state?.pc;
      const deps = pc?.deps;
      card.innerHTML = `
        <h3>Браузер для экспорта, публикации и прогрева <span class="muted tiny">Playwright и Chromium проверяются перед каждым действием и ставятся автоматически</span></h3>
        <div class="rt-grid">
          <section class="rt-box"><header><b>Сервер</b>${server ? chip(server.status) : '<span class="muted tiny">загрузка…</span>'}</header>
            ${server ? `<div class="rt-flags">${yes(server.playwright, 'Playwright ' + (server.playwright || ''))}${yes(server.chromium, 'Chromium')}${yes(server.chrome, 'Google Chrome (видео TikTok при прогреве)')}${yes(server.ffmpeg, 'FFmpeg')}${yes(server.runner?.display, 'виртуальный экран Xvfb')}</div>
              ${server.message ? `<p class="tiny ${server.status === 'error' ? 'rt-err' : 'muted'}">${esc(server.message)}</p>` : ''}${fixHtml(server.fix)}
              ${server.runner?.busy ? `<p class="muted tiny">Браузер сервера сейчас занят: ${server.runner.busy === 'warmup' ? 'прогрев' : server.runner.busy === 'publish' ? 'публикация' : 'проверка сессии'}.</p>` : ''}
              <p class="muted tiny">Нет Google Chrome — прогрев на сервере идёт в Chromium, где ролики TikTok могут не воспроизводиться; Chrome ставится автоматически, если сервер запущен от root или с sudo без пароля. Нет Xvfb — браузер сервера работает без окна (headless).</p>
              <div class="row-btns"><button type="button" class="btn btn-ghost btn-sm" data-runtime-check${['installing', 'checking'].includes(server.status) ? ' disabled' : ''}>Проверить и установить</button></div>` : ''}
          </section>
          <section class="rt-box"><header><b>ПК${pc?.name ? ' · ' + esc(pc.name) : ''}</b>${!pc ? '<span class="muted tiny">загрузка…</span>' : !pc.online ? '<span class="pub-chip none">не в сети</span>' : deps ? chip(deps.status || (deps.ok ? 'ok' : 'error')) : '<span class="pub-chip none">агент обновляется…</span>'}</header>
            ${deps ? `<div class="rt-flags">${yes(deps.playwright, 'Playwright ' + (deps.playwright || ''))}${yes(deps.chromium, 'Chromium')}${yes(deps.chrome, 'Google Chrome')}</div>
              ${deps.message ? `<p class="tiny ${deps.ok ? 'muted' : 'rt-err'}">${esc(deps.message)}</p>` : ''}${fixHtml(deps.fix)}` : ''}
            <p class="muted tiny">Агент на ПК проверяет браузер при запуске и перед каждым заданием и сам доустанавливает недостающее в свою папку (.venv). Если что-то не ставится — здесь будет причина и команда.</p>
          </section>
        </div>`;
    }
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
    clearTimeout(timer);
    const busy = ['installing', 'checking'].includes(state?.server?.status);
    timer = setTimeout(load, busy ? 3000 : (S.tab === 'settings' || S.step === 7) ? 15000 : 60000);
  }

  card?.addEventListener('click', async e => {
    if (!e.target.closest('[data-runtime-check]')) return;
    try { state = await api('/api/runtime/browser', { method: 'POST', body: {} }); toast('Сервер проверяет браузер и ставит недостающее — это может занять несколько минут', 'ok', 7000); }
    catch (error) { toast(error.message, 'err'); }
    render(); load();
  });
  document.addEventListener('click', e => { if (e.target.closest('.render-target [data-target]')) setTimeout(renderHint, 0); });
  window.addEventListener('studio-context', () => { if (S.step === 7) load(); });
  window.runtimeState = () => state;
  load();
})();
