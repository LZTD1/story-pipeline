function(g,t,p,env){
  const L = env.lib, pal = env.pal, W = env.W, H = env.H, R = Math.round;   /* кадр 180×320, только целые координаты */
  const groundY = 226, rt = env.rt;                                        /* t — «на двойках» (12 к/с), env.rt — плавное время для фона */
  /* небо полосами — градиент пиксель-арта */
  const bands = [pal.bg, L.mix(pal.bg, pal.secondary, .35), L.mix(pal.bg, pal.secondary, .7), pal.secondary, L.mix(pal.secondary, pal.accent, .4)];
  bands.forEach((c, i) => L.rect(g, 0, i * 46, W, 46, 0, c));
  L.fx.stars(g, rt, {n: 26, h: 130});
  L.circle(g, 140, 44, 13, pal.highlight);
  /* спрайты из строк: '.' — прозрачно, буква — цвет из легенды */
  const TREE = ['....aa....', '...aaaa...', '..aabaaa..', '.aaaabaaa.', '..aaaaaa..', '.aabaaaaa.', 'aaaaaabaaa', '....cc....', '....cc....'];
  const treeColors = {a: L.mix(pal.shadow, pal.secondary, .3), b: L.mix(pal.shadow, pal.secondary, .55), c: L.shade(pal.shadow, .15)};
  for (let i = 0; i < 6; i++) L.sprite(g, R(i * 40 - 20 - (rt * 4) % 40), groundY - 45 - (i % 2) * 5, TREE, treeColors, 5);
  L.rect(g, 0, groundY, W, H - groundY, 0, pal.surface);
  for (let i = 0; i < 30; i++) L.rect(g, R(L.rand(i, 1) * W), groundY + 2 + R(L.rand(i, 2) * 60), 2, 1, 0, L.shade(pal.surface, .25));
  /* сундук: закрыт → открыт, из него сыплются искры */
  const open = t > 2.3;
  const CHEST = open
    ? ['.hhhhhhhhhh.', 'hssssssssssh', '.ky......yk.', 'kkkkkkkkkkkk', 'kwwwwyywwwwk', 'kwwwwyywwwwk', 'kkkkkkkkkkkk']
    : ['............', '.kkkkkkkkkk.', 'kwwwwwwwwwwk', 'kkkkkyykkkkk', 'kwwwwyywwwwk', 'kwwwwwwwwwwk', 'kkkkkkkkkkkk'];
  const chestColors = {k: pal.ink, w: L.mix(pal.primary, pal.shadow, .35), y: pal.accent, h: pal.highlight, s: pal.accent};
  L.sprite(g, 116, groundY - 21, CHEST, chestColors, 3);
  if (open) { L.fx.sparks(g, t, 134, groundY - 22, {n: 14, color: pal.highlight, spread: 120, size: 3}); L.glow(g, 134, groundY - 20, 40, pal.accent, .5); }
  /* герой: тот же движок персонажей, размеры в пикселях этого кадра */
  const hero = env.actor('hero'), travel = L.key(t, [[0, 0], [1.6, 70, 'linear']]);
  const a = hero.draw(g, {x: 22 + travel, y: groundY + 8, h: 96, face: 1, pose: t < 1.6 ? 'walk' : t < 2.3 ? 'crouch' : 'stand', travel,
    arm: t >= 1.6 && t < 2.3 ? 'reach' : undefined, gesture: t >= 2.6 ? 'cheer' : undefined, emotion: t < 2.3 ? 'neutral' : 'happy'});
  /* пиксельный текст: размер 8–10, чёткий без сглаживания */
  if (t >= 2.5) L.text(g, '+' + L.count(0, 50, L.between(t, 2.5, 3.2)), 134, groundY - 40 - R(10 * L.between(t, 2.5, 3.4, 'out')), {size: 10, color: pal.highlight, align: 'center', stroke: pal.ink});
  L.rect(g, 6, 8, 84, 18, 0, pal.shadow, pal.highlight, 1);
  L.text(g, 'Золото', 11, 21, {size: 10, color: pal.highlight});
  L.text(g, String(L.count(120, 170, L.between(t, 2.5, 3.2))), 85, 21, {size: 10, color: pal.accent, align: 'right'});
}
