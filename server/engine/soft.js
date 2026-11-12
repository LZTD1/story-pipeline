/* Story Engine · soft — «мягкая» картинка стиля «моушн-дизайн» и общие помощники к ней.
   L.defocus — расфокус уже нарисованного (задний план не в резкости), SE.finish — свечение светлых мест и плёночное зерно
   поверх готового кадра, L.icon — значки интерфейсов, L.fx.sparkle — блёстки. Размытие делается уменьшением кадра
   в небольшой буфер и обратно: результат не зависит от разрешения экспорта (в отличие от ctx.filter). */
(() => {
  'use strict';
  const {lib, state, num} = SE, {clamp, rand, rgba, shade} = lib, TAU = Math.PI * 2;
  const pool = {};
  function buffer(name, w, h) {
    let c = pool[name];
    if (!c) c = pool[name] = typeof OffscreenCanvas === 'function' ? new OffscreenCanvas(w, h) : document.createElement('canvas');
    if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
    const b = c.getContext('2d');
    b.setTransform(1, 0, 0, 1, 0, 0); b.globalAlpha = 1; b.globalCompositeOperation = 'source-over'; b.imageSmoothingEnabled = true; b.imageSmoothingQuality = 'high';
    return [c, b];
  }
  /* Экранные операции над главным холстом: без камеры сцены, с восстановлением состояния. */
  function screen(g, draw) {
    g.save();
    try { g.setTransform(1, 0, 0, 1, 0, 0); g.globalAlpha = 1; g.globalCompositeOperation = 'source-over'; g.imageSmoothingEnabled = true; g.imageSmoothingQuality = 'low'; draw(); }   // билинейного растяжения достаточно, а «high» в разы медленнее без видеокарты
    finally { g.restore(); }
  }

  /* defocus(g, k): размыть всё, что уже нарисовано; k от 0 до 1. Нарисованное после вызова остаётся резким. */
  function defocus(g, amount) {
    const k = clamp(num(amount, .5));
    if (state.pixel || SE.headless || k <= 0 || !g || !g.canvas || typeof g.drawImage !== 'function') return;
    const src = g.canvas, W = state.W, H = state.H, div = 2 + k * 6;
    const [small, sb] = buffer('blurSmall', Math.max(8, Math.round(W / div)), Math.max(8, Math.round(H / div)));
    const [mid, mb] = buffer('blurMid', small.width * 2, small.height * 2);
    try {
      sb.drawImage(src, 0, 0, small.width, small.height);
      mb.drawImage(small, 0, 0, mid.width, mid.height);
      screen(g, () => g.drawImage(mid, 0, 0, W, H));
    } catch (e) { /* холст без drawImage (старый браузер) — кадр остаётся резким */ }
  }

  /* Зерно: плитка серого шума, сдвигается 12 раз в секунду. */
  let tile = null, tileReady = false;
  function grainTile() {
    if (tileReady) return tile;
    tileReady = true;
    try {
      const n = 128, [c, b] = buffer('grain', n, n), image = b.getImageData(0, 0, n, n), data = image.data;
      let seed = 0x2f6e2b1;                                                                // свой генератор: у rand на соседних номерах заметен узор
      const next = () => { seed = (seed + 0x6d2b79f5) | 0; let v = Math.imul(seed ^ (seed >>> 15), 1 | seed); v = (v + Math.imul(v ^ (v >>> 7), 61 | v)) ^ v; return ((v ^ (v >>> 14)) >>> 0) / 4294967296; };
      /* чёрные и белые точки разной прозрачности: обычное наложение дешевле режима overlay и не требует чтения кадра */
      for (let i = 0, p = 0; i < n * n; i++, p += 4) { const v = next() + next() - 1; data[p] = data[p + 1] = data[p + 2] = v > 0 ? 255 : 0; data[p + 3] = Math.round(Math.abs(v) * 255); }
      b.putImageData(image, 0, 0);
      tile = c;
    } catch (e) { tile = null; }
    return tile;
  }
  /* finish(g, time, {bloom, grain}): отделка готового кадра. Вызывается движком после сцены в стиле flat. */
  function finish(g, time, o) {
    o = Object.assign({bloom: .26, grain: .06}, o || {});
    if (!g || !g.canvas || typeof g.drawImage !== 'function') return;
    const W = state.W, H = state.H;
    try {
      if (o.bloom > 0) {
        const [a, ab] = buffer('bloomA', Math.round(W / 4), Math.round(H / 4)), [b, bb] = buffer('bloomB', Math.round(W / 10), Math.round(H / 10));
        ab.drawImage(g.canvas, 0, 0, a.width, a.height);
        ab.globalCompositeOperation = 'multiply'; ab.drawImage(a, 0, 0);            // тёмное уходит: светятся только светлые места
        bb.drawImage(a, 0, 0, b.width, b.height);
        ab.globalCompositeOperation = 'source-over'; ab.drawImage(b, 0, 0, a.width, a.height);
        screen(g, () => { g.globalCompositeOperation = 'screen'; g.globalAlpha = clamp(o.bloom); g.drawImage(a, 0, 0, W, H); });
      }
      const noise = o.grain > 0 ? grainTile() : null;
      if (noise && g.createPattern) {
        const f = Math.floor(num(time) * 12 + 1e-6), ox = Math.floor(rand(f, 5) * 128), oy = Math.floor(rand(f, 6) * 128);
        screen(g, () => { g.globalAlpha = clamp(o.grain); g.translate(-ox, -oy); g.fillStyle = g.createPattern(noise, 'repeat'); g.fillRect(ox, oy, W, H); });
      }
    } catch (e) { /* отделка не обязательна: без неё кадр остаётся корректным */ }
  }

  /* Блёстки вокруг точки: монета, экран, магия. */
  function sparkle(g, t, x, y, o) {
    o = Object.assign({n: 6, r: 60, size: 10, color: '#ffffff', alpha: 1, speed: 1, seed: 14}, o || {});
    const k = state.pixel ? 1 / 3 : 1;
    g.save();
    for (let i = 0; i < o.n; i++) {
      const life = ((t * o.speed * (.5 + rand(i, o.seed)) + rand(i, o.seed + 1)) % 1 + 1) % 1, a = rand(i, o.seed + 2) * TAU, d = o.r * k * (.35 + .65 * rand(i, o.seed + 3));
      const s = o.size * k * (.5 + rand(i, o.seed + 4) * .7) * Math.sin(Math.PI * life), cx = x + Math.cos(a) * d, cy = y + Math.sin(a) * d - life * 10 * k;
      if (s < .4) continue;
      g.fillStyle = rgba(o.color, o.alpha * Math.sin(Math.PI * life));
      if (state.pixel) { g.fillRect(Math.round(cx), Math.round(cy - s), 1, Math.max(1, Math.round(s * 2))); g.fillRect(Math.round(cx - s), Math.round(cy), Math.max(1, Math.round(s * 2)), 1); continue; }
      g.beginPath(); g.moveTo(cx, cy - s); g.quadraticCurveTo(cx, cy, cx + s, cy); g.quadraticCurveTo(cx, cy, cx, cy + s); g.quadraticCurveTo(cx, cy, cx - s, cy); g.quadraticCurveTo(cx, cy, cx, cy - s); g.fill();
    }
    g.restore();
  }

  /* Значки на сетке 24×24: c — основной цвет, d — цвет детали. */
  const P = lib.path, C = lib.circle, R = lib.rect, Ln = lib.line, Pl = lib.poly;
  const ICONS = {
    heart: (g, c) => P(g, 'M12 21 C4 14.5 2 10.5 2 7.5 C2 4.5 4.5 2.5 7 2.5 C9 2.5 11 3.6 12 5.6 C13 3.6 15 2.5 17 2.5 C19.5 2.5 22 4.5 22 7.5 C22 10.5 20 14.5 12 21 Z', c),
    star: (g, c) => Pl(g, Array.from({length: 10}, (_, i) => { const a = -Math.PI / 2 + i * Math.PI / 5, r = i % 2 ? 4.4 : 10.5; return [12 + Math.cos(a) * r, 12.6 + Math.sin(a) * r]; }), c),
    coin: (g, c, d) => { C(g, 12, 12, 10, c); C(g, 12, 12, 6.8, null, d, 1.8); Ln(g, [[12, 8.6], [12, 15.4]], d, 2); },
    shield: (g, c, d) => { P(g, 'M12 2 L21 5 V11 C21 16.5 17 20.5 12 22 C7 20.5 3 16.5 3 11 V5 Z', c); P(g, 'M12 5 L18 7 V11 C18 14.8 15.6 17.6 12 19 Z', d); },
    sword: (g, c, d) => { Pl(g, [[18.6, 2.4], [21.6, 2.4], [21.6, 5.4], [10.2, 16.8], [7.2, 13.8]], c); Ln(g, [[5.2, 11.8], [12.2, 18.8]], d, 2.6); Ln(g, [[7.4, 16.6], [3.8, 20.2]], d, 2.8); },
    skull: (g, c, d) => { C(g, 12, 10, 8.2, c); R(g, 7.8, 13.5, 8.4, 7, 2.2, c); C(g, 8.9, 10.2, 2.3, d); C(g, 15.1, 10.2, 2.3, d); Ln(g, [[10.6, 17.2], [10.6, 20]], d, 1.3); Ln(g, [[13.4, 17.2], [13.4, 20]], d, 1.3); },
    check: (g, c, d) => { C(g, 12, 12, 10, c); Ln(g, [[7.2, 12.4], [10.6, 15.8], [16.8, 8.6]], d, 2.6); },
    cross: (g, c, d) => { C(g, 12, 12, 10, c); Ln(g, [[8, 8], [16, 16]], d, 2.6); Ln(g, [[16, 8], [8, 16]], d, 2.6); },
    cart: (g, c) => { Ln(g, [[2, 4], [5, 4], [7.4, 14.6], [18.2, 14.6], [20.6, 7.2], [6, 7.2]], c, 2.2); C(g, 9, 19, 1.9, c); C(g, 17, 19, 1.9, c); },
    pin: (g, c, d) => { P(g, 'M12 22 C7 15.5 4.5 12.2 4.5 8.8 C4.5 4.6 8 2 12 2 C16 2 19.5 4.6 19.5 8.8 C19.5 12.2 17 15.5 12 22 Z', c); C(g, 12, 8.8, 3.1, d); },
    clock: (g, c) => { C(g, 12, 12, 9.2, null, c, 2.4); Ln(g, [[12, 6.8], [12, 12], [15.8, 14.2]], c, 2.2); },
    lock: (g, c, d) => { P(g, 'M8 10.5 V7.6 C8 5 9.8 3.2 12 3.2 C14.2 3.2 16 5 16 7.6 V10.5', null, c, 2.4); R(g, 5, 10, 14, 11.5, 2.6, c); C(g, 12, 15.4, 1.9, d); },
    bolt: (g, c) => Pl(g, [[13.6, 1.5], [4.6, 13.6], [11, 13.6], [9.6, 22.5], [19.4, 9.6], [13, 9.6]], c),
    flame: (g, c, d) => { P(g, 'M12 22 C7 22 4.5 18.6 4.5 15 C4.5 11 8 8.8 9.6 2.5 C13.4 5 14 8.4 13.5 11 C15 10.4 16 9 16.2 7.4 C18.5 10 19.5 12.4 19.5 15 C19.5 18.6 17 22 12 22 Z', c); P(g, 'M12 20.4 C9.6 20.4 8.4 18.8 8.4 17 C8.4 15 10.6 14 11.6 11.4 C14 13.2 15.6 15 15.6 17 C15.6 18.8 14.4 20.4 12 20.4 Z', d); },
    gift: (g, c, d) => { R(g, 3.4, 10, 17.2, 11.4, 2, c); R(g, 2.2, 6.4, 19.6, 4.6, 1.6, c); R(g, 10.5, 6.4, 3, 15, 0, d); C(g, 9.2, 4.6, 2.3, null, d, 1.8); C(g, 14.8, 4.6, 2.3, null, d, 1.8); },
    potion: (g, c, d) => { R(g, 9.8, 2.4, 4.4, 7, 1, c); R(g, 8.6, 1.6, 6.8, 2.2, 1, d); C(g, 12, 15.2, 7, c); C(g, 9.6, 13.4, 1.8, d); },
    crown: (g, c, d) => { Pl(g, [[3.2, 19.5], [2.4, 7], [8, 12], [12, 4.4], [16, 12], [21.6, 7], [20.8, 19.5]], c); C(g, 12, 15, 1.9, d); },
    key: (g, c) => { C(g, 7.6, 8, 4.6, null, c, 2.6); Ln(g, [[11, 11.4], [20.4, 20.8]], c, 2.6); Ln(g, [[16.4, 16.8], [19.2, 14]], c, 2.4); },
    user: (g, c) => { C(g, 12, 7.8, 4.6, c); P(g, 'M3.5 21.5 C3.5 16.4 7.4 13.8 12 13.8 C16.6 13.8 20.5 16.4 20.5 21.5 Z', c); },
    chat: (g, c, d) => { R(g, 2.5, 3.5, 19, 13, 4, c); Pl(g, [[7, 15.5], [6, 21.5], [12.5, 15.5]], c); for (const x of [8, 12, 16]) C(g, x, 10, 1.3, d); },
    arrow: (g, c) => Pl(g, [[12, 2.5], [20.5, 11.5], [15, 11.5], [15, 21.5], [9, 21.5], [9, 11.5], [3.5, 11.5]], c),
    home: (g, c, d) => { Pl(g, [[12, 2.6], [22, 11.4], [19, 11.4], [19, 21.4], [5, 21.4], [5, 11.4], [2, 11.4]], c); R(g, 10, 14, 4, 7.4, 1, d); },
  };
  /* icon(g, 'heart', x, y, size, color, detailColor) — значок с центром в (x, y). */
  function icon(g, name, x, y, size, color, detail) {
    const draw = ICONS[name];
    if (!draw && SE.note) SE.note('Неизвестный значок «' + name + '» (нарисован круг). Доступные: ' + Object.keys(ICONS).join(', '));
    const s = Math.max(1, num(size, 32)) / 24, c = color || '#ffffff';
    g.save(); g.translate(num(x), num(y)); g.scale(s, s); g.translate(-12, -12);
    try { if (draw) draw(g, c, detail || (lib.lum(c) > .55 ? shade(c, -.62) : shade(c, .78))); else C(g, 12, 12, 9, c); }
    finally { g.restore(); }
  }

  lib.defocus = defocus; lib.icon = icon; lib.fx.sparkle = sparkle;
  Object.assign(SE, {finish, defocus, ICONS});
})();
