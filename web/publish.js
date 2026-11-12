/* Шаг 10 «Публикация» (необязательный): YouTube Shorts и TikTok через браузер на ПК пользователя.
   Вход — обычное окно сайта на ПК (агент запоминает сессию в своём профиле браузера),
   перед каждой публикацией агент проверяет, что сессия жива. Shorts — до 3:00 (иначе обрезаем конец
   с согласия пользователя), TikTok — всегда целиком.
   На каждой площадке можно подключить два аккаунта (youtube / youtube2, tiktok / tiktok2): у каждого
   свой профиль браузера на ПК, своё название и описание и своё видео — русское или английское. */
(() => {
  const SHORTS_MAX = 180;
  const TRIM_MARGIN = 0.1;
  const FPS = 60;
  const panel = document.querySelector('[data-panel="publish"]');
  if (!panel) return;

  const CHANNELS = ['youtube', 'youtube2', 'tiktok', 'tiktok2'];
  const platformOf = ch => (ch.startsWith('youtube') ? 'youtube' : 'tiktok');
  const number = ch => (ch.endsWith('2') ? 2 : 1);
  const SITE = { youtube: 'YouTube', tiktok: 'TikTok' };
  const LABEL = { youtube: 'YouTube Shorts', tiktok: 'TikTok' };
  const channelName = ch => `${SITE[platformOf(ch)]} ${number(ch)}`;
  const channelLabel = ch => `${LABEL[platformOf(ch)]} · аккаунт ${number(ch)}`;
  const STATE_TEXT = { waiting: 'Ждём ПК', running: 'Публикуем', done: 'Готово', error: 'Ошибка', cancelled: 'Отменено' };
  const ACCOUNT_TEXT = { none: 'вход не выполнен', ok: 'вход выполнен', expired: 'сессия истекла', error: 'не удалось проверить' };
  const COMMAND_TEXT = { login: 'Идёт вход', check: 'Проверяем сессию', logout: 'Выходим' };
  const YT_PRIVACY = ['private', 'unlisted', 'public'];
  const TT_PRIVACY = ['everyone', 'friends', 'self'];
  const PREFS_KEY = 'publish-prefs';

  const part = () => +(document.querySelector('#animPart')?.value || 1);
  const clock = s => { s = Math.max(0, Math.round(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
  const cutText = s => (s >= 60 ? clock(s) : `${Math.max(0.1, Math.round(s * 10) / 10).toString().replace('.', ',')} с`);
  const mb = n => `${Math.max(1, Math.round(n / 1048576))} МБ`;
  const when = ts => new Date((ts || 0) * 1000).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });

  /** Что уйдёт на каждую площадку: Shorts — до 3:00 (иначе обрезка конца), TikTok — всегда целиком. */
  function plan(duration, limit = SHORTS_MAX) {
    const over = duration > limit + 1e-6;
    return { over, cut: over ? duration - limit : 0, youtube: over ? limit - TRIM_MARGIN : duration, tiktok: duration };
  }
  window.publishPlan = plan;

  // source — выбор пользователя; пока он не выбирал, берутся сборки (если они есть), иначе файл.
  const st = { status: null, jobs: [], key: '', source: 'build', picked: false, file: null, fileMeta: null, upload: null, trim: {},
    busy: false, poll: 0, statusPoll: 0 };
  let prefs = {};
  try { prefs = JSON.parse(localStorage.getItem(PREFS_KEY) || '{}') || {}; } catch { prefs = {}; }
  const savePrefs = () => { try { localStorage.setItem(PREFS_KEY, JSON.stringify(prefs)); } catch { /* хранилище недоступно */ } };
  const draftKey = () => `publish-draft:${S.story?.id}:${part()}`;
  const readDraft = () => { try { return JSON.parse(localStorage.getItem(draftKey()) || '{}') || {}; } catch { return {}; } };
  /* Как публиковать — один выбор для всех аккаунтов:
       server    — браузер сервера, ПК не нужен;
       pc-auto   — браузер ПК, агент сам нажимает «Опубликовать»;
       pc-manual — браузер ПК, агент заполняет форму, «Опубликовать» нажимает пользователь. */
  const METHODS = ['server', 'pc-auto', 'pc-manual'];
  const method = () => {
    if (METHODS.includes(prefs.method)) return prefs.method;
    // Прежние настройки: режим подтверждения и выбор «где» у аккаунтов.
    if (Object.entries(prefs).some(([key, value]) => key.startsWith('where:') && value === 'server')) return 'server';
    return prefs.confirm === 'manual' ? 'pc-manual' : 'pc-auto';
  };
  const confirmMode = () => (method() === 'pc-manual' ? 'manual' : 'auto');
  // Настройки аккаунтов запоминаются в браузере; первые аккаунты наследуют прежние галочки и доступ.
  const pref = (ch, name, fallback) => {
    const value = prefs[`${name}:${ch}`];
    if (value !== undefined) return value;
    if (number(ch) === 1) {
      const legacy = { on: platformOf(ch) === 'youtube' ? prefs.pubYt : prefs.pubTt, privacy: platformOf(ch) === 'youtube' ? prefs.pubYtPrivacy : prefs.pubTtPrivacy,
        kids: prefs.pubYtKids, aigc: prefs.pubTtAigc }[name];
      if (legacy !== undefined) return legacy;
    }
    return fallback;
  };
  const enabled = ch => pref(ch, 'on', number(ch) === 1) !== false;
  /** Где публиковать: браузер ПК (агент) или браузер сервера (сессия перенесена с ПК, ПК может быть выключен). */
  const whereOf = () => (method() === 'server' ? 'server' : 'pc');
  /** Язык видео аккаунта: по умолчанию первый аккаунт — русское, второй — английское (если отмечены оба языка). */
  function channelLang(ch) {
    const langs = S.story ? storyLanguages() : ['ru'];
    if (langs.length < 2) return langs[0];
    const value = pref(ch, 'lang', number(ch) === 2 ? 'en' : 'ru');
    return langs.includes(value) ? value : langs[0];
  }

  panel.innerHTML = `
    <div class="pub-head">
      <h2>Публикация <span class="pub-optional">необязательно</span></h2>
      <p class="muted">Последний шаг — по желанию. Ролик публикуется с вашего компьютера через обычный браузер: один раз войдите в аккаунты YouTube и TikTok, агент запомнит сессию и будет проверять её перед каждой публикацией. На каждой площадке можно подключить два аккаунта — у каждого своё описание и своё видео (например, русское и английское). Можно просто пропустить шаг — видео уже готово.</p>
    </div>
    <section class="card pub-card pub-accounts-mini">
      <div class="pub-mini-list" id="pubAccountsMini"></div>
      <span class="pub-agent" id="pubAgent"></span>
      <a class="btn btn-ghost btn-sm" href="/settings/accounts" data-route data-scroll="accountsCard">Вход и перенос на сервер — «Настройки» → «Аккаунты»</a>
    </section>
    <section class="card pub-card pub-source">
      <h3>Ролик</h3>
      <div class="pub-sources">
        <label class="pub-radio" id="pubSrcBuildRow"><input type="radio" name="pubSource" value="build"><span><b>Сборки с шага «Видео»</b><small id="pubSrcBuildInfo"></small></span></label>
        <label class="pub-radio"><input type="radio" name="pubSource" value="file"><span><b>Другой файл — один для всех аккаунтов</b><small id="pubSrcFileInfo"></small></span></label>
      </div>
      <input type="file" id="pubFile" accept="video/mp4,video/quicktime,.mp4,.mov" hidden>
      <div class="row-btns"><button class="btn btn-ghost btn-sm" type="button" id="pubPick">Выбрать MP4…</button></div>
      <div class="pub-rule" id="pubRule"></div>
    </section>
    <div class="pub-grid" id="pubChannels">${CHANNELS.map(channelCard).join('')}</div>
    <section class="card pub-card pub-method">
      <h3>Как публиковать?</h3>
      <div class="pub-methods" id="pubMethod" role="radiogroup" aria-label="Как публиковать">
        <label class="pub-radio"><input type="radio" name="pubMethod" value="server"><span><b>Сервер, без ПК</b><small>Сервер сам всё сделает в своём браузере. ПК может быть выключен.</small></span></label>
        <label class="pub-radio"><input type="radio" name="pubMethod" value="pc-auto"><span><b>ПК, агент сам</b><small>Агент на ПК сам загрузит ролик и нажмёт «Опубликовать».</small></span></label>
        <label class="pub-radio"><input type="radio" name="pubMethod" value="pc-manual"><span><b>ПК, вы сами</b><small>Агент заполнит форму, а «Опубликовать» нажмёте вы в окне на ПК.</small></span></label>
      </div>
      <p class="pub-method-note tiny" id="pubMethodNote"></p>
    </section>
    <div class="pub-actions">
      <button class="btn btn-primary" type="button" id="pubStart">Опубликовать</button>
      <span class="muted tiny" id="pubHint"></span>
    </div>
    <div class="pub-progress" id="pubUpload" hidden><span class="pub-bar"><i></i></span><span class="pub-upload-text"></span></div>
    <section class="pub-jobs" id="pubJobs"></section>`;

  function channelCard(ch) {
    const yt = platformOf(ch) === 'youtube';
    const texts = yt
      ? `<label class="field"><span>Название · до 100 символов</span><input data-text="title" maxlength="100" autocomplete="off"></label>
         <label class="field"><span>Описание и хэштеги этого аккаунта</span><textarea data-text="description" rows="3" maxlength="4800" placeholder="#история #мистика"></textarea></label>
         <p class="muted tiny">К описанию автоматически добавится #Shorts.</p>`
      : `<label class="field"><span>Подпись этого аккаунта · до 4000 символов</span><textarea data-text="caption" rows="4" maxlength="4000" placeholder="Название, описание и #хэштеги"></textarea></label>`;
    const options = yt
      ? `<label class="field"><span>Доступ</span><select data-opt="privacy"><option value="private">Ограниченный</option><option value="unlisted">По ссылке</option><option value="public">Открытый</option></select></label>
         <label class="pub-check"><input type="checkbox" data-opt="kids"> Ролик снят для детей</label>`
      : `<label class="field"><span>Кто увидит ролик</span><select data-opt="privacy"><option value="everyone">Все</option><option value="friends">Друзья</option><option value="self">Только я</option></select></label>
         <label class="pub-check"><input type="checkbox" data-opt="aigc"> Метка «Создано ИИ»</label>`;
    return `<section class="card pub-card pub-platform" data-channel="${ch}" data-platform="${platformOf(ch)}">
      <header class="pub-platform-head"><label class="pub-check pub-check-lg"><input type="checkbox" data-opt="on"><b>${channelLabel(ch)}</b></label><span class="pub-account" data-badge></span></header>
      <label class="field pub-lang"><span>Видео</span><select data-opt="lang"><option value="ru">Русское (RU)</option><option value="en">Английское (EN)</option></select></label>
      <div data-trim></div>
      <div class="pub-options" data-options>${texts}${options}</div>
    </section>`;
  }

  /* «Настройки» → «Аккаунты»: путь подключения (ПК на связи → вход → перенос на сервер) и карточка
     «Аккаунты YouTube и TikTok» — вход, проверка, выход и перенос сессии на сервер. */
  const accountsCard = document.querySelector('#accountsCard');
  const accountsPath = document.querySelector('#accountsPath');
  if (accountsCard) {
    accountsCard.innerHTML = `
      <header class="pub-accounts-head"><h3>Аккаунты YouTube и TikTok <span class="muted tiny">по два аккаунта на площадку, у каждого свой профиль браузера</span></h3><span class="pub-agent" id="pubAgentSettings"></span></header>
      <div class="pub-acc-grid" id="pubAccounts"></div>
      <details class="pub-acc-help"><summary>Как устроены вход и перенос на сервер</summary>
        <ul>
          <li><b>Войти</b> — на компьютере откроется окно браузера со страницей входа самого сайта. Войдите как обычно (пароль, код из SMS, капча) и закройте окно. Пароль приложение не видит.</li>
          <li>У каждого аккаунта свой профиль браузера на ПК (profiles/youtube, profiles/youtube2, profiles/tiktok, profiles/tiktok2), поэтому во второй аккаунт входите своим логином.</li>
          <li><b>Проверить</b> — агент открывает студию в фоне и смотрит, жива ли сессия. <b>Выйти</b> — сессия удаляется с компьютера.</li>
          <li><b>Перенести на сервер</b> — один раз копирует сессию (cookies) профиля ПК в браузер сервера. После этого публикация и прогрев могут идти на сервере, даже когда ПК выключен. Войти прямо на сервере нельзя: там некому пройти капчу.</li>
          <li>Если площадка не приняла сессию на сервере (другой IP) или она истекла — войдите на ПК заново и перенесите ещё раз. <b>Удалить с сервера</b> стирает сессию на сервере, на ПК она остаётся.</li>
        </ul>
      </details>`;
  }
  const el = id => panel.querySelector('#' + id);
  const card = ch => panel.querySelector(`.pub-platform[data-channel="${ch}"]`);
  const field = (ch, name) => card(ch).querySelector(`[data-text="${name}"]`);
  function fillOptions() {
    for (const ch of CHANNELS) {
      const box = card(ch), yt = platformOf(ch) === 'youtube';
      box.querySelector('[data-opt="on"]').checked = enabled(ch);
      // По умолчанию ролик видят все: YouTube «Открытый», TikTok «Все». Другой выбор запоминается в браузере.
      const privacy = pref(ch, 'privacy', yt ? 'public' : 'everyone');
      box.querySelector('[data-opt="privacy"]').value = (yt ? YT_PRIVACY : TT_PRIVACY).includes(privacy) ? privacy : (yt ? 'public' : 'everyone');
      if (yt) box.querySelector('[data-opt="kids"]').checked = !!pref(ch, 'kids', false);
      else box.querySelector('[data-opt="aigc"]').checked = pref(ch, 'aigc', true) !== false;
    }
  }
  fillOptions();

  // --- источник ролика ------------------------------------------------------------
  /** Готовая сборка части на языке lang: на сервере (ещё не скачана) или на ПК (агент возьмёт файл с диска). */
  function buildExport(lang) {
    const states = window.exportStates?.() || {};
    let job = states[lang];
    const current = window.exportState?.();
    if (!job && current && (current.lang || 'ru') === lang) job = current;
    if (!job || job.status !== 'done') return null;
    if (S.story && job.storyId && job.storyId !== S.story.id) return null;
    if ((job.part || 1) !== part()) return null;
    const duration = (job.totalFrames || 0) / (job.fps || FPS);
    if (!(duration > 0)) return null;
    const base = { id: job.id, lang, duration, width: job.width || 1080, height: job.height || 1920 };
    if (job.target === 'pc') return job.savedPath ? { ...base, where: 'pc', name: job.savedFile || job.filename || 'video.mp4' } : null;
    return job.url ? { ...base, where: 'server', name: job.filename || 'video.mp4' } : null;
  }
  const builds = () => Object.fromEntries((S.story ? storyLanguages() : ['ru']).map(lang => [lang, buildExport(lang)]));

  /** Ролик для аккаунта: сборка его языка или общий файл с компьютера. */
  function sourceFor(ch) {
    if (st.source === 'build') {
      const exp = buildExport(channelLang(ch));
      return exp ? { kind: 'build', key: `build:${exp.id}`, exportId: exp.id, lang: exp.lang, duration: exp.duration, width: exp.width, height: exp.height, name: exp.name, where: exp.where } : null;
    }
    if (st.file && st.fileMeta) return { kind: 'file', key: 'file', duration: st.fileMeta.duration, width: st.fileMeta.width, height: st.fileMeta.height, name: st.file.name };
    return null;
  }

  function readMeta(file) {
    return new Promise(resolve => {
      const video = document.createElement('video');
      const url = URL.createObjectURL(file);
      let finished = false;
      const done = value => { if (finished) return; finished = true; URL.revokeObjectURL(url); video.removeAttribute('src'); resolve(value); };
      video.preload = 'metadata';
      video.muted = true;
      video.onloadedmetadata = () => done(video.duration > 0 && video.duration < 1e7
        ? { duration: video.duration, width: video.videoWidth, height: video.videoHeight } : null);
      video.onerror = () => done(null);
      setTimeout(() => done(null), 15000);
      video.src = url;
    });
  }

  function uploadFile(file) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      const box = el('pubUpload');
      box.hidden = false;
      const show = fraction => {
        box.querySelector('i').style.width = `${Math.round(fraction * 100)}%`;
        box.querySelector('.pub-upload-text').textContent = `Передаём файл на сервер · ${Math.round(fraction * 100)}% из ${mb(file.size)}`;
      };
      show(0);
      xhr.open('POST', `/api/stories/${S.story.id}/publish/upload?part=${part()}&name=${encodeURIComponent(file.name)}`);
      xhr.setRequestHeader('Content-Type', 'application/octet-stream');
      xhr.upload.onprogress = e => { if (e.lengthComputable) show(e.loaded / e.total); };
      xhr.onload = () => {
        box.hidden = true;
        let data = {};
        try { data = JSON.parse(xhr.responseText || '{}'); } catch { data = {}; }
        if (xhr.status === 401) { location.href = typeof loginUrl === 'function' ? loginUrl() : '/login'; return; }
        if (xhr.status >= 200 && xhr.status < 300) resolve(data);
        else reject(new Error(data.error || `Ошибка загрузки (HTTP ${xhr.status})`));
      };
      xhr.onerror = () => { box.hidden = true; reject(new Error('Связь с сервером прервалась — попробуйте ещё раз')); };
      xhr.send(file);
    });
  }

  async function pickFile(file) {
    if (!file) return;
    st.file = file; st.fileMeta = null; st.upload = null; st.trim = {}; st.source = 'file'; st.picked = true;
    render();
    let meta = await readMeta(file);
    if (st.file !== file) return;
    if (!meta) {
      // Браузер не смог прочитать файл (например, HEVC) — длительность узнаёт сервер.
      st.busy = true; render();
      try {
        const uploaded = await uploadFile(file);
        if (st.file !== file) return;
        st.upload = { file, meta: uploaded };
        meta = uploaded;
      } catch (error) {
        toast(error.message, 'err', 7000);
        st.file = null;
      } finally { st.busy = false; }
    }
    if (st.file === file && meta) st.fileMeta = { duration: meta.duration, width: meta.width, height: meta.height };
    render();
  }

  // --- аккаунты ---------------------------------------------------------------------
  const agentReady = () => !!(st.status?.agent?.online && st.status.agent.supportsPublish);
  const session = (ch, where = whereOf(ch)) => (where === 'server' ? st.status?.[ch]?.server : st.status?.[ch]) || {};
  const loggedIn = (ch, where = whereOf(ch)) => session(ch, where).state === 'ok';

  function agentHtml(inSettings = false) {
    const agent = st.status?.agent;
    if (!agent) return '<span class="pub-chip none">проверяем…</span>';
    if (!agent.online) return `<span class="pub-chip err">ПК не в сети</span><small>запустите агента: ${inSettings ? '<a href="/settings/computer" data-route>раздел «Компьютер»</a>' : '«Настройки» → «Компьютер»'}</small>`;
    if (!agent.supportsPublish) return '<span class="pub-chip run">агент обновляется…</span><small>он скачает модуль публикации сам, это меньше минуты</small>';
    return `<span class="pub-chip ok">ПК в сети</span><small>${esc(agent.name || '')}</small>`;
  }

  function accountRow(ch) {
    const info = st.status?.[ch] || {};
    const command = info.command;
    const state = info.state || 'none';
    const site = SITE[platformOf(ch)];
    const chip = command
      ? `<span class="pub-chip run">${COMMAND_TEXT[command.type] || 'Выполняем'}…</span>`
      : `<span class="pub-chip ${esc(state)}">${ACCOUNT_TEXT[state] || esc(state)}</span>`;
    const who = state === 'ok' && info.account ? `<b>${esc(info.account)}</b>` : '';
    const checked = info.checkedAt ? `<small>проверено ${when(info.checkedAt)}</small>` : '';
    const message = command ? command.message : info.message;
    const off = !agentReady() || command ? ' disabled' : '';
    const login = `<button class="btn ${state === 'ok' ? 'btn-ghost' : 'btn-primary'} btn-sm" type="button" data-cmd="login" data-channel="${ch}"${off}>${state === 'ok' ? 'Войти заново' : `Войти в ${site} ${number(ch)}`}</button>`;
    const extra = state !== 'none'
      ? `<button class="btn btn-ghost btn-sm" type="button" data-cmd="check" data-channel="${ch}"${off}>Проверить</button>
         <button class="btn btn-ghost btn-sm" type="button" data-cmd="logout" data-channel="${ch}"${off}>Выйти</button>` : '';
    return `<div class="pub-acc" data-channel="${ch}" data-state="${command ? 'run' : esc(state)}">
      <b class="pub-acc-name">${site} · аккаунт ${number(ch)}</b>
      <div class="pub-acc-place" data-state="${command ? 'run' : esc(state)}">
        <div class="pub-acc-who"><small>На ПК</small>${chip}${who}${checked}</div>
        ${message ? `<p class="pub-acc-msg">${esc(message)}</p>` : ''}
        <div class="row-btns">${login}${extra}</div>
      </div>
      ${serverRow(ch, state === 'ok' && !command)}
    </div>`;
  }

  /** Сессия этого аккаунта в браузере сервера: перенос с ПК, проверка, удаление. */
  function serverRow(ch, pcReady) {
    const info = st.status?.[ch]?.server || {}, command = info.command, state = info.state || 'none';
    const chip = command ? `<span class="pub-chip run">${command.type === 'check' ? 'Сервер проверяет' : 'Выполняем'}…</span>`
      : `<span class="pub-chip ${esc(state)}">${state === 'none' ? 'сессии нет' : ACCOUNT_TEXT[state] || esc(state)}</span>`;
    const transferring = st.status?.[ch]?.command?.type === 'transfer';
    const can = agentReady() && pcReady && !transferring;
    // Перенос недоступен — рядом с кнопкой сказано, чего не хватает.
    const need = transferring || can ? '' : st.status?.[ch]?.state !== 'ok' ? 'сначала войдите на ПК' : !agentReady() ? 'нужен включённый ПК' : '';
    const buttons = [
      `<button class="btn ${state !== 'ok' && can ? 'btn-primary' : 'btn-ghost'} btn-sm" type="button" data-cmd="transfer" data-channel="${ch}"${can ? '' : ' disabled'} title="Сессия профиля ПК (cookies) переносится в браузер сервера — дальше публикация и прогрев идут на сервере, даже когда ПК выключен">${transferring ? 'Переносим…' : state === 'ok' ? 'Перенести заново' : 'Перенести на сервер'}</button>`,
      need ? `<small class="pub-acc-need">${need}</small>` : '',
      state !== 'none' ? `<button class="btn btn-ghost btn-sm" type="button" data-cmd="check" data-where="server" data-channel="${ch}"${command ? ' disabled' : ''}>Проверить на сервере</button>
        <button class="btn btn-ghost btn-sm" type="button" data-cmd="logout" data-where="server" data-channel="${ch}"${command ? ' disabled' : ''}>Удалить с сервера</button>` : '',
    ].join('');
    const message = command ? command.message : info.message;
    return `<div class="pub-acc-server" data-state="${command ? 'run' : esc(state)}">
      <div class="pub-acc-who"><small>На сервере</small>${chip}${state === 'ok' && info.account ? `<b>${esc(info.account)}</b>` : ''}${info.checkedAt ? `<small>проверено ${when(info.checkedAt)}</small>` : ''}</div>
      ${message ? `<p class="pub-acc-msg">${esc(message)}</p>` : ''}
      <div class="row-btns">${buttons}</div>
    </div>`;
  }

  function renderAccounts() {
    el('pubAgent').innerHTML = agentHtml();
    // Шаг «Публикация»: коротко, кто где вошёл; кнопки входа — в «Настройках».
    el('pubAccountsMini').innerHTML = CHANNELS.map(ch => {
      const pc = st.status?.[ch] || {}, remote = st.status?.[ch]?.server || {};
      const mark = (state, label) => `<span class="pub-mini ${state === 'ok' ? 'ok' : 'off'}">${state === 'ok' ? '✓' : '—'} ${label}</span>`;
      return `<span class="pub-mini-item"><b>${channelName(ch)}</b>${mark(pc.state, pc.state === 'ok' && pc.account ? 'ПК · ' + esc(pc.account) : 'ПК')}${mark(remote.state, 'сервер')}</span>`;
    }).join('');
    if (!accountsCard) return;
    accountsCard.querySelector('#pubAgentSettings').innerHTML = agentHtml(true);
    const html = CHANNELS.map(accountRow).join('');
    const box = accountsCard.querySelector('#pubAccounts');
    if (box.dataset.html !== html) { box.innerHTML = html; box.dataset.html = html; }
    renderPath();
  }

  /** «Настройки» → «Аккаунты»: три шага подключения с отметками и строка состояния раздела в меню настроек. */
  function renderPath() {
    const s = st.status;
    if (!s) return;
    const names = list => list.map(channelName).join(', ');
    const onPc = CHANNELS.filter(ch => s[ch]?.state === 'ok'), onServer = CHANNELS.filter(ch => s[ch]?.server?.state === 'ok');
    const broken = CHANNELS.filter(ch => ['expired', 'error'].includes(s[ch]?.state) || ['expired', 'error'].includes(s[ch]?.server?.state));
    const nav = window.SettingsNav;
    if (nav) {
      if (broken.length) nav.status('accounts', `нужен повторный вход: ${names(broken)}`, 'warn');
      else if (onPc.length || onServer.length) nav.status('accounts', `вход: ${onPc.length} из ${CHANNELS.length}${onServer.length ? ` · на сервере: ${onServer.length}` : ''}`, 'ok');
      else nav.status('accounts', 'вход не выполнен');
    }
    if (!accountsPath) return;
    const agent = s.agent || {}, ready = agentReady();
    const computer = '<a href="/settings/computer" data-route>Открыть «Компьютер»</a>';
    const steps = [
      [ready ? 'done' : agent.online ? 'wait' : 'warn', 'Компьютер на связи',
        ready ? `ПК${agent.name ? ` «${esc(agent.name)}»` : ''} в сети — можно входить в аккаунты.`
          : agent.online ? 'Агент обновляется — он скачает модуль публикации сам, это меньше минуты.'
          : `ПК не в сети. Он нужен для входа и переноса сессии${onServer.length ? '; аккаунты, уже перенесённые на сервер, работают без него' : ''}. ${computer}`],
      [onPc.length ? 'done' : 'todo', 'Вход в аккаунты',
        onPc.length ? `Вход выполнен: ${esc(names(onPc))}.` : 'Нажмите «Войти» у нужного аккаунта: на ПК откроется окно сайта — войдите как обычно и закройте окно.'],
      [onServer.length ? 'done' : 'opt', 'Перенос на сервер — по желанию',
        onServer.length ? `На сервере: ${esc(names(onServer))} — публикация и прогрев работают при выключенном ПК.`
          : 'Кнопка «Перенести на сервер» у аккаунта — чтобы публиковать и прогревать при выключенном ПК.'],
    ];
    const mark = { done: '✓', warn: '!', wait: '…' };
    const html = steps.map(([state, title, text], index) => `<li data-state="${state}"><i aria-hidden="true">${mark[state] || index + 1}</i><span><b>${title}</b><small>${text}</small></span></li>`).join('');
    if (accountsPath.dataset.html !== html) { accountsPath.innerHTML = html; accountsPath.dataset.html = html; }
  }

  function accountBadge(ch) {
    if (!st.status) return '<span class="muted">проверяем…</span>';
    if (whereOf(ch) === 'server') {
      const remote = session(ch, 'server');
      if (remote.command) return '<span class="pub-chip run">Сервер проверяет…</span>';
      if (remote.state === 'ok') return `<span class="pub-dot ok"></span>сервер · ${esc(remote.account || 'вход выполнен')}`;
      return '<span class="pub-chip none">на сервере нет сессии</span>';
    }
    const info = st.status[ch] || {};
    if (info.command) return `<span class="pub-chip run">${COMMAND_TEXT[info.command.type] || 'Выполняем'}…</span>`;
    if (info.state === 'ok') return `<span class="pub-dot ok"></span>${esc(info.account || 'вход выполнен')}`;
    return `<button type="button" class="btn btn-ghost btn-sm" data-cmd="login" data-channel="${ch}"${agentReady() ? '' : ' disabled'}>${info.state === 'expired' ? 'Войти заново' : 'Войти'}</button>`;
  }

  // --- отрисовка формы --------------------------------------------------------------
  function renderSource() {
    const found = builds(), langs = Object.keys(found), any = langs.some(l => found[l]);
    const row = el('pubSrcBuildRow');
    row.classList.toggle('is-disabled', !any);
    row.querySelector('input').disabled = !any;
    el('pubSrcBuildInfo').innerHTML = langs.map(lang => {
      const exp = found[lang], tag = langs.length > 1 ? `<b>${lang === 'en' ? 'EN' : 'RU'}</b> ` : '';
      if (!exp) return `${tag}нет готовой сборки этой части: соберите видео на шаге «Видео»${langs.length > 1 ? ' (переключатель RU | EN)' : ''} или выберите файл.`;
      return `${tag}${esc(exp.name)} · ${clock(exp.duration)} · ${exp.where === 'pc' ? 'уже на вашем ПК — агент возьмёт файл с диска' : 'на сервере — компьютер скачает его для публикации'}`;
    }).join('<br>');
    if (!st.picked) st.source = any ? 'build' : 'file';
    panel.querySelectorAll('input[name="pubSource"]').forEach(input => { input.checked = input.value === st.source; });
    el('pubPick').hidden = st.source !== 'file';
    el('pubPick').textContent = st.file ? 'Выбрать другой файл…' : 'Выбрать MP4…';
    el('pubSrcFileInfo').textContent = st.file
      ? `${st.file.name} · ${st.fileMeta ? clock(st.fileMeta.duration) : 'читаем…'} · ${mb(st.file.size)}`
      : 'Уже скачанный ролик или любой MP4 — сначала передадим его на сервер';
  }

  function routeText(ch, src) {
    if (!src) return st.source === 'build' ? `нет сборки ${channelLang(ch) === 'en' ? 'EN' : 'RU'}` : 'выберите файл';
    if (platformOf(ch) === 'tiktok') return `${clock(src.duration)}`;
    const p = plan(src.duration);
    return p.over ? (st.trim[ch] ? `${clock(p.youtube)} — без последних ${cutText(p.cut)}` : 'длиннее 3:00 — нужна обрезка') : `${clock(src.duration)} — целиком`;
  }

  function renderRule() {
    const on = CHANNELS.filter(enabled);
    const two = S.story && storyLanguages().length > 1 && st.source === 'build';
    el('pubRule').innerHTML = on.map(ch => {
      const src = sourceFor(ch), text = routeText(ch, src);
      const warn = !src || (platformOf(ch) === 'youtube' && plan(src.duration).over && !st.trim[ch]);
      return `<div class="pub-route"><span>${channelLabel(ch)}${two ? ` · ${channelLang(ch) === 'en' ? 'EN' : 'RU'}` : ''}</span><b class="${warn ? 'warn' : ''}">${text}</b></div>`;
    }).join('');
  }

  function renderChannel(ch) {
    const box = card(ch), on = enabled(ch), src = sourceFor(ch), yt = platformOf(ch) === 'youtube';
    box.classList.toggle('is-off', !on);
    box.querySelector('[data-badge]').innerHTML = accountBadge(ch);
    box.querySelector('[data-options]').classList.toggle('is-off', !on);
    const langField = box.querySelector('.pub-lang'), langs = S.story ? storyLanguages() : ['ru'];
    langField.hidden = st.source !== 'build' || langs.length < 2;
    langField.querySelector('select').value = channelLang(ch);
    const trim = box.querySelector('[data-trim]');
    if (!yt) {
      trim.innerHTML = `<p class="pub-note ok">${src ? `✓ В TikTok уйдёт полный ролик ${clock(src.duration)} — без обрезки.` : 'В TikTok всегда уходит полный ролик, без обрезки.'}</p>`;
      return;
    }
    if (!src) { trim.innerHTML = '<p class="muted tiny">Shorts принимает вертикальные ролики до 3:00. Если ролик длиннее, предложим обрезать конец.</p>'; return; }
    if (src.width > src.height) { trim.innerHTML = '<p class="pub-note err">Ролик горизонтальный — YouTube Shorts принимает только вертикальные или квадратные.</p>'; return; }
    const p = plan(src.duration);
    if (!p.over) { trim.innerHTML = `<p class="pub-note ok">✓ ${clock(src.duration)} — подходит для Shorts (до 3:00), обрезать не нужно.</p>`; return; }
    trim.innerHTML = `
      <div class="pub-trim${st.trim[ch] ? ' is-on' : ''}">
        <b>Ролик ${clock(src.duration)} — YouTube Shorts принимает до 3:00.</b>
        <label class="pub-check"><input type="checkbox" data-trim-check="${ch}"${st.trim[ch] ? ' checked' : ''}${on ? '' : ' disabled'}> Обрезать конец для Shorts: убрать последние ${cutText(p.cut)}</label>
        <small>Обрежет компьютер перед загрузкой: в Shorts уйдут первые ${clock(p.youtube)}, звук в конце плавно затухнет. В TikTok уйдёт полная версия — без обрезки.</small>
      </div>`;
  }

  /** «Как публиковать?» — один выбор внизу для всех аккаунтов; под ним — чего не хватает для выбранного способа. */
  function renderMethod() {
    const chosen = method(), on = CHANNELS.filter(enabled);
    panel.querySelectorAll('input[name="pubMethod"]').forEach(input => { input.checked = input.value === chosen; });
    const note = el('pubMethodNote');
    let text = '', bad = false;
    if (chosen === 'server') {
      const missing = on.filter(ch => st.status && !loggedIn(ch));
      if (missing.length) { text = `На сервере нет сессии: ${missing.map(channelName).join(', ')}. Перенесите её с ПК: «Настройки» → «Аккаунты» → «Перенести на сервер».`; bad = true; }
      else text = 'Капча или замечания проверок TikTok остановят публикацию — тогда выберите «ПК».';
    } else if (st.status && !agentReady()) {
      text = 'ПК сейчас не в сети — публикация начнётся, когда запустится агент («Настройки» → «Компьютер»).'; bad = true;
    } else if (chosen === 'pc-manual') text = 'Окно браузера откроется на ПК; ждём ваше нажатие до 30 минут.';
    note.textContent = text;
    note.classList.toggle('warn', bad);
    note.hidden = !text;
  }

  function blockers() {
    const out = [], on = CHANNELS.filter(enabled);
    if (!on.length) out.push('отметьте хотя бы один аккаунт');
    if (st.source === 'file' && !(st.file && st.fileMeta)) out.push(st.file ? 'дождитесь проверки файла' : 'выберите MP4-файл');
    for (const ch of on) {
      const src = sourceFor(ch), name = channelName(ch);
      if (st.source === 'build' && !src) out.push(`${name}: нет готовой сборки ${channelLang(ch) === 'en' ? 'английского' : 'русского'} видео`);
      if (st.status && !loggedIn(ch)) out.push(whereOf(ch) === 'server' ? `${name}: нет сессии на сервере` : `войдите в ${name}`);
      if (whereOf(ch) === 'server' && src && src.where === 'pc') out.push(`${name}: сборка лежит только на ПК — для публикации с сервера соберите видео на сервере или выберите файл`);
      if (platformOf(ch) === 'youtube') {
        if (!field(ch, 'title').value.trim()) out.push(`${name}: укажите название`);
        if (src && src.width > src.height) out.push(`${name}: для Shorts нужен вертикальный ролик`);
        else if (src && plan(src.duration).over && !st.trim[ch]) out.push(`${name}: согласитесь обрезать конец или снимите галочку`);
      }
    }
    return out;
  }

  function renderHint() {
    const out = blockers();
    const button = el('pubStart');
    button.disabled = st.busy || out.length > 0;
    button.textContent = st.busy ? 'Отправляем…' : 'Опубликовать';
    let hint = out.length ? 'Чтобы опубликовать: ' + out.join(', ') + '.' : '';
    if (!out.length) {
      hint = 'Уйдёт: ' + CHANNELS.filter(enabled).map(ch => `${channelName(ch)} — ${routeText(ch, sourceFor(ch))}`).join(' · ') + '.';
    }
    el('pubHint').textContent = hint;
  }

  function safeUrl(url) { return /^https:\/\//.test(url || '') ? url : ''; }

  function renderJobs() {
    const box = el('pubJobs');
    if (!st.jobs.length) { box.innerHTML = ''; return; }
    box.innerHTML = '<h3>Публикации этой части</h3>' + st.jobs.map(job => {
      const rows = Object.entries(job.targets || {}).map(([ch, t]) => {
        const url = safeUrl(t.url);
        const bar = t.status === 'running'
          ? `<span class="pub-bar"><i style="width:${Math.round((t.progress || 0) * 100)}%"></i></span>` : '<span></span>';
        const links = [
          url ? `<a class="btn btn-ghost btn-sm" href="${esc(url)}" target="_blank" rel="noopener">Открыть</a>` : '',
          t.screenshot ? `<a class="btn btn-ghost btn-sm" href="/api/stories/${job.storyId}/publish/${esc(job.id)}/${esc(ch)}/screenshot" target="_blank" rel="noopener">Снимок экрана</a>` : '',
        ].join('');
        return `<div class="pub-job-row" data-state="${esc(t.status)}">
          <b>${CHANNELS.includes(ch) ? channelName(ch) : esc(ch)}</b>
          <span class="pub-state">${STATE_TEXT[t.status] || esc(t.status)}</span>
          <span class="pub-msg">${esc(t.message || '')}</span>
          ${bar}
          <span class="pub-job-links">${links}</span>
        </div>`;
      }).join('');
      const failed = Object.values(job.targets || {}).some(t => t.status === 'error' || t.status === 'cancelled');
      const canRetry = failed && job.status !== 'running' && (job.source?.kind === 'pc' || !job.filesRemoved);
      const buttons = (job.status === 'running' ? `<button class="btn btn-ghost btn-sm" type="button" data-cancel="${esc(job.id)}">Отменить</button>` : '')
        + (canRetry ? `<button class="btn btn-ghost btn-sm" type="button" data-retry="${esc(job.id)}">Повторить</button>` : '');
      const manual = job.confirm === 'manual' ? ' · подтверждаете вы' : '';
      return `<article class="pub-job"><header><span>${esc(job.title || job.source?.name || 'Ролик')}</span><small>${when(job.createdAt)} · ${clock(job.duration)} · ${esc(job.source?.name || '')}${manual}</small>${buttons}</header>${rows}</article>`;
    }).join('');
  }

  /** Подписи аккаунтов: у каждого своё название / описание; черновик хранится в браузере по части. */
  function fillText() {
    const draft = readDraft(), saved = draft.channels || {};
    const many = Object.keys(S.story?.revisions || {}).length > 1;
    const title = ((S.story?.title || '') + (many ? ` · Часть ${part()}` : '')).slice(0, 100);
    for (const ch of CHANNELS) {
      // Старый черновик (одна подпись на всё) достаётся первым аккаунтам.
      const own = saved[ch] || (number(ch) === 1 ? { title: draft.title, description: draft.description } : {});
      if (platformOf(ch) === 'youtube') {
        field(ch, 'title').value = typeof own.title === 'string' ? own.title : title;
        field(ch, 'description').value = typeof own.description === 'string' ? own.description : '';
      } else {
        field(ch, 'caption').value = typeof own.caption === 'string' ? own.caption
          : [typeof own.title === 'string' ? own.title : title, typeof own.description === 'string' ? own.description : ''].filter(Boolean).join(' ');
      }
    }
  }
  function saveDraft() {
    const channels = Object.fromEntries(CHANNELS.map(ch => [ch, platformOf(ch) === 'youtube'
      ? { title: field(ch, 'title').value, description: field(ch, 'description').value }
      : { caption: field(ch, 'caption').value }]));
    try { localStorage.setItem(draftKey(), JSON.stringify({ channels })); } catch { /* хранилище недоступно */ }
  }

  function render() {
    renderAccounts();  // карточка в «Настройках» работает и без открытого проекта
    if (!S.story) return;
    const key = `${S.story.id}:${part()}`;
    if (key !== st.key) {
      st.key = key; st.file = null; st.fileMeta = null; st.upload = null; st.trim = {}; st.source = 'build'; st.picked = false; st.jobs = [];
      fillText();
      renderJobs();
      loadJobs();
    }
    renderSource();
    renderRule();
    CHANNELS.forEach(renderChannel);
    renderMethod();
    renderHint();
  }

  // --- сервер ------------------------------------------------------------------------
  function announceCommands(before, after) {
    for (const ch of CHANNELS) {
      const wasRemote = before?.[ch]?.server?.command, remote = after?.[ch]?.server;
      if (wasRemote && remote && !remote.command) {
        if (remote.state === 'ok') toast(`${channelName(ch)}: сессия работает на сервере${remote.account ? ' · ' + remote.account : ''}`, 'ok', 7000);
        else toast(`${channelName(ch)} на сервере: ${remote.message || ACCOUNT_TEXT[remote.state] || 'сессия не работает'}`, 'err', 10000);
      }
      const was = before?.[ch]?.command;
      const now = after?.[ch];
      if (!was || !now || now.command) continue;
      if (was.type === 'transfer') continue; // итог переноса сообщит проверка на сервере
      const who = now.account ? ` · ${now.account}` : '';
      if (was.type === 'logout') toast(`${channelName(ch)}: сессия удалена с компьютера`, 'ok', 5000);
      else if (now.state === 'ok') toast(`${channelName(ch)}: вход выполнен${who}`, 'ok', 6000);
      else toast(`${channelName(ch)}: ${now.message || ACCOUNT_TEXT[now.state] || 'вход не выполнен'}`, 'err', 8000);
    }
  }

  async function loadStatus() {
    const before = st.status;
    try { st.status = await api('/api/publish/status'); } catch { /* оставляем прежнее состояние */ }
    announceCommands(before, st.status);
    render();
  }

  function pollStatus() {
    clearTimeout(st.statusPoll);
    if (!active) return;
    const busy = CHANNELS.some(ch => st.status?.[ch]?.command || st.status?.[ch]?.server?.command);
    st.statusPoll = setTimeout(async () => { await loadStatus(); pollStatus(); }, busy ? 2000 : 6000);
  }

  async function runCommand(ch, kind, where = 'pc') {
    if (kind === 'logout' && !window.confirm(where === 'server'
      ? `Удалить сессию ${channelName(ch)} с сервера? Публикация и прогрев на сервере станут недоступны, пока вы не перенесёте сессию снова.`
      : `Выйти из ${channelName(ch)}? Сессия будет удалена с компьютера, для публикации понадобится войти снова.`)) return;
    try {
      st.status = await api(`/api/publish/${ch}/${kind}`, { method: 'POST', body: { where } });
      if (kind === 'login') toast(`На компьютере откроется окно ${SITE[platformOf(ch)]}: войдите в аккаунт ${number(ch)} и закройте окно`, 'ok', 9000);
      if (kind === 'transfer') toast(`${channelName(ch)}: ПК передаёт сессию на сервер, затем сервер проверит вход — это около минуты`, 'ok', 9000);
    } catch (error) { toast(error.message, 'err', 8000); }
    render();
    pollStatus();
  }

  async function loadJobs() {
    if (!S.story) return;
    const key = st.key;
    try {
      const data = await api(`/api/stories/${S.story.id}/publish?part=${part()}`);
      if (key !== st.key) return;
      st.jobs = data.jobs || [];
    } catch { if (key === st.key) st.jobs = []; }
    renderJobs();
    watch();
    window.dispatchEvent(new CustomEvent('publish-status'));
  }

  function announce(before, after) {
    for (const [ch, target] of Object.entries(after.targets || {})) {
      const was = before?.targets?.[ch]?.status;
      if (was === target.status) continue;
      const name = CHANNELS.includes(ch) ? channelName(ch) : ch;
      if (target.status === 'done') toast(`${name}: опубликовано`, 'ok', 6000);
      if (target.status === 'error') { toast(target.message || `${name}: ошибка`, 'err', 10000); loadStatus(); }
    }
  }

  function watch() {
    clearTimeout(st.poll);
    if (!st.jobs.some(job => job.status === 'running')) return;
    st.poll = setTimeout(async () => {
      const key = st.key;
      for (const job of st.jobs.filter(j => j.status === 'running')) {
        try {
          const fresh = await api(`/api/stories/${job.storyId}/publish/${job.id}`);
          if (key !== st.key) return;
          const index = st.jobs.findIndex(j => j.id === job.id);
          if (index >= 0) { announce(st.jobs[index], fresh); st.jobs[index] = fresh; }
        } catch { /* следующая попытка через 2 с */ }
      }
      renderJobs();
      window.dispatchEvent(new CustomEvent('publish-status'));
      watch();
    }, 2000);
  }

  function targetBody(ch) {
    const box = card(ch);
    if (platformOf(ch) === 'youtube') {
      return { enabled: true, where: whereOf(ch), title: field(ch, 'title').value.trim(), description: field(ch, 'description').value.trim(),
        privacy: box.querySelector('[data-opt="privacy"]').value, madeForKids: box.querySelector('[data-opt="kids"]').checked, trim: !!st.trim[ch] };
    }
    return { enabled: true, where: whereOf(ch), caption: field(ch, 'caption').value.trim(), privacy: box.querySelector('[data-opt="privacy"]').value,
      aigc: box.querySelector('[data-opt="aigc"]').checked };
  }

  /** Аккаунты с одним и тем же роликом уходят одним заданием; русское и английское видео — двумя. */
  async function startPublish() {
    if (st.busy || blockers().length) return;
    const groups = new Map();
    for (const ch of CHANNELS.filter(enabled)) {
      const src = sourceFor(ch);
      if (!src) return;
      if (!groups.has(src.key)) groups.set(src.key, { src, channels: [] });
      groups.get(src.key).channels.push(ch);
    }
    st.busy = true; renderHint();
    const created = [];
    try {
      for (const { src, channels } of groups.values()) {
        let source;
        if (src.kind === 'build') source = { exportId: src.exportId };
        else {
          if (!st.upload || st.upload.file !== st.file) st.upload = { file: st.file, meta: await uploadFile(st.file) };
          source = { uploadId: st.upload.meta.id };
        }
        const targets = Object.fromEntries(channels.map(ch => [ch, targetBody(ch)]));
        const first = channels.map(ch => targets[ch]).find(t => t.title);
        const title = (first?.title || (S.story?.title || '')).slice(0, 100);
        const job = await api(`/api/stories/${S.story.id}/publish`, { method: 'POST', body: {
          part: part(), source, title, confirm: confirmMode(), targets } });
        created.push(job);
        if (src.kind === 'file') st.upload = null; // файл передан заданию
        st.jobs = [job, ...st.jobs.filter(j => j.id !== job.id)];
        renderJobs();
      }
      toast(agentReady() ? `Публикация передана компьютеру${created.length > 1 ? ` (заданий: ${created.length})` : ''} — на ПК откроется окно браузера` : 'Публикация ждёт компьютер: запустите агента', 'ok', 7000);
      watch();
    } catch (error) {
      toast(error.message, 'err', 9000);
      loadStatus();
    } finally {
      st.busy = false;
      render();
    }
  }

  async function jobAction(jid, action) {
    try {
      const job = await api(`/api/stories/${S.story.id}/publish/${jid}/${action}`, { method: 'POST', body: {} });
      st.jobs = st.jobs.map(j => (j.id === jid ? job : j));
      renderJobs();
      watch();
    } catch (error) { toast(error.message, 'err', 8000); }
  }

  // --- события ----------------------------------------------------------------------
  panel.addEventListener('change', event => {
    const t = event.target;
    if (t.id === 'pubFile') { const file = t.files?.[0]; t.value = ''; pickFile(file); return; }
    if (t.name === 'pubMethod') { prefs.method = t.value; savePrefs(); st.trim = {}; }
    if (t.name === 'pubSource') { st.source = t.value; st.picked = true; st.trim = {}; if (t.value === 'file' && !st.file) el('pubFile').click(); }
    if (t.dataset.trimCheck) st.trim[t.dataset.trimCheck] = t.checked;
    const ch = t.closest('.pub-platform')?.dataset.channel, opt = t.dataset.opt;
    if (ch && opt) {
      prefs[`${opt}:${ch}`] = t.type === 'checkbox' ? t.checked : t.value;
      if (opt === 'lang') st.trim[ch] = false; // другой ролик — заново согласиться на обрезку
      savePrefs();
    }
    render();
  });
  panel.addEventListener('input', event => {
    if (event.target.dataset.text) { saveDraft(); renderHint(); }
  });
  panel.addEventListener('click', event => {
    const b = event.target.closest('button');
    if (!b || b.disabled) return;
    if (b.id === 'pubPick') el('pubFile').click();
    else if (b.id === 'pubStart') startPublish();
    else if (b.dataset.cmd) runCommand(b.dataset.channel, b.dataset.cmd, b.dataset.where || 'pc');
    else if (b.dataset.retry) jobAction(b.dataset.retry, 'retry');
    else if (b.dataset.cancel) jobAction(b.dataset.cancel, 'cancel');
  });

  accountsCard?.addEventListener('click', event => {
    const b = event.target.closest('button');
    if (b && !b.disabled && b.dataset.cmd) runCommand(b.dataset.channel, b.dataset.cmd, b.dataset.where || 'pc');
  });

  let active = false;
  /** Состояние аккаунтов опрашивается на шаге «Публикация» и в «Настройках». */
  function sync() {
    const now = (S.tab === 'content' && S.step === 10 && !!S.story) || S.tab === 'settings';
    if (now && !active) { active = true; loadStatus().then(pollStatus); }
    if (!now && active) { active = false; clearTimeout(st.statusPoll); }
    render();
  }
  window.addEventListener('studio-context', sync);
  const settingsTab = document.querySelector('.tab[data-tab="settings"]');
  if (settingsTab) new MutationObserver(sync).observe(settingsTab, { attributes: true, attributeFilter: ['class'] });
  window.addEventListener('export-status', () => { if (S.story) render(); });
  window.addEventListener('speech-languages', () => { if (S.story) render(); });
  document.querySelector('#animPart')?.addEventListener('change', () => setTimeout(sync, 0));

  /** Шаг отмечается галочкой, если хотя бы один аккаунт принял эту часть. */
  window.publishDone = () => st.jobs.some(job => Object.values(job.targets || {}).some(t => t.status === 'done'));
  window.publishState = () => ({ ...st, sources: Object.fromEntries(CHANNELS.map(ch => [ch, sourceFor(ch)])) });
})();
