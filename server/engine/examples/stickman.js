function(g,t,p,env){
  const L = env.lib, pal = env.pal, W = env.W, H = env.H, groundY = 660, ink = pal.ink;
  /* минимализм: ровный фон, линия земли, предметы — контуром той же толщины, что фигурки */
  L.sky(g, [pal.bg, L.shade(pal.bg, -.06)]);
  L.circle(g, 410, 200, 54, pal.highlight, ink, 7);                                  /* солнце */
  for (let i = 0; i < 8; i++) { const a = i * Math.PI / 4 + t * .25; L.line(g, [[410 + Math.cos(a) * 74, 200 + Math.sin(a) * 74], [410 + Math.cos(a) * 96, 200 + Math.sin(a) * 96]], ink, 7); }
  L.line(g, [[-20, groundY], [W + 20, groundY]], ink, 7);
  L.line(g, [[96, groundY], [96, 470]], ink, 8);                           /* дерево */
  L.circle(g, 96, 410, 72, pal.surface, ink, 7);
  L.line(g, [[452, groundY], [452, 500]], ink, 8);                           /* указатель */
  L.poly(g, [[392, 470], [500, 470], [526, 500], [500, 530], [392, 530]], pal.accent, ink, 7);
  L.text(g, 'ГОРОД', 452, 512, {size: 28, color: ink, align: 'center', weight: 700});
  /* фигурки: движок рисует тело, сцена задаёт позы и эмоции */
  const hero = env.actor('hero'), friend = env.actor('friend');
  const travel = L.key(t, [[0, 0], [1.4, 125, 'out']]);
  const b = friend.draw(g, {x: 330, y: groundY, h: 300, face: -1, pose: 'stand',
    gesture: t > 1.5 && t < 2.6 ? 'shrug' : undefined, arm: t >= 2.6 ? ['hang', 'point', L.between(t, 2.6, 2.9, 'outBack')] : undefined,
    emotion: t < 2.6 ? 'thinking' : 'happy', lookAt: t < 2.6 ? [170, 480] : [460, 500]});
  const a = hero.draw(g, {x: 44 + travel, y: groundY, h: 300, face: 1, pose: ['walk', 'stand', L.between(t, 1.2, 1.5)], travel,
    arm: t > .3 && t < 1.5 ? 'wave' : undefined, gesture: t > 3.1 ? 'cheer' : undefined,
    emotion: t > 3.0 ? 'laugh' : 'happy', lookAt: [330, 440]});
  /* знаки над головой читаются мгновенно */
  if (t > 1.5 && t < 2.6) L.text(g, '?', b.head.x - 10, b.top - 18 - 8 * L.pulse(t, 1.5, .5), {size: 72, color: pal.accent, align: 'center', weight: 700, stroke: ink, strokeWidth: 8});
  if (t > 3.0) L.text(g, '!', a.head.x, a.top - 22 - 14 * L.pulse(t, 3.0, .4), {size: 76, color: pal.accent, align: 'center', weight: 700, stroke: ink, strokeWidth: 8});
  if (t > 2.7 && t < 3.9) L.bubble(g, b.head.x + 30, b.top - 12, 'Туда!', {size: 30, fill: '#ffffff', color: ink, stroke: ink});
}
