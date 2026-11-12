/* «Настройки»: четыре раздела с собственными адресами, все поля формы на месте, панель «Сохранить»
   только там, где есть что сохранять. Проверяется разметка и настоящий settings-nav.js в маленьком DOM-макете. */
const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const read = name => fs.readFileSync(__dirname + '/' + name, 'utf8');
const html = read('index.html'), app = read('app.js'), nav = read('navigation.js'), css = read('styles.css');
const SECTIONS = ['service', 'voice', 'computer', 'accounts'];

// 1. Разметка: вкладка настроек состоит из меню разделов и четырёх разделов — в порядке пути пользователя.
const settings = html.slice(html.indexOf('<section class="tab" data-tab="settings"'), html.indexOf('</main>'));
assert.deepStrictEqual([...settings.matchAll(/data-settings-section="([a-z]+)"/g)].map(m => m[1]), SECTIONS);
assert.deepStrictEqual([...settings.matchAll(/data-settings-link="([a-z]+)"/g)].map(m => m[1]), SECTIONS);
for (const name of SECTIONS) {
  assert.ok(settings.includes(`href="/settings/${name}" data-route data-settings-link="${name}"`), `ссылка раздела ${name}`);
  assert.ok(settings.includes(`data-settings-status="${name}"`), `строка состояния раздела ${name}`);
}
const section = name => {
  const start = settings.indexOf(`data-settings-section="${name}"`);
  const next = SECTIONS[SECTIONS.indexOf(name) + 1];
  return settings.slice(start, next ? settings.indexOf(`data-settings-section="${next}"`) : settings.indexOf('id="settingsSaveBar"'));
};
// 2. Каждая настройка лежит в своём разделе.
const PLACES = {
  service: ['setClodexKey', 'setFreesoundKey', 'btnTestKeys', 'setChatModel', 'setAnimModel', 'btnRefreshModels', 'setTemp', 'setEpisodes',
    'setDuration', 'setIdeaCount', 'setMinWords', 'setMaxWords', 'setCW', 'setCH', 'setSceneMaxDuration', 'setSceneMinCount',
    'setSceneMaxCount', 'setScenePlanAttempts', 'setAdvanced', 'btnClearLogs', 'btnResetSettings', 'promptFilter', 'promptGroups', 'runtimeServerCard'],
  voice: ['setFishKey', 'btnTestFishKey', 'setFishModel', 'setTtsConc', 'voiceList'],
  computer: ['agentCard', 'runtimePcCard'],
  accounts: ['accountsPath', 'accountsCard', 'warmupCard'],
};
for (const [name, ids] of Object.entries(PLACES)) {
  for (const id of ids) {
    assert.strictEqual(html.split(`id="${id}"`).length, 2, `#${id} есть в разметке ровно один раз`);
    assert.ok(section(name).includes(`id="${id}"`), `#${id} находится в разделе ${name}`);
  }
}
// 3. Все элементы, к которым app.js обращается в настройках, существуют (иначе страница падает при загрузке).
for (const id of new Set([...app.matchAll(/\$\('#((?:set|btn|keys|fish|models|ratio|prompt|voice|settings)[A-Za-z]*)'\)/g)].map(m => m[1])))
  assert.ok(html.includes(`id="${id}"`), `app.js использует #${id}, а в index.html его нет`);
// 4. «Компьютер» и «Аккаунты» применяются сразу: их поля не помечают форму несохранённой, панель «Сохранить» там скрыта.
for (const name of ['computer', 'accounts']) {
  assert.match(section(name).slice(0, 80), /data-autosave/, `раздел ${name} помечен data-autosave`);
  assert.ok(css.includes(`.tab[data-tab="settings"][data-section="${name}"]:not(.is-dirty)>.sticky-bar`), `панель сохранения скрыта в разделе ${name}`);
}
assert.match(app, /closest\('\[data-autosave\]'\)\) return;/);
assert.match(html, /<script src="\/ui-kit\.js[^"]*"><\/script>\s*<script src="\/settings-nav\.js[^"]*"><\/script>\s*<script src="\/preview-runtime\.js/,
  'settings-nav.js подключён до app.js');

