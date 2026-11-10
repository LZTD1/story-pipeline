function(g,t,p,env){
  const L = env.lib, pal = env.pal;
  /* 1. Мир строится ОДИН раз (функция build). Единицы — метры, y вверх, земля y = 0, камера смотрит вдоль −Z. */
  const S = env.stage3d((THREE, scene, kit) => {
    kit.sky(scene, pal.bg, pal.highlight);
    kit.fog(scene, L.mix(pal.bg, pal.highlight, .4), 30, 110);
    kit.lights(scene, {key: pal.highlight, keyPower: .8, sky: pal.bg, groundColor: pal.shadow, fill: .42, dir: [6, 10, 5], area: 16});
    scene.add(kit.ground(160, pal.surface));
    scene.add(kit.box(2.4, .04, 40, L.shade(pal.surface, .3), {pos: [1, .02, -8], rot: [0, -16, 0], cast: false}));   /* тропа */
    scene.add(kit.house({w: 4.2, h: 2.7, d: 4, wall: pal.primary, roof: pal.secondary, windows: pal.accent, pos: [-3.4, 0, -4.5], rot: [0, 24, 0]}));
    for (let i = 0; i < 14; i++) {                                    /* деревья и кусты по детерминированным местам */
      const side = i % 2 ? 1 : -1, x = side * (4.5 + L.rand(i, 1) * 9), z = 2 - L.rand(i, 2) * 26;
      scene.add(i % 3 ? kit.tree(3 + L.rand(i, 3) * 2, L.mix(pal.surface, pal.shadow, .35 + L.rand(i, 4) * .3), null, {pos: [x, 0, z]}) : kit.pine(4 + L.rand(i, 3) * 2, pal.shadow, null, {pos: [x, 0, z]}));
    }
    scene.add(kit.rock(.6, '#9aa0a8', {pos: [3.1, .25, .6]}), kit.bush(.55, L.mix(pal.surface, pal.shadow, .5), {pos: [-1.6, 0, 1.2]}));
    const clouds = [0, 1, 2].map(i => kit.cloud(2.6 + i, pal.highlight, {pos: [-9 + i * 9, 9 + i, -24 - i * 5]}));
    clouds.forEach(c => scene.add(c));
    const hero = kit.actor('hero'); scene.add(hero.group);
    return {hero, clouds};
  });
  /* 2. Каждый кадр ВСЁ подвижное задаётся из t: герой идёт по тропе к камере, останавливается и машет. */
  const k = L.key(t, [[0, 0], [2.4, 1, 'out']]), from = [2.6, -5.5], to = [.7, 1.1];
  const dist = Math.hypot(to[0] - from[0], to[1] - from[1]) * k, stop = L.between(t, 2.1, 2.6, 'inOut');
  S.hero.pose({
    x: L.lerp(from[0], to[0], k), z: L.lerp(from[1], to[1], k), heading: L.key(t, [[0, -17], [2.3, -17], [2.9, 8, 'inOut']]),
    pose: ['walk', 'stand', stop], travel: dist,
    arm: t > 2.6 ? ['hang', 'wave', L.between(t, 2.6, 2.9, 'outBack')] : undefined,
    emotion: ['neutral', 'happy', L.between(t, 2.3, 2.7)], talk: t > 3 ? Math.abs(Math.sin(t * 9)) * .5 : 0,
  });
  S.clouds.forEach((c, i) => { c.position.x = -9 + i * 9 + t * .5; });
  /* 3. Камера: автокадрирование по герою — он всегда целиком в кадре и лицом к нам; угол и приближение меняются во времени. */
  env.cam3d({fit: [S.hero], yaw: L.key(t, [[0, -34], [4, 18, 'inOut']]), pitch: 9, zoom: L.key(t, [[0, .42], [2.4, .62, 'inOut'], [4, .8, 'inOut']]), offset: [0, .35, 0], fov: 38});
  env.render3d();
  /* 4. 2D-слой поверх: облачко привязано к 3D-точке через env.project. */
  if (t > 2.9) { const q = env.project(S.hero.point('top')); L.bubble(g, q.x + 40, q.y - 4, 'Привет!', {size: 26, fill: pal.highlight, color: pal.ink, stroke: pal.ink}); }
  L.vignette(g, .22, pal.ink);
}
