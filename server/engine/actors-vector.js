/* Story Engine · actors-vector — отрисовка персонажа в стилях «вектор» и «аниме» (тело и одежда).
   Голова и лицо — в actors-head.js. Порядок слоёв: дальняя рука и нога → ближняя нога → подол → корпус → голова → ближняя рука. */
(() => {
  'use strict';
  const {lib, state, num} = SE, {clamp, shade, mix} = lib;
  const SKIRT = {tunic: .11, coat: .2, jacket: .035, dress: .27, robe: .43, cloak: .4, armor: .05, vest: 0, hoodie: .03, suit: .045, rags: .1, shirt: .02, tshirt: .02, sweater: .025, uniform: .03};

  function roundPoly(g, pts, radius) {
    const n = pts.length;
    g.beginPath();
    for (let i = 0; i < n; i++) {
      const p0 = pts[(i + n - 1) % n], p1 = pts[i], p2 = pts[(i + 1) % n];
      const r = Math.min(radius, Math.hypot(p1[0] - p0[0], p1[1] - p0[1]) / 2, Math.hypot(p2[0] - p1[0], p2[1] - p1[1]) / 2);
      if (!i) g.moveTo((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2);
      g.arcTo(p1[0], p1[1], p2[0], p2[1], Math.max(0, r));
    }
    g.closePath();
  }
  function shape(g, pts, radius, fill, ink, ol) {
    roundPoly(g, pts, radius);
    if (fill) { g.fillStyle = fill; g.fill(); }
    if (ink && ol > 0) { g.strokeStyle = ink; g.lineWidth = ol; g.lineJoin = 'round'; g.stroke(); }
  }
  /* Конечность: сначала контур потолще, затем заливка — суставы получаются круглыми и без швов. */
  function limb(g, pts, width, fill, ink, ol) {
    const draw = (color, w) => { g.strokeStyle = color; g.lineWidth = w; g.lineCap = 'round'; g.lineJoin = 'round'; g.beginPath(); g.moveTo(pts[0][0], pts[0][1]); for (let i = 1; i < pts.length; i++) g.lineTo(pts[i][0], pts[i][1]); g.stroke(); };
    if (ink && ol > 0) draw(ink, width + ol * 2);
    draw(fill, width);
  }
  const along = (a, b, k) => [a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k];
  const add = (p, v, k) => [p[0] + v[0] * k, p[1] + v[1] * k];

  function body(g, look, s, anime) {
    const J = s.J, h = s.h, d = s.d, face = s.face, tinted = !!s.tint;
    const ink = tinted ? null : (anime ? mix(state.pal && state.pal.ink || '#1f2236', look.hair.color, .25) : (state.pal && state.pal.ink) || '#1f2236');
    const ol = tinted ? 0 : clamp(h * (anime ? .0075 : .0105), anime ? 1.2 : 1.6, anime ? 3.4 : 5);
    const C = color => (tinted ? s.tint : color), far = color => (tinted ? s.tint : shade(color, -.2));
    const slim = anime ? .84 : 1, armW = d.arm * h * slim, legW = d.legw * h * slim;
    const top = look.top.color, skin = look.skin, acc = look.accessories;
    const has = name => acc.some(a => a.includes(name));
    const legColor = look.bottom.type === 'pants' ? look.bottom.color : skin, robe = ['robe', 'dress', 'cloak'].includes(look.top.type);
    const up = (() => { const dx = J.chest[0] - J.hip[0], dy = J.chest[1] - J.hip[1], n = Math.hypot(dx, dy) || 1; return [dx / n, dy / n]; })();
    const side = [-up[1] * face, up[0] * face];           // вперёд по ходу персонажа, перпендикулярно корпусу
    const shW = d.shW * h * (anime ? .9 : 1), hipW = d.shW * h * .82 * d.torso * (look.female ? .96 : .9), waistW = shW * (look.female ? .7 : .86) * d.torso;

    /* 1. То, что позади корпуса: плащ, рюкзак. */
    if ((has('cape') || look.top.type === 'cloak') && !s.rotated) {
      const sway = Math.sin(s.time * 1.6 + look.seed) * h * .012, len = h * .46, capeColor = look.top.type === 'cloak' ? shade(top, -.12) : look.accent;
      shape(g, [add(J.chest, side, -shW * .9), add(J.chest, side, shW * .4), add(add(J.chest, up, -len), side, shW * .3 + sway), add(add(J.chest, up, -len), side, -shW * 1.9 + sway * 2)], h * .03, C(capeColor), ink, ol);
    }
    if (has('bag') || has('backpack')) {
      const c = add(add(J.hip, up, (d.sh - d.hip) * h * .55), side, -shW * 1.15);
      shape(g, [add(add(c, up, h * .09), side, -h * .045), add(add(c, up, h * .09), side, h * .05), add(add(c, up, -h * .08), side, h * .05), add(add(c, up, -h * .08), side, -h * .045)], h * .025, C(shade(look.accent, -.25)), ink, ol);
    }
    /* 2. Дальняя рука и дальняя нога (темнее — глубина). */
    const sleeve = (sh, elbow, hand, shadeIt) => {
      const tone = c => (shadeIt ? far(c) : C(c));
      if (look.sleeves === 'long') { limb(g, [sh, elbow, hand], armW, tone(top), ink, ol); }
      else { limb(g, [sh, elbow, hand], armW * .92, tone(skin), ink, ol); limb(g, [sh, along(sh, elbow, .58)], armW * 1.12, tone(top), ink, ol); }
      const hr = armW * .64;
      g.beginPath(); g.arc(hand[0], hand[1], hr, 0, Math.PI * 2); g.fillStyle = tone(has('glove') ? look.accent : skin); g.fill();
      if (ink) { g.strokeStyle = ink; g.lineWidth = ol; g.stroke(); }
    };
    const legDraw = (hipP, knee, ankle, toe, shadeIt) => {
      const tone = c => (shadeIt ? far(c) : C(c));
      limb(g, [hipP, knee, ankle], legW, tone(legColor), ink, ol);
      if (look.bottom.type === 'shorts') limb(g, [hipP, along(hipP, knee, .62)], legW * 1.1, tone(look.bottom.color), ink, ol);
      limb(g, [along(ankle, toe, -.25), toe], legW * .78, tone(look.shoes), ink, ol);
    };
    sleeve(J.shB, J.elbowB, J.handB, true);
    legDraw(J.hipB, J.kneeB, J.ankleB, J.toeB, true);
    legDraw(J.hipA, J.kneeA, J.ankleA, J.toeA, false);
    /* 3. Подол: туника, пальто, платье, мантия, юбка. Висит от бёдер в сторону коленей. */
    let len = num(SKIRT[look.top.type], .02) * h, skirtColor = top;
    if (look.bottom.type === 'skirt' && len < .2 * h) { len = .2 * h; skirtColor = look.bottom.color; }
    if (len > h * .03) {
      const km = [(J.kneeA[0] + J.kneeB[0]) / 2, (J.kneeA[1] + J.kneeB[1]) / 2], dx = km[0] - J.hip[0], dy = km[1] - J.hip[1], n = Math.hypot(dx, dy) || 1;
      const dir = [dx / n * .75 - up[0] * .25, dy / n * .75 - up[1] * .25], end = add(J.hip, dir, len), flare = hipW * (1.12 + len / h * (robe ? 1.3 : 1.9));
      const sway = Math.sin(s.time * 2.1 + look.seed) * h * .006;
      shape(g, [add(J.hip, side, -hipW * 1.02), add(J.hip, side, hipW * 1.02), add(end, side, flare + sway), add(end, side, -flare + sway)], h * .02, C(skirtColor === top ? shade(top, -.06) : skirtColor), ink, ol);
    }
    /* 4. Корпус. */
    const base = add(J.hip, up, -h * .035), waist = add(J.hip, up, (d.sh - d.hip) * h * .42), shoulder = add(J.chest, up, -h * .012);
    const torso = [add(shoulder, side, -shW), add(add(J.chest, up, h * .018), side, -shW * .45), add(add(J.chest, up, h * .018), side, shW * .5), add(shoulder, side, shW), add(waist, side, waistW), add(base, side, hipW), add(base, side, -hipW), add(waist, side, -waistW)];
    shape(g, torso, h * .035, C(top), ink, ol);
    if (!tinted) {
      /* Жёсткая тень по спине — объём без градиентов. */
      g.save(); roundPoly(g, torso, h * .035); g.clip();
      g.fillStyle = lib.rgba(shade(top, -.5), anime ? .34 : .2);
      g.beginPath(); const b0 = add(shoulder, side, -shW * 1.2), b1 = add(shoulder, side, -shW * .38), b2 = add(base, side, -hipW * .3), b3 = add(base, side, -hipW * 1.3);
      g.moveTo(b0[0], b0[1]); g.lineTo(b1[0], b1[1]); g.lineTo(b2[0], b2[1]); g.lineTo(b3[0], b3[1]); g.closePath(); g.fill();
      const type = look.top.type, dark = shade(top, -.38), lite = shade(top, .28), mid = add(J.chest, up, -h * .03);
      const stroke = (pts, color, w) => { g.strokeStyle = color; g.lineWidth = w; g.lineCap = 'round'; g.lineJoin = 'round'; g.beginPath(); g.moveTo(pts[0][0], pts[0][1]); for (let i = 1; i < pts.length; i++) g.lineTo(pts[i][0], pts[i][1]); g.stroke(); };
      if (['suit', 'coat', 'jacket', 'uniform'].includes(type)) {
        const v = add(waist, side, shW * .18);
        stroke([add(mid, side, -shW * .22), v, add(mid, side, shW * .62)], dark, ol * 1.1);
        if (type === 'suit' || has('tie')) stroke([add(mid, side, shW * .2), add(add(waist, up, h * .02), side, shW * .2)], look.accent, armW * .34);
        else stroke([v, add(base, side, shW * .18)], dark, ol);
      } else if (type === 'armor') {
        shape(g, [add(mid, side, -shW * .5), add(mid, side, shW * .72), add(waist, side, waistW * .8), add(waist, side, -waistW * .45)], h * .02, lite, dark, ol * .8);
        for (const p of [J.shA, J.shB]) { g.beginPath(); g.arc(p[0], p[1], armW * .95, 0, Math.PI * 2); g.fillStyle = lite; g.fill(); g.strokeStyle = dark; g.lineWidth = ol * .8; g.stroke(); }
      } else if (type === 'hoodie') {
        stroke([add(waist, side, -waistW * .1), add(add(waist, up, -h * .05), side, waistW * .15), add(waist, side, waistW * .7)], dark, ol);
      } else if (type === 'vest') {
        stroke([add(mid, side, shW * .1), add(base, side, shW * .12)], dark, ol);
      } else if (!['dress', 'robe', 'cloak', 'rags'].includes(type)) {
        stroke([add(mid, side, shW * .02), add(add(mid, up, -h * .028), side, shW * .3), add(mid, side, shW * .58)], dark, ol);   // вырез ворота
      }
      if (['tunic', 'robe', 'coat', 'rags'].includes(type) || has('belt')) stroke([add(add(J.hip, up, h * .028), side, -hipW * .98), add(add(J.hip, up, h * .028), side, hipW * .98)], has('belt') ? look.accent : dark, Math.max(ol * 1.4, h * .016));
      if (has('apron')) shape(g, [add(mid, side, shW * .0), add(mid, side, shW * .78), add(add(J.hip, up, -h * .12), side, hipW * 1.05), add(add(J.hip, up, -h * .12), side, -hipW * .1)], h * .015, shade(top, .55), dark, ol * .8);
      g.restore();
      if (acc.some(a => /medal|amulet|necklace|pendant/.test(a))) {
        const m = add(add(J.chest, up, -h * .075), side, shW * .3);
        stroke([add(J.neck, side, -shW * .12), m, add(J.neck, side, shW * .5)], shade(look.accent, -.3), Math.max(1, ol * .6));
        g.beginPath(); g.arc(m[0], m[1], h * .022, 0, Math.PI * 2); g.fillStyle = look.accent; g.fill(); g.strokeStyle = ink; g.lineWidth = ol * .8; g.stroke();
      }
    }
    /* 5. Шея и голова. */
    limb(g, [add(J.chest, up, -h * .01), J.neck], d.head * h * .62, C(shade(skin, -.12)), ink, ol);
    if (has('scarf') && !tinted) {
      limb(g, [add(J.chest, side, -shW * .5), add(J.chest, side, shW * .55)], h * .05, look.accent, ink, ol);
      limb(g, [add(J.chest, side, shW * .3), add(add(J.chest, up, -h * .13), side, shW * .42 + Math.sin(s.time * 2 + look.seed) * h * .008)], h * .034, look.accent, ink, ol);
    }
    SE.drawHead(g, look, s, {anime, ink, ol, C});
    /* 6. Ближняя рука — поверх всего. */
    sleeve(J.shA, J.elbowA, J.handA, false);
  }
  SE.renderers.vector = (g, look, s) => body(g, look, s, false);
  SE.renderers.anime = (g, look, s) => body(g, look, s, true);
  Object.assign(SE, {roundPoly, shape, limb, SKIRT});
})();
