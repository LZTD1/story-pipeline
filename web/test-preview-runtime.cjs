const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const listeners = new Set(), sent = [];
let sequence = 0;
const context = {
  window: {addEventListener: (_, fn) => listeners.add(fn), removeEventListener: (_, fn) => listeners.delete(fn)},
  crypto: {randomUUID: () => `preview-${++sequence}`}, location: {origin: 'https://studio.test'},
  setTimeout, clearTimeout, Promise, Uint8Array,
  // Шрифты кадра недоступны (нет сети): показ не должен от них зависеть.
  fetch: async () => { throw new Error('offline'); },
};
const tick = () => new Promise(resolve => setTimeout(resolve, 5));
vm.runInNewContext(fs.readFileSync(__dirname + '/preview-runtime.js', 'utf8') + '\nglobalThis.runtime = PreviewRuntime;', context);
const runtime = context.runtime, frame = {contentWindow: {postMessage: data => sent.push(data)}, setAttribute(name, value) { this[name] = value; }};
const canvas = {width: 540, height: 960, getContext: () => ({clearRect() {}})};
const receive = (data, source = frame.contentWindow, origin = 'null') => {
  for (const listener of listeners) listener({data, source, origin});
};
(async () => {
  const errors = [], issues = [], loading = runtime.load(frame, canvas, '<img src="https://untrusted.test/pixel"><canvas></canvas>', error => errors.push(error), found => issues.push(found));
  await tick();
  assert.equal(frame.sandbox, 'allow-scripts');
  assert(frame.srcdoc.indexOf('Content-Security-Policy') < frame.srcdoc.indexOf('https://untrusted.test/pixel'));
  assert.doesNotMatch(fs.readFileSync(__dirname + '/preview-runtime.js', 'utf8'), /DOMParser|innerHTML/);
  assert.match(frame.srcdoc, /default-src 'none'/);
  assert.match(frame.srcdoc, /connect-src 'none'/);
  assert.match(frame.srcdoc, /form-action 'none'/);
  const ready = {channel: 'preview-1', type: 'ready', duration: 8, cues: [{key: 'c1', text: 'Text', start: 0, end: 8}]};
  receive(ready, {}); receive(ready, frame.contentWindow, 'https://studio.test');
  receive({...ready, channel: 'stale'});
  assert.equal(runtime.current().STA_DURATION, undefined, 'Unrelated windows/origins/sessions cannot drive the player');
  receive(ready);
  const player = await loading;
  assert.equal(player.STA_DURATION, 8); assert.equal(player.STA_CUES().length, 1);
  player.STA_RENDER(2); assert.equal(sent.at(-1).time, 2);
  const checked = player.check(3);
  receive({channel: 'preview-1', type: 'result', id: sent.at(-1).id}); await checked;
  const broken = player.check(4);
  receive({channel: 'preview-1', type: 'error', id: sent.at(-1).id, error: 'render failed'});
  await assert.rejects(broken, /render failed/);
  const snapshot = player.snapshot(), bitmap = {};
  receive({channel: 'preview-1', type: 'result', id: sent.at(-1).id, bitmap});
  assert.equal(await snapshot, bitmap);
  // Сцена начинается с затемнения: афиша ищет первый непустой кадр, а не показывает чёрный экран.
  const poster = player.poster([0, .5, 1]);
  assert.equal(sent.at(-1).type, 'probe'); assert.equal(sent.at(-1).time, 0);
  receive({channel: 'preview-1', type: 'result', id: sent.at(-1).id, value: {blank: true}}); await tick();
  assert.equal(sent.at(-1).time, .5);
  receive({channel: 'preview-1', type: 'result', id: sent.at(-1).id, value: {blank: false}});
  assert.equal(await poster, .5);
  // Сбой одной сцены не роняет плеер: кадр сообщает номера сцен с ошибкой.
  receive({channel: 'preview-1', type: 'issues', errors: {2: 'x is not defined'}});
  assert.deepEqual(issues, [{2: 'x is not defined'}]); assert.equal(player.sceneErrors[2], 'x is not defined');
  const cancelled = player.check(5); runtime.clear();
  await assert.rejects(cancelled, /Предпросмотр закрыт/);
  assert.equal(runtime.current(), null); assert.equal(listeners.size, 0);
  assert.equal(errors.length, 0);
  // Страница открыта по http://IP:порт — незащищённый контекст: crypto.randomUUID там нет, и раньше
  // плеер падал до загрузки кадра (чёрный экран). Канал должен создаваться и без него.
  for (const crypto of [{getRandomValues: bytes => { bytes.fill(7); return bytes; }}, {}]) {
    const plain = {...context, crypto, window: {addEventListener() {}, removeEventListener() {}}};
    vm.runInNewContext(fs.readFileSync(__dirname + '/preview-runtime.js', 'utf8') + '\nglobalThis.runtime = PreviewRuntime;', plain);
    const target = {contentWindow: {postMessage() {}}, setAttribute(name, value) { this[name] = value; }};
    const waiting = plain.runtime.load(target, canvas, '<canvas></canvas>', () => {});
    await tick();
    assert.match(target.srcdoc, /"[0-9a-f]{32}"/, 'канал — 32 шестнадцатеричных символа');
    plain.runtime.clear(); await assert.rejects(waiting, /Предпросмотр закрыт/);
  }
  console.log('Preview isolation: scripts-only sandbox, restrictive CSP, checked message sources, render errors, snapshots and disposal passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
