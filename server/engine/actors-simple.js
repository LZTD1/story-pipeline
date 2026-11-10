/* Story Engine · actors-simple — персонаж в стилях «стикмен» и «пиксель-арт».
   Скелет, позы и эмоции те же, что у векторного персонажа: меняется только способ рисования. */
(() => {
  'use strict';
  const {lib, state, num} = SE, {clamp, shade, rgba} = lib, TAU = Math.PI * 2, RAD = Math.PI / 180;

  /* ---------------- стикмен ---------------- */
  SE.renderers.stickman = function stick(g, look, s) {
    const J = s.J, h = s.h, r = s.d.head * h * 1.08, E = s.E, f = s.face;
    const ink = s.tint || look.color || (state.pal && state.pal.ink) || '#1b1b22', lw = clamp(h * .03, 2, 14);
    const cloth = s.tint || look.top.color, accent = s.tint || look.accent, hairC = s.tint || look.hair.color;
    const line = (pts, color, w) => { g.strokeStyle = color || ink; g.lineWidth = w || lw; g.lineCap = 'round'; g.lineJoin = 'round'; g.beginPath(); g.moveTo(pts[0][0], pts[0][1]); for (let i = 1; i < pts.length; i++) g.lineTo(pts[i][0], pts[i][1]); g.stroke(); };
    const fillPoly = (pts, color) => { g.fillStyle = color; g.beginPath(); pts.forEach((p, i) => (i ? g.lineTo(p[0], p[1]) : g.moveTo(p[0], p[1]))); g.closePath(); g.fill(); g.strokeStyle = ink; g.lineWidth = lw * .6; g.lineJoin = 'round'; g.stroke(); };
    const up = (() => { const dx = J.chest[0] - J.hip[0], dy = J.chest[1] - J.hip[1], n = Math.hypot(dx, dy) || 1; return [dx / n, dy / n]; })(), side = [-up[1] * f, up[0] * f];
    const at = (p, a, b) => [p[0] + up[0] * a + side[0] * b, p[1] + up[1] * a + side[1] * b];
    const type = look.top.type, acc = look.accessories, has = n => acc.some(a => a.includes(n));
    const sh = at(J.chest, -h * .012, 0);
    if (has('cape') || type === 'cloak') fillPoly([at(sh, 0, -h * .02), at(sh, -h * .42, -h * .2 + Math.sin(s.time * 1.6 + look.seed) * h * .015), at(sh, -h * .42, -h * .02)], type === 'cloak' ? cloth : accent);
    if (has('bag') || has('backpack')) fillPoly([at(sh, -h * .03, -h * .03), at(sh, -h * .03, -h * .1), at(sh, -h * .16, -h * .1), at(sh, -h * .16, -h * .03)], accent);
    /* дальние конечности чуть тоньше и прозрачнее — читается глубина */
    g.save(); if (!s.tint) g.globalAlpha *= .62;
    line([sh, J.elbowB, J.handB]); line([J.hip, J.kneeB, J.ankleB, J.toeB]); g.restore();
    line([J.hip, J.kneeA, J.ankleA, J.toeA]);
    const skirt = ['dress', 'robe'].includes(type) ? .3 : look.bottom.type === 'skirt' || ['tunic', 'coat'].includes(type) ? .17 : 0;
    if (skirt) { const km = [(J.kneeA[0] + J.kneeB[0]) / 2, (J.kneeA[1] + J.kneeB[1]) / 2], dx = km[0] - J.hip[0], dy = km[1] - J.hip[1], n = Math.hypot(dx, dy) || 1, e = [J.hip[0] + dx / n * skirt * h, J.hip[1] + dy / n * skirt * h]; fillPoly([at(J.hip, h * .06, 0), [e[0] + side[0] * h * skirt * .55, e[1] + side[1] * h * skirt * .55], [e[0] - side[0] * h * skirt * .55, e[1] - side[1] * h * skirt * .55]], look.bottom.type === 'skirt' && !['dress', 'robe'].includes(type) ? look.bottom.color : cloth); }
    line([J.hip, sh, J.neck]);
    if (!s.tint && look.top.color !== '#b9a6a2') line([at(J.hip, h * .04, 0), at(sh, -h * .02, 0)], cloth, lw * 1.9);   // цветная «рубашка» отличает героев
    if (has('scarf')) line([at(sh, 0, -h * .03), at(sh, 0, h * .035), at(sh, -h * .09, h * .05)], accent, lw * 1.2);
    if (has('tie') || type === 'suit') line([at(sh, -h * .02, h * .012), at(sh, -h * .11, h * .012)], accent, lw * .8);
    if (acc.some(a => /medal|amulet|necklace|pendant/.test(a))) { const m = at(sh, -h * .07, h * .02); g.fillStyle = accent; g.beginPath(); g.arc(m[0], m[1], lw * .9, 0, TAU); g.fill(); }
    /* голова */
    g.save(); g.translate(J.head[0], J.head[1]); g.scale(f, 1); g.rotate(s.headAngle);
    const style = look.hair.style, wear = look.headwear;
    const hl = (pts, color, w) => line(pts.map(p => [p[0] * r, p[1] * r]), color, w);
    if (wear === 'hood') { g.fillStyle = cloth; g.beginPath(); g.arc(-.08 * r, -.05 * r, r * 1.28, 0, TAU); g.fill(); }
    if (wear === 'none' || wear === 'headband' || wear === 'crown') {
      if (['long', 'bob', 'braid', 'ponytail'].includes(style)) { const len = style === 'bob' ? 1.1 : style === 'ponytail' ? 1.3 : 1.9, sw = Math.sin(s.time * 1.8 + look.seed) * .08; hl([[-.7, -.7], [-1.1 - (style === 'ponytail' ? .3 : 0), 0], [-.95 + sw, len]], hairC, lw * (style === 'braid' ? 1.5 : 1.9)); if (style === 'long') hl([[-.4, -.9], [-.75, .3], [-.6 + sw, len - .2]], hairC, lw * 1.6); }
      else if (style === 'afro' || style === 'curly') { g.fillStyle = hairC; g.beginPath(); g.arc(-.1 * r, -.3 * r, r * (style === 'afro' ? 1.4 : 1.15), 0, TAU); g.fill(); }
    }
    g.fillStyle = s.tint || look.fill || '#ffffff'; g.beginPath(); g.arc(0, 0, r, 0, TAU); g.fill(); g.strokeStyle = ink; g.lineWidth = lw; g.stroke();
    if (!s.tint) {
      if (wear === 'none' || wear === 'headband' || wear === 'crown') {
        if (style === 'spiky' || style === 'messy') for (let i = 0; i < 4; i++) { const a = (-50 - i * 28) * RAD, k = style === 'spiky' ? 1.55 : 1.3; hl([[Math.cos(a) * .95, Math.sin(a) * .95], [Math.cos(a + .2) * k, Math.sin(a + .2) * k]], hairC, lw * 1.1); }
        else if (['short', 'parted', 'long', 'bob', 'braid', 'ponytail', 'bun'].includes(style)) { g.strokeStyle = hairC; g.lineWidth = lw * 1.5; g.lineCap = 'round'; g.beginPath(); g.arc(0, 0, r * .98, -205 * RAD, -32 * RAD); g.stroke(); }
        if (style === 'bun') { g.fillStyle = hairC; g.beginPath(); g.arc(-.6 * r, -.95 * r, r * .36, 0, TAU); g.fill(); }
      }
      /* лицо: точки-глаза, брови только при сильной эмоции, рот */
      const eyeOpen = E.eye, er = Math.max(1.2, r * .1) * (eyeOpen > 1.15 ? 1.5 : 1), ex = [.12, .58], ey = -.12;
      ex.forEach((x, i) => {
        const closed = eyeOpen < .15 || (E.wink && !i);
        if (closed) { const upc = E.arc || E.wink || E.curve > .6; g.strokeStyle = ink; g.lineWidth = Math.max(1.2, lw * .5); g.lineCap = 'round'; g.beginPath(); g.moveTo((x - .14) * r, ey * r); g.quadraticCurveTo(x * r, (ey + (upc ? -.16 : .12)) * r, (x + .14) * r, ey * r); g.stroke(); }
        else { g.fillStyle = ink; g.beginPath(); g.ellipse((x + s.look2[0] * .06) * r, (ey + s.look2[1] * .06) * r, er, er * clamp(eyeOpen, .45, 1.3), 0, 0, TAU); g.fill(); }
      });
      const brow = num(E.brow), by = -.42 - num(E.browY) * .12;
      if (Math.abs(brow) > 7 || Math.abs(num(E.browY)) > .25) { const a = brow * RAD; [[.12, -1], [.58, 1]].forEach(([x, sign]) => { const dx = Math.cos(a * sign) * .17, dy = Math.sin(a * sign) * .17; hl([[x - dx, by - dy], [x + dx, by + dy]], ink, Math.max(1.2, lw * .5)); }); }
      const mw = num(E.mw, 1) * .26, mx = .34, my = .42, cv = num(E.curve) * .16, op = num(E.open);
      if (op > .12) { g.fillStyle = ink; g.beginPath(); g.ellipse(mx * r, (my + op * .08) * r, mw * r * .8, Math.max(.06, op * .26) * r, 0, 0, TAU); g.fill(); }
      else { g.strokeStyle = ink; g.lineWidth = Math.max(1.2, lw * .5); g.lineCap = 'round'; g.beginPath(); g.moveTo((mx - mw) * r, (my - cv * .5) * r); g.quadraticCurveTo(mx * r, (my + cv) * r, (mx + mw) * r, (my - cv * .5) * r); g.stroke(); }
      if (E.sweat) { g.fillStyle = '#7cc8ff'; g.beginPath(); g.ellipse(-.6 * r, -.3 * r, r * .1, r * .17, 0, 0, TAU); g.fill(); }
      if (E.tears) hl([[.12, .05], [.1, .4]], '#7cc8ff', Math.max(1.5, lw * .5));
      if (E.blush) { g.fillStyle = rgba('#ff6b6b', .4 * E.blush); g.beginPath(); g.ellipse(.42 * r, .16 * r, r * .2, r * .1, 0, 0, TAU); g.fill(); }
      if (['beard', 'longbeard'].includes(look.facial)) { g.strokeStyle = look.facialColor; g.lineWidth = lw * 1.3; g.lineCap = 'round'; g.beginPath(); g.arc(.2 * r, .1 * r, r * .96, 20 * RAD, 120 * RAD); g.stroke(); if (look.facial === 'longbeard') hl([[.3, 1.0], [.34, 1.6]], look.facialColor, lw * 1.6); }
      if (look.facial === 'mustache') hl([[.2, .3], [.62, .3]], look.facialColor, lw);
      if (has('glass')) { g.strokeStyle = ink; g.lineWidth = Math.max(1, lw * .4); for (const x of ex) { g.beginPath(); g.arc(x * r, ey * r, r * .2, 0, TAU); g.stroke(); } }
      const wc = look.headwearColor;
      if (wear === 'hat') { hl([[-1.25, -.72], [1.3, -.78]], wc, lw * 1.3); g.fillStyle = wc; g.fillRect(-.65 * r, -1.5 * r, 1.3 * r, .78 * r); }
      else if (wear === 'cap' || wear === 'beanie') { g.fillStyle = wc; g.beginPath(); g.arc(0, -.05 * r, r * 1.06, -190 * RAD, -8 * RAD); g.closePath(); g.fill(); if (wear === 'cap') hl([[.8, -.42], [1.55, -.34]], wc, lw * 1.2); }
      else if (wear === 'helmet') { g.fillStyle = wc; g.beginPath(); g.arc(0, 0, r * 1.1, -200 * RAD, -20 * RAD); g.closePath(); g.fill(); g.strokeStyle = ink; g.lineWidth = lw * .6; g.stroke(); }
      else if (wear === 'wizard') { hl([[-1.3, -.7], [1.35, -.76]], wc, lw * 1.3); g.fillStyle = wc; g.beginPath(); g.moveTo(-.7 * r, -.72 * r); g.lineTo(-.25 * r, -2.3 * r); g.lineTo(.72 * r, -.76 * r); g.closePath(); g.fill(); }
      else if (wear === 'crown') { g.fillStyle = accent; g.beginPath(); [[-.72, -.7], [-.8, -1.35], [-.4, -1.02], [-.05, -1.48], [.3, -1.04], [.7, -1.38], [.7, -.76]].forEach((p, i) => (i ? g.lineTo(p[0] * r, p[1] * r) : g.moveTo(p[0] * r, p[1] * r))); g.closePath(); g.fill(); }
      else if (wear === 'kerchief') { g.fillStyle = wc; g.beginPath(); g.arc(-.05 * r, -.02 * r, r * 1.08, -215 * RAD, -25 * RAD); g.closePath(); g.fill(); }
      else if (wear === 'headband') hl([[-.95, -.4], [.92, -.5]], accent, lw * 1.1);
    }
    g.restore();
    line([sh, J.elbowA, J.handA]);
    g.fillStyle = ink; for (const p of [J.handA, J.handB]) { g.beginPath(); g.arc(p[0], p[1], lw * .75, 0, TAU); g.fill(); }
  };

  /* ---------------- пиксель-арт ---------------- */
  const R = Math.round;
  function pline(g, a, b, w, color) {
    const n = Math.max(1, Math.ceil(Math.hypot(b[0] - a[0], b[1] - a[1]))), o = Math.floor(w / 2);
    g.fillStyle = color;
    for (let i = 0; i <= n; i++) g.fillRect(R(a[0] + (b[0] - a[0]) * i / n) - o, R(a[1] + (b[1] - a[1]) * i / n) - o, w, w);
  }
  function pdisc(g, cx, cy, rad, color) {
    g.fillStyle = color; cx = R(cx); cy = R(cy);
    for (let dy = -rad; dy <= rad; dy++) { const half = Math.floor(Math.sqrt(rad * rad - dy * dy + rad * .8)); g.fillRect(cx - half, cy + dy, half * 2 + 1, 1); }
  }
  function pquad(g, pts, color) {
    g.fillStyle = color;
    const ys = pts.map(p => p[1]), y0 = Math.floor(Math.min.apply(null, ys)), y1 = Math.ceil(Math.max.apply(null, ys));
    for (let y = y0; y <= y1; y++) {
      const xs = [];
      for (let i = 0; i < pts.length; i++) { const a = pts[i], b = pts[(i + 1) % pts.length]; if ((a[1] <= y && b[1] > y) || (b[1] <= y && a[1] > y)) xs.push(a[0] + (y - a[1]) / (b[1] - a[1]) * (b[0] - a[0])); }
      xs.sort((p, q) => p - q);
      for (let i = 0; i + 1 < xs.length; i += 2) g.fillRect(R(xs[i]), y, Math.max(1, R(xs[i + 1]) - R(xs[i]) + 1), 1);
    }
  }
  SE.renderers.pixel = function pixel(g, look, s) {
    const J = s.J, h = s.h, f = s.face, E = s.E, tinted = !!s.tint, ink = tinted ? s.tint : (state.pal && state.pal.ink) || '#1a1626';
    const C = c => (tinted ? s.tint : c), far = c => (tinted ? s.tint : shade(c, -.24));
    const aw = Math.max(2, R(s.d.arm * h * .95)), lw = Math.max(2, R(s.d.legw * h * .95)), hr = Math.max(3, R(s.d.head * h)), top = look.top.color, skin = look.skin;
    const legC = look.bottom.type === 'pants' ? look.bottom.color : skin, armC = look.sleeves === 'long' ? top : skin;
    const up = (() => { const dx = J.chest[0] - J.hip[0], dy = J.chest[1] - J.hip[1], n = Math.hypot(dx, dy) || 1; return [dx / n, dy / n]; })(), side = [-up[1] * f, up[0] * f];
    const at = (p, a, b) => [p[0] + up[0] * a + side[0] * b, p[1] + up[1] * a + side[1] * b];
    const shW = Math.max(2, s.d.shW * h * .95), hipW = shW * .82 * s.d.torso;
    const torso = [at(J.chest, 0, -shW), at(J.chest, 0, shW), at(J.hip, -h * .03, hipW), at(J.hip, -h * .03, -hipW)];
    const grow = (pts, k) => { const cx = pts.reduce((a, p) => a + p[0], 0) / pts.length, cy = pts.reduce((a, p) => a + p[1], 0) / pts.length; return pts.map(p => [p[0] + Math.sign(p[0] - cx) * k, p[1] + Math.sign(p[1] - cy) * k]); };
    const limb = (pts, w, color, outline) => { for (let i = 0; i + 1 < pts.length; i++) pline(g, pts[i], pts[i + 1], outline ? w + 2 : w, outline ? ink : color); };
    let len = num({tunic: .11, coat: .2, dress: .27, robe: .43, cloak: .4}[look.top.type], 0) * h, skirtC = shade(top, -.08);
    if (look.bottom.type === 'skirt' && len < .2 * h) { len = .2 * h; skirtC = look.bottom.color; }
    const skirt = len > 2 ? (() => { const km = [(J.kneeA[0] + J.kneeB[0]) / 2, (J.kneeA[1] + J.kneeB[1]) / 2], dx = km[0] - J.hip[0], dy = km[1] - J.hip[1], n = Math.hypot(dx, dy) || 1, e = [J.hip[0] + dx / n * len, J.hip[1] + dy / n * len], fl = hipW * (1.15 + len / h * 1.6); return [at(J.hip, 0, -hipW), at(J.hip, 0, hipW), [e[0] + side[0] * fl, e[1] + side[1] * fl], [e[0] - side[0] * fl, e[1] - side[1] * fl]]; })() : null;
    const has = n => look.accessories.some(a => a.includes(n));
    if ((has('cape') || look.top.type === 'cloak') && !tinted) pquad(g, [at(J.chest, 0, -shW), at(J.chest, 0, shW * .3), at(J.chest, -h * .42, shW * .2), at(J.chest, -h * .42, -shW * 2.2)], look.top.type === 'cloak' ? shade(top, -.2) : look.accent);
    /* проход 0 — контур, проход 1 — заливка: чёткая обводка в 1 пиксель без сглаживания */
    for (let pass = tinted ? 1 : 0; pass < 2; pass++) {
      const o = !pass;
      limb([J.shB, J.elbowB, J.handB], aw, far(armC), o); limb([J.hipB, J.kneeB, J.ankleB], lw, far(legC), o); limb([J.ankleB, J.toeB], Math.max(2, lw - 1), far(look.shoes), o);
      limb([J.hipA, J.kneeA, J.ankleA], lw, C(legC), o); limb([J.ankleA, J.toeA], Math.max(2, lw - 1), C(look.shoes), o);
      if (skirt) pquad(g, o ? grow(skirt, 1) : skirt, o ? ink : C(skirtC));
      pquad(g, o ? grow(torso, 1) : torso, o ? ink : C(top));
      pline(g, at(J.chest, 0, 0), J.neck, Math.max(2, R(hr * .5)) + (o ? 2 : 0), o ? ink : C(shade(skin, -.12)));
      pdisc(g, J.head[0], J.head[1], hr + (o ? 1 : 0), o ? ink : C(skin));
    }
    if (!tinted) {
      pquad(g, [at(J.chest, 0, -shW), at(J.chest, 0, -shW * .45), at(J.hip, -h * .03, -hipW * .4), at(J.hip, -h * .03, -hipW)], shade(top, -.2));
      if (['tunic', 'robe', 'coat', 'rags'].includes(look.top.type) || has('belt')) pline(g, at(J.hip, h * .03, -hipW), at(J.hip, h * .03, hipW), 1, has('belt') ? look.accent : shade(top, -.45));
      if (look.accessories.some(a => /medal|amulet|necklace|pendant/.test(a))) { const m = at(J.chest, -h * .08, shW * .3); g.fillStyle = look.accent; g.fillRect(R(m[0]) - 1, R(m[1]) - 1, 2, 2); }
      if (look.top.type === 'armor') pquad(g, [at(J.chest, -h * .03, -shW * .3), at(J.chest, -h * .03, shW * .7), at(J.hip, h * .08, hipW * .6), at(J.hip, h * .08, -hipW * .2)], shade(top, .3));
      /* голова: волосы, лицо, головной убор — на целочисленной сетке */
      const cx = R(J.head[0]), cy = R(J.head[1]), style = look.hair.style, wear = look.headwear, hc = look.hair.color;
      const rowHair = (y0, y1, x0, x1, color) => { g.fillStyle = color; for (let y = y0; y <= y1; y++) { const half = Math.floor(Math.sqrt(Math.max(0, (hr + 1) * (hr + 1) - (y - cy) * (y - cy)))); const a = Math.max(cx - half, Math.min(x0, x1)), b = Math.min(cx + half, Math.max(x0, x1)); if (b >= a) g.fillRect(a, y, b - a + 1, 1); } };
      if (!s.rotated) {
        const covered = ['hood', 'helmet', 'kerchief', 'beanie'].includes(wear);
        if (style !== 'bald' && !covered) {
          rowHair(cy - hr - 1, cy - R(hr * .38), cx - hr - 1, cx + hr + 1, hc);                      // макушка и чёлка
          rowHair(cy - R(hr * .38), cy + R(hr * (['long', 'bob', 'braid', 'ponytail'].includes(style) ? .9 : .35)), cx - f * (hr + 1), cx - f * R(hr * .45), hc);   // затылок
          if (['long', 'braid', 'ponytail'].includes(style)) pline(g, [cx - f * hr, cy + R(hr * .3)], [cx - f * (hr + (style === 'ponytail' ? 2 : 0)), cy + R(hr * (style === 'long' ? 2.1 : 2.6))], style === 'long' ? Math.max(2, R(hr * .7)) : 2, shade(hc, -.15));
          if (style === 'bun') pdisc(g, cx - f * R(hr * .6), cy - hr - 1, Math.max(1, R(hr * .35)), hc);
          if (style === 'spiky' || style === 'messy') for (let i = -1; i <= 1; i++) g.fillRect(cx + i * R(hr * .55), cy - hr - (style === 'spiky' ? 3 : 2), Math.max(1, R(hr * .28)), 2);
          if (style === 'afro' || style === 'curly') pdisc(g, cx - f, cy - R(hr * .5), hr + (style === 'afro' ? 2 : 1), hc), pdisc(g, cx + f * R(hr * .25), cy + R(hr * .2), R(hr * .8), skin);
          g.fillStyle = shade(hc, .35); g.fillRect(cx - f * R(hr * .2), cy - hr + 1, Math.max(1, R(hr * .5)), 1);
        }
        const ey = cy - (hr > 5 ? 1 : 0), e1 = cx + f * R(hr * .1), e2 = cx + f * R(hr * .62), big = hr >= 7 ? 2 : 1, open = E.eye;
        [[e1, false], [e2, true]].forEach(([x, isFar]) => {
          if (open < .15 || (E.wink && !isFar)) { g.fillStyle = ink; g.fillRect(x - (big > 1 ? 1 : 0), ey + 1, big + 1, 1); return; }
          const eh = open > 1.15 ? big + 1 : big;
          if (open > 1.15 || hr >= 9) { g.fillStyle = '#ffffff'; g.fillRect(x - (f > 0 ? 1 : 0), ey - (eh - big), big + 1, eh + 1); }
          g.fillStyle = look.eyes; g.fillRect(x + (s.look2[0] > .4 ? (f > 0 ? 1 : -1) : 0), ey + (s.look2[1] > .5 ? 1 : 0), big, eh);
        });
        const brow = num(E.brow);
        if (Math.abs(brow) > 10 && hr >= 6) { g.fillStyle = shade(hc, -.4); const dy = brow > 0 ? -1 : 0; g.fillRect(e1 - 1, ey - 2 + (brow > 0 ? 0 : -1), big + 1, 1); g.fillRect(e1 + f * 1, ey - 2 + dy + (brow > 0 ? 0 : 0), 1, 1); g.fillRect(e2, ey - 2 + (brow > 0 ? -1 : 0), big, 1); }
        const my = cy + R(hr * .55), mx = cx + f * R(hr * .35), mw = Math.max(2, R(hr * .45));
        g.fillStyle = '#5a1f2a';
        if (num(E.open) > .3) g.fillRect(mx - (f > 0 ? 0 : mw - 1), my - 1, Math.max(2, mw - 1), 2 + (E.open > .7 ? 1 : 0));
        else { g.fillRect(mx - (f > 0 ? 0 : mw - 1), my, mw, 1); if (E.curve > .5) { g.fillRect(mx - (f > 0 ? 1 : mw), my - 1, 1, 1); g.fillRect(mx + (f > 0 ? mw : -1) - (f > 0 ? 0 : 0), my - 1, 1, 1); } else if (E.curve < -.4) { g.fillRect(mx - (f > 0 ? 1 : mw), my + 1, 1, 1); g.fillRect(mx + (f > 0 ? mw : -1), my + 1, 1, 1); } }
        if (E.blush && hr >= 6) { g.fillStyle = rgba('#ff6b6b', .5); g.fillRect(e1 - 1, ey + big + 1, 2, 1); }
        if (E.sweat) { g.fillStyle = '#7cc8ff'; g.fillRect(cx - f * R(hr * .7), cy - R(hr * .5), 1, 2); }
        if (E.tears) { g.fillStyle = '#7cc8ff'; g.fillRect(e1, ey + big, 1, 3); }
        if (['beard', 'longbeard'].includes(look.facial)) { rowHair(cy + R(hr * .45), cy + hr + (look.facial === 'longbeard' ? R(hr * .9) : 1), cx - f * R(hr * .2), cx + f * (hr + 1), look.facialColor); g.fillStyle = '#5a1f2a'; g.fillRect(mx - (f > 0 ? 0 : mw - 1), my, mw, 1); }
        const wc = look.headwearColor;
        if (wear === 'hat') { g.fillStyle = wc; g.fillRect(cx - hr - 3, cy - R(hr * .7), hr * 2 + 7, 2); g.fillRect(cx - R(hr * .7), cy - R(hr * 1.6), R(hr * 1.4) + 1, R(hr * .9)); }
        else if (wear === 'cap' || wear === 'beanie') { rowHair(cy - hr - 1, cy - R(hr * .45), cx - hr - 1, cx + hr + 1, wc); if (wear === 'cap') { g.fillStyle = shade(wc, -.25); g.fillRect(cx + (f > 0 ? R(hr * .6) : -R(hr * 1.6)), cy - R(hr * .5), hr, 1); } }
        else if (wear === 'helmet' || wear === 'kerchief' || wear === 'hood') { rowHair(cy - hr - 1, cy - R(hr * .3), cx - hr - 1, cx + hr + 1, wc); rowHair(cy - R(hr * .3), cy + R(hr * .7), cx - f * (hr + 1), cx - f * R(hr * .35), wc); g.fillStyle = shade(wc, .3); g.fillRect(cx - f * 1, cy - hr, 2, 1); }
        else if (wear === 'wizard') { g.fillStyle = wc; g.fillRect(cx - hr - 3, cy - R(hr * .7), hr * 2 + 7, 2); pquad(g, [[cx - R(hr * .75), cy - R(hr * .7)], [cx - f * 1, cy - R(hr * 2.6)], [cx + R(hr * .75), cy - R(hr * .7)]], wc); }
        else if (wear === 'crown') { g.fillStyle = look.accent; g.fillRect(cx - R(hr * .7), cy - hr - 1, R(hr * 1.4) + 1, 2); for (let i = -1; i <= 1; i++) g.fillRect(cx + i * R(hr * .6), cy - hr - 3, 1, 2); }
        else if (wear === 'headband') { g.fillStyle = look.accent; g.fillRect(cx - hr, cy - R(hr * .55), hr * 2 + 1, 1); }
        if (has('glass')) { g.fillStyle = '#20202a'; g.fillRect(Math.min(e1, e2) - 1, ey - 1, Math.abs(e2 - e1) + big + 2, 1); }
      } else { rowHair(cy - hr - 1, cy + hr + 1, cx - f * (hr + 1), cx - f * R(hr * .2), hc); }
    }
    for (let pass = tinted ? 1 : 0; pass < 2; pass++) limb([J.shA, J.elbowA, J.handA], aw, C(armC), !pass);
    if (!tinted) { g.fillStyle = has('glove') ? look.accent : skin; for (const p of [J.handA]) g.fillRect(R(p[0]) - Math.floor(aw / 2), R(p[1]) - Math.floor(aw / 2), aw, aw); g.fillStyle = far(has('glove') ? look.accent : skin); g.fillRect(R(J.handB[0]) - Math.floor(aw / 2), R(J.handB[1]) - Math.floor(aw / 2), aw, aw); }
  };
  Object.assign(SE, {pline, pdisc, pquad});
})();
