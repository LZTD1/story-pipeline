import test from 'node:test';
import assert from 'node:assert/strict';
import {Relay, challengeVersion, createServer} from './tiktok_captcha_relay.mjs';

function fixture() {
  const calls = [];
  const cdp = {
    widget: {active: true, ready: true, images: ['data:image/webp;base64,AA', 'data:image/webp;base64,BB'],
      innerRatio: 128 / 210, handle: {x: 100, y: 200, width: 64, height: 40}, bound: 284},
    async evaluate() { return structuredClone(this.widget); },
    async call(method, params) { if (method.startsWith('Input.')) calls.push({method, ...params}); },
  };
  return {relay: new Relay(cdp), cdp, calls, version: challengeVersion(cdp.widget.images)};
}

test('human movement rotates the original touch; ending is an explicit separate action', async () => {
  const {relay, calls, version} = fixture();
  const {dragId} = await relay.input({phase: 'start', version, fraction: 0, y: 0});
  await relay.input({phase: 'move', version, dragId, fraction: .25, y: .1});
  assert.deepEqual(calls.map(c => c.type), ['touchStart', 'touchMove']);
  assert.deepEqual(calls[1].touchPoints, [{x: 203, y: 248.4, id: 1}]);
  await relay.input({phase: 'end', version, dragId, fraction: .3, y: 0});
  assert.deepEqual(calls.map(c => c.type), ['touchStart', 'touchMove', 'touchMove', 'touchEnd']);
  assert.equal(relay.drag, null);
});

test('stale image challenges cancel the original touch and never submit', async () => {
  const {relay, calls, cdp, version} = fixture();
  const {dragId} = await relay.input({phase: 'start', version, fraction: 0, y: 0});
  cdp.widget.images[0] += 'new';
  await assert.rejects(relay.input({phase: 'end', version, dragId, fraction: .4, y: 0}), /устарело/);
  assert.deepEqual(calls.map(c => c.type), ['touchStart', 'touchCancel']);
});

test('refreshing the challenge invalidates old gestures even when images are reused', async () => {
  const {relay, cdp, calls, version} = fixture();
  const {dragId} = await relay.input({phase: 'start', version, fraction: 0, y: 0});
  cdp.widget.challengeStamp = 'new request';
  await assert.rejects(relay.input({phase: 'end', version, dragId, fraction: .4, y: 0}), /устарело/);
  assert.equal(calls.at(-1).type, 'touchCancel');
});

test('invalid coordinates, stale starts, and wrong drag leases cannot inject pointer events', async () => {
  const {relay, calls, version} = fixture();
  for (const fraction of [NaN, Infinity, -.01, 1.01, '0.5']) {
    await assert.rejects(relay.input({phase: 'start', version, fraction, y: 0}), /координаты/);
  }
  await assert.rejects(relay.input({phase: 'start', version: '0'.repeat(64), fraction: 0, y: 0}), /устарело/);
  assert.equal(calls.length, 0);
  await relay.input({phase: 'start', version, fraction: 0, y: 0});
  await assert.rejects(relay.input({phase: 'end', version, dragId: 'wrong', fraction: .2, y: 0}), /завершено/);
  assert.equal(calls.length, 1);
  await relay.cancel();
});

test('expired widgets cannot be submitted', async () => {
  const {relay, cdp, calls, version} = fixture();
  const {dragId} = await relay.input({phase: 'start', version, fraction: 0, y: 0});
  cdp.widget.ready = false;
  await assert.rejects(relay.input({phase: 'end', version, dragId, fraction: .2, y: 0}), /устарело/);
  assert.equal(calls.at(-1).type, 'touchCancel');
  assert.ok(!calls.some(c => c.type === 'touchEnd'));
});

test('an uncertain browser command cancels the held touch without retrying the answer', async () => {
  const {relay, cdp, calls, version} = fixture();
  const original = cdp.call.bind(cdp);
  cdp.call = async (method, params) => {
    await original(method, params);
    if (params?.type === 'touchEnd') throw new Error('transport timeout');
  };
  const {dragId} = await relay.input({phase: 'start', version, fraction: 0, y: 0});
  await assert.rejects(relay.input({phase: 'end', version, dragId, fraction: .2, y: 0}), /timeout/);
  assert.equal(calls.filter(call => call.type === 'touchEnd').length, 1);
  assert.equal(calls.at(-1).type, 'touchCancel');
  assert.equal(relay.drag, null);
});

test('HTTP surface exports only widget data and rejects cross-origin actions and old stream routes', async t => {
  const {relay, version} = fixture(), root = '/' + 'a'.repeat(64);
  const server = createServer(relay, {root, origin: 'https://allowed.example', expires: Date.now() + 60000, html: '<html>Manual</html>'});
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => { server.closeAllConnections(); server.close(); });
  const base = `http://127.0.0.1:${server.address().port}`;
  assert.equal((await fetch(base + '/')).status, 404);
  assert.equal((await fetch(base + root + '/shot')).status, 404);
  const response = await fetch(base + root + '/state'), state = await response.json();
  assert.equal(response.headers.get('cache-control'), 'no-store');
  assert.equal(state.version, version);
  assert.equal(state.handle, undefined); assert.equal(state.bound, undefined);
  assert.equal((await (await fetch(base + root + '/state?version=' + version)).json()).images, undefined);
  const post = origin => fetch(base + root + '/input', {method: 'POST', headers: {
    'Origin': origin, 'Content-Type': 'application/json',
  }, body: JSON.stringify({phase: 'start', version, fraction: 0, y: 0})});
  assert.equal((await post('https://evil.example')).status, 403);
  assert.equal((await post('https://allowed.example')).status, 200);
  await relay.cancel();
});
