// Manual assistance for the TikTok browser already running on this server.
// No screenshot stream, captcha answer computation, cookies, or verification tokens.
import http from 'node:http';
import {createHash, randomBytes} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {fileURLToPath} from 'node:url';

export function challengeVersion(images, stamp = '') {
  return createHash('sha256').update(images.join('\0') + '\0' + stamp).digest('hex');
}

// This function executes in the existing TikTok page. Export rendered images only.
export function readWidget() {
  const modal = document.querySelector('.captcha-verify-container');
  if (!modal) return {active: false};
  const images = [...modal.querySelectorAll('img[alt="Captcha"]')];
  const button = modal.querySelector('#captcha_slide_button');
  const handle = button?.parentElement;
  const track = handle?.parentElement;
  const rect = element => element?.getBoundingClientRect().toJSON();
  const source = image => image?.currentSrc || image?.src || '';
  const challengeStamp = modal.innerText.match(/\b\d{14}[A-F\d]{12,}\b/)?.[0] || '';
  const ready = images.length === 2 && images.every(image => image.complete &&
    image.naturalWidth > 0 && image.style.clipPath === 'circle(50%)' &&
    source(image).startsWith('data:image/') && source(image).length < 2_000_000) &&
    button && track && getComputedStyle(images[0]).display !== 'none';
  return {
    active: true, ready: Boolean(ready),
    message: modal.innerText.replace(challengeStamp || /$^/, '').slice(0, 500),
    challengeStamp,
    images: ready ? images.map(source) : [],
    innerRatio: ready ? images[1].offsetHeight / images[0].offsetHeight : null,
    handle: rect(handle), track: rect(track),
    bound: ready ? track.offsetWidth - button.offsetWidth : null,
  };
}

export class Cdp {
  constructor(endpoint) { this.endpoint = endpoint; this.pending = new Map(); this.seq = 0; }
  async connect() {
    if (this.ws?.readyState === WebSocket.OPEN) return;
    if (this.connecting) return this.connecting;
    this.connecting = this.open();
    try { await this.connecting; } finally { this.connecting = null; }
  }
  async open() {
    const targets = await (await fetch(this.endpoint + '/json/list', {signal: AbortSignal.timeout(5000)})).json();
    const target = targets.find(target => {
      try { const u = new URL(target.url); return target.type === 'page' && u.protocol === 'https:' &&
        (u.hostname === 'www.tiktok.com' || u.hostname === 'tiktok.com'); } catch { return false; }
    });
    if (!target) throw new Error('Серверный браузер TikTok не открыт');
    this.ws = new WebSocket(target.webSocketDebuggerUrl);
    this.ws.onmessage = event => {
      const message = JSON.parse(event.data), pending = this.pending.get(message.id);
      if (!pending) return;
      this.pending.delete(message.id); clearTimeout(pending.timer);
      message.error ? pending.reject(new Error('Браузер отклонил команду')) : pending.resolve(message.result);
    };
    this.ws.onclose = () => {
      for (const pending of this.pending.values()) { clearTimeout(pending.timer); pending.reject(new Error('Браузер отключился')); }
      this.pending.clear();
    };
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => { this.ws.close(); reject(new Error('Браузер не отвечает')); }, 6000);
      this.ws.onopen = () => { clearTimeout(timer); resolve(); };
      this.ws.onerror = () => { clearTimeout(timer); reject(new Error('Не удалось подключиться к браузеру')); };
    });
  }
  async call(method, params = {}) {
    await this.connect();
    return new Promise((resolve, reject) => {
      const id = ++this.seq;
      const timer = setTimeout(() => { this.pending.delete(id); reject(new Error('Браузер не ответил вовремя')); }, 8000);
      this.pending.set(id, {resolve, reject, timer});
      this.ws.send(JSON.stringify({id, method, params}));
    });
  }
  async evaluate(fn) {
    const result = await this.call('Runtime.evaluate', {expression: '(' + fn.toString() + ')()', returnByValue: true});
    if (result.exceptionDetails) throw new Error('Не удалось прочитать виджет');
    return result.result.value;
  }
}

