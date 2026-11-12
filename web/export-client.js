'use strict';
/* Шаг «Видео»: сборка на сервере или на своём ПК (агент рендера), прогресс, отмена,
   продолжение с места остановки и инструкция «Настроить компьютер». */
(() => {
  let watching = false, current = null, agent = null, agentTimer = 0;
  const activeSeen = new Set();
  // У каждого языка своя сборка: русская — под прежним ключом, английская — с суффиксом «:en».
  const exportKey = (sid, aid, lang = S.lang) => `offline-export:${sid}:${aid}${lang === 'en' ? ':en' : ''}`;
  const key = () => S.story && exportKey(S.story.id, S.viewedAnimId);
  const LANG_NAME = {ru: 'русское', en: 'английское'};
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
  const terminal = job => ['done', 'error', 'cancelled', 'interrupted'].includes(job.status);
  const stopped = job => ['error', 'cancelled', 'interrupted'].includes(job.status);
  const target = () => localStorage.getItem('export-target') === 'pc' ? 'pc' : 'server';
  const plural = (n, one, few, many) => { const m = n % 10, h = n % 100; return m === 1 && h !== 11 ? one : m >= 2 && m <= 4 && (h < 10 || h >= 20) ? few : many; };
  window.exportState = () => current;
  const code = text => `<span class="cmd-row"><code>${esc(text)}</code><button type="button" class="icon-btn" data-copy="${esc(text)}" aria-label="Скопировать команду">${icon('copy')}</button></span>`;

  /* ---------- где собирать ---------- */
  const place = document.createElement('div');
  place.className = 'render-target';
  place.innerHTML = `<span class="render-target-label">Где собирать</span>
    <div class="segmented" role="radiogroup" aria-label="Где собирать видео">
      <button type="button" role="radio" data-target="server">${icon('server')}<span>Сервер</span></button>
      <button type="button" role="radio" data-target="pc">${icon('pc')}<span>Мой ПК</span></button>
    </div>
    <p id="agentStatus" class="agent-status tiny" role="status" hidden></p>
    <div id="agentQuick" class="agent-quick" hidden></div>
    <a id="btnSetupPc" class="btn btn-ghost btn-sm" href="/settings/computer" data-route data-scroll="agentCard" hidden>Настройка ПК — «Настройки» → «Компьютер»</a>`;
  $('.render-box').prepend(place);
  function label() {
    const pc = target() === 'pc';
    const both = !!S.story && storyLanguages().length > 1;
    $('#btnRender').textContent = (both ? 'Собрать 2 видео: RU + EN' : 'Собрать видео') + (pc ? ' на ПК' : ' на сервере');
    $$('[data-target]', place).forEach(b => b.setAttribute('aria-checked', String(b.dataset.target === target())));
    $('#btnSetupPc').hidden = !pc;
    renderAgent();
  }
  place.addEventListener('click', e => {
    const choice = e.target.closest('[data-target]');
    if (!choice) return;
    localStorage.setItem('export-target', choice.dataset.target);
    label();
    if (choice.dataset.target === 'pc') pollAgent();
  });
  place.addEventListener('keydown', e => {
    if (!e.target.closest('[data-target]') || !['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
    e.preventDefault();
    const next = target() === 'pc' ? 'server' : 'pc';
    localStorage.setItem('export-target', next); label();
    place.querySelector(`[data-target="${next}"]`).focus();
    if (next === 'pc') pollAgent();
  });
  const FOLDER = '%USERPROFILE%\\StoryStudioRender';
  // Одна команда для cmd: сама переходит в папку агента и запускает start-agent.bat.
  const quickCmd = () => agent?.quickStart || `cd /d "${FOLDER}" && start-agent.bat`;
  const folderOf = () => agent?.installDir || FOLDER;
  const known = () => !!(agent?.tokenSet && (agent.connectedBefore || agent.lastSeen));
  function renderAgent() {
    renderAgentCard();
    const line = $('#agentStatus'), quick = $('#agentQuick');
    line.hidden = target() !== 'pc';
    quick.hidden = line.hidden || !agent || agent.online || !known();
    if (!quick.hidden && !quick.dataset.cmd) {
      quick.dataset.cmd = quickCmd();
      quick.innerHTML = `<span class="muted tiny">Всё уже установлено? Win+R → cmd → вставьте команду:</span>${code(quickCmd())}`;
    }
    if (line.hidden) return;
    if (!agent) { line.innerHTML = '<span class="agent-dot"></span>Проверяем компьютер…'; return; }
    const info = agent.info || {};
    if (agent.online) {
      const bits = [`ПК «${info.name || 'ПК'}» в сети`];
      if (info.workers) bits.push(`${info.workers} ${plural(info.workers, 'поток', 'потока', 'потоков')}`);
      if (info.gpu) bits.push(info.gpu);
      if (agent.busy) bits.push('собирает видео');
      line.innerHTML = `<span class="agent-dot on"></span>${esc(bits.join(' · '))}`;
    } else if (known()) line.innerHTML = '<span class="agent-dot"></span>ПК не в сети — запустите агента одной командой ниже';
    else line.innerHTML = '<span class="agent-dot"></span>Компьютер ещё не подключён — «Настройки» → «Компьютер» → «Настроить компьютер»';
  }

  /* «Настройки» → «Компьютер»: агент сборки, публикации и прогрева — шаги подключения с отметками
     (установлен → запущен → версия → браузер), быстрый запуск, установка и ключ. */
  const agentCard = document.querySelector('#agentCard');
  let agentCardHtml = '';
  function renderAgentCard() {
    if (!agentCard) return;
    const info = agent?.info || {}, deps = info.deps, online = !!agent?.online, installed = known();
    const nav = window.SettingsNav;
    if (nav && agent) {
      if (online) nav.status('computer', `в сети · ${info.name || 'ПК'}`, 'ok');
      else if (installed) nav.status('computer', 'не в сети — запустите агента', 'warn');
      else nav.status('computer', 'не подключён');
    }
    const fresh = online && !!info.version && info.version === agent.agentVersion;
    const bits = [info.os, info.workers ? `${info.workers} ${plural(info.workers, 'поток', 'потока', 'потоков')} рендера` : '', info.gpu, agent?.busy ? 'сейчас собирает видео' : ''].filter(Boolean);
    // Шаги подключения по порядку: что уже сделано и что делать дальше.
    const steps = !agent ? [['wait', 'Проверяем компьютер…', '']] : [
      [installed ? 'done' : 'todo', installed ? 'Агент установлен' : 'Установите агента',
        installed ? `Папка на ПК: ${folderOf()}. Команды установки и запуска — кнопка «Настроить компьютер» ниже.` : 'Кнопка «Настроить компьютер» ниже покажет команды по шагам: Python и FFmpeg, скачивание агента, зависимости. Это делается один раз.'],
      [online ? 'done' : installed ? 'warn' : 'todo', online ? `Агент запущен — ПК «${info.name || 'ПК'}» в сети` : 'Запустите агента',
        online ? bits.join(' · ') : installed ? 'ПК не в сети. Выполните на нём команду быстрого запуска (ниже) и не закрывайте окно агента.' : 'После установки запустите start-agent.bat и не закрывайте его окно.'],
      [fresh ? 'done' : online ? 'wait' : 'todo', fresh ? 'Версия агента актуальная' : online ? 'Агент обновляется до версии сервера' : 'Агент обновляется сам',
        fresh ? `Версия ${info.version}. Обновления агент скачивает сам.` : online ? `На ПК версия ${info.version || '—'}, на сервере ${agent.agentVersion}. Обычно это меньше минуты; задания агент возьмёт после обновления. Если строка не меняется несколько минут — посмотрите окно агента на ПК.` : 'Новую версию он скачивает с сервера при запуске — переустанавливать не нужно.'],
      [online && deps?.ok ? 'done' : online && deps && deps.status === 'error' ? 'warn' : online ? 'wait' : 'todo',
        online && deps?.ok ? 'Браузер на ПК готов' : online && deps && deps.status === 'error' ? 'Браузер на ПК не готов' : 'Браузер на ПК',
        online && deps?.ok ? `Playwright ${deps.playwright || ''}, ${deps.chrome ? 'Google Chrome' : 'Chromium'} — для сборки видео, входа, публикации и прогрева.`
          : online && deps && deps.status === 'error' ? `${deps.message || 'Причина — в карточке «Браузер на ПК» ниже.'}` : 'Агент проверяет и доустанавливает его сам при запуске и перед каждым заданием.'],
    ];
    const mark = { done: '✓', warn: '!', wait: '…', todo: '' };
    const html = `
      <h3>Агент на ПК <span class="muted tiny">сборка видео «Мой ПК», вход в аккаунты, публикация и прогрев в браузере ПК</span></h3>
      <ol class="setup-check">${steps.map(([state, title, text], index) => `<li data-state="${state}"><i aria-hidden="true">${mark[state] || index + 1}</i><span><b>${esc(title)}</b>${text ? `<small>${esc(text)}</small>` : ''}</span></li>`).join('')}</ol>
      ${installed && !online ? `<div class="agent-quick"><span class="muted tiny">Быстрый запуск (всё уже установлено, например после перезагрузки): Win+R → cmd → вставьте команду:</span>${code(quickCmd())}</div>` : ''}
      <div class="row-btns">
        <button type="button" class="btn ${installed ? 'btn-ghost' : 'btn-primary'} btn-sm" data-agent-setup>Настроить компьютер</button>
        ${agent?.tokenSet ? '<button type="button" class="btn btn-ghost btn-sm" data-agent-regenerate>Создать новый ключ</button>' : ''}
      </div>
      <p class="muted tiny">Агент сам забирает задания с сервера — порты дома открывать не нужно. За раз он выполняет одно задание: сборку, публикацию или прогрев. Новый ключ отключит старый: агента нужно будет скачать заново (шаг 2 установки).</p>`;
    // Опрос идёт каждые 5 секунд: без изменений карточку не трогаем, чтобы не сбрасывать выделенный текст команды.
    if (agentCardHtml !== html) { agentCard.innerHTML = html; agentCardHtml = html; }
  }
  agentCard?.addEventListener('click', async e => {
    if (e.target.closest('[data-agent-setup]')) return setup(false);
    if (e.target.closest('[data-agent-regenerate]') && await uiConfirm('Старый ключ перестанет работать, и агент на ПК отключится, пока вы не скачаете его заново (шаг 2).', {title: 'Создать новый ключ?', ok: 'Создать ключ', danger: true})) setup(true);
  });
  async function pollAgent() {
    clearTimeout(agentTimer);
    const onVideo = target() === 'pc' && S.tab === 'content' && S.step === 7;
    if ((!onVideo && S.tab !== 'settings') || document.hidden) return;
    try { agent = await api('/api/agent/status'); } catch { agent = null; }
    renderAgent();
    agentTimer = setTimeout(pollAgent, 5000);
  }
  window.addEventListener('studio-context', () => { if (S.step === 7) pollAgent(); else clearTimeout(agentTimer); });
  const settingsTab = document.querySelector('.tab[data-tab="settings"]');
  if (settingsTab) new MutationObserver(() => { if (S.tab === 'settings') pollAgent(); }).observe(settingsTab, {attributes: true, attributeFilter: ['class']});
  document.addEventListener('visibilitychange', () => { if (!document.hidden) pollAgent(); });

  /* ---------- «Настроить компьютер» ---------- */
  function quickStart(folder, open) {
    const shell = folder.replace('%USERPROFILE%', '$env:USERPROFILE');
    return `<div class="setup-quick${open ? ' setup-quick-main' : ''}">
        <b>${open ? 'Быстрый запуск — всё уже установлено' : 'Потом, например после перезагрузки, — одна команда'}</b>
        <p class="muted tiny">Win+R → <b>cmd</b> → Enter и вставьте команду: она сама перейдёт в папку агента и запустит start-agent.bat. Повторно скачивать и устанавливать ничего не нужно — обновления агент берёт сам.</p>
        ${code(`cd /d "${folder}" && start-agent.bat`)}
        <p class="muted tiny">В PowerShell или «Терминале Windows»:</p>${code(`& "${shell}\\start-agent.bat"`)}
        <p class="muted tiny">Без консоли: Win+R → вставьте путь → Enter:</p>${code(`"${folder}\\start-agent.bat"`)}
      </div>`;
  }
  async function setup(regenerate = false) {
    let data;
    try { data = await api('/api/agent/token', {method: 'POST', body: {regenerate}}); }
    catch (e) { return toast(e.message, 'err'); }
    if (!regenerate) agent = await api('/api/agent/status').catch(() => agent);
    const origin = location.origin, folder = folderOf(), ready = !regenerate && known();
    const steps = [
      ['Установите Python и FFmpeg — один раз', ['winget install -e --id Python.Python.3.12', 'winget install -e --id Gyan.FFmpeg']],
      ['Закройте окно cmd и откройте новое, чтобы заработали команды py и ffmpeg. Скачайте агента', [`mkdir "${folder}"`, `cd /d "${folder}"`, `curl -fL -H "Authorization: Bearer ${data.token}" -o agent.zip "${origin}/api/agent/package?server=${origin}"`, 'tar -xf agent.zip']],
      ['Установите зависимости — займёт несколько минут', ['py -3.12 -m venv .venv', '.venv\\Scripts\\python -m pip install -r requirements-agent.txt', '.venv\\Scripts\\python -m playwright install chromium']],
      ['Запустите агента и не закрывайте его окно', ['start-agent.bat']],
      ['По желанию: запускать агента при входе в Windows', [`echo start "" /min "${folder}\\start-agent.bat" > "%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\Startup\\story-studio-agent.bat"`]],
    ];
    // Шаги 2–4 одной строкой: в cmd «&&» останавливает цепочку на первой ошибке.
    const all = [`mkdir "${folder}" 2>nul`, ...steps[1][1].slice(1), ...steps[2][1], ...steps[3][1]].join(' && ').replace(' 2>nul && ', ' 2>nul & ');
    const insecure = location.protocol !== 'https:' && !['localhost', '127.0.0.1'].includes(location.hostname);
    const install = `<ol class="setup-steps">${steps.map(([title, list]) => `<li><b>${esc(title)}</b>${list.map(code).join('')}</li>`).join('')}</ol>
        <div class="row-btns"><button type="button" class="btn btn-ghost btn-sm" data-copy="${esc(all)}">${icon('copy')} Шаги 2–4 одной командой</button><button type="button" class="btn btn-ghost btn-sm" data-regenerate>Создать новый ключ</button></div>
        <p class="muted tiny">Ключ в команде даёт доступ только к сборке видео. Новый ключ отключит старый: на ПК нужно будет заново выполнить шаг 2.</p>`;
    uiDialog({
      title: ready ? 'Запустить агента на ПК' : 'Настроить компьютер',
      wide: true,
      ok: 'Готово',
      cancel: '',
      html: `<p>Агент — небольшая программа на Python. Он сам забирает задания с сервера и собирает видео на этом ПК. Готовый MP4 сохраняется <b>только на компьютере</b> — в папку «Видео\\StoryStudio»; на сервер видео не загружается. Порты дома открывать не нужно.</p>
        ${insecure ? '<p class="setup-warning">Сайт открыт по http: ключ компьютера передаётся без шифрования. Подключайте ПК из домашней сети или через Tailscale.</p>' : ''}
        ${ready
          ? `${quickStart(folder, true)}<details class="setup-full"><summary>Полная установка — первый раз или на другом компьютере</summary><p class="muted tiny">Выполните команды по порядку в <b>cmd</b> (Win+R → cmd).</p>${install}</details>`
          : `<p>Выполните команды по порядку в <b>cmd</b> (Win+R → cmd).</p>${install}${quickStart(folder, false)}`}`,
    });
  }
  document.addEventListener('click', async e => {
    const copy = e.target.closest('[data-copy]');
    if (copy) {
      const text = copy.dataset.copy;
      try { await navigator.clipboard.writeText(text); }
      catch {
        const area = document.createElement('textarea'); area.value = text;
        (copy.closest('dialog') || document.body).append(area); area.select(); document.execCommand('copy'); area.remove();
      }
      if (!copy.classList.contains('copied')) {
        const html = copy.innerHTML, aria = copy.getAttribute('aria-label');
        copy.classList.add('copied');
        copy.innerHTML = copy.classList.contains('icon-btn') ? icon('check') : `${icon('check')} Скопировано`;
        if (aria) copy.setAttribute('aria-label', 'Скопировано');
        setTimeout(() => { copy.classList.remove('copied'); copy.innerHTML = html; if (aria) copy.setAttribute('aria-label', aria); }, 1500);
      }
      return;
    }
    const regenerate = e.target.closest('[data-regenerate]');
    if (regenerate) {
      regenerate.closest('dialog')?.close('cancel');
      if (await uiConfirm('Старый ключ перестанет работать, и агент на ПК отключится, пока вы не скачаете его заново (шаг 2).', {title: 'Создать новый ключ?', ok: 'Создать ключ', danger: true})) setup(true);
    }
  });

  /* ---------- два видео: русское и английское ---------- */
  const langBox = document.createElement('div');
  langBox.className = 'export-langs'; langBox.hidden = true;
  $('#exportDownload').after(langBox);
  const builds = new Map();   // «sid:aid:lang» → последнее известное состояние сборки
  let langTimer = 0;
  const slot = (sid, aid, lang) => `${sid}:${aid}:${lang}`;
  function remember(job) {
    if (!job?.id) return;
    builds.set(slot(job.storyId, job.animationId, job.lang === 'en' ? 'en' : 'ru'), job);
    renderLangs();
    window.dispatchEvent(new CustomEvent('export-status'));
  }
  function langRow(lang) {
    const job = builds.get(slot(S.story.id, S.viewedAnimId, lang));
    const title = `<b>${lang === 'en' ? 'EN' : 'RU'} · ${LANG_TITLE[lang]}</b>`;
    if (!job) return `<div class="export-lang" data-state="none">${title}<span class="muted tiny">ещё не собрано</span></div>`;
    const percent = job.status === 'done' ? 100 : Math.round(Math.min(95, (job.completedFrames || 0) / Math.max(1, job.totalFrames || 1) * 90));
    let tail = `<span class="muted tiny">${esc(job.message || '')}</span>`;
    if (job.status === 'done' && job.target === 'pc') tail = `<span class="muted tiny">на ПК: ${esc(job.savedPath || 'Видео\\StoryStudio')}</span>`;
    else if (job.status === 'done' && job.url) tail = `<a class="btn btn-ghost btn-sm" href="${esc(job.url)}" download="${esc(job.filename || '')}" data-lang-download="${esc(job.id)}">Скачать ${esc(job.filename || '')}</a>`;
    else if (job.status === 'done') tail = '<span class="muted tiny">готово, файл уже скачан</span>';
    else if (!terminal(job)) tail = `<span class="pub-bar"><i style="width:${percent}%"></i></span><span class="muted tiny">${percent}% · ${esc(job.message || '')}</span>`;
    return `<div class="export-lang" data-state="${esc(job.status)}">${title}${tail}</div>`;
  }
  function renderLangs() {
    const show = !!S.story && !!S.viewedAnimId && storyLanguages().length > 1;
    langBox.hidden = !show;
    if (!show) return;
    langBox.innerHTML = '<p class="muted tiny">Два видео — по одному на язык. Переключатель RU | EN открывает каждое в плеере.</p>' + storyLanguages().map(langRow).join('');
  }
  async function refreshLangs() {
    clearTimeout(langTimer);
    if (!S.story || !S.viewedAnimId) return renderLangs();
    const sid = S.story.id, aid = S.viewedAnimId;
    for (const lang of storyLanguages()) {
      const jid = localStorage.getItem(exportKey(sid, aid, lang));
      if (!jid) continue;
      const job = await api(`/api/stories/${sid}/exports/${jid}`).catch(() => null);
      if (job) remember(job); else localStorage.removeItem(exportKey(sid, aid, lang));
    }
    renderLangs();
    const active = storyLanguages().some(lang => { const job = builds.get(slot(sid, aid, lang)); return job && !terminal(job); });
    if (active && S.story?.id === sid) langTimer = setTimeout(refreshLangs, 3000);
  }
  langBox.addEventListener('click', e => {
    const link = e.target.closest('[data-lang-download]');
    if (!link) return;
    // Ссылка одноразовая: после скачивания сервер удаляет файл.
    setTimeout(() => { link.replaceWith(Object.assign(document.createElement('span'), {className: 'muted tiny', textContent: 'скачивание началось — файл удалится с сервера'})); }, 300);
  });
  /** Готовые сборки ролика по языкам — для шага «Публикация». */
  window.exportStates = () => {
    if (!S.story || !S.viewedAnimId) return {};
    return Object.fromEntries(storyLanguages().map(lang => [lang, builds.get(slot(S.story.id, S.viewedAnimId, lang)) || null]));
  };
  window.addEventListener('speech-languages', () => { label(); refreshLangs(); });
  window.addEventListener('speech-language-change', () => { label(); renderLangs(); });

  /* ---------- прогресс сборки ---------- */
  function show(job) {
    current = job;
    remember(job);
    const percent = job.status === 'done' ? 100 : Math.min(95, (job.completedFrames || 0) / Math.max(1, job.totalFrames || 1) * 90);
    const active = !terminal(job);
    $('#renderStatus').textContent = job.message;
    $('#renderBar').style.width = `${percent}%`;
    $('#btnStopRender').hidden = !active;
    $('#btnRender').disabled = active;
    $('#btnResumeRender').hidden = !stopped(job);
    $('#btnResumeRender').textContent = job.target === 'pc' ? 'Продолжить на ПК' : 'Продолжить с места остановки';
    $('#btnServerRender').hidden = !(job.target === 'pc' && (job.status === 'waiting' || stopped(job)));
    const link = $('#exportDownload'), saved = $('#exportSaved');
    link.hidden = true; saved.hidden = true;
    if (job.status === 'done' && job.target === 'pc') {
      // Ролик есть только на ПК: показываем, куда он сохранён.
      saved.innerHTML = job.savedPath
        ? `<span class="muted tiny">Файл на компьютере «${esc(job.agent || 'ПК')}»:</span>${code(job.savedPath)}`
        : '<span class="muted tiny">Файл сохранён на компьютере в папку «Видео\\StoryStudio».</span>';
      saved.hidden = false;
    } else if (job.status === 'done' && job.url) {
      // MP4 серверной сборки временный: одно скачивание — и файл удаляется с сервера.
      link.href = job.url; link.download = job.filename; link.hidden = false;
    }
    const name = `Видео ч.${job.part || $('#animPart').value}${storyLanguages().length > 1 ? ' ' + (job.lang === 'en' ? 'EN' : 'RU') : ''}`;
    if (active) {
      activeSeen.add(job.id);
      TaskStatus.progress('export', job.status === 'waiting' ? `${name} · ждёт ПК` : name, job.status === 'waiting' ? null : percent);
    } else if (activeSeen.delete(job.id)) {
      if (job.status === 'done') TaskStatus.done('export', `${name} готово`);
      else if (job.status === 'cancelled') TaskStatus.clear('export');
      else TaskStatus.fail('export', `${name}: сборка остановлена`);
    }
    window.dispatchEvent(new CustomEvent('export-status'));
  }
  async function watch(sid, aid, jid) {
    if (watching) return;
    watching = true;
    const lang = S.lang;
    try {
      while (S.story?.id === sid && S.viewedAnimId === aid && S.lang === lang) {
        const job = await api(`/api/stories/${sid}/exports/${jid}`);
        // Сообщаем о готовности, только если сборка шла на наших глазах, а не при каждом открытии шага.
        const wasActive = activeSeen.has(job.id);
        show(job);
        if (terminal(job)) {
          if (job.status === 'done' && wasActive) {
            toast(job.target === 'pc' ? `Видео готово и сохранено на ПК${job.savedPath ? ': ' + job.savedPath : ''}`
              : 'Видео готово. Нажмите «Скачать» — после скачивания файл удалится с сервера.', 'ok', 9000);
          }
          return;
        }
        await delay(1500);
      }
    } catch (e) {
      $('#renderStatus').textContent = `Не удалось получить статус: ${e.message}. Сборка продолжается — обновите страницу позже.`;
      $('#btnRender').disabled = false;
    } finally { watching = false; }
  }
  const delay2 = ms => new Promise(resolve => setTimeout(resolve, ms));
  /** Плеер открытого языка готов к сборке: анимация подогнана под его озвучку, субтитры его языка. */
  async function settled(timeout = 180000) {
    const end = Date.now() + timeout;
    while (Date.now() < end) {
      const w = previewWindow();
      if (w?.STA_TIMELINE_ERROR) throw Error(w.STA_TIMELINE_ERROR_TEXT || 'Анимация не подстроилась под голос');
      if (w && typeof w.STA_RENDER === 'function' && w.STA_TIMELINE_FINAL && !w.STA_TIMELINE_PENDING) { await delay2(400); return w; }
      await delay2(200);
    }
    throw Error('Плеер не успел подготовить ролик — попробуйте ещё раз');
  }
  /** Запускает сборку ролика открытого языка: его озвучка, его тайминги и его субтитры. */
  async function submit(w, sid, aid, where) {
    const lang = S.lang;
    const tracks = {}, voiceVolumes = {};
    for (const cue of S.cues) {
      const track = (S.story.voiceTracks || []).find(t => t.ok && t.animId === aid && trackLang(t) === lang && t.cueKey === cue.key && t.voiceId === S.assign[cue.key]);
      if (track) tracks[cue.key] = track.id;
      voiceVolumes[cue.key] = effectiveCueVolume(cue.key);
    }
    const audioProject = structuredClone(window.audioProject?.() || {});
    audioProject.musicVolume = +$('#musicVolume').value;
    audioProject.effectsVolume = +$('#effectsVolume').value;
    const job = await api(`/api/stories/${sid}/exports`, {method: 'POST', body: {
      animationId: aid, duration: +$('#seek').max, cues: S.cues, timeMap: w.STA_TIME_MAP || [],
      subtitles: w.__subtitleLayer?.settings || {enabled: false}, tracks, voiceVolumes, audioProject, target: where, lang,
    }});
    localStorage.setItem(exportKey(sid, aid, lang), job.id);
    activeSeen.add(job.id);
    remember(job);
    return job;
  }
  async function running(sid, aid, lang) {
    const saved = localStorage.getItem(exportKey(sid, aid, lang));
    if (!saved) return null;
    const previous = await api(`/api/stories/${sid}/exports/${saved}`).catch(() => null);
    return previous && !terminal(previous) ? previous : null;
  }
  $('#btnRender').onclick = async () => {
    if (!S.story || !S.viewedAnimId || !S.animHtml) return toast('Откройте сохранённую анимацию', 'warn');
    const w = previewWindow();
    if (!w || typeof w.STA_RENDER !== 'function' || w.STA_TIMELINE_PENDING || w.STA_TIMELINE_ERROR) {
      return toast('Дождитесь, пока анимация подстроится под голос', 'warn');
    }
    if (watching) return;
    const sid = S.story.id, aid = S.viewedAnimId, where = target();
    // Отмечены оба языка — собираются два ролика: русский и английский, каждый со своей озвучкой и субтитрами.
    const langs = storyLanguages(), original = S.lang, order = [original, ...langs.filter(l => l !== original)].filter(l => langs.includes(l));
    for (const lang of order) {
      const voice = window.voiceReadiness?.(lang) || {total: 0, ok: 0};
      if (voice.total && voice.ok < voice.total) {
        const title = langs.length > 1 ? `${LANG_TITLE[lang]}: ` : '';
        const text = voice.ok ? `${title}озвучено ${voice.ok} из ${voice.total} реплик — остальные прозвучат без голоса.` : `${title}в видео не будет голоса: реплики ещё не озвучены.`;
        if (!(await uiConfirm(text, {title: 'Собрать видео без озвучки?', ok: 'Собрать без голоса'}))) return;
      }
    }
    if (where === 'pc') {
      agent = await api('/api/agent/status').catch(() => agent);
      renderAgent();
      if (!agent?.online && !(await uiConfirm('Компьютер сейчас не в сети. Задание подождёт: сборка начнётся, как только вы запустите start-agent.bat. Если ПК так и не появится, видео можно доделать на сервере.', {title: 'Отправить на ПК?', ok: 'Отправить на ПК'}))) return;
    }
    playing = false; cancelAnimationFrame(rafId); stopPreviewAudio(); w.STA_AUDIO?.pause?.();
    $('#btnPlay').textContent = '▶';
    $('#btnRender').disabled = true;
    let firstJob = null;
    try {
      for (const lang of order) {
        if (S.lang !== lang) {
          $('#renderStatus').textContent = `Готовим ${LANG_NAME[lang]} видео: озвучка и субтитры ${LANG_TITLE[lang]}…`;
          await window.speechLanguage.open(lang);
        }
        if (S.story?.id !== sid || S.viewedAnimId !== aid || S.lang !== lang) throw Error('Ролик или язык сменился во время запуска сборки');
        const active = await running(sid, aid, lang);
        if (active) { firstJob ||= active; continue; }
        const ready = await settled();
        playing = false; cancelAnimationFrame(rafId); stopPreviewAudio(); ready.STA_AUDIO?.pause?.();
        const job = await submit(ready, sid, aid, where);
        firstJob ||= job;
      }
      if (order.length > 1) toast(`Запущены две сборки: русское и английское видео${where === 'pc' ? ' — на ПК' : ''}. Переключатель RU | EN показывает каждую.`, 'ok', 9000);
    } catch (e) {
      $('#renderStatus').textContent = 'Сборка не запущена: ' + e.message;
      $('#btnRender').disabled = false;
      toast(e.message, 'err', 9000);
    } finally {
      if (S.story?.id === sid && S.viewedAnimId === aid && S.lang !== original && storyLanguages().includes(original)) await window.speechLanguage.open(original);
    }
    if (!firstJob || S.story?.id !== sid || S.viewedAnimId !== aid) return;
    const mine = localStorage.getItem(key());
    $('#exportDownload').hidden = true; $('#exportSaved').hidden = true;
    if (mine) await watch(sid, aid, mine);
  };
  $('#btnStopRender').onclick = async () => {
    if (!current) return;
    try { show(await api(`/api/stories/${current.storyId}/exports/${current.id}/cancel`, {method: 'POST'})); }
    catch (e) { toast(e.message, 'err'); }
  };
  const resume = document.createElement('button');
  resume.id = 'btnResumeRender'; resume.className = 'btn btn-ghost'; resume.hidden = true;
  resume.textContent = 'Продолжить с места остановки';
  const server = document.createElement('button');
  server.id = 'btnServerRender'; server.className = 'btn btn-ghost'; server.hidden = true;
  server.textContent = 'Доделать на сервере';
  $('#btnStopRender').after(resume, server);
  async function proceed(where) {
    if (!current || (watching && where !== 'server')) return;
    try {
      const job = await api(`/api/stories/${current.storyId}/exports/${current.id}/resume`, {method: 'POST', body: where ? {target: where} : {}});
      show(job);
      await watch(job.storyId, job.animationId, job.id);
    } catch (e) { toast(e.message, 'err'); }
  }
  $('#exportDownload').addEventListener('click', () => {
    // Ссылка одноразовая: после скачивания сервер удаляет файл.
    $('#renderStatus').textContent = 'Скачивание началось. Когда файл скачается, он удалится с сервера.';
    setTimeout(() => { $('#exportDownload').hidden = true; }, 300);
  });
  resume.onclick = () => proceed(null);
  server.onclick = () => proceed('server');
  window.addEventListener('studio-player-ready', async () => {
    // Ждём, пока закончится опрос прошлого ролика, затем восстанавливаем сохранённую сборку.
    const sid = S.story?.id, aid = S.viewedAnimId, jid = key() && localStorage.getItem(key());
    current = null;
    $('#btnStopRender').hidden = true; $('#btnResumeRender').hidden = true; $('#btnServerRender').hidden = true;
    $('#exportDownload').hidden = true; $('#exportSaved').hidden = true; $('#renderBar').style.width = '0%';
    while (watching) await delay(100);
    refreshLangs();
    if (jid && S.story?.id === sid && S.viewedAnimId === aid) await watch(sid, aid, jid);
  });
  window.addEventListener('audio-timeline-ready', () => {
    if (current && current.storyId === S.story?.id && current.animationId === S.viewedAnimId) setTimeout(() => show(current), 0);
  });
  label();
})();
