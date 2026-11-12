/* Story Engine · lib — общая библиотека сцен (env.lib).
   Всё детерминированно: результат зависит только от аргументов и времени кадра.
   Сцены получают её как `const L = env.lib;` и не объявляют эти помощники заново. */
const SE = (() => {
  'use strict';
  const TAU = Math.PI * 2;
  const state = {time: 0, W: 540, H: 960, style: 'vector', pixel: false, pal: null};

  /* ---------- числа и время ---------- */
  const num = (v, d = 0) => (typeof v === 'number' && isFinite(v) ? v : d);
  const clamp = (v, a = 0, b = 1) => (v < a ? a : v > b ? b : v);
  const lerp = (a, b, k) => a + (b - a) * k;
  const map = (v, a, b, c, d) => c + (d - c) * clamp((v - a) / ((b - a) || 1e-9));
  const smooth = k => { k = clamp(k); return k * k * (3 - 2 * k); };
  const EASE = {
    linear: k => k,
    in: k => k * k, out: k => 1 - (1 - k) * (1 - k), inOut: k => (k < .5 ? 2 * k * k : 1 - 2 * (1 - k) * (1 - k)),
    inCubic: k => k * k * k, outCubic: k => 1 - Math.pow(1 - k, 3),
    inOutCubic: k => (k < .5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2),
    outQuart: k => 1 - Math.pow(1 - k, 4),
    inExpo: k => (k <= 0 ? 0 : Math.pow(2, 10 * k - 10)), outExpo: k => (k >= 1 ? 1 : 1 - Math.pow(2, -10 * k)),
    inBack: k => 2.70158 * k * k * k - 1.70158 * k * k,
    outBack: k => 1 + 2.70158 * Math.pow(k - 1, 3) + 1.70158 * Math.pow(k - 1, 2),
    outElastic: k => (k <= 0 ? 0 : k >= 1 ? 1 : Math.pow(2, -10 * k) * Math.sin((k * 10 - .75) * TAU / 3) + 1),
    outBounce: k => {
      const n = 7.5625, d = 2.75;
      if (k < 1 / d) return n * k * k;
      if (k < 2 / d) return n * (k -= 1.5 / d) * k + .75;
      if (k < 2.5 / d) return n * (k -= 2.25 / d) * k + .9375;
      return n * (k -= 2.625 / d) * k + .984375;
    },
    smooth,
  };
  /* На краях — ровно 0 и 1: у outBack и outElastic там погрешность ~1e-16, из-за неё условие «k > 0» срабатывало с первого кадра. */
  const ease = (k, name) => { k = clamp(num(k)); return k <= 0 ? 0 : k >= 1 ? 1 : (EASE[name] || EASE.inOut)(k); };
  /* Прогресс 0..1 между моментами a и b (с плавностью). */
  const between = (t, a, b, name) => (b <= a ? (t >= b ? 1 : 0) : ease((t - a) / (b - a), name || 'linear'));
  /* Ключевые кадры: key(t, [[время, значение, 'ease'?], ...]). Значение — число или массив чисел.
     Плавность относится к участку, который ЗАКАНЧИВАЕТСЯ на этом ключе. До первого и после последнего — удержание. */
  function key(t, track) {
    if (!Array.isArray(track) || !track.length) return 0;
    if (!Array.isArray(track[0])) {           // плоская запись [t0,v0,t1,v1,...]
      const flat = []; for (let i = 0; i + 1 < track.length; i += 2) flat.push([track[i], track[i + 1]]); track = flat;
    }
    if (t <= track[0][0]) return track[0][1];
    for (let i = 1; i < track.length; i++) {
      const a = track[i - 1], b = track[i];
      if (t <= b[0]) {
        const k = ease((t - a[0]) / ((b[0] - a[0]) || 1e-9), b[2] || 'inOut');
        if (Array.isArray(a[1])) return a[1].map((v, j) => lerp(num(v), num(b[1][j], num(v)), k));
        return lerp(num(a[1]), num(b[1]), k);
      }
    }
    return track[track.length - 1][1];
  }
  /* Всплеск 0→1→0 вокруг момента at. */
  const pulse = (t, at, dur = .4) => { const k = (t - at) / (dur || 1e-9); return k <= 0 || k >= 1 ? 0 : Math.sin(Math.PI * k); };
  /* Детерминированный «случай» 0..1 по номеру. Math.random в сценах запрещён. */
  const rand = (n, m = 0) => { const x = Math.sin(num(n) * 127.1 + num(m) * 311.7 + 74.7) * 43758.5453; return x - Math.floor(x); };
  const noise = (x, seed = 0) => { const i = Math.floor(x), f = x - i; return lerp(rand(i, seed), rand(i + 1, seed), f * f * (3 - 2 * f)); };
  const wiggle = (t, speed = 1, seed = 0) => noise(t * speed, seed) * 2 - 1;
  /* Монтажные склейки внутри сцены: cuts(t, [0, 3.2, 6.5], duration) → {i, t, p, d}. */
  function cuts(t, times, duration) {
    const list = (Array.isArray(times) && times.length ? times : [0]).slice().sort((a, b) => a - b);
    let i = 0; while (i + 1 < list.length && t >= list[i + 1]) i++;
    const start = list[i], end = i + 1 < list.length ? list[i + 1] : num(duration, start + 1);
    const d = Math.max(1e-6, end - start);
    return {i, t: t - start, p: clamp((t - start) / d), d};
  }
  /* Квантование времени: step(t, 12) — «на двойках», как в рисованной анимации. */
  const step = (t, fps = 12) => Math.floor(t * fps + 1e-6) / fps;

  /* ---------- цвет ---------- */
  function rgb(color) {
    if (Array.isArray(color)) return color;
    let s = String(color || '#000').trim();
    if (s[0] === '#') {
      s = s.slice(1);
      if (s.length === 3 || s.length === 4) s = s.split('').map(c => c + c).join('');
      const n = parseInt(s.slice(0, 6), 16);
      if (isFinite(n)) return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
    }
    const m = s.match(/rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)/i);
    return m ? [+m[1], +m[2], +m[3]] : [128, 128, 128];
  }
  const hex = c => '#' + c.map(v => clamp(Math.round(v), 0, 255).toString(16).padStart(2, '0')).join('');
  const rgba = (color, a = 1) => { const c = rgb(color); return `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${clamp(num(a, 1))})`; };
  const mix = (a, b, k) => { const x = rgb(a), y = rgb(b); k = clamp(num(k)); return hex([lerp(x[0], y[0], k), lerp(x[1], y[1], k), lerp(x[2], y[2], k)]); };
  /* shade(color, k): k>0 светлее (к тёплому белому), k<0 темнее (к холодной тени) — «сдвиг тона», а не серость. */
  const shade = (color, k) => (k >= 0 ? mix(color, '#fff6e6', k) : mix(color, '#141028', -k));
  const lum = color => { const c = rgb(color); return (c[0] * 299 + c[1] * 587 + c[2] * 114) / 255000; };

  /* ---------- рисование ---------- */
  const px = v => (state.pixel ? Math.round(v) : v);
  function paint(g, fill, stroke, lw) {
    if (fill) { g.fillStyle = fill; g.fill(); }
    if (stroke) { g.strokeStyle = stroke; g.lineWidth = num(lw, state.pixel ? 1 : 3); g.lineJoin = 'round'; g.lineCap = 'round'; g.stroke(); }
  }
  function rect(g, x, y, w, h, r, fill, stroke, lw) {
    if (state.pixel && !stroke && !r) { if (fill) { g.fillStyle = fill; g.fillRect(Math.round(x), Math.round(y), Math.round(w), Math.round(h)); } return; }
    r = Math.max(0, Math.min(num(r), Math.abs(w) / 2, Math.abs(h) / 2));
    g.beginPath();
    if (!r) g.rect(x, y, w, h);
    else {
      g.moveTo(x + r, y); g.lineTo(x + w - r, y); g.quadraticCurveTo(x + w, y, x + w, y + r);
      g.lineTo(x + w, y + h - r); g.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
      g.lineTo(x + r, y + h); g.quadraticCurveTo(x, y + h, x, y + h - r);
      g.lineTo(x, y + r); g.quadraticCurveTo(x, y, x + r, y); g.closePath();
    }
    paint(g, fill, stroke, lw);
  }
  function circle(g, x, y, r, fill, stroke, lw) { g.beginPath(); g.arc(x, y, Math.max(0, r), 0, TAU); paint(g, fill, stroke, lw); }
  function ellipse(g, x, y, rx, ry, fill, stroke, lw, rot = 0) { g.beginPath(); g.ellipse(x, y, Math.max(0, rx), Math.max(0, ry), rot, 0, TAU); paint(g, fill, stroke, lw); }
  /* Ломаная: line(g, [[x,y],...], цвет, толщина). */
  function line(g, pts, color, width, closed) {
    if (!pts || pts.length < 2) return;
    g.beginPath(); g.moveTo(pts[0][0], pts[0][1]);
    for (let i = 1; i < pts.length; i++) g.lineTo(pts[i][0], pts[i][1]);
    if (closed) g.closePath();
    paint(g, null, color || '#000', width);
  }
  function poly(g, pts, fill, stroke, lw) {
    if (!pts || pts.length < 2) return;
    g.beginPath(); g.moveTo(pts[0][0], pts[0][1]);
    for (let i = 1; i < pts.length; i++) g.lineTo(pts[i][0], pts[i][1]);
    g.closePath(); paint(g, fill, stroke, lw);
  }
  /* Гладкая замкнутая форма через точки (облако, куст, лужа, тень, холм). */
  function blob(g, pts, fill, stroke, lw) {
    const n = pts ? pts.length : 0; if (n < 3) return;
    g.beginPath();
    for (let i = 0; i < n; i++) {
      const a = pts[i], b = pts[(i + 1) % n], mx = (a[0] + b[0]) / 2, my = (a[1] + b[1]) / 2;
      if (!i) { const z = pts[n - 1]; g.moveTo((z[0] + a[0]) / 2, (z[1] + a[1]) / 2); }
      g.quadraticCurveTo(a[0], a[1], mx, my);
    }
    g.closePath(); paint(g, fill, stroke, lw);
  }
  /* Гладкая незамкнутая кривая через точки (верёвка, дым, тропа, волос). */
  function curve(g, pts, color, width) {
    const n = pts ? pts.length : 0; if (n < 2) return;
    g.beginPath(); g.moveTo(pts[0][0], pts[0][1]);
    for (let i = 1; i < n - 1; i++) g.quadraticCurveTo(pts[i][0], pts[i][1], (pts[i][0] + pts[i + 1][0]) / 2, (pts[i][1] + pts[i + 1][1]) / 2);
    g.lineTo(pts[n - 1][0], pts[n - 1][1]);
    paint(g, null, color || '#000', width);
  }
  /* SVG path: path(g, 'M10 10 L50 10 Q60 30 50 50 Z', fill, stroke, lw). Path2D сценам недоступен. */
  function path(g, d, fill, stroke, lw) {
    const tokens = String(d || '').match(/[a-zA-Z]|-?\d*\.?\d+(?:e[-+]?\d+)?/g) || [];
    let i = 0, cx = 0, cy = 0, sx = 0, sy = 0, lx = 0, ly = 0, cmd = '', last = '';
    const next = () => +tokens[i++];
    g.beginPath();
    while (i < tokens.length) {
      if (/[a-zA-Z]/.test(tokens[i])) cmd = tokens[i++];
      else if (!cmd) break;
      const rel = cmd === cmd.toLowerCase(), c = cmd.toUpperCase(), ox = rel ? cx : 0, oy = rel ? cy : 0;
      if (c === 'M') { cx = next() + ox; cy = next() + oy; sx = cx; sy = cy; g.moveTo(cx, cy); cmd = rel ? 'l' : 'L'; }
      else if (c === 'L') { cx = next() + ox; cy = next() + oy; g.lineTo(cx, cy); }
      else if (c === 'H') { cx = next() + ox; g.lineTo(cx, cy); }
      else if (c === 'V') { cy = next() + oy; g.lineTo(cx, cy); }
      else if (c === 'C') { const x1 = next() + ox, y1 = next() + oy, x2 = next() + ox, y2 = next() + oy; cx = next() + ox; cy = next() + oy; g.bezierCurveTo(x1, y1, x2, y2, cx, cy); lx = x2; ly = y2; }
      else if (c === 'S') { const x1 = /[CS]/.test(last) ? 2 * cx - lx : cx, y1 = /[CS]/.test(last) ? 2 * cy - ly : cy, x2 = next() + ox, y2 = next() + oy; cx = next() + ox; cy = next() + oy; g.bezierCurveTo(x1, y1, x2, y2, cx, cy); lx = x2; ly = y2; }
      else if (c === 'Q') { const x1 = next() + ox, y1 = next() + oy; cx = next() + ox; cy = next() + oy; g.quadraticCurveTo(x1, y1, cx, cy); lx = x1; ly = y1; }
      else if (c === 'T') { const x1 = /[QT]/.test(last) ? 2 * cx - lx : cx, y1 = /[QT]/.test(last) ? 2 * cy - ly : cy; cx = next() + ox; cy = next() + oy; g.quadraticCurveTo(x1, y1, cx, cy); lx = x1; ly = y1; }
      else if (c === 'A') { next(); next(); next(); next(); next(); cx = next() + ox; cy = next() + oy; g.lineTo(cx, cy); }
      else if (c === 'Z') { g.closePath(); cx = sx; cy = sy; }
      else break;
      last = c;
      if (!isFinite(cx) || !isFinite(cy)) break;
    }
    paint(g, fill, stroke, lw);
  }
  /* Градиенты: stops = ['#a','#b'] или [[0,'#a'],[.6,'#b'],[1,'#c']]. */
  function stops(gradient, list) {
    (list || []).forEach((s, i, all) => {
      if (Array.isArray(s)) gradient.addColorStop(clamp(num(s[0])), s[1]);
      else gradient.addColorStop(all.length > 1 ? i / (all.length - 1) : 0, s);
    });
    return gradient;
  }
  const grad = (g, x0, y0, x1, y1, list) => stops(g.createLinearGradient(x0, y0, x1, y1), list);
  const radial = (g, x, y, r, list) => stops(g.createRadialGradient(x, y, 0, x, y, Math.max(1e-3, r)), list);
  /* Фон на весь кадр: вертикальный градиент. Вызывай первым — кадр всегда закрыт целиком. */
  function sky(g, list) {
    g.save(); g.setTransform(1, 0, 0, 1, 0, 0);
    g.fillStyle = Array.isArray(list) ? grad(g, 0, 0, 0, state.H, list) : (list || '#101827');
    g.fillRect(0, 0, state.W, state.H); g.restore();
  }
  /* Земля/пол от y до низа кадра (с запасом под движение камеры). */
  function ground(g, y, fill, margin = 600) { g.fillStyle = fill; g.fillRect(-margin, y, state.W + margin * 2, state.H - y + margin); }
  /* Мягкое свечение (аддитивно) и пятно света. */
  function glow(g, x, y, r, color, a = .6) {
    g.save(); g.globalCompositeOperation = 'lighter';
    g.fillStyle = radial(g, x, y, r, [[0, rgba(color, a)], [1, rgba(color, 0)]]);
    g.fillRect(x - r, y - r, r * 2, r * 2); g.restore();
  }
  function light(g, x, y, r, color, a = .5) {
    g.save(); g.globalCompositeOperation = 'screen';
    g.fillStyle = radial(g, x, y, r, [[0, rgba(color, a)], [.6, rgba(color, a * .35)], [1, rgba(color, 0)]]);
    g.fillRect(x - r, y - r, r * 2, r * 2); g.restore();
  }
  /* Контактная тень под персонажем или предметом. */
  function shadow(g, x, y, rx, ry, a = .28, color = '#000') { g.save(); g.fillStyle = rgba(color, a); g.beginPath(); g.ellipse(x, y, Math.max(0, rx), Math.max(0, ry === undefined ? rx * .22 : ry), 0, 0, TAU); g.fill(); g.restore(); }
  /* Виньетка, заливка-затемнение и цветной фильтр — поверх готового кадра, в экранных координатах. */
  function vignette(g, a = .45, color = '#000') {
    g.save(); g.setTransform(1, 0, 0, 1, 0, 0);
    const W = state.W, H = state.H, grd = g.createRadialGradient(W / 2, H / 2, H * .28, W / 2, H / 2, H * .75);
    grd.addColorStop(0, rgba(color, 0)); grd.addColorStop(1, rgba(color, a));
    g.fillStyle = grd; g.fillRect(0, 0, W, H); g.restore();
  }
  function fade(g, a, color = '#000') {
    a = clamp(num(a)); if (a <= 0) return;
    g.save(); g.setTransform(1, 0, 0, 1, 0, 0); g.fillStyle = rgba(color, a); g.fillRect(0, 0, state.W, state.H); g.restore();
  }
  function tint(g, color, a = .25, mode = 'multiply') {
    g.save(); g.setTransform(1, 0, 0, 1, 0, 0); g.globalCompositeOperation = mode; g.globalAlpha = clamp(num(a));
    g.fillStyle = color; g.fillRect(0, 0, state.W, state.H); g.restore();
  }
  /* Камера: cam(g, {x, y, zoom, rot, shake, world:[x0,y0,x1,y1]}, () => {...рисуем мир...}).
     (x, y) — точка мира в центре кадра. Камера не выходит за границы мира: пустых краёв не бывает. */
  function cam(g, o, draw) {
    o = o || {};
    const W = state.W, H = state.H, world = o.world || [0, 0, W, H];
    const rot = num(o.rot) * Math.PI / 180, c = Math.abs(Math.cos(rot)), s = Math.abs(Math.sin(rot));
    const needW = W * c + H * s, needH = W * s + H * c;
    let zoom = Math.max(num(o.zoom, 1), needW / Math.max(1, world[2] - world[0]), needH / Math.max(1, world[3] - world[1]));
    const hw = needW / 2 / zoom, hh = needH / 2 / zoom;
    let x = clamp(num(o.x, (world[0] + world[2]) / 2), world[0] + hw, world[2] - hw);
    let y = clamp(num(o.y, (world[1] + world[3]) / 2), world[1] + hh, world[3] - hh);
    const shake = num(o.shake);
    g.save();
    g.translate(W / 2 + (shake ? wiggle(state.time, 23, 3) * shake : 0), H / 2 + (shake ? wiggle(state.time, 27, 9) * shake : 0));
    if (rot) g.rotate(rot);
    g.scale(zoom, zoom); g.translate(-x, -y);
    try { draw && draw({x, y, zoom}); } finally { g.restore(); }
    return {x, y, zoom};
  }
  /* Параллакс слоя: par(g, depth, camX, draw) — depth 0 (далеко) .. 1 (как герой). */
  function par(g, depth, camX, draw) { g.save(); g.translate(-num(camX) * clamp(num(depth, 1), 0, 2), 0); try { draw(); } finally { g.restore(); } }

  /* ---------- текст ---------- */
  const FONT = '"Story Sans", "Segoe UI", Roboto, "Noto Sans", Arial, sans-serif';
  const MONO = '"JetBrains Mono", "Cascadia Mono", Consolas, "DejaVu Sans Mono", monospace';
  function fontOf(o) {
    const family = o.font === 'mono' ? MONO : o.font === 'serif' ? '"Story Serif", Georgia, "Times New Roman", serif' : (o.font && o.font.length > 6 ? o.font : FONT);
    return `${o.italic ? 'italic ' : ''}${o.weight || 600} ${Math.max(4, num(o.size, 24))}px ${family}`;
  }
  function wrap(g, str, maxWidth) {
    const out = [];
    for (const para of String(str).split('\n')) {
      let cur = '';
      for (const word of para.split(/\s+/).filter(Boolean)) {
        const probe = cur ? cur + ' ' + word : word;
        if (cur && g.measureText(probe).width > maxWidth) { out.push(cur); cur = word; } else cur = probe;
      }
      out.push(cur);
    }
    return out;
  }
  /* text(g, 'Дерево 140', x, y, {size, color, align, weight, maxWidth, lineHeight, fit, stroke, strokeWidth, shadow, alpha, font, baseline})
     Возвращает {width, height, lines}. maxWidth переносит строки; fit:true уменьшает кегль, чтобы текст поместился в maxWidth одной строкой. */
  function text(g, str, x, y, o) {
    o = Object.assign({size: 24, color: '#fff', align: 'left'}, o || {});
    str = String(str === undefined || str === null ? '' : str);
    if (state.pixel && SE.pixelText) return SE.pixelText(g, str, x, y, o);
    g.save();
    if (o.alpha !== undefined) g.globalAlpha *= clamp(num(o.alpha, 1));
    g.font = fontOf(o);
    if (o.fit && o.maxWidth) {
      let size = num(o.size, 24);
      while (size > 8 && g.measureText(str).width > o.maxWidth) { size -= 1; g.font = fontOf(Object.assign({}, o, {size})); }
      o.size = size;
    }
    const lines = o.maxWidth && !o.fit ? wrap(g, str, o.maxWidth) : str.split('\n');
    const lh = num(o.lineHeight, o.size * 1.25);
    g.textAlign = o.align; g.textBaseline = o.baseline || 'alphabetic'; g.lineJoin = 'round';
    let width = 0;
    lines.forEach((ln, i) => {
      const yy = y + i * lh;
      width = Math.max(width, g.measureText(ln).width);
      if (o.shadow) { g.fillStyle = typeof o.shadow === 'string' ? o.shadow : 'rgba(0,0,0,.55)'; g.fillText(ln, x + Math.max(1, o.size * .06), yy + Math.max(1, o.size * .08)); }
      if (o.stroke) { g.strokeStyle = o.stroke; g.lineWidth = num(o.strokeWidth, Math.max(2, o.size * .16)); g.strokeText(ln, x, yy); }
      g.fillStyle = o.color; g.fillText(ln, x, yy);
    });
    g.restore();
    return {width, height: lines.length * lh, lines: lines.length};
  }
  /* Счётчик: число, плавно дорастающее до значения: count(from, to, k) → целое. */
  const count = (from, to, k) => Math.round(lerp(num(from), num(to), clamp(num(k))));
  /* Печать по буквам: typed('Текст', k) → подстрока. */
  const typed = (str, k) => String(str).slice(0, Math.round(String(str).length * clamp(num(k))));

  /* ---------- интерфейсы внутри кадра ---------- */
  /* Панель окна: panel(g, x, y, w, h, {title, fill, stroke, radius, glow, alpha, titleColor, titleSize, headerFill}). Возвращает область содержимого {x,y,w,h}. */
  function panel(g, x, y, w, h, o) {
    o = Object.assign({fill: 'rgba(14,18,32,.86)', stroke: 'rgba(255,255,255,.28)', radius: 14, titleSize: 22}, o || {});
    const pix = state.pixel, r = pix ? 0 : o.radius, pad = pix ? 4 : 16;
    g.save();
    if (o.alpha !== undefined) g.globalAlpha *= clamp(num(o.alpha, 1));
    if (o.glow && !pix) { g.shadowColor = o.glow; g.shadowBlur = 24; }
    rect(g, x, y, w, h, r, o.fill, null);
    g.shadowBlur = 0; g.shadowColor = 'transparent';
    rect(g, x, y, w, h, r, null, o.stroke, pix ? 1 : num(o.lineWidth, 2));
    let top = y + pad;
    if (o.title) {
      const size = pix ? Math.max(7, Math.round(o.titleSize / 3)) : o.titleSize, bar = size + pad * (pix ? 1.2 : 1.1);
      if (o.headerFill) { g.save(); g.beginPath(); g.rect(x, y, w, bar); g.clip(); rect(g, x, y, w, h, r, o.headerFill, null); g.restore(); }
      text(g, o.title, x + pad, y + pad * (pix ? .6 : .55) + size * .86, {size, color: o.titleColor || '#fff', weight: 700, maxWidth: w - pad * 2, fit: true});
      g.fillStyle = o.stroke; g.fillRect(x + (pix ? 1 : 2), Math.round(y + bar), w - (pix ? 2 : 4), 1);
      top = y + bar + pad * (pix ? .7 : .6);
    }
    g.restore();
    return {x: x + pad, y: top, w: w - pad * 2, h: y + h - pad - top};
  }
  /* Шкала прогресса: bar(g, x, y, w, h, k, {color, bg, radius, stroke}). */
  function bar(g, x, y, w, h, k, o) {
    o = Object.assign({color: '#ffd166', bg: 'rgba(255,255,255,.14)'}, o || {});
    const r = state.pixel ? 0 : num(o.radius, h / 2);
    rect(g, x, y, w, h, r, o.bg, o.stroke || null, 1);
    const ww = w * clamp(num(k));
    if (ww > .5) rect(g, x, y, Math.max(ww, state.pixel ? 1 : Math.min(w, r * 2)), h, r, o.color, null);
  }
  /* Строка «подпись … значение»: row(g, x, y, w, 'Дерево', '140', {size, color, valueColor, icon}). Возвращает высоту строки. */
  function row(g, x, y, w, label, value, o) {
    o = Object.assign({size: state.pixel ? 8 : 22, color: 'rgba(255,255,255,.82)', valueColor: '#fff'}, o || {});
    let lx = x;
    if (o.icon) { const s = o.size * .8; rect(g, x, y - s * .85, s, s, state.pixel ? 0 : s * .25, o.icon, null); lx += s + o.size * .45; }
    text(g, label, lx, y, {size: o.size, color: o.color, weight: 500, maxWidth: w * .68 - (lx - x), fit: true});
    if (value !== undefined && value !== null) text(g, value, x + w, y, {size: o.size, color: o.valueColor, weight: 700, align: 'right'});
    return o.size * 1.55;
  }
  /* Плашка-бейдж с текстом по центру: chip(g, cx, cy, 'Уровень 2', {size, fill, color, padX}). */
  function chip(g, cx, cy, label, o) {
    o = Object.assign({size: state.pixel ? 7 : 20, fill: '#ffd166', color: '#1b1b22'}, o || {});
    g.save(); g.font = fontOf({size: o.size, weight: 700});
    const tw = state.pixel ? String(label).length * o.size * .62 : g.measureText(String(label)).width, padX = num(o.padX, o.size * .7), h = o.size * 1.7, w = tw + padX * 2;
    g.restore();
    rect(g, cx - w / 2, cy - h / 2, w, h, state.pixel ? 0 : h / 2, o.fill, o.stroke || null, 2);
    text(g, label, cx, cy + o.size * .34, {size: o.size, color: o.color, weight: 700, align: 'center'});
    return {w, h};
  }
  /* Облачко речи/мысли над точкой (обычно над головой): bubble(g, x, y, 'Текст', {size, maxWidth, fill, color, think}). */
  function bubble(g, x, y, str, o) {
    o = Object.assign({size: state.pixel ? 7 : 22, maxWidth: state.pixel ? 90 : 260, fill: '#ffffff', color: '#1b1b22', stroke: '#1b1b22'}, o || {});
    g.save(); g.font = fontOf({size: o.size, weight: 600});
    const lines = state.pixel ? [String(str)] : wrap(g, str, o.maxWidth);
    const tw = state.pixel ? String(str).length * o.size * .62 : Math.max.apply(null, lines.map(l => g.measureText(l).width));
    g.restore();
    const pad = o.size * .7, lh = o.size * 1.25, w = tw + pad * 2, h = lines.length * lh + pad * 1.4;
    const bx = clamp(x - w / 2, 8, state.W - w - 8), by = y - h - o.size * .9;
    rect(g, bx, by, w, h, state.pixel ? 0 : Math.min(18, h / 2), o.fill, o.stroke, state.pixel ? 1 : 2.5);
    if (o.think) { circle(g, x - 4, by + h + o.size * .35, o.size * .22, o.fill, o.stroke, 2); circle(g, x, by + h + o.size * .8, o.size * .13, o.fill, o.stroke, 2); }
    else poly(g, [[x - o.size * .4, by + h - 1], [x + o.size * .4, by + h - 1], [x, by + h + o.size * .7]], o.fill, null);
    if (!o.think && !state.pixel) { g.strokeStyle = o.stroke; g.lineWidth = 2.5; g.beginPath(); g.moveTo(x - o.size * .4, by + h); g.lineTo(x, by + h + o.size * .7); g.lineTo(x + o.size * .4, by + h); g.stroke(); }
    lines.forEach((ln, i) => text(g, ln, bx + w / 2, by + pad * .7 + lh * (i + .78), {size: o.size, color: o.color, weight: 600, align: 'center'}));
    return {x: bx, y: by, w, h};
  }

  /* ---------- атмосфера: «живые мелочи» одной строкой ---------- */
  const area = o => [num(o.x, 0), num(o.y, 0), num(o.w, state.W), num(o.h, state.H)];
  const dot = (g, x, y, r) => { if (state.pixel) g.fillRect(Math.round(x), Math.round(y), Math.max(1, Math.round(r * 2)), Math.max(1, Math.round(r * 2))); else { g.beginPath(); g.arc(x, y, r, 0, TAU); g.fill(); } };
  const fx = {
    /* Дождь: циклически перезапускается, не статичные линии. */
    rain(g, t, o) {
      o = Object.assign({n: 90, color: '#bcd2ff', alpha: .5, speed: 900, len: 26, slant: .18, seed: 1}, o || {});
      const [x0, y0, w, h] = area(o), k = state.pixel ? 1 / 3 : 1;
      g.save(); g.strokeStyle = rgba(o.color, o.alpha); g.fillStyle = rgba(o.color, o.alpha); g.lineWidth = state.pixel ? 1 : 1.6; g.lineCap = 'round';
      for (let i = 0; i < o.n; i++) {
        const sp = o.speed * k * (.75 + rand(i, o.seed) * .5), len = o.len * k * (.6 + rand(i, o.seed + 1) * .8);
        const y = y0 + ((rand(i, o.seed + 2) * (h + len) + t * sp) % (h + len)) - len, x = x0 + ((rand(i, o.seed + 3) * w + (y - y0) * o.slant) % w + w) % w;
        if (state.pixel) g.fillRect(Math.round(x), Math.round(y), 1, Math.max(2, Math.round(len)));
        else { g.beginPath(); g.moveTo(x, y); g.lineTo(x - len * o.slant, y + len); g.stroke(); }
      }
      g.restore();
    },
    snow(g, t, o) {
      o = Object.assign({n: 70, color: '#ffffff', alpha: .85, speed: 60, size: 3, seed: 2}, o || {});
      const [x0, y0, w, h] = area(o), k = state.pixel ? 1 / 3 : 1;
      g.save(); g.fillStyle = rgba(o.color, o.alpha);
      for (let i = 0; i < o.n; i++) {
        const r = Math.max(.5, o.size * k * (.4 + rand(i, o.seed) * .8)), sp = o.speed * k * (.5 + rand(i, o.seed + 1));
        const y = y0 + (rand(i, o.seed + 2) * h + t * sp) % h, x = x0 + ((rand(i, o.seed + 3) * w + Math.sin(t * (.6 + rand(i, o.seed + 4)) + i) * 14 * k) % w + w) % w;
        dot(g, x, y, r);
      }
      g.restore();
    },
    /* Пылинки / искры в луче света: медленно плавают и мерцают. */
    dust(g, t, o) {
      o = Object.assign({n: 40, color: '#ffe9b8', alpha: .55, size: 2.2, speed: 10, seed: 3}, o || {});
      const [x0, y0, w, h] = area(o), k = state.pixel ? 1 / 3 : 1;
      g.save();
      for (let i = 0; i < o.n; i++) {
        const x = x0 + ((rand(i, o.seed) * w + Math.sin(t * .3 + i * 1.7) * 18 * k + t * o.speed * k * (rand(i, o.seed + 5) - .5)) % w + w) % w;
        const y = y0 + ((rand(i, o.seed + 1) * h - t * o.speed * k * (.3 + rand(i, o.seed + 2))) % h + h) % h;
        g.fillStyle = rgba(o.color, o.alpha * (.35 + .65 * Math.abs(Math.sin(t * (.8 + rand(i, o.seed + 3)) + i))));
        dot(g, x, y, Math.max(.5, o.size * k * (.5 + rand(i, o.seed + 4))));
      }
      g.restore();
    },
    stars(g, t, o) {
      o = Object.assign({n: 60, color: '#ffffff', alpha: .9, size: 1.8, seed: 4}, o || {});
      const [x0, y0, w, h] = area(Object.assign({h: state.H * .5}, o)), k = state.pixel ? 1 / 3 : 1;
      g.save();
      for (let i = 0; i < o.n; i++) {
        g.fillStyle = rgba(o.color, o.alpha * (.45 + .55 * Math.abs(Math.sin(t * (.5 + rand(i, o.seed + 2) * 1.5) + i * 2.1))));
        dot(g, x0 + rand(i, o.seed) * w, y0 + rand(i, o.seed + 1) * h, Math.max(.5, o.size * k * (.4 + rand(i, o.seed + 3) * .9)));
      }
      g.restore();
    },
    fireflies(g, t, o) {
      o = Object.assign({n: 14, color: '#d8ff7a', alpha: .9, size: 3, seed: 5}, o || {});
      const [x0, y0, w, h] = area(o), k = state.pixel ? 1 / 3 : 1;
      for (let i = 0; i < o.n; i++) {
        const x = x0 + rand(i, o.seed) * w + Math.sin(t * (.4 + rand(i, o.seed + 2) * .5) + i) * 30 * k, y = y0 + rand(i, o.seed + 1) * h + Math.cos(t * (.5 + rand(i, o.seed + 3) * .5) + i * 2) * 22 * k;
        const a = o.alpha * (.25 + .75 * Math.pow(Math.abs(Math.sin(t * (.9 + rand(i, o.seed + 4)) + i * 1.3)), 2));
        if (!state.pixel) glow(g, x, y, o.size * 5, o.color, a * .5);
        g.fillStyle = rgba(o.color, a); dot(g, x, y, Math.max(.5, o.size * k * .5));
      }
    },
    /* Дым/пар из точки вверх. */
    smoke(g, t, x, y, o) {
      o = Object.assign({n: 9, color: '#cfd3dc', alpha: .34, size: 18, rise: 150, speed: .35, drift: 26, seed: 6}, o || {});
      const k = state.pixel ? 1 / 3 : 1;
      g.save();
      for (let i = 0; i < o.n; i++) {
        const life = ((t * o.speed + i / o.n + rand(i, o.seed)) % 1 + 1) % 1, r = o.size * k * (.35 + life * 1.1);
        g.fillStyle = rgba(o.color, o.alpha * (1 - life) * Math.min(1, life * 6));
        dot(g, x + (Math.sin(i * 2.4 + life * 4) * 8 + life * o.drift) * k - (state.pixel ? r : 0), y - life * o.rise * k - (state.pixel ? r : 0), r);
      }
      g.restore();
    },
    /* Пламя (костёр, факел, свеча) с основанием в (x, y). */
    fire(g, t, x, y, o) {
      o = Object.assign({size: 46, colors: ['#ff5a1f', '#ffb21f', '#fff3b0'], seed: 7}, o || {});
      const k = state.pixel ? 1 / 3 : 1, s = o.size * k;
      if (!state.pixel) glow(g, x, y - s * .5, s * 2.6, o.colors[1], .28 + .08 * Math.sin(t * 13));
      o.colors.forEach((color, layer) => {
        const w = s * (.5 - layer * .13), h = s * (1.15 - layer * .28) * (1 + .1 * Math.sin(t * (9 + layer * 3) + layer));
        const sway = Math.sin(t * (5 + layer * 2) + layer * 1.7) * s * .09;
        if (state.pixel) {
          g.fillStyle = color;
          for (let j = 0; j < h; j++) { const ww = Math.max(1, Math.round(w * 2 * (1 - j / h) * (.75 + .25 * Math.sin(j * .9 + t * 12)))); g.fillRect(Math.round(x - ww / 2 + sway * j / h), Math.round(y - j), ww, 1); }
        } else blob(g, [[x - w, y], [x - w * .8, y - h * .45], [x + sway, y - h], [x + w * .8, y - h * .45], [x + w, y]], color);
      });
      for (let i = 0; i < 6; i++) { const life = ((t * .9 + rand(i, o.seed)) % 1 + 1) % 1; g.fillStyle = rgba(o.colors[1], 1 - life); dot(g, x + Math.sin(i * 3 + life * 5) * s * .4, y - s * (.6 + life * 1.5), Math.max(.5, k * 1.6)); }
    },
    sparks(g, t, x, y, o) {
      o = Object.assign({n: 16, color: '#ffd27a', speed: 1, spread: 90, size: 2.4, seed: 8}, o || {});
      const k = state.pixel ? 1 / 3 : 1;
      for (let i = 0; i < o.n; i++) {
        const life = ((t * o.speed * (.6 + rand(i, o.seed)) + rand(i, o.seed + 1)) % 1 + 1) % 1, ang = rand(i, o.seed + 2) * TAU, d = life * o.spread * k * (.4 + rand(i, o.seed + 3));
        g.fillStyle = rgba(o.color, 1 - life); dot(g, x + Math.cos(ang) * d, y + Math.sin(ang) * d - life * 30 * k, Math.max(.5, o.size * k * (1 - life * .6)));
      }
    },
    /* Туман: мягкие полосы без резких краёв, плывут по горизонтали. */
    fog(g, t, o) {
      o = Object.assign({n: 5, color: '#dfe6ff', alpha: .12, y: state.H * .55, h: state.H * .3, speed: 14, seed: 9}, o || {});
      const W = state.W, k = state.pixel ? 1 / 3 : 1, alpha = clamp(num(o.alpha, .12), 0, .6);
      g.save();
      for (let i = 0; i < o.n; i++) {
        const w = W * (.9 + rand(i, o.seed) * .8), x = ((rand(i, o.seed + 1) * (W + w) + t * o.speed * k * (.5 + rand(i, o.seed + 2))) % (W + w)) - w, y = o.y + rand(i, o.seed + 3) * o.h, hh = o.h * (.22 + rand(i, o.seed + 4) * .26);
        if (state.pixel) { g.fillStyle = rgba(o.color, alpha * .8); g.fillRect(Math.round(x), Math.round(y), Math.round(w), Math.max(1, Math.round(hh * .4))); continue; }
        g.save(); g.translate(x + w / 2, y); g.scale(w / 2, Math.max(1, hh));
        const soft = g.createRadialGradient(0, 0, 0, 0, 0, 1);
        soft.addColorStop(0, rgba(o.color, alpha)); soft.addColorStop(.55, rgba(o.color, alpha * .45)); soft.addColorStop(1, rgba(o.color, 0));
        g.fillStyle = soft; g.beginPath(); g.arc(0, 0, 1, 0, TAU); g.fill(); g.restore();
      }
      g.restore();
    },
    clouds(g, t, o) {
      o = Object.assign({n: 4, color: '#ffffff', alpha: .5, y: state.H * .08, h: state.H * .22, speed: 6, size: 70, seed: 10}, o || {});
      const W = state.W, k = state.pixel ? 1 / 3 : 1;
      g.save(); g.fillStyle = rgba(o.color, o.alpha);
      for (let i = 0; i < o.n; i++) {
        const s = o.size * k * (.7 + rand(i, o.seed) * .8), span = W + s * 4, x = ((rand(i, o.seed + 1) * span + t * o.speed * k * (.5 + rand(i, o.seed + 2))) % span) - s * 2, y = o.y + rand(i, o.seed + 3) * o.h;
        if (state.pixel) { g.fillRect(Math.round(x - s), Math.round(y), Math.round(s * 2), Math.max(2, Math.round(s * .35))); g.fillRect(Math.round(x - s * .55), Math.round(y - s * .25), Math.round(s * 1.1), Math.max(2, Math.round(s * .3))); }
        else for (const [dx, dy, r] of [[-.7, .1, .5], [-.2, -.15, .7], [.4, 0, .6], [.9, .15, .4]]) { g.beginPath(); g.ellipse(x + dx * s, y + dy * s, r * s, r * s * .55, 0, 0, TAU); g.fill(); }
      }
      g.restore();
    },
    /* Падающие листья / лепестки / пепел. */
    leaves(g, t, o) {
      o = Object.assign({n: 16, colors: ['#e8a03a', '#c9642a', '#8fae3c'], alpha: .9, size: 7, speed: 70, seed: 11}, o || {});
      const [x0, y0, w, h] = area(o), k = state.pixel ? 1 / 3 : 1;
      for (let i = 0; i < o.n; i++) {
        const sp = o.speed * k * (.5 + rand(i, o.seed)), y = y0 + (rand(i, o.seed + 1) * h + t * sp) % h, x = x0 + ((rand(i, o.seed + 2) * w + Math.sin(t * 1.3 + i) * 26 * k + t * 18 * k) % w + w) % w, s = o.size * k * (.6 + rand(i, o.seed + 3) * .7);
        g.fillStyle = rgba(o.colors[i % o.colors.length], o.alpha);
        if (state.pixel) g.fillRect(Math.round(x), Math.round(y), Math.max(1, Math.round(s)), Math.max(1, Math.round(s * .6)));
        else { g.beginPath(); g.ellipse(x, y, s, s * .45, t * 2 + i, 0, TAU); g.fill(); }
      }
    },
    /* Лучи света из точки (окно, лампа, солнце сквозь ветви). */
    rays(g, t, x, y, o) {
      o = Object.assign({n: 5, color: '#fff1c2', alpha: .16, len: 520, spread: 50, angle: 100, seed: 12}, o || {});
      if (state.pixel) return;
      g.save(); g.globalCompositeOperation = 'screen';
      for (let i = 0; i < o.n; i++) {
        const a = (o.angle - o.spread / 2 + o.spread * (i + .5) / o.n + Math.sin(t * .4 + i) * 1.5) * Math.PI / 180, wd = (o.spread / o.n) * .35 * Math.PI / 180;
        const grd = g.createLinearGradient(x, y, x + Math.cos(a) * o.len, y + Math.sin(a) * o.len);
        grd.addColorStop(0, rgba(o.color, o.alpha * (.7 + .3 * Math.sin(t * .7 + i * 2)))); grd.addColorStop(1, rgba(o.color, 0));
        g.fillStyle = grd; g.beginPath(); g.moveTo(x, y);
        g.lineTo(x + Math.cos(a - wd) * o.len, y + Math.sin(a - wd) * o.len); g.lineTo(x + Math.cos(a + wd) * o.len, y + Math.sin(a + wd) * o.len); g.closePath(); g.fill();
      }
      g.restore();
    },
    /* Линии скорости (аниме, рывок, удар): из центра (x, y) наружу. */
    speed(g, t, x, y, o) {
      o = Object.assign({n: 34, color: '#ffffff', alpha: .8, inner: 150, outer: 760, seed: 13}, o || {});
      const k = state.pixel ? 1 / 3 : 1, flip = Math.floor(t * 12);
      g.save(); g.fillStyle = rgba(o.color, o.alpha);
      for (let i = 0; i < o.n; i++) {
        const a = rand(i, o.seed + flip) * TAU, r0 = o.inner * k * (.8 + rand(i, o.seed + flip + 1) * .6), wd = (.006 + rand(i, o.seed + 2) * .014);
        g.beginPath(); g.moveTo(x + Math.cos(a) * r0, y + Math.sin(a) * r0);
        g.lineTo(x + Math.cos(a - wd) * o.outer * k, y + Math.sin(a - wd) * o.outer * k); g.lineTo(x + Math.cos(a + wd) * o.outer * k, y + Math.sin(a + wd) * o.outer * k); g.closePath(); g.fill();
      }
      g.restore();
    },
  };

  /* Пиксельный спрайт из строк: sprite(g, x, y, ['..aa..', '.abba.'], {a: '#222', b: '#fc0'}, scale, flipX).
     Символ '.' или пробел — прозрачный пиксель. (x, y) — левый верхний угол. Работает в любом стиле. */
  function sprite(g, x, y, rows, colors, scale = 1, flip = false) {
    if (!Array.isArray(rows)) return {w: 0, h: 0};
    const s = Math.max(1, num(scale, 1)), w = rows.reduce((m, r) => Math.max(m, String(r).length), 0);
    x = Math.round(x); y = Math.round(y);
    rows.forEach((row, j) => {
      row = String(row);
      for (let i = 0; i < row.length; i++) {
        const ch = row[i]; if (ch === '.' || ch === ' ') continue;
        const color = colors && colors[ch]; if (!color) continue;
        let run = 1; while (i + run < row.length && row[i + run] === ch) run++;
        g.fillStyle = color; g.fillRect(x + (flip ? w - i - run : i) * s, y + j * s, run * s, s);
        i += run - 1;
      }
    });
    return {w: w * s, h: rows.length * s};
  }

  /* ---------- суставы для существ, которых рисует сцена (животные, монстры, роботы) ---------- */
  function ik2(ax, ay, bx, by, l1, l2, px, py) {
    const dx = bx - ax, dy = by - ay, d = Math.max(1e-3, Math.min(Math.hypot(dx, dy), l1 + l2 - 1e-3)), a = Math.atan2(dy, dx);
    const k = Math.acos(Math.max(-1, Math.min(1, (l1 * l1 + d * d - l2 * l2) / (2 * l1 * d))));
    let j = null;
    for (const s of [1, -1]) { const x = ax + l1 * Math.cos(a + s * k), y = ay + l1 * Math.sin(a + s * k), q = (x - px) ** 2 + (y - py) ** 2; if (!j || q < j.q) j = {x, y, q}; }
    return {jx: j.x, jy: j.y, ex: ax + d * Math.cos(a), ey: ay + d * Math.sin(a)};
  }
  const leg = (hx, hy, fx_, fy, l1, l2, face) => ik2(hx, hy, fx_, fy, l1, l2, (hx + fx_) / 2 + face * l1, (hy + fy) / 2);
  const arm = (sx, sy, hx, hy, l1, l2, side, face) => ik2(sx, sy, hx, hy, l1, l2, sx + side * l1 * .6 - face * l1 * .3, sy + l1 * 1.1);
  function gait(t, hx, groundY, face, speed, stride, lift, ph) {
    const c = ((t * speed / stride + ph) % 1 + 1) % 1, st = .6, w = stride * st;
    if (c < st) { const u = c / st; return {fx: hx + face * w * (.5 - u), fy: groundY}; }
    const u = (c - st) / (1 - st), e = u * u * (3 - 2 * u);
    return {fx: hx + face * w * (e - .5), fy: groundY - lift * Math.sin(Math.PI * u)};
  }

  const lib = {
    TAU, clamp, lerp, map, smooth, ease, between, key, pulse, rand, noise, wiggle, cuts, step,
    rgb, rgba, mix, shade, lum,
    rect, circle, ellipse, line, poly, blob, curve, path, grad, radial, sky, ground, glow, light, shadow, vignette, fade, tint, cam, par,
    text, wrap, count, typed, panel, bar, row, chip, bubble, sprite,
    fx, ik2, leg, arm, gait,
  };
  return {state, lib, num, hex, EASE, px, dot, fontOf};
})();