export class Relay {
  constructor(cdp) { this.cdp = cdp; this.drag = null; }
  async state() {
    const widget = await this.cdp.evaluate(readWidget);
    widget.version = widget.ready ? challengeVersion(widget.images, widget.challengeStamp) : null;
    return widget;
  }
  async cancel() {
    if (!this.drag) return;
    clearTimeout(this.drag.timer); this.drag = null;
    await this.cdp.call('Input.dispatchTouchEvent', {type: 'touchCancel', touchPoints: []});
  }
  armTimeout() {
    clearTimeout(this.drag.timer);
    this.drag.timer = setTimeout(() => this.cancel().catch(() => {}), 90000);
    this.drag.timer.unref?.();
  }
  async input(data) {
    if (!['start', 'move', 'end', 'cancel'].includes(data.phase)) throw new Error('Неизвестное действие');
    if (typeof data.version !== 'string' || !/^[a-f0-9]{64}$/.test(data.version)) throw new Error('Неверное задание');
    if (!Number.isFinite(data.fraction) || data.fraction < 0 || data.fraction > 1 ||
        !Number.isFinite(data.y) || Math.abs(data.y) > 0.25) throw new Error('Неверные координаты');
    if (data.phase === 'start') {
      if (this.drag) throw new Error('Ползунок уже занят. Обновите задание');
      await this.cdp.call('Page.bringToFront');
      const widget = await this.state();
      if (!widget.ready || widget.version !== data.version || widget.bound <= 0) throw new Error('Задание устарело. Обновите его');
      const drag = {version: widget.version, id: randomBytes(16).toString('hex'),
        x: widget.handle.x + widget.handle.width / 2, y: widget.handle.y + widget.handle.height / 2,
        bound: widget.bound};
      this.drag = drag;
      try {
        await this.cdp.call('Input.dispatchTouchEvent', {type: 'touchStart', touchPoints: [{x: drag.x, y: drag.y, id: 1}]});
        this.armTimeout();
      } catch (error) { await this.cancel().catch(() => {}); throw error; }
      return {dragId: drag.id};
    }
    const drag = this.drag;
    if (!drag || drag.version !== data.version || drag.id !== data.dragId) throw new Error('Перетаскивание завершено. Обновите задание');
    if (data.phase === 'cancel') { await this.cancel(); return {ok: true}; }
    if (data.phase === 'end') {
      const widget = await this.state();
      if (!widget.ready || widget.version !== drag.version) {
        await this.cancel(); throw new Error('Задание устарело. Обновите его');
      }
    }
    this.armTimeout();
    try {
      await this.cdp.call('Input.dispatchTouchEvent', {type: 'touchMove', touchPoints: [{
        x: drag.x + data.fraction * drag.bound, y: drag.y + data.y * drag.bound, id: 1,
      }]});
      if (data.phase === 'end') {
        await this.cdp.call('Input.dispatchTouchEvent', {type: 'touchEnd', touchPoints: []});
        clearTimeout(drag.timer); this.drag = null;
      }
    } catch (error) { await this.cancel().catch(() => {}); throw error; }
    return {ok: true};
  }
  async refresh() {
    await this.cancel();
    const point = await this.cdp.evaluate(function() {
      const button = document.querySelector('#captcha_refresh_button');
      if (!button) return null;
      const r = button.getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2};
    });
    if (!point) throw new Error('Окно капчи не открыто');
    await this.cdp.call('Input.dispatchMouseEvent', {type: 'mousePressed', ...point, button: 'left', clickCount: 1});
    await this.cdp.call('Input.dispatchMouseEvent', {type: 'mouseReleased', ...point, button: 'left', clickCount: 1});
  }
}

