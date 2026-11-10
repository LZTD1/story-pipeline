function(g,t,p,env){
  const L = env.lib, pal = env.pal, W = env.W, H = env.H;
  /* два кадра внутри сцены: средний план → резкий крупный план с реакцией */
  const shot = L.cuts(t, [0, 1.7], env.duration), hero = env.actor('hero');
  const sky = () => {
    L.sky(g, [L.mix(pal.bg, pal.secondary, .35), pal.secondary, L.mix(pal.accent, pal.highlight, .45)]);
    L.fx.rays(g, t, 470, 250, {angle: 150, spread: 70, len: 760, color: pal.highlight, alpha: .2});
    L.fx.clouds(g, t, {n: 5, y: 120, h: 300, color: pal.highlight, alpha: .55, size: 110, speed: 12});
  };
  if (shot.i === 0) {
    /* КАДР 1 · средний план: героиня на холме, ветер, спокойствие. Камера плывёт плавно. */
    sky();
    L.cam(g, {x: 270 + shot.p * 24, y: 470, zoom: 1.04 + shot.p * .05, rot: -2}, () => {
      L.blob(g, [[-120, 760], [60, 560], [300, 610], [560, 520], [700, 760]], L.mix(pal.secondary, pal.shadow, .45));
      L.blob(g, [[-100, 800], [140, 690], [420, 720], [680, 660], [680, 1000], [-100, 1000]], L.mix(pal.surface, pal.shadow, .25));
      for (let i = 0; i < 14; i++) {                                   /* трава на ветру */
        const x = 10 + i * 40 + L.rand(i, 2) * 20, y = 716 + L.rand(i, 3) * 26, sway = Math.sin(t * 2.2 + i) * 9;
        L.curve(g, [[x, y + 16], [x + sway * .5, y - 6], [x + sway, y - 26]], L.shade(pal.surface, .35), 3);
      }
      hero.draw(g, {x: 250, y: 742, h: 400, face: 1, pose: 'relaxed', arm2: 'hips', emotion: 'neutral', lookAt: [470, 300]});
      L.fx.leaves(g, t, {n: 10, y: 300, h: 420, colors: [pal.accent, pal.highlight], size: 6, speed: 60});
    });
  } else {
    /* КАДР 2 · крупный план: шок. Позы — «на двойках» (env.t12), акцент: вспышка, линии скорости, толчок камеры. */
    const k = shot.t, snap = L.between(L.step(k, 12), 0, .18, 'outBack');
    sky();
    L.tint(g, pal.shadow, .28, 'multiply');
    L.fx.speed(g, t, 270, 430, {n: 40, color: pal.highlight, alpha: .55 * (1 - L.between(k, .9, 1.6)), inner: 210});
    L.cam(g, {x: 270, y: 470, zoom: 1 + .06 * snap, rot: 4, shake: 7 * (1 - L.between(k, 0, .4))}, () => {
      const a = hero.draw(g, {
        x: 240, y: 1500, h: 1250, face: 1, pose: 'stand', lean: -.12 * snap,
        emotion: ['surprised', k < 1.5 ? 'shock' : 'determined', k < 1.5 ? snap : L.between(k, 1.5, 1.8)],
        lookAt: [520, 380], talk: k > .2 && k < .9 ? .7 : 0,
      });
      L.glow(g, a.eye.x + 40, a.eye.y, 150, pal.highlight, .18);
    });
    L.fade(g, 1 - L.between(k, 0, .14), '#ffffff');                    /* вспышка на склейке */
    L.rect(g, 0, 0, W, 70, 0, pal.ink); L.rect(g, 0, H - 70, W, 70, 0, pal.ink);   /* кинополосы усиливают драму */
  }
  L.vignette(g, .34, pal.shadow);
}
