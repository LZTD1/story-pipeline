function(g,t,p,env){
  const L = env.lib, pal = env.pal, W = env.W, H = env.H;
  const groundY = 690, coin = [352, 700];
  /* тайминги сцены: идёт → замечает → приседает и берёт → встаёт, появляется окно */
  const travel = L.key(t, [[0, 0], [1.5, 190, 'out']]);
  const crouch = L.key(t, [[1.7, 0], [2.2, 1, 'inOut'], [2.7, 1], [3.2, 0, 'inOut']]);
  const taken = t > 2.5, panelK = L.between(t, 3.0, 3.35, 'outBack');
  /* 1. фон на весь кадр */
  L.sky(g, [pal.bg, L.mix(pal.bg, pal.secondary, .7), L.mix(pal.secondary, pal.accent, .75)]);
  L.glow(g, 410, 520, 240, pal.accent, .5);
  L.circle(g, 410, 540, 46, pal.highlight);
  L.fx.clouds(g, t, {n: 3, y: 90, h: 200, color: pal.highlight, alpha: .22, size: 90});
  /* 2. мир под камерой: медленный наезд на находку */
  L.cam(g, {x: L.key(t, [[0, 270], [4, 300, 'inOut']]), y: 500, zoom: L.key(t, [[0, 1], [4, 1.12, 'inOut']])}, () => {
    L.par(g, .3, travel * .2, () => L.blob(g, [[-200, 720], [-40, 560], [150, 610], [330, 540], [520, 600], [760, 720]], L.mix(pal.secondary, pal.bg, .5)));
    L.par(g, .6, travel * .2, () => {
      for (const [x, w, h] of [[60, 150, 120], [400, 190, 150]]) {             /* дома с тёплыми окнами */
        const wall = L.mix(pal.shadow, pal.secondary, .35);
        L.rect(g, x, groundY - h, w, h, 4, wall, pal.ink, 3);
        L.poly(g, [[x - 16, groundY - h], [x + w / 2, groundY - h - 78], [x + w + 16, groundY - h]], L.shade(wall, -.25), pal.ink, 3);
        L.rect(g, x + w * .58, groundY - h * .62, 34, 38, 3, pal.accent, pal.ink, 3);
        L.glow(g, x + w * .58 + 17, groundY - h * .62 + 19, 60, pal.accent, .35);
      }
    });
    L.ground(g, groundY, pal.surface);
    L.rect(g, -100, groundY + 26, 800, 60, 0, L.shade(pal.surface, .1));       /* дорога */
    for (let i = 0; i < 9; i++) {                                            /* трава качается */
      const x = 20 + i * 62 + L.rand(i, 1) * 30, sway = L.wiggle(t, .8, i) * 5;
      L.line(g, [[x, groundY + 4], [x - 6 + sway, groundY - 18]], L.shade(pal.surface, .3), 3);
      L.line(g, [[x + 6, groundY + 4], [x + 12 + sway, groundY - 14]], L.shade(pal.surface, .3), 3);
    }
    /* находка: блестит, пока её не взяли */
    if (!taken) {
      L.glow(g, coin[0], coin[1], 34 + 8 * Math.sin(t * 6), pal.highlight, .7);
      L.ellipse(g, coin[0], coin[1], 13, 7, pal.accent, pal.ink, 3);
    }
    /* 3. герой — только через движок */
    const hero = env.actor('hero');
    const a = hero.draw(g, {
      x: 90 + travel, y: groundY + 22, h: 330, face: 1,
      pose: ['walk', 'crouch', crouch], travel,
      arm: t > 1.9 && t < 2.7 ? coin : taken ? ['hang', 'hold', L.between(t, 2.7, 3.1, 'out')] : undefined,
      emotion: ['neutral', 'surprised', L.between(t, 1.4, 1.7)], lookAt: taken ? [300, 560] : coin,
    });
    if (taken) {                                                             /* предмет в руке — в точке a.hand */
      L.glow(g, a.hand.x, a.hand.y, 30, pal.highlight, .6);
      L.circle(g, a.hand.x, a.hand.y - 4, 11, pal.accent, pal.ink, 3);
    }
    L.fx.dust(g, t, {n: 22, y: 380, h: 300, color: pal.highlight});
  });
  /* 4. интерфейс поверх камеры: точные слова и числа из сценария */
  if (panelK > 0) {
    g.save(); g.globalAlpha = L.clamp(panelK); g.translate(0, (1 - panelK) * -30);
    const box = L.panel(g, 60, 110, 420, 176, {title: 'Найден предмет', stroke: pal.accent, glow: pal.accent});
    L.row(g, box.x, box.y + 30, box.w, 'Медальон', '1 шт.', {icon: pal.accent});
    L.row(g, box.x, box.y + 66, box.w, 'Сила', String(L.count(0, 12, L.between(t, 3.3, 3.9))), {icon: pal.primary});
    L.bar(g, box.x, box.y + 84, box.w, 10, L.between(t, 3.3, 3.9, 'out') * .6, {color: pal.accent});
    g.restore();
  }
  L.vignette(g, .4, pal.shadow);
}