export function createServer(relay, {root, origin, expires, html}) {
  // Serialize mutations to preserve touchStart -> touchMove -> touchEnd ordering.
  let mutation = Promise.resolve();
  const mutate = fn => { const next = mutation.then(fn); mutation = next.catch(() => {}); return next; };
  return http.createServer(async (req, res) => {
    res.setHeader('Cache-Control', 'no-store');
    res.setHeader('Referrer-Policy', 'no-referrer');
    res.setHeader('X-Frame-Options', 'DENY');
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Content-Security-Policy', "default-src 'self'; img-src data:; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'");
    const pathname = new URL(req.url, 'http://localhost').pathname;
    if (![root, root + '/', root + '/state', root + '/input', root + '/refresh'].includes(pathname)) {
      res.writeHead(404).end(); return;
    }
    if (Date.now() >= expires) { res.writeHead(410).end('Ссылка истекла'); return; }
    const json = (code, value) => { res.writeHead(code, {'Content-Type': 'application/json; charset=utf-8'}).end(JSON.stringify(value)); };
    try {
      if (req.method === 'GET' && [root, root + '/'].includes(pathname)) {
        res.writeHead(200, {'Content-Type': 'text/html; charset=utf-8'}).end(html); return;
      }
      if (req.method === 'GET' && pathname === root + '/state') {
        const state = await relay.state();
        const {handle, track, bound, challengeStamp, ...publicState} = state;
        if (new URL(req.url, 'http://localhost').searchParams.get('version') === state.version) delete publicState.images;
        json(200, publicState); return;
      }
      if (req.method !== 'POST') { json(405, {error: 'Метод не поддерживается'}); return; }
      const requestOrigin = req.headers.origin;
      if (!requestOrigin || !(requestOrigin === origin || requestOrigin === 'http://' + req.headers.host) ||
          !req.headers['content-type']?.startsWith('application/json')) { json(403, {error: 'Запрос запрещён'}); return; }
      let body = '';
      for await (const chunk of req) { body += chunk; if (body.length > 4096) { json(413, {error: 'Запрос слишком большой'}); return; } }
      const data = JSON.parse(body);
      if (pathname === root + '/refresh') { await mutate(() => relay.refresh()); json(200, {ok: true}); }
      else if (pathname === root + '/input') json(200, await mutate(() => relay.input(data)));
      else json(405, {error: 'Метод не поддерживается'});
    } catch (error) { json(409, {error: error instanceof SyntaxError ? 'Неверный запрос' : error.message}); }
  });
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  if (!process.env.CAPTCHA_PATH_FILE) throw new Error('Set CAPTCHA_PATH_FILE to a private file containing the random access path');
  const root = readFileSync(process.env.CAPTCHA_PATH_FILE, 'utf8').trim();
  if (!/^\/[a-f0-9]{64}$/.test(root)) throw new Error('A random 64-character access path is required');
  const ttl = Number(process.env.CAPTCHA_TTL_SECONDS || 1800);
  if (!Number.isFinite(ttl) || ttl < 1 || ttl > 1800) throw new Error('Invalid captcha lifetime');
  const expires = Date.now() + ttl * 1000;
  const relay = new Relay(new Cdp(process.env.CAPTCHA_CDP || 'http://127.0.0.1:9223'));
  const html = readFileSync(new URL('../web/tiktok-captcha.html', import.meta.url), 'utf8');
  const server = createServer(relay, {root, origin: process.env.CAPTCHA_ORIGIN, expires, html});
  const port = Number(process.env.CAPTCHA_PORT || 8890);
  server.listen(port, '127.0.0.1', () => console.log(`Manual captcha relay listening on loopback:${port}; expires ${new Date(expires).toISOString()}`));
  async function stop() { await relay.cancel().catch(() => {}); server.close(); relay.cdp.ws?.close(); process.exit(0); }
  process.on('SIGTERM', stop); process.on('SIGINT', stop);
  setTimeout(stop, expires - Date.now()).unref();
}
