'use strict';
/* «Настройки» → «Аккаунты» → «Прогрев TikTok»: браузер ПК (агент) или браузер сервера листает ленту
   «Для вас» как обычный зритель. У каждого аккаунта TikTok — где прогревать, выключатель, автоотключение,
   расписание (1–3 раза в сутки) и правила просмотра. Изменения сохраняются сразу; сеанс идёт в профиле
   браузера этого аккаунта — на ПК или на сервере (сессию на сервер один раз переносят с ПК). */
(() => {
  const card = document.querySelector('#warmupCard');
  if (!card) return;
  const CHANNELS = ['tiktok', 'tiktok2'];
  const STATUS = { queued: 'ждёт ПК', running: 'идёт', done: 'готово', stopped: 'остановлен', error: 'ошибка', missed: 'пропущен' };
  const RULES = [
    ['skip', 'Пропустить сразу', 'листает через 1–2,5 с'],
    ['half', 'До середины', 'около половины ролика'],
    ['full', 'Целиком', 'до конца и чуть дольше'],
    ['halfPlus', 'Середина + часть второй половины', 'случайная точка после середины'],
  ];
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  const st = { data: null, channel: localStorage.getItem('warmup-channel') === 'tiktok2' ? 'tiktok2' : 'tiktok', timer: 0, saving: 0, rulesOpen: {} };
  const clock = s => { s = Math.max(0, Math.round(s)); const m = Math.floor(s / 60); return `${m}:${String(s % 60).padStart(2, '0')}`; };
  const when = ts => ts ? new Date(ts * 1000).toLocaleString('ru-RU', { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '';
  const info = () => st.data?.accounts?.[st.channel];

  card.innerHTML = `
    <h3>Прогрев TikTok <span class="muted tiny">автопросмотр ленты «Для вас», как у обычного зрителя</span></h3>
    <div class="warm-top">
      <div class="segmented" id="warmChannel" role="radiogroup" aria-label="Аккаунт TikTok">
        ${CHANNELS.map(ch => `<button type="button" role="radio" data-warm-channel="${ch}">TikTok ${ch === 'tiktok2' ? 2 : 1}</button>`).join('')}
      </div>
      <span class="warm-agent" id="warmAgent"></span>
    </div>
    <div id="warmBody"></div>
    <p class="muted tiny warm-risk">Прогрев идёт в профиле браузера этого аккаунта — на ПК (агент должен быть включён) или на сервере (сессию один раз переносят с ПК, дальше ПК не нужен). Публикация, вход и проверка аккаунта важнее: если они ждут тот же браузер, прогрев уступает его и сеанс завершается. Автоматизация может противоречить правилам TikTok — держите умеренные настройки и длительность.</p>`;
  const body = card.querySelector('#warmBody');

  function rulesHtml(rules) {
    return `<details class="warm-rules"${st.rulesOpen[st.channel] ? ' open' : ''}><summary>Правила просмотра</summary>
      <p class="muted tiny">Как часто ролик досматривается так или иначе (доли нормируются, сумма не обязана быть 100 %). Всё случайно для каждого ролика.</p>
      <div class="warm-grid">${RULES.map(([key, title, hint]) => `<label class="field"><span>${title}, %</span><input type="number" min="0" max="100" step="1" data-rule="${key}" value="${rules[key]}"><small class="muted tiny">${hint}</small></label>`).join('')}</div>
      <p class="muted tiny">Из роликов, досмотренных дальше середины («Целиком» и «Середина + …»):</p>
      <div class="warm-grid">
        <label class="field"><span>Только лайк, %</span><input type="number" min="0" max="100" step="1" data-rule="like" value="${rules.like}"><small class="muted tiny">лайк — после середины ролика</small></label>
        <label class="field"><span>Комментарий + лайк, %</span><input type="number" min="0" max="100" step="1" data-rule="comment" value="${rules.comment}"><small class="muted tiny">комментарий — ссылка на этот ролик</small></label>
      </div>
      <p class="muted tiny">Предохранители на сеанс: не больше ${st.data?.limits?.likes ?? 60} лайков и ${st.data?.limits?.comments ?? 10} комментариев, один ролик — не дольше ${Math.round((st.data?.limits?.maxWatch ?? 240) / 60)} мин.</p>
    </details>`;
  }

  function activeHtml(session, config) {
    if (!session) return '';
    const now = Date.now() / 1000;
    const s = session.stats || {};
    const left = session.status === 'running' && session.until ? Math.max(0, session.until - now) : null;
    const share = left === null ? 0 : Math.min(100, Math.round((1 - left / Math.max(1, session.duration)) * 100));
    const link = session.current ? ` · <a href="${esc(session.current)}" target="_blank" rel="noopener">текущий ролик</a>` : '';
    return `<div class="warm-active" data-state="${esc(session.status)}">
      <div class="warm-active-top"><b>${session.status === 'running' ? `Идёт прогрев${session.where === 'server' ? ' на сервере' : ''}` : session.where === 'server' ? 'Прогрев ждёт браузер сервера' : 'Прогрев ждёт компьютер'}</b>
        <span class="muted tiny">${session.trigger === 'schedule' ? `по расписанию (${esc(session.slot || '')})` : 'запущен вручную'}${left !== null ? ` · до автоотключения ${clock(left)}` : ` · ${Math.round(session.duration / 60)} мин`}</span></div>
      ${left !== null ? `<span class="pub-bar warm-bar"><i style="width:${share}%"></i></span>` : ''}
      <span class="tiny">Роликов: <b>${s.videos || 0}</b> (пропущено ${s.skip || 0}, до середины ${s.half || 0}, целиком ${s.full || 0}, дальше середины ${s.halfPlus || 0}) · лайков: <b>${s.likes || 0}</b> · комментариев: <b>${s.comments || 0}</b>${link}</span>
      <span class="muted tiny">${esc(session.message || '')}</span>
      ${(session.warnings || []).length ? `<span class="muted tiny">Не все действия выполнены: ${session.warnings.map(esc).join('; ')}</span>` : ''}
    </div>`;
  }

  function historyHtml(sessions) {
    const done = sessions.filter(s => !['queued', 'running'].includes(s.status));
    if (!done.length) return '';
    return `<div class="warm-history"><b class="tiny">Последние сеансы</b>${done.map(s => `<div class="warm-row" data-state="${s.status === 'done' && s.warnings?.length ? 'warning' : esc(s.status)}">
      <span>${when(s.startedAt || s.createdAt)}</span><span>${s.trigger === 'schedule' ? 'по расписанию' : 'вручную'}</span>
      <span class="warm-state">${s.status === 'done' && s.warnings?.length ? 'с предупреждениями' : STATUS[s.status] || esc(s.status)}</span><span class="muted">${esc(s.message || '')}</span></div>`).join('')}</div>`;
  }

  /** Кто выполняет прогрев этого аккаунта и готов ли он: агент на ПК или браузер сервера. */
  function placeHtml(where) {
    if (where === 'server') {
      const server = window.runtimeState?.()?.server;
      const link = '<small class="muted"><a href="/settings/service" data-route data-scroll="runtimeServerCard">«Сервис» → «Браузер на сервере»</a></small>';
      if (!server) return '<span class="pub-chip none">браузер сервера: проверяем…</span>';
      if (server.status === 'error') return `<span class="pub-chip err">браузер сервера не готов</span> ${link}`;
      if (['installing', 'checking'].includes(server.status)) return '<span class="pub-chip run">браузер сервера готовится…</span>';
      return `<span class="pub-chip ok">браузер сервера готов</span> <small class="muted">${server.runner?.busy ? 'сейчас занят другим заданием — прогрев начнётся после него'
        : server.chrome ? 'ПК для прогрева не нужен' : 'без Google Chrome ролики TikTok могут не воспроизводиться'}</small>`;
    }
    const agent = st.data?.agent;
    return !agent ? '<span class="pub-chip none">проверяем…</span>'
      : agent.online ? `<span class="pub-chip ok">ПК в сети</span> <small class="muted">${esc(agent.name || '')}</small>`
      : '<span class="pub-chip err">ПК не в сети</span> <small class="muted">запустите агента: <a href="/settings/computer" data-route>раздел «Компьютер»</a></small>';
  }

  function render() {
    const rules = body.querySelector('.warm-rules');
    if (rules) st.rulesOpen[body.dataset.channel] = rules.open;
    card.querySelectorAll('[data-warm-channel]').forEach(b => b.setAttribute('aria-checked', String(b.dataset.warmChannel === st.channel)));
    const item = info();
    card.querySelector('#warmAgent').innerHTML = placeHtml(item?.config?.where === 'server' ? 'server' : 'pc');
    if (!item) { body.innerHTML = '<p class="muted tiny">Загрузка…</p>'; return; }
    const config = item.config, login = item.login || {}, active = item.active;
    // Пока пользователь вводит значение в поле, не перерисовываем карточку под ним.
    if (body.contains(document.activeElement) && document.activeElement.matches('input:not([type=checkbox])')) {
      const box = body.querySelector('.warm-live');
      if (box) box.innerHTML = activeHtml(active, config);
      return;
    }
    const where = config.where === 'server' ? 'server' : 'pc', remote = item.serverLogin || {};
    const loggedIn = (where === 'server' ? remote.state : login.state) === 'ok';
    const n = st.channel === 'tiktok2' ? 2 : 1, agentOnline = !!st.data?.agent?.online;
    const transferring = item.pcCommand?.type === 'transfer' || remote.command;
    // Почему «Запустить сейчас» недоступна — словами, а не просто серой кнопкой.
    const blocked = !config.enabled ? 'Чтобы запустить сеанс, включите автопрогрев.'
      : loggedIn ? '' : where === 'server' ? `Чтобы запустить сеанс, перенесите сессию TikTok ${n} на сервер.` : `Чтобы запустить сеанс, войдите в TikTok ${n} на ПК.`;
    const pcLine = login.state === 'ok' ? `<span class="pub-dot ok"></span> ПК: <b>${esc(login.account || 'вход выполнен')}</b>`
      : `<span class="pub-chip ${esc(login.state || 'none')}">ПК: вход не выполнен</span> <span class="muted tiny">Войдите в TikTok ${n} в карточке «Аккаунты YouTube и TikTok» выше.</span>`;
    const serverLine = remote.state === 'ok' ? `<span class="pub-dot ok"></span> Сервер: <b>${esc(remote.account || 'сессия есть')}</b>`
      : `<span class="pub-chip ${esc(remote.state || 'none')}">Сервер: ${remote.state === 'expired' ? 'сессия истекла' : 'сессии нет'}</span>`;
    const transfer = `<button type="button" class="btn ${remote.state === 'ok' ? 'btn-ghost' : 'btn-primary'} btn-sm" data-warm-transfer${agentOnline && login.state === 'ok' && !transferring ? '' : ' disabled'}
      title="Сессия профиля ПК переносится в браузер сервера: дальше прогрев идёт на сервере, даже когда ПК выключен">${transferring ? 'Переносим…' : remote.state === 'ok' ? 'Перенести заново' : 'Перенести на сервер'}</button>`;
    body.dataset.channel = st.channel;
    body.innerHTML = `
      <div class="warm-line">
        <label class="field warm-where"><span>Где прогревать</span><select data-warm="where">
          <option value="pc"${where === 'pc' ? ' selected' : ''}>На ПК — браузер компьютера</option>
          <option value="server"${where === 'server' ? ' selected' : ''}>На сервере — ПК может быть выключен</option></select></label>
      </div>
      <div class="warm-account">${where === 'pc' ? pcLine : `${serverLine} ${transfer}`}</div>
      ${where === 'server' ? `<p class="muted tiny">${remote.command ? esc(remote.command.message || 'Сервер проверяет сессию…') : esc(remote.message ? remote.message.replace(/\.?$/, '.') : '')}
        ${remote.state !== 'ok' ? `Чтобы прогревать на сервере, один раз перенесите сессию: войдите в TikTok ${n} на ПК (карточка «Аккаунты YouTube и TikTok»), ПК и агент должны быть включены. ${login.state === 'ok' ? '' : 'Сейчас на ПК нет входа.'}` : ''}</p>` : ''}
      <label class="warm-switch"><input type="checkbox" data-warm="enabled"${config.enabled ? ' checked' : ''}><b>Автопрогрев включён</b>
        <small class="muted tiny">выключатель останавливает идущий сеанс и отключает расписание</small></label>
      <div class="warm-section${config.enabled ? '' : ' is-off'}">
        <div class="warm-line">
          <label class="field warm-num"><span>Автоотключение через, мин</span><input type="number" min="5" max="240" step="5" data-warm="duration" value="${config.duration}"></label>
          ${active ? `<button type="button" class="btn btn-ghost" data-warm-action="stop">Остановить прогрев</button>`
            : `<button type="button" class="btn btn-primary" data-warm-action="start"${blocked ? ' disabled' : ''}>Запустить сейчас на ${config.duration} мин</button>`}
          ${!active && blocked ? `<span class="muted tiny warm-blocked">${blocked}</span>` : ''}
        </div>
        <label class="field"><span>Максимальная длительность ролика, сек</span>
          <input type="number" min="1" max="3600" step="1" data-warm="maxVideoDuration" value="${config.maxVideoDuration ?? 30}">
          <small class="muted tiny">Ролики длиннее лимита сразу пропускаются без лайков и комментариев. По умолчанию — 30 секунд. Изменение применяется со следующего сеанса.</small></label>
        <div class="warm-live">${activeHtml(active, config)}</div>
        <div class="warm-schedule">
          <label class="warm-switch"><input type="checkbox" data-warm="schedule.enabled"${config.schedule.enabled ? ' checked' : ''}><b>По расписанию</b>
            <small class="muted tiny">${config.schedule.times.length} ${config.schedule.times.length === 1 ? 'раз' : 'раза'} в сутки, часовой пояс ${esc(config.timezone)}</small></label>
          <div class="warm-line${config.schedule.enabled ? '' : ' is-off'}">
            ${config.schedule.times.map((t, i) => `<span class="warm-time"><input type="time" data-time="${i}" value="${esc(t)}" aria-label="Время запуска ${i + 1}">${config.schedule.times.length > 1 ? `<button type="button" class="icon-btn" data-time-remove="${i}" title="Убрать">✕</button>` : ''}</span>`).join('')}
            ${config.schedule.times.length < 3 ? '<button type="button" class="btn btn-ghost btn-sm" data-time-add>＋ Время</button>' : ''}
            <label class="field warm-num"><span>Каждый сеанс, мин</span><input type="number" min="5" max="240" step="5" data-warm="schedule.duration" value="${config.schedule.duration}"></label>
          </div>
          <p class="muted tiny">${item.nextRun ? `Следующий запуск: ${when(item.nextRun)}.` : config.schedule.enabled ? 'Включите автопрогрев, чтобы расписание работало.' : 'Расписание выключено.'}${config.timezone !== zone ? ` Часовой пояс этого браузера — ${esc(zone)}: он сохранится при следующем изменении.` : ''}</p>
        </div>
        ${rulesHtml(config.rules)}
        ${historyHtml(item.sessions || [])}
      </div>
      <p class="muted tiny warm-saved" role="status"></p>`;
  }

  function status(text, kind = '') {
    const el = body.querySelector('.warm-saved');
    if (el) { el.textContent = text; el.dataset.kind = kind; }
  }

  async function load() {
    try { st.data = await api('/api/warmup'); } catch (e) { if (!st.data) body.innerHTML = `<p class="muted tiny">${esc(e.message)}</p>`; return; }
    render();
  }

  /** Сохраняет изменение настроек аккаунта сразу (часовой пояс берётся из браузера). */
  async function save(patch) {
    const channel = st.channel, seq = ++st.saving;
    status('Сохраняем…');
    try {
      st.data = await api(`/api/warmup/${channel}`, { method: 'POST', body: { config: { ...patch, timezone: zone } } });
      if (seq === st.saving) { render(); status('Сохранено', 'ok'); }
    } catch (e) {
      toast(e.message, 'err', 8000);
      await load();
      status(e.message, 'err');
    }
  }

  async function action(kind) {
    try {
      st.data = await api(`/api/warmup/${st.channel}/${kind}`, { method: 'POST', body: {} });
      const onServer = info()?.config?.where === 'server';
      toast(kind === 'start' ? (onServer ? 'Прогрев запущен в браузере сервера — ПК для него не нужен'
        : st.data.agent?.online ? 'Прогрев передан компьютеру — на ПК откроется лента TikTok' : 'Прогрев ждёт компьютер: запустите агента')
        : 'Прогрев останавливается — досмотрим ролик и закроем браузер', 'ok', 7000);
    } catch (e) { toast(e.message, 'err', 8000); }
    render(); poll();
  }

  /** Перенос сессии ПК → сервер (та же команда, что в карточке «Аккаунты»). */
  async function transfer() {
    try {
      await api(`/api/publish/${st.channel}/transfer`, { method: 'POST', body: { where: 'pc' } });
      toast(`TikTok ${st.channel === 'tiktok2' ? 2 : 1}: ПК передаёт сессию на сервер, затем сервер проверит вход — около минуты`, 'ok', 8000);
    } catch (e) { toast(e.message, 'err', 9000); }
    await load(); poll();
  }

  function times() { return [...body.querySelectorAll('[data-time]')].map(input => input.value).filter(Boolean); }

  card.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b || b.disabled) return;
    if (b.dataset.warmChannel) { st.channel = b.dataset.warmChannel; localStorage.setItem('warmup-channel', st.channel); render(); return; }
    if (b.dataset.warmAction) return action(b.dataset.warmAction);
    if (b.dataset.warmTransfer !== undefined) return transfer();
    const config = info()?.config;
    if (!config) return;
    if (b.dataset.timeAdd !== undefined) {
      const last = config.schedule.times.at(-1) || '12:00', [h, m] = last.split(':').map(Number);
      save({ schedule: { times: [...config.schedule.times, `${String((h + 5) % 24).padStart(2, '0')}:${String(m).padStart(2, '0')}`] } });
    }
    if (b.dataset.timeRemove !== undefined) save({ schedule: { times: config.schedule.times.filter((_, i) => i !== +b.dataset.timeRemove) } });
  });
  card.addEventListener('change', e => {
    const t = e.target, config = info()?.config;
    if (!config) return;
    if (t.dataset.warm === 'enabled') return save({ enabled: t.checked });
    if (t.dataset.warm === 'where') return save({ where: t.value });
    if (t.dataset.warm === 'schedule.enabled') return save({ schedule: { enabled: t.checked } });
    if (t.dataset.warm === 'duration') return save({ duration: +t.value });
    if (t.dataset.warm === 'maxVideoDuration') return save({ maxVideoDuration: +t.value });
    if (t.dataset.warm === 'schedule.duration') return save({ schedule: { duration: +t.value } });
    if (t.dataset.time !== undefined) return save({ schedule: { times: times() } });
    if (t.dataset.rule) return save({ rules: { [t.dataset.rule]: +t.value } });
  });

  /* Опрос: чаще, пока идёт сеанс и открыты настройки. */
  function poll() {
    clearTimeout(st.timer);
    const visible = S.tab === 'settings';
    const busy = Object.values(st.data?.accounts || {}).some(a => a.active || a.pcCommand || a.serverLogin?.command);
    st.timer = setTimeout(async () => { if (S.tab === 'settings') await load(); poll(); }, visible && busy ? 3000 : 15000);
  }
  window.addEventListener('popstate', () => { if (S.tab === 'settings') load(); });
  window.addEventListener('runtime-status', () => { if (S.tab === 'settings') render(); });
  const observer = new MutationObserver(() => { if (S.tab === 'settings') { load(); poll(); } });
  observer.observe(document.querySelector('.tab[data-tab="settings"]'), { attributes: true, attributeFilter: ['class'] });
  load().then(poll);
})();