// 5. settings-nav.js: переключение разделов, запоминание, строки состояния.
function element(attrs = {}) {
  const classes = new Set();
  return { dataset: { ...attrs }, hidden: false, textContent: '', scrollTop: 50, attributes: {},
    classList: { toggle(name, on) { on ? classes.add(name) : classes.delete(name); }, contains: name => classes.has(name) },
    setAttribute(name, value) { this.attributes[name] = value; }, removeAttribute(name) { delete this.attributes[name]; } };
}
function boot(saved) {
  const boxes = SECTIONS.map(name => element({ settingsSection: name }));
  const links = SECTIONS.map(name => element({ settingsLink: name }));
  const statuses = Object.fromEntries(SECTIONS.map(name => [name, element()]));
  const tab = element();
  tab.querySelectorAll = selector => selector === '[data-settings-section]' ? boxes : selector === '[data-settings-link]' ? links : [];
  tab.querySelector = selector => statuses[(selector.match(/data-settings-status="([a-z]+)"/) || [])[1]] || null;
  const store = new Map(saved ? [['settings-section', saved]] : []);
  const events = [];
  const context = { document: { querySelector: () => tab }, localStorage: { getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) },
    CustomEvent: class { constructor(type, init) { this.type = type; this.detail = init.detail; } } };
  context.window = context;
  context.dispatchEvent = event => events.push(event.detail.section);
  vm.runInNewContext(read('settings-nav.js'), context);
  return { api: context.SettingsNav, boxes, links, statuses, tab, store, events };
}
let page = boot();
assert.strictEqual(page.api.current(), 'service', 'первый раздел — «Сервис»');
assert.deepStrictEqual(page.boxes.map(box => box.hidden), [false, true, true, true]);
assert.strictEqual(page.api.show('accounts'), 'accounts');
assert.deepStrictEqual(page.boxes.map(box => box.hidden), [true, true, true, false]);
assert.strictEqual(page.tab.dataset.section, 'accounts');
assert.strictEqual(page.tab.scrollTop, 0, 'новый раздел открывается с начала');
assert.strictEqual(page.links[3].attributes['aria-current'], 'page');
assert.ok(!('aria-current' in page.links[0].attributes));
assert.strictEqual(page.store.get('settings-section'), 'accounts');
assert.deepStrictEqual(page.events, ['accounts']);
assert.strictEqual(page.api.show('nope'), 'accounts', 'незнакомый раздел не меняет текущий');
assert.strictEqual(page.api.title(), 'Аккаунты');
page.api.status('computer', 'в сети · HOME-PC', 'ok');
assert.deepStrictEqual([page.statuses.computer.textContent, page.statuses.computer.dataset.kind], ['в сети · HOME-PC', 'ok']);
page = boot('computer');
assert.strictEqual(page.api.current(), 'computer', 'раздел, открытый в прошлый раз, запоминается');
assert.strictEqual(boot('unknown').api.current(), 'service');

// 6. Адреса: /settings/<раздел> разбирается и собирается навигацией, сервер отдаёт по нему приложение.
assert.match(nav, /path\.match\(\/\^\\\/settings\(\?:\\\/\(\[a-z-\]\+\)\)\?\$\/\)/);
assert.match(nav, /return '\/settings\/' \+ \(window\.SettingsNav\?\.current\(\) \|\| 'service'\)/);
assert.match(read('../server/app.py'), /APP_ROUTE = re\.compile\(r"\/\(\?:projects\|settings\(\?:\/\[a-z-\]\+\)\?\|p\//);
for (const [file, href] of [['publish.js', '/settings/accounts'], ['export-client.js', '/settings/computer']])
  assert.ok(read(file).includes(`href="${href}" data-route`), `${file}: ссылка ведёт сразу в нужный раздел`);

console.log('Settings sections: four sections with own addresses, every control in its section, autosave sections without the save bar passed');
