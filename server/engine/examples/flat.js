function(g,t,p,env){
  const L = env.lib, pal = env.pal, W = env.W, H = env.H;
  const groundY = 640, camX = L.key(t, [[0, -8], [4, 12, 'inOut']]), hero = env.actor('hero'), sun = [412, 168];
  /* тайминги сцены: герой оглядывается → всплывает карточка системы → шкала заполняется → графическая галочка, герой рад */
  const cardK = L.between(t, 1.0, 1.4, 'outBack'), fillK = L.between(t, 1.6, 2.6, 'out'), doneK = L.between(t, 2.8, 3.1, 'outBack');
  /* 1. небо: мягкий градиент, солнце с ореолом, облака. Контуров нет нигде — формы разделяет цвет */
  L.sky(g, [pal.bg, L.mix(pal.bg, pal.highlight, .5), L.mix(pal.bg, pal.highlight, .82)]);
  L.glow(g, sun[0], sun[1], 240, pal.highlight, .5);
  for (const [r, a] of [[96, .16], [66, .24]]) L.circle(g, sun[0], sun[1], r, L.rgba(pal.highlight, a));
  L.circle(g, sun[0], sun[1], 40, L.mix(pal.accent, pal.highlight, .72));
  L.fx.clouds(g, t, {n: 3, y: 50, h: 130, color: pal.highlight, alpha: .92, size: 58, speed: 5});
  /* 2. мир под камерой — задний план: море, дома, флажки, брусчатка, прохожие */
  L.cam(g, {x: 270, y: 480, zoom: L.key(t, [[0, 1], [4, 1.07, 'inOut']])}, () => {
    L.par(g, .3, camX, () => L.rect(g, -100, 468, 760, 190, 0, L.grad(g, 0, 468, 0, 650, [L.mix(pal.bg, pal.shadow, .5), L.mix(pal.bg, pal.shadow, .22)])));
    L.par(g, .65, camX, () => {
      for (const [x, w, hh, wall] of [[-36, 176, 262, L.mix(pal.highlight, pal.secondary, .16)], [392, 196, 226, L.mix(pal.highlight, pal.accent, .3)]]) {
        L.rect(g, x, groundY - hh, w, hh, 0, L.grad(g, 0, groundY - hh, 0, groundY, [wall, L.shade(wall, -.14)]));
        L.poly(g, [[x - 14, groundY - hh], [x + w / 2, groundY - hh - 104], [x + w + 14, groundY - hh]], pal.secondary);
        L.poly(g, [[x + w / 2, groundY - hh - 104], [x + w + 14, groundY - hh], [x + w / 2, groundY - hh]], L.shade(pal.secondary, -.14));   /* теневой скат */
        for (const k of [.3, .7]) {                                                                                                       /* окна с цветочным ящиком */
          L.rect(g, x + w * k - 15, groundY - hh + 48, 30, 54, 3, L.mix(pal.bg, pal.shadow, .25));
          L.rect(g, x + w * k - 19, groundY - hh + 100, 38, 8, 2, L.shade(wall, -.4));
        }
        L.rect(g, x + w / 2 - 18, groundY - 70, 36, 70, 18, L.shade(wall, -.55));
      }
    });
    L.par(g, 1, camX, () => {
      const rope = k => [-20 + 600 * k, 392 + 44 * Math.sin(Math.PI * k) + L.wiggle(t, .6, 3) * 3];
      L.curve(g, [rope(0), rope(.25), rope(.5), rope(.75), rope(1)], L.rgba(pal.ink, .55), 2);
      for (let i = 1; i < 12; i++) { const f = rope(i / 12), sway = L.wiggle(t, 1.4, i) * 3; L.poly(g, [[f[0] - 8, f[1]], [f[0] + 8, f[1]], [f[0] + sway, f[1] + 20]], [pal.secondary, pal.accent, pal.highlight, pal.shadow][i % 4]); }
      L.ground(g, groundY, pal.surface);
      for (let row = 0; row < 9; row++) for (let i = -1; i < 9; i++) L.rect(g, i * 76 + (row % 2) * 38, groundY + 14 + row * 36, 62, 20, 9, L.shade(pal.surface, row % 2 ? .1 : -.05));
      env.extra(1).draw(g, {x: 430 - t * 26, y: groundY + 40, h: 180, face: -1, pose: 'walk', travel: t * 26});
      env.extra(2).draw(g, {x: 60 + t * 20, y: groundY + 62, h: 196, face: 1, pose: 'walk', travel: t * 20});
      /* 3. фон остаётся чётким: глубину дают параллакс, перекрытие и разный масштаб планов. */
      const a = hero.draw(g, {
        x: 196, y: 1010 - 16 * L.pulse(t, 2.85, .4), h: 560, face: 1, pose: 'stand',
        arm2: t > .9 ? L.key(t, [[.9, [250, 800]], [1.3, [338, 500], 'outBack']]) : undefined,   /* дальняя рука тянется к карточке и не закрывает лицо */
        emotion: doneK > 0 ? 'laugh' : t > .9 ? 'surprised' : 'neutral', lookAt: t < .7 ? [60, 470] : [372, 300],
      });
      L.glow(g, a.head.x, a.head.y, 200, pal.highlight, .16 * cardK);                       /* отсвет карточки на лице */
    });
  });
  /* 4. интерфейс поверх камеры — парящая карточка: только значки, шкалы и сегменты без букв и цифр */
  if (cardK > 0) {
    g.save(); g.translate(376, 286 + L.wiggle(t, .5, 1) * 5); g.rotate(-.05); g.scale(cardK, cardK);
    L.glow(g, 0, 0, 190, pal.highlight, .4);
    L.rect(g, -118, -98, 236, 196, 22, L.grad(g, 0, -98, 0, 98, [L.shade(pal.secondary, .1), L.shade(pal.secondary, -.14)]));
    L.rect(g, -100, -80, 200, 14, 7, L.rgba(pal.highlight, .34));
    L.icon(g, 'bolt', -76, -22, 38, pal.accent);
    L.bar(g, -44, -31, 142, 18, fillK, {color: pal.highlight, bg: L.rgba(pal.ink, .28)});
    L.icon(g, 'heart', -76, 42, 34, pal.highlight);
    for (let i = 0; i < 5; i++) L.circle(g, -40 + i * 20, 44, 6, i < Math.round(fillK * 5) ? pal.highlight : L.rgba(pal.highlight, .25));
    if (doneK > 0) L.icon(g, 'check', 74, 42, 46 * doneK, '#3fc46b', pal.highlight);
    g.restore();
    L.fx.sparkle(g, t, 376, 286, {n: 7, r: 170, size: 11, color: pal.highlight});
  }
  /* 5. воздух и свет: пылинки в лучах, лёгкая виньетка. Свечение и зерно движок добавит сам */
  L.fx.rays(g, t, sun[0], sun[1], {angle: 118, spread: 46, len: 900, color: pal.highlight, alpha: .1});
  L.fx.dust(g, t, {n: 16, y: 200, h: 480, color: pal.highlight, alpha: .6});
  L.vignette(g, .2, pal.shadow);
}
