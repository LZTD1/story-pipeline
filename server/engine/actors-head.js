/* Story Engine · actors-head — голова, лицо, причёски и головные уборы (вектор, аниме и моушн-дизайн).
   Рисуется в локальных координатах головы: +x — куда смотрит персонаж, единица = радиус головы.
   opt.flat — моушн-дизайн: формы без контура, круглые глаза с бликом и румянец; opt.ink в этом режиме — цвет черт лица. */
(() => {
  'use strict';
  const {lib, state, num} = SE, {clamp, shade, mix, rgba} = lib, RAD = Math.PI / 180, TAU = Math.PI * 2;

  SE.drawHead = function drawHead(g, look, s, opt) {
    const {anime, ink, ol, C} = opt, flat = !!opt.flat, r = s.d.head * s.h, E = s.E, tinted = !!s.tint, t = s.time;
    const hair = C(look.hair.color), hairDark = C(shade(look.hair.color, -.22)), skin = C(look.skin), sway = Math.sin(t * 1.8 + look.seed) * .06;
    const P = (x, y) => [x * r, y * r];
    const fillStroke = (fill, w) => { if (fill) { g.fillStyle = fill; g.fill(); } if (ink && w !== 0 && !flat) { g.strokeStyle = ink; g.lineWidth = w || ol; g.lineJoin = 'round'; g.lineCap = 'round'; g.stroke(); } };
    const blob = (pts, fill, w) => { lib.blob(g, pts.map(p => P(p[0], p[1])), null, null); fillStroke(fill, w); };
    const poly = (pts, fill, w) => { g.beginPath(); pts.forEach((p, i) => (i ? g.lineTo(p[0] * r, p[1] * r) : g.moveTo(p[0] * r, p[1] * r))); g.closePath(); fillStroke(fill, w); };
    const stroke = (pts, color, w, curveIt) => {
      g.strokeStyle = color; g.lineWidth = w; g.lineCap = 'round'; g.lineJoin = 'round'; g.beginPath(); g.moveTo(pts[0][0] * r, pts[0][1] * r);
      if (curveIt && pts.length === 3) g.quadraticCurveTo(pts[1][0] * r, pts[1][1] * r, pts[2][0] * r, pts[2][1] * r);
      else for (let i = 1; i < pts.length; i++) g.lineTo(pts[i][0] * r, pts[i][1] * r);
      g.stroke();
    };
    const disc = (x, y, rad, fill, w) => { g.beginPath(); g.arc(x * r, y * r, Math.max(0, rad * r), 0, TAU); fillStroke(fill, w); };
    const oval = (x, y, rx, ry, fill, w, rot) => { g.beginPath(); g.ellipse(x * r, y * r, Math.max(0, rx * r), Math.max(0, ry * r), rot || 0, 0, TAU); fillStroke(fill, w); };
    const style = look.hair.style, wear = look.headwear, wearColor = C(look.headwearColor);

    g.save();
    g.translate(s.J.head[0], s.J.head[1]); g.scale(s.face, 1); g.rotate(s.headAngle);

    /* --- позади головы: длинные волосы, капюшон --- */
    if (wear === 'hood') blob([[-1.25, -.5], [-.7, -1.4], [.5, -1.35], [1.05, -.6], [.9, .7], [.1, 1.25], [-.9, 1.1], [-1.3, .3]], C(shade(look.headwearColor, -.12)));
    if (wear === 'none' || wear === 'headband' || wear === 'crown') {
      if (style === 'long') blob([[-1.0, -.5], [-1.22, .5], [-1.08 + sway, 1.75], [-.5 + sway, 2.05], [-.02, 1.3], [-.3, .2]], hairDark);
      else if (style === 'bob') blob([[-1.02, -.4], [-1.2, .5], [-.95, 1.2], [-.3, 1.2], [-.1, .4]], hairDark);
      else if (style === 'afro') disc(-.12, -.32, 1.5, hair);
      else if (style === 'curly') for (let i = 0; i < 7; i++) disc(-1.0 + .16 * Math.sin(i * 2), -.75 + i * .27, .36, hairDark);
      else if (style === 'ponytail') { SE.limb(g, [P(-.85, -.2), P(-1.4, .15), P(-1.35 + sway * 2, 1.15)], r * .36, hairDark, flat ? null : ink, ol); }
      else if (style === 'braid') for (let i = 0; i < 6; i++) oval(-.92 + sway * i * .4, .2 + i * .36, .2, .23, hairDark);
    } else if (['long', 'bob', 'braid', 'ponytail'].includes(style)) blob([[-1.0, -.2], [-1.15, .6], [-.9 + sway, 1.5], [-.3, 1.4], [-.2, .3]], hairDark);

    /* --- ухо и голова --- */
    disc(-.38, .1, .19, skin, ol * .8);
    if (anime) blob([[-.98, -.22], [-.68, -1.0], [.2, -1.14], [.9, -.62], [1.0, .12], [.7, .82], [.24, 1.18], [-.4, .96], [-.9, .4]], skin);
    else blob([[-1.0, -.16], [-.7, -.98], [.12, -1.13], [.86, -.7], [1.02, .06], [.8, .78], [.26, 1.12], [-.45, .96], [-.93, .44]], skin);

    if (!tinted) face();
    hairFront();
    headwear();
    if (!tinted && look.accessories.some(a => a.includes('glass'))) {
      for (const [x, rr] of [[.1, .27], [.6, .21]]) { g.beginPath(); g.arc(x * r, -.05 * r, rr * r, 0, TAU); g.strokeStyle = '#20202a'; g.lineWidth = Math.max(1, ol * .8); g.stroke(); g.fillStyle = 'rgba(255,255,255,.12)'; g.fill(); }
      stroke([[.36, -.06], [.4, -.06]], '#20202a', Math.max(1, ol * .8)); stroke([[-.17, -.08], [-.42, -.02]], '#20202a', Math.max(1, ol * .8));
    }
    g.restore();

    function eye(cx, cy, rx, ry, near) {
      const open = E.wink && near ? 0 : E.eye, lw = Math.max(1, ol * (anime ? 1.3 : .9));
      if (open < .15) {
        if (E.squint) { const dir = near ? 1 : -1; stroke([[cx - rx * dir, cy - ry * .5], [cx + rx * .4 * dir, cy], [cx - rx * dir, cy + ry * .5]], ink, lw); return; }
        const up = E.arc || E.wink || E.curve > .6;
        stroke([[cx - rx, cy + (up ? ry * .15 : 0)], [cx, cy + (up ? -ry * .75 : ry * .5)], [cx + rx, cy + (up ? ry * .15 : 0)]], ink, lw, true);
        return;
      }
      const h2 = ry * Math.min(open, 1.45), px = cx + s.look2[0] * rx * .34, py = cy + s.look2[1] * h2 * .3;
      g.save(); g.beginPath(); g.ellipse(cx * r, cy * r, rx * r, h2 * r, 0, 0, TAU); g.fillStyle = '#ffffff'; g.fill(); g.clip();
      if (flat) {
        const iris = look.eyes === '#2b2330' ? mix(look.hair.color, '#7a4a2a', .65) : look.eyes, ir = Math.min(rx, h2) * .78;
        disc(px, py, ir, iris, 0); disc(px, py, ir * .56 * E.pupil, '#1d1420', 0); disc(px - ir * .42, py - ir * .44, ir * .3, '#ffffff', 0);
      } else if (anime) {
        const iris = look.eyes === '#2b2330' ? mix(look.hair.color, '#3d6fd6', .55) : look.eyes;
        oval(px, py + h2 * .06, rx * .8, h2 * .9, iris, 0); oval(px, py + h2 * .12, rx * .42 * E.pupil, h2 * .5 * E.pupil, shade(iris, -.7), 0);
        g.fillStyle = rgba(shade(iris, -.6), .55); g.fillRect((cx - rx) * r, (cy - h2) * r, rx * 2 * r, h2 * .5 * r);
        disc(px - rx * .3, py - h2 * .38, rx * .27, '#ffffff', 0); disc(px + rx * .3, py + h2 * .35, rx * .13, '#ffffff', 0);
      } else {
        disc(px, py, Math.min(rx, h2) * .66 * E.pupil, look.eyes, 0); disc(px - rx * .22, py - h2 * .26, Math.min(rx, h2) * .15, '#ffffff', 0);
      }
      if (E.lid) { g.fillStyle = shade(look.skin, -.1); g.fillRect((cx - rx) * r, (cy - h2) * r, rx * 2 * r, h2 * 2 * E.lid * .9 * r); }
      g.restore();
      if (flat) { stroke([[cx - rx * 1.04, cy - h2 * .4], [cx, cy - h2 * 1.42], [cx + rx * 1.04, cy - h2 * .4]], ink, Math.max(1, r * .05), true); }
      else if (anime) { stroke([[cx - rx * 1.08, cy - h2 * .45], [cx - rx * .1, cy - h2 * 1.3], [cx + rx * 1.1, cy - h2 * .5]], ink, Math.max(1.2, r * .075), true); }
      else { g.beginPath(); g.ellipse(cx * r, cy * r, rx * r, h2 * r, 0, 0, TAU); g.strokeStyle = ink; g.lineWidth = Math.max(1, ol * .7); g.stroke(); }
      if (E.lid) stroke([[cx - rx, cy - h2 + h2 * 2 * E.lid * .9], [cx + rx, cy - h2 + h2 * 2 * E.lid * .9]], ink, lw);
    }
    function face() {
      const blush = flat ? .62 + .38 * num(E.blush) : num(E.blush);
      if (flat) { g.fillStyle = rgba(mix(look.skin, '#ff5a5a', .55), .5 * blush); for (const [x, y, rad] of [[.02, .36, .2], [.7, .34, .15]]) { g.beginPath(); g.arc(x * r, y * r, rad * r, 0, TAU); g.fill(); } }
      else if (blush) { g.fillStyle = rgba('#ff6b6b', .3 * blush); g.beginPath(); g.ellipse(.12 * r, .34 * r, .2 * r, .11 * r, 0, 0, TAU); g.fill(); g.beginPath(); g.ellipse(.66 * r, .32 * r, .13 * r, .1 * r, 0, 0, TAU); g.fill(); }
      if (anime) { g.fillStyle = rgba(shade(look.skin, -.45), .22); g.beginPath(); g.ellipse(.15 * r, -.62 * r, .8 * r, .26 * r, 0, 0, TAU); g.fill(); }
      const ey = anime ? .02 : flat ? -.03 : -.06;
      eye(.6, ey, anime ? .15 : flat ? .185 : .135, anime ? .27 : flat ? .25 : .225, false);
      eye(.1, ey, anime ? .21 : flat ? .235 : .185, anime ? .29 : flat ? .28 : .245, true);
      /* брови: внутренний конец у переносицы поднимается (грусть) или опускается (злость) */
      const browColor = shade(look.hair.color === '#3a2f3c' ? '#2a2230' : look.hair.color, -.35), by = (anime ? -.42 : -.44) - num(E.browY) * .13, bw = Math.max(1.4, r * (anime ? .055 : flat ? .07 : .095));
      const a = num(E.brow) * RAD;
      for (const [cx, half, sign, extra] of [[.1, .22, -1, E.asym ? -.1 : 0], [.6, .16, 1, 0]]) {
        const dx = Math.cos(a * sign) * half, dy = Math.sin(a * sign) * half;
        stroke([[cx - dx, by + extra - dy], [cx + dx, by + extra + dy]], browColor, bw);
      }
      if (flat) stroke([[.4, .17], [.45, .25]], shade(look.skin, -.24), Math.max(1, r * .06));
      else if (anime) stroke([[.41, .2], [.44, .27]], shade(look.skin, -.4), Math.max(1, ol * .8));
      else stroke([[.37, .0], [.48, .2], [.37, .25]], ink, Math.max(1, ol * .8));
      /* рот */
      const mw = num(E.mw, 1) * (anime ? .2 : flat ? .24 : .3), mx = anime ? .3 : .32, my = anime ? .56 : .54, cv = num(E.curve) * .14, op = num(E.open), tilt = E.asym ? -.07 : 0;
      if (op > .1) {
        g.beginPath(); g.moveTo((mx - mw) * r, (my - cv * .3) * r); g.quadraticCurveTo(mx * r, (my + cv * .5 - op * .04) * r, (mx + mw) * r, (my - cv * .3 + tilt) * r);
        g.quadraticCurveTo(mx * r, (my + op * .5 + cv) * r, (mx - mw) * r, (my - cv * .3) * r); g.closePath();
        g.fillStyle = '#4a1a26'; g.fill();
        if (op > .42) { g.save(); g.clip(); g.fillStyle = '#e0707a'; g.beginPath(); g.ellipse(mx * r, (my + op * .36 + cv * .6) * r, mw * .7 * r, op * .16 * r, 0, 0, TAU); g.fill(); g.restore(); }
        if (!flat) { g.strokeStyle = ink; g.lineWidth = Math.max(1, ol * .85); g.lineJoin = 'round'; g.stroke(); }
      } else stroke([[mx - mw, my - cv * .45], [mx, my + cv], [mx + mw, my - cv * .45 + tilt]], ink, Math.max(1, ol * (anime ? .9 : 1.05)), true);
      if (E.sweat) { g.fillStyle = rgba('#9fd8ff', .9 * E.sweat); g.beginPath(); g.moveTo(-.5 * r, -.62 * r); g.quadraticCurveTo(-.72 * r, -.2 * r, -.5 * r, -.16 * r); g.quadraticCurveTo(-.3 * r, -.2 * r, -.5 * r, -.62 * r); g.fill(); }
      if (E.tears) for (const x of [.1, .6]) stroke([[x, .16], [x - .02, .42 + .1 * Math.sin(t * 5 + x * 9)]], rgba('#9fd8ff', .9), Math.max(1.5, r * .07));
      if (anime && num(E.brow) < -16) { for (const [dx, dy] of [[0, 0], [.14, .14]]) stroke([[-.62 + dx, -.86 + dy], [-.5 + dx, -.74 + dy]], '#e23b3b', Math.max(1.5, r * .05)); stroke([[-.48, -.86], [-.6, -.74]], '#e23b3b', Math.max(1.5, r * .05)); }
      /* борода и усы */
      const fc = look.facialColor;
      if (look.facial === 'beard' || look.facial === 'longbeard') {
        const down = look.facial === 'longbeard' ? 2.0 : 1.36;
        blob([[-.34, .46], [.08, .7], [.52, .62], [.92, .34], [.8, .95], [.42, down], [-.1, down - .24], [-.42, .9]], fc);
        stroke([[mx - mw * .8, my + .02], [mx, my + Math.max(.03, cv * .6) + op * .2], [mx + mw * .8, my + .02]], shade(fc, -.5), Math.max(1, ol * .9), true);
      } else if (look.facial === 'stubble') { g.fillStyle = rgba(fc, .22); g.beginPath(); g.ellipse(.3 * r, .62 * r, .58 * r, .36 * r, 0, 0, TAU); g.fill(); }
      if (look.facial === 'mustache' || look.facial === 'longbeard') blob([[.1, .38], [.36, .3], [.7, .36], [.74, .5], [.4, .44], [.08, .52]], fc, ol * .7);
      if (look.accessories.some(x => x.includes('eyepatch'))) { oval(.1, -.05, .22, .2, '#1b1b22', 0); stroke([[-.7, -.5], [.75, -.2]], '#1b1b22', Math.max(1.5, r * .05)); }
      if (look.accessories.some(x => x.includes('mask'))) blob([[-.2, .22], [.4, .12], [.95, .22], [.82, .86], [.3, 1.1], [-.25, .88]], look.accent, ol * .8);
    }
    function hairFront() {
      if (style === 'bald' || ['hood', 'helmet', 'kerchief', 'beanie'].includes(wear)) return;
      const hat = ['hat', 'cap', 'wizard'].includes(wear);
      if (style === 'curly' || style === 'afro') {
        const n = style === 'afro' ? 9 : 8, rad = style === 'afro' ? .42 : .3, dist = style === 'afro' ? 1.12 : .98;
        for (let i = 0; i < n; i++) { const ang = (-20 - i * 23) * RAD; disc(Math.cos(ang) * dist * .95, Math.sin(ang) * dist - .03, rad, hair, ol * .8); }
        disc(-.1, -.72, style === 'afro' ? .7 : .5, hair, 0);
        return;
      }
      /* контур: от лба через макушку к затылку, затем линия роста волос обратно */
      const spike = hat ? 0 : style === 'spiky' ? (flat ? .3 : .46) : style === 'messy' ? (flat ? .14 : .2) : anime ? .1 : 0, pts = [], n = 13, a0 = -26, a1 = -219;
      for (let i = 0; i <= n; i++) {
        const ang = (a0 + (a1 - a0) * i / n) * RAD, k = 1.05 + (spike && i % 2 && i < n - 1 ? spike : 0);
        pts.push([Math.cos(ang + (i % 2 ? .12 : 0)) * .97 * k, Math.sin(ang) * 1.07 * k - .02]);
      }
      const line = style === 'parted' ? [[-.5, .28], [-.38, -.24], [.02, -.34], [.36, -.62], [.7, -.3]] : anime
        ? [[-.52, .3], [-.36, -.2], [-.16, -.05], [0, -.42], [.2, -.02], [.4, -.46], [.6, -.12], [.78, -.5]]
        : [[-.5, .28], [-.38, -.22], [.1, -.54], [.62, -.52]];
      poly(pts.concat(line), hair);
      if (!tinted) {
        g.save(); g.beginPath(); pts.concat(line).forEach((p, i) => (i ? g.lineTo(p[0] * r, p[1] * r) : g.moveTo(p[0] * r, p[1] * r))); g.closePath(); g.clip();
        g.strokeStyle = rgba(shade(look.hair.color, .5), anime ? .75 : .4); g.lineWidth = r * (anime ? .13 : .1); g.lineCap = 'round';
        g.beginPath(); g.arc(-.05 * r, -.02 * r, .8 * r, -150 * RAD, -62 * RAD); g.stroke(); g.restore();
      }
      if (style === 'bun') disc(-.72, -.82, .4, hair);
    }
    function headwear() {
      if (wear === 'none') return;
      const dark = C(shade(look.headwearColor, -.3));
      if (wear === 'hat') { oval(.02, -.62, 1.42, .24, wearColor, ol, -.06); poly([[-.72, -.66], [-.62, -1.42], [.62, -1.46], [.76, -.7]], wearColor); stroke([[-.7, -.78], [.75, -.82]], dark, Math.max(1.5, r * .1)); }
      else if (wear === 'cap') { blob([[-1.04, -.4], [-.8, -1.14], [.1, -1.3], [.9, -.9], [1.0, -.42], [0, -.52]], wearColor); poly([[.72, -.56], [1.62, -.42], [1.58, -.3], [.8, -.38]], dark); }
      else if (wear === 'beanie') { blob([[-1.06, -.34], [-.86, -1.2], [.1, -1.4], [.92, -1.0], [1.02, -.36], [0, -.46]], wearColor); poly([[-1.06, -.5], [1.02, -.5], [1.0, -.24], [-1.04, -.24]], dark); disc(.05, -1.34, .2, C(look.accent)); }
      else if (wear === 'wizard') { oval(.02, -.6, 1.5, .26, wearColor, ol, -.05); poly([[-.74, -.64], [-.32, -2.1], [-.9 + sway * 3, -2.5], [.1, -2.2], [.78, -.7]], wearColor); stroke([[-.7, -.8], [.76, -.84]], C(look.accent), Math.max(1.5, r * .1)); }
      else if (wear === 'helmet') { blob([[-1.12, .3], [-1.06, -.9], [0, -1.38], [1.0, -.98], [1.1, -.5], [.4, -.56], [-.2, -.44], [-.34, .3], [-.6, .62]], wearColor); stroke([[-.02, -1.24], [-.02, -.4]], dark, Math.max(1.5, r * .09)); stroke([[-.2, -.5], [1.02, -.56]], dark, Math.max(1.5, r * .07)); }
      else if (wear === 'crown') { poly([[-.74, -.72], [-.84, -1.36], [-.44, -1.04], [-.08, -1.5], [.3, -1.06], [.72, -1.4], [.72, -.78]], C(look.accent)); disc(-.08, -1.0, .1, '#e23b5a', 0); }
      else if (wear === 'kerchief') { blob([[-1.08, .2], [-1.0, -.9], [0, -1.3], [.94, -.92], [1.04, -.34], [.5, -.56], [-.1, -.5], [-.46, .56]], wearColor); stroke([[-.44, .5], [.1, 1.02], [.34, .92]], dark, Math.max(1.5, r * .09)); disc(.14, 1.04, .12, wearColor); }
      else if (wear === 'headband') stroke([[-.94, -.42], [.0, -.66], [.92, -.5]], C(look.accent), Math.max(2, r * .14), true);
      else if (wear === 'hood') { g.beginPath(); g.ellipse(.06 * r, -.04 * r, 1.12 * r, 1.22 * r, 0, -8 * RAD, 150 * RAD, true); g.strokeStyle = wearColor; g.lineWidth = r * .34; g.lineCap = 'round'; g.stroke(); if (ink && !flat) { g.beginPath(); g.ellipse(.06 * r, -.04 * r, 1.3 * r, 1.4 * r, 0, -8 * RAD, 150 * RAD, true); g.strokeStyle = ink; g.lineWidth = ol; g.stroke(); } }
    }
  };
})();
