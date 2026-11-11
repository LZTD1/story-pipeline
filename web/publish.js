/* Шаг 10 «Публикация» (необязательный): YouTube Shorts и TikTok через браузер на ПК пользователя.
   Вход — обычное окно сайта на ПК (агент запоминает сессию в своём профиле браузера),
   перед каждой публикацией агент проверяет, что сессия жива. Shorts — до 3:00 (иначе обрезаем конец
   с согласия пользователя), TikTok — всегда целиком. */
(() => {
  const SHORTS_MAX = 180;
  const TRIM_MARGIN = 0.1;
  const FPS = 60;
  const panel = document.querySelector('[data-panel="publish"]');
  if (!panel) return;

  const LABEL = { youtube: 'YouTube Shorts', tiktok: 'TikTok' };
  const SITE = { youtube: 'YouTube', tiktok: 'TikTok' };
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

  const st = { status: null, jobs: [], key: '', source: 'build', file: null, fileMeta: null, upload: null, trim: false,
    busy: false, poll: 0, statusPoll: 0 };
  let prefs = {};
  try { prefs = JSON.parse(localStorage.getItem(PREFS_KEY) || '{}') || {}; } catch { prefs = {}; }
  const savePrefs = () => { try { localStorage.setItem(PREFS_KEY, JSON.stringify(prefs)); } catch { /* хранилище недоступно */ } };
  const draftKey = () => `publish-draft:${S.story?.id}:${part()}`;
  const readDraft = () => { try { return JSON.parse(localStorage.getItem(draftKey()) || '{}') || {}; } catch { return {}; } };
  const confirmMode = () => (prefs.confirm === 'manual' ? 'manual' : 'auto');

  panel.innerHTML = `
    <div class="pub-head">
      <h2>Публикация <span class="pub-optional">необязательно</span></h2>
      <p class="muted">Последний шаг — по желанию. Ролик публикуется с вашего компьютера через обычный браузер: один раз войдите в YouTube и TikTok, агент запомнит сессию и будет проверять её перед каждой публикацией. Можно просто пропустить шаг — видео уже готово.</p>
    </div>
    <section class="card pub-card pub-accounts">
      <header class="pub-accounts-head"><h3>Аккаунты</h3><span class="pub-agent" id="pubAgent"></span></header>
      <div class="pub-acc-grid" id="pubAccounts"></div>
      <p class="muted tiny">«Войти» откроет на компьютере окно браузера со страницей входа самого сайта. Войдите как обычно — пароль, код из SMS, капча — и закройте окно. Сессия хранится только на ПК, в папке агента; пароль приложение не видит. «Выйти» удаляет сессию с компьютера.</p>
    </section>
    <div class="pub-grid">
      <section class="card pub-card">
        <h3>Ролик</h3>
        <div class="pub-sources">
          <label class="pub-radio" id="pubSrcBuildRow"><input type="radio" name="pubSource" value="build"><span><b>Сборка с шага «Видео»</b><small id="pubSrcBuildInfo"></small></span></label>
          <label class="pub-radio"><input type="radio" name="pubSource" value="file"><span><b>Другой файл</b><small id="pubSrcFileInfo"></small></span></label>
        </div>
        <input type="file" id="pubFile" accept="video/mp4,video/quicktime,.mp4,.mov" hidden>
        <div class="row-btns"><button class="btn btn-ghost btn-sm" type="button" id="pubPick">Выбрать MP4…</button></div>
        <div class="pub-rule" id="pubRule"></div>
      </section>
      <section class="card pub-card">
        <h3>Подпись</h3>
        <label class="field"><span>Название · для YouTube до 100 символов</span><input id="pubTitle" maxlength="100" autocomplete="off"></label>
        <label class="field"><span>Описание и хэштеги</span><textarea id="pubDescription" rows="4" maxlength="4800" placeholder="#история #мистика"></textarea></label>
        <p class="muted tiny">В TikTok подпись — это название и описание вместе (до 4000 символов). В YouTube к описанию автоматически добавится #Shorts.</p>
      </section>
      <section class="card pub-card pub-platform" data-platform="youtube">
        <header class="pub-platform-head"><label class="pub-check pub-check-lg"><input type="checkbox" id="pubYt"><b>YouTube Shorts</b></label><span class="pub-account" id="pubYtAccount"></span></header>
        <div id="pubYtTrim"></div>
        <div class="pub-options" id="pubYtOptions">
          <label class="field"><span>Доступ</span><select id="pubYtPrivacy"><option value="private">Ограниченный</option><option value="unlisted">По ссылке</option><option value="public">Открытый</option></select></label>
          <label class="pub-check"><input type="checkbox" id="pubYtKids"> Ролик снят для детей</label>
        </div>
      </section>
      <section class="card pub-card pub-platform" data-platform="tiktok">
        <header class="pub-platform-head"><label class="pub-check pub-check-lg"><input type="checkbox" id="pubTt"><b>TikTok</b></label><span class="pub-account" id="pubTtAccount"></span></header>
        <p class="pub-note ok" id="pubTtFull"></p>
        <div class="pub-options" id="pubTtOptions">
          <label class="field"><span>Кто увидит ролик</span><select id="pubTtPrivacy"><option value="everyone">Все</option><option value="friends">Друзья</option><option value="self">Только я</option></select></label>
          <label class="pub-check"><input type="checkbox" id="pubTtAigc"> Метка «Создано ИИ»</label>
          <p class="muted tiny">Перед публикацией агент включает все проверки TikTok (авторские права на музыку, быстрая проверка контента) и ждёт их окончания — обычно до 10 минут. Если TikTok найдёт замечания, агент не опубликует ролик сам, а оставит решение вам в окне на ПК. Загрузка идёт в высоком качестве (HD).</p>
          <p class="muted tiny">Длинные ролики (больше 10 минут) TikTok принимает не у всех аккаунтов — тогда агент покажет, что ответил сайт.</p>
        </div>
      </section>
    </div>
    <div class="pub-confirm">
      <span>Кнопку «Опубликовать» на сайте нажимает:</span>
      <div class="segmented" id="pubConfirm" role="radiogroup" aria-label="Кто подтверждает публикацию">
        <button type="button" role="radio" data-confirm="auto">Агент сам</button>
        <button type="button" role="radio" data-confirm="manual">Я — в окне на ПК</button>
      </div>
      <small class="muted tiny" id="pubConfirmHint"></small>
    </div>
    <div class="pub-actions">
      <button class="btn btn-primary" type="button" id="pubStart">Опубликовать</button>
      <span class="muted tiny" id="pubHint"></span>
    </div>
    <div class="pub-progress" id="pubUpload" hidden><span class="pub-bar"><i></i></span><span class="pub-upload-text"></span></div>
    <section class="pub-jobs" id="pubJobs"></section>`;

  const el = id => panel.querySelector('#' + id);
  el('pubYt').checked = prefs.pubYt !== false;
  el('pubTt').checked = prefs.pubTt !== false;
  el('pubYtKids').checked = !!prefs.pubYtKids;
  el('pubTtAigc').checked = prefs.pubTtAigc !== false;
  // По умолчанию ролик видят все: YouTube «Открытый», TikTok «Все». Другой выбор запоминается в браузере.
  el('pubYtPrivacy').value = YT_PRIVACY.includes(prefs.pubYtPrivacy) ? prefs.pubYtPrivacy : 'public';
  el('pubTtPrivacy').value = TT_PRIVACY.includes(prefs.pubTtPrivacy) ? prefs.pubTtPrivacy : 'everyone';

  // --- источник ролика ------------------------------------------------------------
  /** Готовая сборка этой части: на сервере (ещё не скачана) или на ПК (агент возьмёт файл с диска). */
  function buildExport() {
    const job = window.exportState?.();
    if (!job || job.status !== 'done') return null;
    if (S.story && job.storyId && job.storyId !== S.story.id) return null;
    if ((job.part || 1) !== part()) return null;
    const duration = (job.totalFrames || 0) / (job.fps || FPS);
    if (!(duration > 0)) return null;
    const base = { id: job.id, duration, width: job.width || 1080, height: job.height || 1920 };
    if (job.target === 'pc') return job.savedPath ? { ...base, where: 'pc', name: job.savedFile || job.filename || 'video.mp4' } : null;
    return job.url ? { ...base, where: 'server', name: job.filename || 'video.mp4' } : null;
  }

  function currentSource() {
    if (st.source === 'build') {
      const exp = buildExport();
      return exp ? { kind: 'build', exportId: exp.id, duration: exp.duration, width: exp.width, height: exp.height, name: exp.name, where: exp.where } : null;
    }
    if (st.file && st.fileMeta) return { kind: 'file', duration: st.fileMeta.duration, width: st.fileMeta.width, height: st.fileMeta.height, name: st.file.name };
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
    st.file = file; st.fileMeta = null; st.upload = null; st.trim = false; st.source = 'file';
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
  const loggedIn = platform => st.status?.[platform]?.state === 'ok';

  function agentHtml() {
    const agent = st.status?.agent;
    if (!agent) return '<span class="pub-chip none">проверяем…</span>';
    if (!agent.online) return '<span class="pub-chip err">ПК не в сети</span><small>запустите агента: «Видео» → «Настроить компьютер»</small>';
    if (!agent.supportsPublish) return '<span class="pub-chip run">агент обновляется…</span><small>он скачает модуль публикации сам, это меньше минуты</small>';
    return `<span class="pub-chip ok">ПК в сети</span><small>${esc(agent.name || '')}</small>`;
  }

  function accountRow(platform) {
    const info = st.status?.[platform] || {};
    const command = info.command;
    const state = info.state || 'none';
    const chip = command
      ? `<span class="pub-chip run">${COMMAND_TEXT[command.type] || 'Выполняем'}…</span>`
      : `<span class="pub-chip ${esc(state)}">${ACCOUNT_TEXT[state] || esc(state)}</span>`;
    const who = state === 'ok' && info.account ? `<b>${esc(info.account)}</b>` : '';
    const checked = info.checkedAt ? `<small>проверено ${when(info.checkedAt)}</small>` : '';
    const message = command ? command.message : info.message;
    const off = !agentReady() || command ? ' disabled' : '';
    const login = `<button class="btn ${state === 'ok' ? 'btn-ghost' : 'btn-primary'} btn-sm" type="button" data-cmd="login" data-platform="${platform}"${off}>${state === 'ok' ? 'Войти заново' : `Войти в ${SITE[platform]}`}</button>`;
    const extra = state !== 'none'
      ? `<button class="btn btn-ghost btn-sm" type="button" data-cmd="check" data-platform="${platform}"${off}>Проверить</button>
         <button class="btn btn-ghost btn-sm" type="button" data-cmd="logout" data-platform="${platform}"${off}>Выйти</button>` : '';
    return `<div class="pub-acc" data-platform="${platform}" data-state="${command ? 'run' : esc(state)}">
      <div class="pub-acc-top"><b class="pub-acc-name">${SITE[platform]}</b>${chip}</div>
      <div class="pub-acc-who">${who}${checked}</div>
      ${message ? `<p class="pub-acc-msg">${esc(message)}</p>` : ''}
      <div class="row-btns">${login}${extra}</div>
    </div>`;
  }

  function renderAccounts() {
    el('pubAgent').innerHTML = agentHtml();
    const html = accountRow('youtube') + accountRow('tiktok');
    const box = el('pubAccounts');
    if (box.dataset.html !== html) { box.innerHTML = html; box.dataset.html = html; }
  }

  function accountBadge(platform) {
    if (!st.status) return '<span class="muted">проверяем…</span>';
    const info = st.status[platform] || {};
    if (info.command) return `<span class="pub-chip run">${COMMAND_TEXT[info.command.type] || 'Выполняем'}…</span>`;
    if (info.state === 'ok') return `<span class="pub-dot ok"></span>${esc(info.account || 'вход выполнен')}`;
    return `<button type="button" class="btn btn-ghost btn-sm" data-cmd="login" data-platform="${platform}"${agentReady() ? '' : ' disabled'}>${info.state === 'expired' ? 'Войти заново' : 'Войти'}</button>`;
  }

  // --- отрисовка формы --------------------------------------------------------------
  function renderSource() {
    const exp = buildExport();
    const row = el('pubSrcBuildRow');
    row.classList.toggle('is-disabled', !exp);
    row.querySelector('input').disabled = !exp;
    el('pubSrcBuildInfo').textContent = !exp
      ? 'Нет готовой сборки этой части: соберите видео на шаге «Видео» или выберите файл.'
      : exp.where === 'pc'
        ? `${exp.name} · ${clock(exp.duration)} · уже на вашем ПК — агент возьмёт файл с диска, ничего не загружаем`
        : `${exp.name} · ${clock(exp.duration)} · на сервере — компьютер скачает его для публикации`;
    if (st.source === 'build' && !exp) st.source = 'file';
    panel.querySelectorAll('input[name="pubSource"]').forEach(input => { input.checked = input.value === st.source; });
    el('pubPick').hidden = st.source !== 'file';
    el('pubPick').textContent = st.file ? 'Выбрать другой файл…' : 'Выбрать MP4…';
    el('pubSrcFileInfo').textContent = st.file
      ? `${st.file.name} · ${st.fileMeta ? clock(st.fileMeta.duration) : 'читаем…'} · ${mb(st.file.size)}`
      : 'Уже скачанный ролик или любой MP4 — сначала передадим его на сервер';
  }

  function renderRule(src) {
    const box = el('pubRule');
    if (!src) { box.innerHTML = ''; return; }
    const p = plan(src.duration);
    const yt = p.over ? (st.trim ? `${clock(p.youtube)} — без последних ${cutText(p.cut)}` : 'длиннее 3:00 — нужна обрезка') : `${clock(src.duration)} — целиком`;
    box.innerHTML = `
      <div class="pub-route"><span>YouTube Shorts</span><b class="${p.over && !st.trim ? 'warn' : ''}">${yt}</b></div>
      <div class="pub-route"><span>TikTok</span><b>${clock(src.duration)} — целиком</b></div>`;
  }

  function renderYoutube(src) {
    el('pubYtAccount').innerHTML = accountBadge('youtube');
    const box = el('pubYtTrim');
    const on = el('pubYt').checked;
    el('pubYtOptions').classList.toggle('is-off', !on);
    if (!src) {
      box.innerHTML = '<p class="muted tiny">Shorts принимает вертикальные ролики до 3:00. Если ролик длиннее, предложим обрезать конец.</p>';
      return;
    }
    if (src.width > src.height) {
      box.innerHTML = '<p class="pub-note err">Ролик горизонтальный — YouTube Shorts принимает только вертикальные или квадратные.</p>';
      return;
    }
    const p = plan(src.duration);
    if (!p.over) {
      box.innerHTML = `<p class="pub-note ok">✓ ${clock(src.duration)} — подходит для Shorts (до 3:00), обрезать не нужно.</p>`;
      return;
    }
    box.innerHTML = `
      <div class="pub-trim${st.trim ? ' is-on' : ''}">
        <b>Ролик ${clock(src.duration)} — YouTube Shorts принимает до 3:00.</b>
        <label class="pub-check"><input type="checkbox" id="pubTrim"${st.trim ? ' checked' : ''}${on ? '' : ' disabled'}> Обрезать конец для Shorts: убрать последние ${cutText(p.cut)}</label>
        <small>Обрежет компьютер перед загрузкой: в Shorts уйдут первые ${clock(p.youtube)}, звук в конце плавно затухнет. В TikTok уйдёт полная версия ${clock(src.duration)} — без обрезки.</small>
      </div>`;
  }

  function renderTiktok(src) {
    el('pubTtAccount').innerHTML = accountBadge('tiktok');
    el('pubTtOptions').classList.toggle('is-off', !el('pubTt').checked);
    el('pubTtFull').textContent = src ? `✓ В TikTok уйдёт полный ролик ${clock(src.duration)} — без обрезки.` : 'В TikTok всегда уходит полный ролик, без обрезки.';
  }

  function renderConfirm() {
    const mode = confirmMode();
    el('pubConfirm').querySelectorAll('button').forEach(b => b.setAttribute('aria-checked', String(b.dataset.confirm === mode)));
    el('pubConfirmHint').textContent = mode === 'manual'
      ? 'Агент загрузит ролик и заполнит форму, а последнюю кнопку нажмёте вы в окне браузера на ПК (ждём до 30 минут).'
      : 'Агент сам загрузит ролик, заполнит форму и нажмёт «Опубликовать». Окно браузера на ПК при этом будет видно.';
  }

  function blockers(src) {
    const out = [];
    const yt = el('pubYt').checked, tt = el('pubTt').checked;
    if (!src) out.push(st.source === 'file' ? (st.file ? 'дождитесь проверки файла' : 'выберите MP4-файл') : 'выберите ролик');
    if (!yt && !tt) out.push('отметьте YouTube Shorts или TikTok');
    if (yt) {
      if (st.status && !loggedIn('youtube')) out.push('войдите в YouTube');
      if (!el('pubTitle').value.trim()) out.push('укажите название');
      if (src && src.width > src.height) out.push('для Shorts нужен вертикальный ролик');
      else if (src && plan(src.duration).over && !st.trim) out.push('согласитесь обрезать конец для Shorts или снимите галочку YouTube');
    }
    if (tt && st.status && !loggedIn('tiktok')) out.push('войдите в TikTok');
    return out;
  }

  function renderHint(src = currentSource()) {
    const out = blockers(src);
    const button = el('pubStart');
    button.disabled = st.busy || out.length > 0;
    button.textContent = st.busy ? 'Отправляем…' : 'Опубликовать';
    const yt = el('pubYt').checked, tt = el('pubTt').checked;
    let hint = out.length ? 'Чтобы опубликовать: ' + out.join(', ') + '.' : '';
    if (!out.length && src) {
      const p = plan(src.duration);
      const parts = [];
      if (yt) parts.push(`YouTube Shorts — ${p.over ? clock(p.youtube) + ' (конец обрезан)' : clock(src.duration)}`);
      if (tt) parts.push(`TikTok — ${clock(src.duration)} целиком`);
      hint = 'Уйдёт: ' + parts.join(' · ') + '.';
      if (st.status && !agentReady()) hint += ' ПК сейчас не в сети — публикация начнётся, когда агент запустится.';
    }
    el('pubHint').textContent = hint;
  }

  function safeUrl(url) { return /^https:\/\//.test(url || '') ? url : ''; }

  function renderJobs() {
    const box = el('pubJobs');
    if (!st.jobs.length) { box.innerHTML = ''; return; }
    box.innerHTML = '<h3>Публикации этой части</h3>' + st.jobs.map(job => {
      const rows = Object.entries(job.targets || {}).map(([platform, t]) => {
        const url = safeUrl(t.url);
        const bar = t.status === 'running'
          ? `<span class="pub-bar"><i style="width:${Math.round((t.progress || 0) * 100)}%"></i></span>` : '<span></span>';
        const links = [
          url ? `<a class="btn btn-ghost btn-sm" href="${esc(url)}" target="_blank" rel="noopener">Открыть</a>` : '',
          t.screenshot ? `<a class="btn btn-ghost btn-sm" href="/api/stories/${job.storyId}/publish/${esc(job.id)}/${platform}/screenshot" target="_blank" rel="noopener">Снимок экрана</a>` : '',
        ].join('');
        return `<div class="pub-job-row" data-state="${esc(t.status)}">
          <b>${LABEL[platform] || esc(platform)}</b>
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
      return `<article class="pub-job"><header><span>${esc(job.title || job.source?.name || 'Ролик')}</span><small>${when(job.createdAt)} · ${clock(job.duration)}${manual}</small>${buttons}</header>${rows}</article>`;
    }).join('');
  }

  function fillText() {
    const draft = readDraft();
    const many = Object.keys(S.story?.revisions || {}).length > 1;
    const title = ((S.story?.title || '') + (many ? ` · Часть ${part()}` : '')).slice(0, 100);
    el('pubTitle').value = typeof draft.title === 'string' ? draft.title : title;
    el('pubDescription').value = typeof draft.description === 'string' ? draft.description : '';
  }

  function render() {
    if (!S.story) return;
    const key = `${S.story.id}:${part()}`;
    if (key !== st.key) {
      st.key = key; st.file = null; st.fileMeta = null; st.upload = null; st.trim = false; st.source = 'build'; st.jobs = [];
      fillText();
      renderJobs();
      loadJobs();
    }
    renderAccounts();
    renderSource();
    const src = currentSource();
    renderRule(src);
    renderYoutube(src);
    renderTiktok(src);
    renderConfirm();
    renderHint(src);
  }

  // --- сервер ------------------------------------------------------------------------
  function announceCommands(before, after) {
    for (const platform of ['youtube', 'tiktok']) {
      const was = before?.[platform]?.command;
      const now = after?.[platform];
      if (!was || !now || now.command) continue;
      const who = now.account ? ` · ${now.account}` : '';
      if (was.type === 'logout') toast(`${SITE[platform]}: сессия удалена с компьютера`, 'ok', 5000);
      else if (now.state === 'ok') toast(`${SITE[platform]}: вход выполнен${who}`, 'ok', 6000);
      else toast(`${SITE[platform]}: ${now.message || ACCOUNT_TEXT[now.state] || 'вход не выполнен'}`, 'err', 8000);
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
    const busy = ['youtube', 'tiktok'].some(p => st.status?.[p]?.command);
    st.statusPoll = setTimeout(async () => { await loadStatus(); pollStatus(); }, busy ? 2000 : 6000);
  }

  async function runCommand(platform, kind) {
    if (kind === 'logout' && !window.confirm(`Выйти из ${SITE[platform]}? Сессия будет удалена с компьютера, для публикации понадобится войти снова.`)) return;
    try {
      st.status = await api(`/api/publish/${platform}/${kind}`, { method: 'POST', body: {} });
      if (kind === 'login') toast(`На компьютере откроется окно ${SITE[platform]}: войдите и закройте его`, 'ok', 9000);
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
    for (const [platform, target] of Object.entries(after.targets || {})) {
      const was = before?.targets?.[platform]?.status;
      if (was === target.status) continue;
      if (target.status === 'done') toast(`${LABEL[platform]}: опубликовано`, 'ok', 6000);
      if (target.status === 'error') { toast(target.message || `${LABEL[platform]}: ошибка`, 'err', 10000); loadStatus(); }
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

  async function startPublish() {
    const src = currentSource();
    if (!src || st.busy || blockers(src).length) return;
    st.busy = true; renderHint(src);
    try {
      let source;
      if (src.kind === 'build') source = { exportId: src.exportId };
      else {
        if (!st.upload || st.upload.file !== st.file) st.upload = { file: st.file, meta: await uploadFile(st.file) };
        source = { uploadId: st.upload.meta.id };
      }
      const title = el('pubTitle').value.trim();
      const description = el('pubDescription').value.trim();
      const body = {
        part: part(), source, title, description, confirm: confirmMode(),
        youtube: { enabled: el('pubYt').checked, privacy: el('pubYtPrivacy').value, madeForKids: el('pubYtKids').checked, trim: st.trim },
        tiktok: { enabled: el('pubTt').checked, privacy: el('pubTtPrivacy').value, aigc: el('pubTtAigc').checked,
          caption: [title, description].filter(Boolean).join('\n\n') },
      };
      const job = await api(`/api/stories/${S.story.id}/publish`, { method: 'POST', body });
      if (src.kind === 'file') st.upload = null; // файл передан заданию
      st.jobs = [job, ...st.jobs.filter(j => j.id !== job.id)];
      toast(agentReady() ? 'Публикация передана компьютеру — на ПК откроется окно браузера' : 'Публикация ждёт компьютер: запустите агента', 'ok', 7000);
      renderJobs();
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

  function saveDraft() {
    try { localStorage.setItem(draftKey(), JSON.stringify({ title: el('pubTitle').value, description: el('pubDescription').value })); }
    catch { /* хранилище недоступно */ }
  }

  // --- события ----------------------------------------------------------------------
  panel.addEventListener('change', event => {
    const t = event.target;
    if (t.id === 'pubFile') { const file = t.files?.[0]; t.value = ''; pickFile(file); return; }
    if (t.name === 'pubSource') { st.source = t.value; st.trim = false; if (t.value === 'file' && !st.file) el('pubFile').click(); }
    if (t.id === 'pubTrim') st.trim = t.checked;
    if (['pubYt', 'pubTt', 'pubYtKids', 'pubTtAigc'].includes(t.id)) { prefs[t.id] = t.checked; savePrefs(); }
    if (t.id === 'pubYtPrivacy' || t.id === 'pubTtPrivacy') { prefs[t.id] = t.value; savePrefs(); }
    render();
  });
  panel.addEventListener('input', event => {
    if (event.target.id === 'pubTitle' || event.target.id === 'pubDescription') { saveDraft(); renderHint(); }
  });
  panel.addEventListener('click', event => {
    const b = event.target.closest('button');
    if (!b || b.disabled) return;
    if (b.id === 'pubPick') el('pubFile').click();
    else if (b.id === 'pubStart') startPublish();
    else if (b.dataset.cmd) runCommand(b.dataset.platform, b.dataset.cmd);
    else if (b.dataset.confirm) { prefs.confirm = b.dataset.confirm; savePrefs(); render(); }
    else if (b.dataset.retry) jobAction(b.dataset.retry, 'retry');
    else if (b.dataset.cancel) jobAction(b.dataset.cancel, 'cancel');
  });

  let active = false;
  function sync() {
    if (!S.story) return;
    const now = S.tab === 'content' && S.step === 10;
    if (now && !active) { active = true; loadStatus().then(pollStatus); }
    if (!now && active) { active = false; clearTimeout(st.statusPoll); }
    render();
  }
  window.addEventListener('studio-context', sync);
  window.addEventListener('export-status', () => { if (S.story) render(); });
  document.querySelector('#animPart')?.addEventListener('change', () => setTimeout(sync, 0));

  /** Шаг отмечается галочкой, если хотя бы одна площадка приняла эту часть. */
  window.publishDone = () => st.jobs.some(job => Object.values(job.targets || {}).some(t => t.status === 'done'));
  window.publishState = () => ({ ...st, source: currentSource() });
})();
