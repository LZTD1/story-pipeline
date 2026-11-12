/* Story Engine · actors-flat — персонаж в стиле «моушн-дизайн»: кукла-перекладка без контура.
   Конечности — отдельные капсулы (рукав и предплечье, бедро и голень), суставы читаются перекрытием форм;
   объём дают мягкий вертикальный градиент и тон дальних конечностей. Скелет, позы и эмоции — общие (actors-core.js). */
(() => {
  'use strict';
  const {lib, state, num} = SE, {clamp, shade, mix, rgba} = lib, TAU = Math.PI * 2;
  const along = (a, b, k) => [a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k];
  const add = (p, v, k) => [p[0] + v[0] * k, p[1] + v[1] * k];

  SE.renderers.flat = function flat(g, look, s) {
    const J = s.J, h = s.h, d = s.d, face = s.face, tinted = !!s.tint;
    const top = look.top.color, skin = look.skin, acc = look.accessories, type = look.top.type;
    const has = name => acc.some(a => a.includes(name));
    /* Один градиент на цвет в пределах фигуры: сверху светлее, к ногам темнее. */
    const ys = [J.head[1] - d.head * h, J.head[1] + d.head * h, J.ankleA[1], J.ankleB[1], J.hip[1]], y0 = Math.min.apply(null, ys), y1 = Math.max(Math.max.apply(null, ys), y0 + 1);
    const cache = new Map();
    const G = (color, k) => {
      if (tinted) return s.tint;
      const c = k ? shade(color, k) : color;
      if (!cache.has(c)) cache.set(c, lib.grad(g, 0, y0, 0, y1, [[0, shade(c, .1)], [.42, c], [1, shade(c, -.17)]]));
      return cache.get(c);
    };
    const F = color => (tinted ? s.tint : color), FAR = -.14;
    const capsule = (a, b, w, fill) => { g.strokeStyle = fill; g.lineWidth = Math.max(.5, w); g.lineCap = 'round'; g.lineJoin = 'round'; g.beginPath(); g.moveTo(a[0], a[1]); g.lineTo(b[0], b[1]); g.stroke(); };
    const disc = (p, r, fill) => { g.fillStyle = fill; g.beginPath(); g.arc(p[0], p[1], Math.max(0, r), 0, TAU); g.fill(); };
    const fillPoly = (pts, fill, radius) => { if (radius) SE.roundPoly(g, pts, radius); else { g.beginPath(); pts.forEach((p, i) => (i ? g.lineTo(p[0], p[1]) : g.moveTo(p[0], p[1]))); g.closePath(); } g.fillStyle = fill; g.fill(); };
    const armW = d.arm * h * 1.14, legW = d.legw * h * 1.08;
    const pants = look.bottom.type === 'pants', legColor = pants ? look.bottom.color : skin, robe = ['robe', 'dress', 'cloak'].includes(type);
    const up = (() => { const dx = J.chest[0] - J.hip[0], dy = J.chest[1] - J.hip[1], n = Math.hypot(dx, dy) || 1; return [dx / n, dy / n]; })();
    const side = [-up[1] * face, up[0] * face];           // вперёд по ходу персонажа, перпендикулярно корпусу
    const shW = d.shW * h * 1.04, hipW = d.shW * h * .86 * d.torso * (look.female ? .96 : .92), waistW = shW * (look.female ? .72 : .9) * d.torso;

    /* 1. Позади корпуса: плащ, рюкзак. */
    if ((has('cape') || type === 'cloak') && !s.rotated) {
      const sway = Math.sin(s.time * 1.6 + look.seed) * h * .012, len = h * .47, capeColor = type === 'cloak' ? shade(top, -.14) : look.accent;
      fillPoly([add(J.chest, side, -shW * .95), add(J.chest, side, shW * .5), add(add(J.chest, up, -len), side, shW * .45 + sway), add(add(J.chest, up, -len), side, -shW * 1.9 + sway * 2)], G(capeColor), h * .03);
    }
    if (has('bag') || has('backpack')) {
      const c = add(add(J.hip, up, (d.sh - d.hip) * h * .55), side, -shW * 1.15);
      fillPoly([add(add(c, up, h * .09), side, -h * .045), add(add(c, up, h * .09), side, h * .05), add(add(c, up, -h * .08), side, h * .05), add(add(c, up, -h * .08), side, -h * .045)], G(look.accent, -.28), h * .028);
    }
    /* 2. Рука: предплечье, поверх него рукав (сустав — перекрытие двух капсул), кисть-шар. */
    const arm = (sh, elbow, hand, k) => {
      const long = look.sleeves === 'long';
      capsule(elbow, hand, armW * (long ? .94 : .84), G(long ? top : skin, k - (long ? .07 : 0)));
      capsule(sh, elbow, armW * 1.14, G(top, k));
      if (long) capsule(along(elbow, hand, .86), hand, armW * 1.0, G(top, k - .2));          // манжета
      disc(hand, armW * .62, G(has('glove') ? look.accent : skin, k));
    };
    /* Нога: голень чуть светлее бедра (колено читается без контура), ботинок-капсула. */
    const leg = (hipP, knee, ankle, toe, k) => {
      capsule(knee, ankle, legW * .9, G(legColor, k + (pants ? .09 : -.04)));
      capsule(hipP, knee, legW * 1.08, G(legColor, k));
      if (look.bottom.type === 'shorts') capsule(hipP, along(hipP, knee, .6), legW * 1.2, G(look.bottom.color, k));
      capsule(along(ankle, toe, -.1), along(ankle, toe, .82), legW * .8, G(look.shoes, k));
    };
    arm(J.shB, J.elbowB, J.handB, FAR);
    leg(J.hipB, J.kneeB, J.ankleB, J.toeB, FAR);
    leg(J.hipA, J.kneeA, J.ankleA, J.toeA, 0);
    /* 3. Подол: туника, пальто, платье, мантия, юбка; у лохмотьев — рваный край. */
    let len = num(SE.SKIRT[type], .02) * h, skirtColor = top;
    if (look.bottom.type === 'skirt' && len < .2 * h) { len = .2 * h; skirtColor = look.bottom.color; }
    if (len > h * .03) {
      const km = [(J.kneeA[0] + J.kneeB[0]) / 2, (J.kneeA[1] + J.kneeB[1]) / 2], dx = km[0] - J.hip[0], dy = km[1] - J.hip[1], n = Math.hypot(dx, dy) || 1;
      const dir = [dx / n * .75 - up[0] * .25, dy / n * .75 - up[1] * .25], end = add(J.hip, dir, len), flare = hipW * (1.1 + len / h * (robe ? 1.3 : 1.8));
      const sway = Math.sin(s.time * 2.1 + look.seed) * h * .006, a = add(J.hip, side, -hipW * 1.02), b = add(J.hip, side, hipW * 1.02), c = add(end, side, flare + sway), e = add(end, side, -flare + sway);
      const fill = G(skirtColor, skirtColor === top ? -.05 : 0);
      if (type === 'rags') { const pts = [a, b]; for (let i = 0; i <= 8; i++) pts.push(add(along(c, e, i / 8), dir, i % 2 ? -len * .2 : len * .08)); fillPoly(pts, fill); }
      else fillPoly([a, b, c, e], fill, h * .022);
    }
    /* 4. Корпус: крупная скруглённая форма, детали одежды — плоскими пятнами. */
    const base = add(J.hip, up, -h * .036), waist = add(J.hip, up, (d.sh - d.hip) * h * .42), shoulder = add(J.chest, up, -h * .014), mid = add(J.chest, up, -h * .03);
    const torso = [add(shoulder, side, -shW), add(add(J.chest, up, h * .02), side, -shW * .5), add(add(J.chest, up, h * .02), side, shW * .55), add(shoulder, side, shW), add(waist, side, waistW), add(base, side, hipW), add(base, side, -hipW), add(waist, side, -waistW)];
    fillPoly(torso, G(top), h * .042);
    if (!tinted) {
      g.save(); SE.roundPoly(g, torso, h * .042); g.clip();
      fillPoly([add(shoulder, side, -shW * 1.3), add(shoulder, side, -shW * .46), add(base, side, -hipW * .36), add(base, side, -hipW * 1.4)], rgba(shade(top, -.55), .13));   // мягкая тень по спине
      const dark = shade(top, -.24), lite = shade(top, .3);
      if (!['armor', 'cloak', 'hoodie'].includes(type)) fillPoly([add(J.chest, side, -shW * .1), add(add(J.chest, up, h * .03), side, shW * .2), add(J.chest, side, shW * .52), add(add(J.chest, up, -h * .05), side, shW * .2)], shade(skin, -.1), h * .012);   // вырез ворота
      if (['suit', 'coat', 'jacket', 'uniform'].includes(type)) {
        const v = add(waist, side, shW * .2);
        fillPoly([add(mid, side, -shW * .3), add(add(J.chest, up, h * .01), side, shW * .0), v], dark); fillPoly([add(mid, side, shW * .7), add(add(J.chest, up, h * .01), side, shW * .42), v], dark);
        if (type === 'suit' || has('tie')) capsule(add(add(J.chest, up, -h * .035), side, shW * .2), add(add(waist, up, h * .025), side, shW * .2), armW * .34, look.accent);
        else for (let i = 0; i < 2; i++) disc(add(add(waist, up, -i * h * .05), side, shW * .2), h * .009, shade(top, -.45));
      } else if (type === 'armor') {
        fillPoly([add(mid, side, -shW * .56), add(mid, side, shW * .78), add(waist, side, waistW * .84), add(waist, side, -waistW * .5)], lib.grad(g, J.chest[0] - shW, 0, J.chest[0] + shW, 0, [shade(top, .12), shade(top, .5), shade(top, .16)]), h * .024);
        for (const p of [J.shA, J.shB]) disc(p, armW * .98, lite);
      } else if (type === 'hoodie') {
        fillPoly([add(waist, side, -waistW * .2), add(waist, side, waistW * .78), add(add(waist, up, -h * .06), side, waistW * .7), add(add(waist, up, -h * .06), side, -waistW * .12)], dark, h * .014);
      } else if (type === 'vest') {
        capsule(add(mid, side, shW * .18), add(base, side, shW * .18), Math.max(1, h * .007), dark);
      } else if (type === 'rags') {
        const pc = add(add(J.chest, up, -h * .075), side, shW * .46);                       // заплатка
        fillPoly([add(add(pc, up, h * .02), side, -h * .018), add(add(pc, up, h * .02), side, h * .018), add(add(pc, up, -h * .02), side, h * .018), add(add(pc, up, -h * .02), side, -h * .018)], shade(top, -.2), h * .005);
      }
      if (['tunic', 'robe', 'coat', 'rags'].includes(type) || has('belt')) {
        const by = add(J.hip, up, h * .03), beltColor = has('belt') ? look.accent : mix(shade(top, -.5), '#6a4028', .5);
        g.lineCap = 'butt'; g.strokeStyle = beltColor; g.lineWidth = Math.max(2, h * .02); g.beginPath(); const b0 = add(by, side, -hipW * 1.1), b1 = add(by, side, hipW * 1.1); g.moveTo(b0[0], b0[1]); g.lineTo(b1[0], b1[1]); g.stroke();
        disc(add(by, side, hipW * .34), h * .012, shade(beltColor, .45));
      }
      if (has('apron')) fillPoly([add(mid, side, shW * .0), add(mid, side, shW * .8), add(add(J.hip, up, -h * .12), side, hipW * 1.05), add(add(J.hip, up, -h * .12), side, -hipW * .1)], shade(top, .55), h * .016);
      g.restore();
      if (acc.some(a => /medal|amulet|necklace|pendant/.test(a))) {
        const m = add(add(J.chest, up, -h * .078), side, shW * .3);
        g.strokeStyle = shade(look.accent, -.2); g.lineWidth = Math.max(1, h * .005); g.lineCap = 'round'; g.beginPath(); const n0 = add(J.neck, side, -shW * .12), n1 = add(J.neck, side, shW * .5); g.moveTo(n0[0], n0[1]); g.lineTo(m[0], m[1]); g.lineTo(n1[0], n1[1]); g.stroke();
        disc(m, h * .023, look.accent); disc(add(m, up, h * .006), h * .009, shade(look.accent, .5));
      }
    }
    /* 5. Шея, шарф, голова. */
    capsule(add(J.chest, up, -h * .012), J.neck, d.head * h * .58, G(skin, -.16));
    if (has('scarf') && !tinted) {
      capsule(add(J.chest, side, -shW * .5), add(J.chest, side, shW * .55), h * .052, G(look.accent));
      capsule(add(J.chest, side, shW * .3), add(add(J.chest, up, -h * .13), side, shW * .42 + Math.sin(s.time * 2 + look.seed) * h * .008), h * .036, G(look.accent, -.1));
    }
    SE.drawHead(g, look, s, {anime: false, flat: true, ink: tinted ? null : mix(skin, '#2a1622', .8), ol: clamp(h * .0085, 1.2, 4.5), C: F});
    /* 6. Ближняя рука — поверх всего. */
    arm(J.shA, J.elbowA, J.handA, 0);
  };
})();
