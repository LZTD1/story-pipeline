/* Story Engine · runtime — кадр ролика: выбор сцены, окружение env, пиксельный буфер, отделка кадра, защита от сбоев сцены. */
(() => {
  'use strict';
  const {lib, state, num} = SE, {clamp, shade, rgb} = lib;
  const PIXEL = {w: 180, h: 320, fps: 12};
  const ROLES = ['bg', 'surface', 'primary', 'secondary', 'accent', 'ink', 'shadow', 'highlight'];
  const DEFAULT_PAL = {bg: '#1c2238', surface: '#2c3350', primary: '#d9a15b', secondary: '#5f7fa6', accent: '#ff8a4c', ink: '#161826', shadow: '#12142a', highlight: '#fff0c9'};
  let cfg = null, main = null, canvas = null, actors = new Map(), errors = {}, buffer = null, bctx = null, lut = null, colors = [], textCache = new Map();

  function palette(source) {
    const out = Object.assign({}, DEFAULT_PAL);
    for (const role of ROLES) { const m = String((source || {})[role] || '').match(/#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b/); if (m) out[role] = lib.mix(m[0], m[0], 0); }
    return out;
  }
  /* save/restore считаются: незакрытый g.save() в сцене не накапливается от кадра к кадру. */
  function track(ctx) {
    if (!ctx || ctx.__seDepth !== undefined) return ctx;
    const save = ctx.save, restore = ctx.restore;
    ctx.__seDepth = 0;
    ctx.save = function () { this.__seDepth++; return save.call(this); };
    ctx.restore = function () { if (this.__seDepth > 0) { this.__seDepth--; return restore.call(this); } };
    return ctx;
  }
  function reset(ctx, w, h, bg) {
    while (ctx.__seDepth > 0) ctx.restore();
    ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.globalAlpha = 1; ctx.globalCompositeOperation = 'source-over';
    ctx.filter = 'none'; ctx.shadowBlur = 0; ctx.shadowColor = 'transparent'; ctx.lineDashOffset = 0;
    if (ctx.setLineDash) ctx.setLineDash([]);
    ctx.clearRect(0, 0, w, h); ctx.fillStyle = bg; ctx.fillRect(0, 0, w, h);
  }

  /* ---------- пиксель-арт: буфер 180×320, ограниченная палитра, упорядоченный дизеринг ---------- */
  function pixelBuffer() {
    if (bctx) return bctx;
    if (typeof OffscreenCanvas === 'function') buffer = new OffscreenCanvas(PIXEL.w, PIXEL.h);
    else { buffer = document.createElement('canvas'); buffer.width = PIXEL.w; buffer.height = PIXEL.h; }
    bctx = track(buffer.getContext('2d', {willReadFrequently: true}));
    return bctx;
  }
  function buildPalette() {
    const list = [], seen = new Set(), add = c => { const v = rgb(c), key = (v[0] >> 2) + ',' + (v[1] >> 2) + ',' + (v[2] >> 2); if (!seen.has(key) && list.length < 250) { seen.add(key); list.push(v); } };
    for (const role of ROLES) for (const k of [-.6, -.32, 0, .3, .6]) add(shade(state.pal[role], k));
    for (const a of actors.values()) { const l = a.look; for (const c of [l.skin, l.hair.color, l.top.color, l.bottom.color, l.shoes, l.accent, l.headwearColor, l.facialColor, l.eyes]) for (const k of [-.24, 0, .3]) add(shade(c, k)); }
    for (const c of ['#000000', '#ffffff', '#24242c', '#55555f', '#8c8c98', '#c9c9d2', '#e23b3b', '#f08a2e', '#ffd23f', '#58b85c', '#2f8f6b', '#3ec6d8', '#3a6fd8', '#8e5bd8', '#ff7ab0', '#7a4a2a', '#e8b796', '#c98972', '#5a1f2a', '#7cc8ff']) { add(c); add(shade(c, -.4)); }
    colors = list; lut = new Uint8Array(32768).fill(255);
  }
  function nearest(r, g, b) {
    let best = 0, dist = 1e9;
    for (let i = 0; i < colors.length; i++) { const c = colors[i], dr = r - c[0], dg = g - c[1], db = b - c[2], d = dr * dr * 2 + dg * dg * 4 + db * db * 3; if (d < dist) { dist = d; best = i; } }
    return best;
  }
  const BAYER = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5];
  function quantize() {
    if (!bctx.getImageData) return;
    let image;
    try { image = bctx.getImageData(0, 0, buffer.width, buffer.height); } catch (e) { return; }
    const data = image.data, w = image.width, h = image.height, spread = 14;
    if (!data || !data.length) return;
    for (let y = 0, i = 0; y < h; y++) for (let x = 0; x < w; x++, i += 4) {
      const d = (BAYER[(x & 3) + ((y & 3) << 2)] / 16 - .47) * spread;
      const r = clamp(data[i] + d, 0, 255), g = clamp(data[i + 1] + d, 0, 255), b = clamp(data[i + 2] + d, 0, 255);
      const key = ((r >> 3) << 10) | ((g >> 3) << 5) | (b >> 3);
      let p = lut[key];
      if (p === 255) p = lut[key] = nearest((r & 248) + 4, (g & 248) + 4, (b & 248) + 4);
      const c = colors[p]; data[i] = c[0]; data[i + 1] = c[1]; data[i + 2] = c[2]; data[i + 3] = 255;
    }
    bctx.putImageData(image, 0, 0);
  }
  /* Чёткий пиксельный текст: растеризуем шрифт в маску без сглаживания. */
  let scratch = null;
  function textMask(str, size, weight) {
    const key = size + '|' + weight + '|' + str;
    if (textCache.has(key)) return textCache.get(key);
    let mask = null;
    try {
      if (!scratch) scratch = (typeof OffscreenCanvas === 'function' ? new OffscreenCanvas(8, 8) : document.createElement('canvas')).getContext('2d', {willReadFrequently: true});
      const font = `${weight} ${size}px "Story Sans", "Segoe UI", Arial, sans-serif`;
      scratch.font = font;
      const w = Math.max(1, Math.ceil(scratch.measureText(str).width) + 2), h = Math.ceil(size * 1.5);
      scratch.canvas.width = w; scratch.canvas.height = h;
      scratch.font = font; scratch.textBaseline = 'alphabetic'; scratch.fillStyle = '#fff'; scratch.fillText(str, 1, Math.round(size * 1.08));
      const data = scratch.getImageData(0, 0, w, h).data, runs = [];
      for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) if (data[(y * w + x) * 4 + 3] > 96) { let x1 = x; while (x1 + 1 < w && data[(y * w + x1 + 1) * 4 + 3] > 96) x1++; runs.push([x, y, x1 - x + 1]); x = x1; }
      mask = {w, base: Math.round(size * 1.08), runs};
    } catch (e) { mask = null; }
    if (textCache.size > 400) textCache.clear();
    textCache.set(key, mask);
    return mask;
  }
  SE.pixelText = function pixelText(g, str, x, y, o) {
    let size = Math.max(7, Math.round(num(o.size, 9)));
    const weight = o.weight && o.weight < 700 ? o.weight : 600, measure = (s, sz) => { const m = textMask(s, sz, weight); return m ? m.w - 2 : s.length * sz * .6; };
    if (o.fit && o.maxWidth) while (size > 6 && measure(str, size) > o.maxWidth) size--;
    let lines = str.split('\n');
    if (o.maxWidth && !o.fit) { lines = []; for (const para of str.split('\n')) { let cur = ''; for (const word of para.split(/\s+/).filter(Boolean)) { const probe = cur ? cur + ' ' + word : word; if (cur && measure(probe, size) > o.maxWidth) { lines.push(cur); cur = word; } else cur = probe; } lines.push(cur); } }
    const lh = Math.round(num(o.lineHeight, size * 1.3));
    let width = 0;
    g.save(); if (o.alpha !== undefined) g.globalAlpha *= clamp(num(o.alpha, 1));
    lines.forEach((ln, i) => {
      const m = textMask(ln, size, weight), w = measure(ln, size); width = Math.max(width, w);
      const x0 = Math.round(o.align === 'center' ? x - w / 2 : o.align === 'right' ? x - w : x), y0 = Math.round(y + i * lh);
      if (!m) { g.fillStyle = o.color; g.font = `${weight} ${size}px sans-serif`; g.textAlign = 'left'; g.fillText(ln, x0, y0); return; }
      const put = (dx, dy, color) => { g.fillStyle = color; for (const run of m.runs) g.fillRect(x0 - 1 + run[0] + dx, y0 - m.base + run[1] + dy, run[2], 1); };
      if (o.stroke) for (const [dx, dy] of [[-1, 0], [1, 0], [0, -1], [0, 1]]) put(dx, dy, o.stroke);
      else if (o.shadow) put(1, 1, typeof o.shadow === 'string' ? o.shadow : 'rgba(0,0,0,.6)');
      put(0, 0, o.color);
    });
    g.restore();
    return {width, height: lines.length * lh, lines: lines.length};
  };

  /* ---------- персонажи ---------- */
  function actor(ref) {
    if (ref && typeof ref === 'object') return SE.makeActor(ref.look || ref, ref.id || ref.name || 'custom');
    const id = String(ref === undefined || ref === null ? 'actor' : ref);
    if (actors.has(id)) return actors.get(id);
    const low = id.toLowerCase(), found = (cfg.cast || []).find(c => String(c.id).toLowerCase() === low || String(c.name || '').toLowerCase() === low);
    if (!found && SE.note) SE.note('Персонажа «' + id + '» нет в cast плана (нарисован случайный прохожий). Доступные id: ' + ((cfg.cast || []).map(c => c.id).join(', ') || 'cast пуст') + '. Для массовки используйте env.extra(n).');
    const made = found ? SE.makeActor(found.look, found.id) : SE.makeActor(SE.extraLook(SE.seedOf(id)), id);
    if (found && state.pixel) lut = null;
    actors.set(id, made);
    return made;
  }
  const extra = n => { const key = '#extra' + num(n); if (!actors.has(key)) actors.set(key, SE.makeActor(SE.extraLook(num(n) + 11), key)); return actors.get(key); };

  function errorCard(index, error) {
    const g = main, W = 540, H = 960;
    g.save(); g.setTransform(1, 0, 0, 1, 0, 0); g.globalAlpha = 1; g.globalCompositeOperation = 'source-over';
    g.fillStyle = '#141a2a'; g.fillRect(0, 0, W, H);
    g.fillStyle = '#ff8a7a'; g.font = '700 26px sans-serif'; g.textAlign = 'center'; g.fillText('Сцена ' + (index + 1) + ' не отрисована', W / 2, 400);
    g.fillStyle = '#c9d2e6'; g.font = '18px sans-serif';
    const words = String(error && error.message || error).slice(0, 260).split(/\s+/); let line = '', y = 446;
    for (const w of words) { if (g.measureText(line + ' ' + w).width > 440) { g.fillText(line, W / 2, y); y += 26; line = w; } else line = line ? line + ' ' + w : w; }
    g.fillText(line, W / 2, y);
    g.fillStyle = '#8fa0bf'; g.fillText('Пересоздайте эту сцену: «Продолжить с места ошибки»', W / 2, y + 44);
    g.restore();
  }

  function renderFrame(time) {
    const DUR = cfg.duration, t = Math.max(0, Math.min(DUR - 1e-6, Number(time) || 0)), T = cfg.timings;
    let i = T.findIndex(s => t >= s.start && t < s.end); if (i < 0) i = T.length - 1;
    const s = T[i], dur = Math.max(1e-6, s.end - s.start), local = t - s.start, pix = cfg.style === 'pixel';
    state.time = t; state.style = cfg.style; state.pixel = pix; state.W = pix ? PIXEL.w : 540; state.H = pix ? PIXEL.h : 960;
    reset(main, 540, 960, state.pal.bg);
    let g = main, tt = local;
    if (pix) { g = pixelBuffer(); reset(g, PIXEL.w, PIXEL.h, state.pal.bg); tt = Math.floor(local * PIXEL.fps + 1e-6) / PIXEL.fps; }
    const env = {
      time: t, duration: dur, W: state.W, H: state.H, style: cfg.style, detail: cfg.detail, scene: i, scenes: T.length,
      rt: local, rp: local / dur, t12: Math.floor(local * 12 + 1e-6) / 12, pal: state.pal, lib: SE.strictLib || lib, L: SE.strictLib || lib, actor, extra,
      cast: (cfg.cast || []).map(c => c.id), safe: {top: pix ? 16 : 48, bottom: pix ? 243 : 730, left: pix ? 6 : 18, right: pix ? 174 : 522},
    };
    if (cfg.style === '3d' && SE.stage3d) SE.stage3d.extend(env, i, main, canvas);
    g.save();
    try { cfg.scenes[i](g, tt, tt / dur, env); delete errors[i]; }
    catch (error) {
      if (errors[i] !== String(error && error.message || error)) { errors[i] = String(error && error.message || error); try { console.error('Scene ' + (i + 1) + ':', error); } catch (e) {} }
      reset(main, 540, 960, state.pal.bg); errorCard(i, error);
      window.STA_SCENE_ERRORS = Object.assign({}, errors);
      return;
    } finally { while (g.__seDepth > 0) g.restore(); g.setTransform(1, 0, 0, 1, 0, 0); }
    if (pix) {
      if (!lut) buildPalette();
      quantize();
      main.save(); main.imageSmoothingEnabled = false; main.drawImage(buffer, 0, 0, 540, 960); main.restore();
    }
    /* Моушн-дизайн: свечение и зерно поверх готового кадра. Пробный прогон (headless) считает только то, что нарисовала сцена. */
    if (cfg.style === 'flat' && SE.finish && !SE.headless) SE.finish(main, t);
    window.STA_SCENE_ERRORS = Object.assign({}, errors);
  }

  /* start({canvas, duration, timings, scenes, style, detail, palette, cast}) */
  SE.start = function start(config) {
    cfg = Object.assign({style: 'vector', detail: 'medium', cast: []}, config);
    if (!['flat', 'vector', 'pixel', 'anime', '3d', 'stickman'].includes(cfg.style)) cfg.style = 'vector';
    canvas = cfg.canvas; main = track(canvas.getContext('2d'));
    state.pal = palette(cfg.palette); state.style = cfg.style;
    actors = new Map(); errors = {}; lut = null; textCache.clear();
    try { if (typeof document !== 'undefined' && document.fonts && document.fonts.addEventListener) document.fonts.addEventListener('loadingdone', () => textCache.clear()); } catch (e) {}
    window.STA_ENGINE = {version: 2, style: cfg.style, detail: cfg.detail};
    window.STA_SCENE_ERRORS = {};
    return renderFrame;
  };
  Object.assign(SE, {PIXEL, palette, renderFrame, getActor: actor});
})();
