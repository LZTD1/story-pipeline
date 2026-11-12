'use strict';
/* «Настройки»: четыре раздела вместо одной длинной страницы.

   service  — «Сервис»: ключи, модели ИИ, параметры историй, промпты, браузер сервера;
   voice    — «Озвучка»: генерация голоса (Fish Audio) и список голосов;
   computer — «Компьютер»: агент на ПК и его браузер;
   accounts — «Аккаунты»: вход в YouTube и TikTok, перенос сессии на сервер, прогрев TikTok.

   У раздела свой адрес (/settings/accounts — см. navigation.js) и строка состояния в меню разделов:
   её обновляют модули, которые знают состояние (app.js, export-client.js, publish.js).
   Подключается до app.js: showTab и маршруты уже могут переключать раздел. */
(() => {
  const SECTIONS = ['service', 'voice', 'computer', 'accounts'];
  const TITLES = { service: 'Сервис', voice: 'Озвучка', computer: 'Компьютер', accounts: 'Аккаунты' };
  const KEY = 'settings-section';
  const tab = document.querySelector('.tab[data-tab="settings"]');
  if (!tab) return;
  const valid = name => SECTIONS.includes(name);
  let saved = null;
  try { saved = localStorage.getItem(KEY); } catch { /* хранилище недоступно */ }
  let current = valid(saved) ? saved : SECTIONS[0];

  function paint() {
    tab.dataset.section = current;
    for (const box of tab.querySelectorAll('[data-settings-section]')) box.hidden = box.dataset.settingsSection !== current;
    for (const link of tab.querySelectorAll('[data-settings-link]')) {
      const on = link.dataset.settingsLink === current;
      link.classList.toggle('is-active', on);
      if (on) link.setAttribute('aria-current', 'page'); else link.removeAttribute('aria-current');
    }
  }

  /** Открывает раздел; незнакомое имя оставляет текущий. Возвращает имя открытого раздела. */
  function show(name) {
    if (!valid(name) || name === current) { paint(); return current; }
    current = name;
    try { localStorage.setItem(KEY, current); } catch { /* хранилище недоступно */ }
    paint();
    tab.scrollTop = 0;
    window.dispatchEvent(new CustomEvent('settings-section', { detail: { section: current } }));
    return current;
  }

  /** Строка состояния раздела в меню: kind — '' (обычная), 'ok' или 'warn'. */
  function status(section, text, kind = '') {
    const el = tab.querySelector(`[data-settings-status="${section}"]`);
    if (!el) return;
    if (el.textContent !== text) el.textContent = text;
    el.dataset.kind = kind;
  }

  window.SettingsNav = { SECTIONS, TITLES, valid, show, status, current: () => current, title: () => TITLES[current] };
  paint();
})();
