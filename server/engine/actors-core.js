/* Story Engine · actors-core — скелет, позы и эмоции персонажей.
   Движок сам строит анатомию (двухзвенные конечности через IK с правильной стороной сгиба),
   сцена задаёт только смысл: где стоит герой, что делает и что чувствует. */
(() => {
  'use strict';
  const {lib, state, num} = SE, {clamp, lerp, rand} = lib, RAD = Math.PI / 180;

  /* Пропорции в долях роста (1 = от земли до макушки). */
  const BUILDS = {
    average: {head: .105, neck: .028, sh: .765, hip: .5, upper: .165, fore: .155, shW: .1, arm: .05, legw: .064, torso: 1},
    slim: {head: .1, neck: .032, sh: .775, hip: .51, upper: .168, fore: .158, shW: .088, arm: .042, legw: .054, torso: .86},
    broad: {head: .105, neck: .024, sh: .76, hip: .49, upper: .165, fore: .155, shW: .125, arm: .064, legw: .078, torso: 1.25},
    child: {head: .15, neck: .02, sh: .68, hip: .42, upper: .14, fore: .13, shW: .095, arm: .05, legw: .064, torso: 1},
    elder: {head: .108, neck: .024, sh: .74, hip: .49, upper: .16, fore: .15, shW: .098, arm: .048, legw: .06, torso: 1.05, stoop: 9},
  };
  const HEIGHT = {child: .62, elder: .94};

  /* Базовые позы. Углы рук: [плечо, локоть] в градусах: 0 — рука вниз, 90 — вперёд, 180 — вверх;
     локоть > 0 сгибает предплечье вперёд-вверх. Стопы: [вперёд, вверх] в долях роста от точки опоры. */
  const POSES = {
    stand: {hipY: .497, lean: 2, head: 0, aA: [-5, 9], aB: [5, 9], fA: [-.035, 0], fB: [.04, 0]},
    relaxed: {hipY: .492, lean: -2, head: -3, aA: [-8, 14], aB: [8, 6], fA: [-.05, 0], fB: [.055, 0]},
    sit: {hipY: .275, lean: -3, head: 0, aA: [32, 58], aB: [26, 62], fA: [.21, 0], fB: [.25, 0]},
    sitGround: {hipY: .075, lean: -8, head: 0, aA: [40, 40], aB: [34, 44], fA: [.3, 0], fB: [.34, 0]},
    kneel: {hipY: .27, lean: 6, head: 6, aA: [22, 34], aB: [16, 40], fA: [-.23, .0], fB: [.14, 0], kneeA: 1},
    crouch: {hipY: .27, lean: 26, head: -8, aA: [42, 74], aB: [36, 80], fA: [-.07, 0], fB: [.09, 0]},
    bow: {hipY: .49, lean: 46, head: 16, aA: [8, 6], aB: [4, 8], fA: [-.035, 0], fB: [.04, 0]},
    jump: {hipY: .5, lean: 6, head: -6, aA: [152, 18], aB: [140, 22], fA: [-.07, .1], fB: [.07, .06]},
    fall: {hipY: .5, lean: -14, head: -10, aA: [128, 34], aB: [-70, -30], fA: [-.12, .07], fB: [.15, .12]},
    push: {hipY: .44, lean: 24, head: -6, aA: [84, 6], aB: [78, 10], fA: [-.2, 0], fB: [.08, 0]},
    pull: {hipY: .43, lean: -16, head: 4, aA: [62, 16], aB: [56, 20], fA: [-.06, 0], fB: [.2, 0]},
    fight: {hipY: .46, lean: 8, head: 0, aA: [62, 108], aB: [44, 118], fA: [-.13, 0], fB: [.13, 0]},
    carry: {hipY: .49, lean: -3, head: 0, aA: [44, 74], aB: [40, 78], fA: [-.04, 0], fB: [.045, 0]},
    lie: {hipY: .497, lean: 0, head: 0, aA: [10, 8], aB: [-4, 6], fA: [-.03, 0], fB: [.03, 0], rot: 90},
    sleep: {hipY: .497, lean: 0, head: 6, aA: [34, 70], aB: [-4, 6], fA: [-.03, 0], fB: [.05, .02], rot: 90},
  };
  /* Жесты рук: [плечо, локоть] для ближней (a) и дальней (b) руки; wave/amp — качание во времени. */
  const ARMS = {
    hang: [0, 9], hips: [-34, 118], wave: [158, 24, {wave: 18, speed: 9}], point: [86, 4], pointUp: [168, 4],
    think: [48, 128], shrug: [34, 92], cheer: [162, 8, {wave: 7, speed: 10}], facepalm: [66, 152], cover: [118, 122],
    crossed: [40, 112], reach: [100, 8], reachUp: [150, 6], hold: [44, 86], carry: [44, 74], give: [72, 28],
    stop: [96, -4], pray: [54, 116], write: [42, 84, {wave: 4, speed: 14}], salute: [116, 134], phone: [36, 140],
    drink: [56, 134], back: [-22, -18], pocket: [4, 22], up: [176, 0], fist: [60, 122], chest: [38, 124], head: [130, 126],
  };
  const EMOTIONS = {
    neutral: {brow: 0, browY: 0, eye: 1, pupil: 1, curve: .12, open: 0, mw: 1},
    happy: {brow: 4, browY: .25, eye: .92, pupil: 1.05, curve: 1, open: .22, mw: 1.15, blush: .5},
    laugh: {brow: 6, browY: .35, eye: 0, pupil: 1, curve: 1, open: .85, mw: 1.2, blush: .6, arc: 1},
    sad: {brow: 20, browY: -.1, eye: .82, pupil: 1.05, curve: -.85, open: 0, mw: .9},
    crying: {brow: 24, browY: -.1, eye: .5, pupil: 1.05, curve: -1, open: .3, mw: .95, tears: 1},
    angry: {brow: -24, browY: -.35, eye: .78, pupil: .9, curve: -.55, open: .16, mw: 1},
    surprised: {brow: 4, browY: .9, eye: 1.28, pupil: .72, curve: 0, open: .62, mw: .62},
    shock: {brow: 8, browY: 1.2, eye: 1.4, pupil: .5, curve: -.1, open: 1, mw: .7},
    scared: {brow: 22, browY: .7, eye: 1.3, pupil: .6, curve: -.5, open: .5, mw: .8, sweat: 1},
    thinking: {brow: -4, browY: .3, eye: .9, pupil: 1, curve: -.1, open: 0, mw: .7, asym: 1, lookUp: 1},
    tired: {brow: 8, browY: -.3, eye: .52, pupil: 1, curve: -.25, open: 0, mw: .85, lid: .5},
    sleepy: {brow: 4, browY: -.2, eye: 0, pupil: 1, curve: 0, open: .12, mw: .5},
    smug: {brow: -6, browY: .1, eye: .6, pupil: 1, curve: .7, open: 0, mw: 1, asym: 1, lid: .4},
    worried: {brow: 18, browY: .3, eye: 1.05, pupil: .85, curve: -.35, open: .08, mw: .85, sweat: .7},
    determined: {brow: -14, browY: -.2, eye: .88, pupil: 1, curve: -.05, open: 0, mw: .95},
    pain: {brow: -10, browY: -.4, eye: 0, pupil: 1, curve: -.6, open: .45, mw: 1, squint: 1},
    love: {brow: 6, browY: .3, eye: 1.05, pupil: 1.25, curve: .9, open: .15, mw: 1, blush: 1},
    wink: {brow: 2, browY: .2, eye: 1, pupil: 1, curve: .9, open: .1, mw: 1.05, wink: 1},
  };
  const ALIAS = {idle: 'stand', standing: 'stand', sitting: 'sit', kneeling: 'kneel', crouching: 'crouch', lying: 'lie', running: 'run', walking: 'walk', sleeping: 'sleep', squat: 'crouch', seated: 'sit'};
  const EMO_ALIAS = {
    surprise: 'surprised', fear: 'scared', afraid: 'scared', joy: 'happy', smile: 'happy', anger: 'angry', think: 'thinking', calm: 'neutral',
    shocked: 'shock', sleep: 'sleepy', cry: 'crying', worry: 'worried', confident: 'smug', serious: 'determined', sadness: 'sad', laughing: 'laugh',
  };

  const mixNum = (a, b, k) => lerp(num(a), num(b, num(a)), k);
  function mixObj(a, b, k) {
    const out = {};
    for (const key of new Set(Object.keys(a).concat(Object.keys(b)))) {
      const x = a[key], y = b[key];
      if (Array.isArray(x) || Array.isArray(y)) { const xa = x || y, ya = y || x; out[key] = xa.map((v, i) => (typeof v === 'number' ? mixNum(v, ya[i], k) : v)); }
      else out[key] = mixNum(x, y === undefined ? x : y, k);
    }
    return out;
  }
  /* Циклы шага и бега. c — фаза в циклах (два шага = один цикл). */
  function cycle(c, o) {
    const foot = ph => {
      const u = ((c + ph) % 1 + 1) % 1, st = o.stance, w = o.stride * st;
      if (u < st) return [w * (.5 - u / st), 0];
      const v = (u - st) / (1 - st), e = v * v * (3 - 2 * v);
      return [w * (e - .5), o.lift * Math.sin(Math.PI * v)];
    };
    const swing = Math.cos(c * Math.PI * 2);
    return {
      hipY: o.hipY - o.bob * (.5 + .5 * Math.cos(c * Math.PI * 4)), lean: o.lean, head: -o.lean * .35,
      aA: [-o.arm * swing + o.armBase, o.elbow + (swing > 0 ? 0 : -swing * o.elbowSwing)],
      aB: [o.arm * swing + o.armBase, o.elbow + (swing < 0 ? 0 : swing * o.elbowSwing)],
      fA: foot(0), fB: foot(.5),
    };
  }
  const CYCLES = {
    walk: {stride: .36, stance: .6, lift: .045, hipY: .492, bob: .012, lean: 5, arm: 26, armBase: 2, elbow: 14, elbowSwing: 14},
    run: {stride: .62, stance: .38, lift: .13, hipY: .475, bob: .03, lean: 16, arm: 44, armBase: 10, elbow: 82, elbowSwing: 10},
    sneak: {stride: .26, stance: .66, lift: .07, hipY: .4, bob: .01, lean: 24, arm: 10, armBase: 46, elbow: 78, elbowSwing: 4},
    march: {stride: .34, stance: .55, lift: .11, hipY: .495, bob: .008, lean: 0, arm: 40, armBase: 0, elbow: 6, elbowSwing: 4},
    limp: {stride: .22, stance: .68, lift: .03, hipY: .485, bob: .028, lean: 10, arm: 12, armBase: 6, elbow: 22, elbowSwing: 8},
  };
  function basePose(name, phase) {
    name = ALIAS[name] || name;
    if (CYCLES[name]) return cycle(num(phase), CYCLES[name]);
    if (name === 'dance') { const s = Math.sin(num(phase) * Math.PI * 2); return {hipY: .47 + .02 * Math.abs(s), lean: s * 6, head: -s * 8, aA: [120 + s * 40, 40], aB: [120 - s * 40, 40], fA: [-.08, s > 0 ? .04 * s : 0], fB: [.08, s < 0 ? -.04 * s : 0]}; }
    if (name === 'climb') { const s = Math.sin(num(phase) * Math.PI * 2); return {hipY: .46, lean: 4, head: -14, aA: [150 + s * 22, 30 - s * 20], aB: [150 - s * 22, 30 + s * 20], fA: [.04, .1 + s * .08], fB: [.06, .1 - s * .08]}; }
    if (!POSES[name] && typeof name === 'string' && SE.note) SE.note('Неизвестная поза «' + name + '» (нарисована stand). Доступные позы: ' + Object.keys(POSES).concat(Object.keys(CYCLES), ['dance', 'climb']).join(', '));
    return POSES[name] || POSES.stand;
  }
  function resolve(table, value, base, extra, alias) {
    if (Array.isArray(value) && typeof value[0] !== 'number') {
      const a = resolve(table, value[0], base, extra, alias), b = resolve(table, value[1], base, extra, alias);
      return mixObj(a, b, clamp(num(value[2], .5)));
    }
    if (value && typeof value === 'object' && !Array.isArray(value)) return Object.assign({}, base, value);
    if (extra) return extra(value);
    const found = table[alias[value] || value];
    if (!found && typeof value === 'string' && SE.note) SE.note('Неизвестная эмоция «' + value + '» (нарисована neutral). Доступные: ' + Object.keys(table).join(', '));
    return found || base;
  }
  /* Позу можно задать именем, смесью ['stand','sit',k] или объектом с числами. */
  const poseOf = (value, phase) => resolve(POSES, value || 'stand', POSES.stand, name => basePose(name, phase), ALIAS);
  const emotionOf = value => resolve(EMOTIONS, value || 'neutral', EMOTIONS.neutral, null, EMO_ALIAS);
  function armOf(value, time, seed) {
    if (Array.isArray(value) && typeof value[0] === 'string') {
      const a = armOf(value[0], time, seed), b = armOf(value[1], time, seed), k = clamp(num(value[2], .5));
      return a && b ? [lerp(a[0], b[0], k), lerp(a[1], b[1], k)] : (a || b);
    }
    if (value && typeof value === 'object' && !Array.isArray(value)) return [num(value.a, 6), num(value.b, 10)];
    const g = ARMS[value];
    if (!g) { if (typeof value === 'string' && SE.note) SE.note('Неизвестный жест руки «' + value + '». Доступные: ' + Object.keys(ARMS).join(', ')); return null; }
    const w = g[2] ? Math.sin(time * g[2].speed + seed) * g[2].wave : 0;
    return [g[0] + w, g[1] + w * .6];
  }

  /* ---------- внешность ---------- */
  const HAIRS = ['short', 'messy', 'spiky', 'long', 'bob', 'ponytail', 'bun', 'braid', 'curly', 'bald', 'afro', 'parted'];
  const TOPS = ['shirt', 'tshirt', 'tunic', 'coat', 'jacket', 'dress', 'robe', 'armor', 'hoodie', 'suit', 'cloak', 'vest', 'sweater', 'uniform', 'rags'];
  function colorIn(value, fallback) { const m = String(value || '').match(/#[0-9a-fA-F]{3,8}\b/); return m ? m[0].slice(0, 7) : fallback; }
  function part(value, types, defType, defColor) {
    if (value && typeof value === 'object') { const key = value.type || value.style; return {type: types.includes(key) ? key : defType, color: colorIn(value.color, defColor)}; }   // причёска приходит как {style, color}
    const s = String(value || '').toLowerCase();
    return {type: types.find(t => s.includes(t)) || defType, color: colorIn(s, defColor)};
  }
  function seedOf(s) { let h = 7; for (const ch of String(s)) h = (h * 31 + ch.charCodeAt(0)) % 100003; return h; }
  /* Случайный, но детерминированный прохожий: extra(seed). */
  function extraLook(seed) {
    const r = i => rand(seed, i), pick = (list, i) => list[Math.floor(r(i) * list.length) % list.length];
    const pal = state.pal || {};
    return normalizeLook({
      build: pick(['average', 'average', 'slim', 'broad', 'elder'], 1), skin: pick(['#e8b796', '#d49a78', '#c48563', '#f0c9a8', '#a8694a'], 2),
      hair: {style: pick(['short', 'messy', 'long', 'bob', 'bun', 'ponytail', 'bald', 'parted'], 3), color: pick(['#2e2a33', '#5a3a26', '#8a5a34', '#b9b3ad', '#1f1b22', '#c08a4a'], 4)},
      top: {type: pick(['shirt', 'tunic', 'coat', 'dress', 'vest', 'sweater'], 5), color: lib.mix(pick([pal.secondary, pal.primary, pal.surface, '#8a7f9a', '#6f8a7a', '#9a7a62'].filter(Boolean), 6), '#808080', .25)},
      bottom: {type: 'pants', color: lib.mix(pal.shadow || '#3a3550', '#6a6470', r(7) * .5)}, facial: r(8) > .75 ? 'beard' : 'none', headwear: r(9) > .8 ? 'hat' : 'none',
    }, 'extra' + seed);
  }
  function normalizeLook(look, id) {
    look = look && typeof look === 'object' ? look : {};
    const pal = state.pal || {}, seed = seedOf(id || look.name || 'actor');
    const build = BUILDS[look.build] ? look.build : 'average';
    const hair = part(look.hair, HAIRS, 'short', '#3a2f3c'); hair.style = hair.type;
    const top = part(look.top, TOPS, 'shirt', pal.primary || '#b9a6a2');
    const bottom = part(look.bottom, ['pants', 'skirt', 'shorts', 'none'], 'pants', '#3d3a52');
    const list = v => (Array.isArray(v) ? v : String(v || '').split(/[,;\s]+/)).map(s => String(s).toLowerCase()).filter(Boolean);
    return {
      id: id || 'actor', seed, build, dims: BUILDS[build], height: clamp(num(look.height, HEIGHT[build] || 1), .3, 1.6),
      skin: colorIn(look.skin, '#e2b08e'), hair, top, bottom,
      shoes: colorIn(look.shoes, '#2a2630'), eyes: colorIn(look.eyes, '#2b2330'),
      facial: ['beard', 'mustache', 'stubble', 'longbeard'].find(f => String(look.facial || '').toLowerCase().includes(f)) || 'none',
      facialColor: colorIn(look.facialColor, hair.color),
      headwear: ['hat', 'cap', 'hood', 'helmet', 'crown', 'kerchief', 'beanie', 'wizard', 'headband'].find(f => String(look.headwear || '').toLowerCase().includes(f)) || 'none',
      headwearColor: colorIn(look.headwearColor || look.headwear, top.color),
      accessories: list(look.accessories || look.accessory), accent: colorIn(look.accent, pal.accent || '#ffd166'),
      sleeves: look.sleeves === 'short' || ['tshirt', 'vest', 'rags'].includes(top.type) ? 'short' : 'long',
      female: /f|ж|w/i.test(String(look.gender || '')) || ['dress'].includes(top.type) || ['long', 'bob', 'ponytail', 'bun', 'braid'].includes(hair.style),
      color: colorIn(look.color, null),
    };
  }

  /* ---------- решение скелета ---------- */
  function solve(look, o, time) {
    /* Моушн-дизайн: голова крупнее — лицо читается на общем плане без контура. */
    const d = (o.style || state.style) === 'flat' ? (look.flatDims || (look.flatDims = Object.assign({}, look.dims, {head: look.dims.head * 1.14}))) : look.dims;
    const W = state.W, Hh = state.H, face = num(o.face, 1) < 0 ? -1 : 1;
    const h = num(o.h, num(o.scale, 1) * Hh * .34) * look.height, seed = look.seed;
    const P = Object.assign({}, poseOf(o.pose, o.travel !== undefined ? num(o.travel) / (.36 * h || 1) : num(o.phase, time * 1.5)));
    const still = !!o.still, breath = still ? 0 : Math.sin(time * 1.7 + seed) * .5 + .5;
    const lean = num(P.lean) + num(o.lean) * 30 + num(d.stoop) + (still ? 0 : Math.sin(time * 1.1 + seed * 1.3) * .5);
    const hipY = num(P.hipY, .497) - clamp(num(o.crouch), 0, 1) * .2, hipX = num(P.hipX);
    const torso = d.sh - d.hip, la = lean * RAD;
    const hip = [hipX, hipY], sc = [hipX + Math.sin(la) * torso, hipY + Math.cos(la) * torso + breath * .004];
    const ha = (lean * .45 + num(P.head) + num(o.headTilt) * 30) * RAD;
    const neckTop = [sc[0] + Math.sin(ha) * d.neck, sc[1] + Math.cos(ha) * d.neck];
    const head = [neckTop[0] + Math.sin(ha) * d.head * .92, neckTop[1] + Math.cos(ha) * d.head * .92];
    const shA = [sc[0] - d.shW * .72, sc[1] - .02], shB = [sc[0] + d.shW * .78, sc[1] - .016];
    const toBody = pt => [face * (pt[0] - num(o.x, W / 2)) / h, (num(o.y, Hh * .8) - pt[1]) / h];
    function armJoints(sh, spec, fallback, phaseSeed, near) {
      let target = null, ang = null;
      if (Array.isArray(spec) && typeof spec[0] === 'number') target = toBody(spec);
      else if (spec !== undefined && spec !== null) ang = armOf(spec, time, seed + phaseSeed);
      if (!target && !ang) ang = fallback;
      if (target) {
        const r = lib.ik2(sh[0], sh[1], target[0], target[1], d.upper, d.fore, sh[0] - .12, sh[1] - .3);
        return {elbow: [r.jx, r.jy], hand: [r.ex, r.ey]};
      }
      const u = (ang[0] + lean * .25) * RAD, f = (ang[0] + ang[1] + lean * .25) * RAD;
      const elbow = [sh[0] + Math.sin(u) * d.upper, sh[1] - Math.cos(u) * d.upper];
      return {elbow, hand: [elbow[0] + Math.sin(f) * d.fore, elbow[1] - Math.cos(f) * d.fore]};
    }
    const gest = o.gesture ? [o.gesture, o.gesture] : [o.arm, o.arm2];
    const armA = armJoints(shA, gest[0], P.aA, 0, true), armB = armJoints(shB, gest[1], P.aB, 2.1, false);
    const thigh = d.hip * .5 - .0165, footH = .035;
    function legJoints(hx, spec, kneel) {
      const fx = num(spec[0]), fy = num(spec[1]);
      const ankle = [fx, fy + footH];
      const r = lib.ik2(hx, hipY, ankle[0], ankle[1], thigh, thigh, (hx + ankle[0]) / 2 + .3, (hipY + ankle[1]) / 2 + (kneel ? -.3 : 0));
      return {knee: [r.jx, r.jy], ankle: [r.ex, r.ey], toe: [r.ex + .075, Math.max(fy, r.ey - footH) + .012 + fy * .2]};
    }
    const legA = legJoints(hipX - .022, P.fA || [-.035, 0], P.kneeA), legB = legJoints(hipX + .024, P.fB || [.04, 0], false);
    /* Перевод в координаты холста с учётом разворота и положения «лёжа». */
    const rot = num(P.rot) * RAD, ox = num(o.x, W / 2), oy = num(o.y, Hh * .8), cr = Math.cos(rot), sr = Math.sin(rot);
    /* «Лёжа»: тело повёрнуто на спину, центр тела над точкой (x, y), спина касается земли. */
    const C = pt => { const bx = pt[0] + (P.rot ? .085 : 0), by = pt[1] - (P.rot ? .5 : 0); const rx = bx * cr - by * sr, ry = bx * sr + by * cr; return [ox + face * rx * h, oy - ry * h]; };
    const J = {
      hip: C(hip), chest: C(sc), neck: C(neckTop), head: C(head), shA: C(shA), shB: C(shB),
      elbowA: C(armA.elbow), handA: C(armA.hand), elbowB: C(armB.elbow), handB: C(armB.hand),
      hipA: C([hipX - .022, hipY]), hipB: C([hipX + .024, hipY]),
      kneeA: C(legA.knee), ankleA: C(legA.ankle), toeA: C(legA.toe), kneeB: C(legB.knee), ankleB: C(legB.ankle), toeB: C(legB.toe),
    };
    /* Лицо: эмоция, моргание, взгляд, речь. */
    const E = Object.assign({}, emotionOf(o.emotion));
    const blinkPhase = ((time + (seed % 17) * .37) / 3.4) % 1;
    const blinking = !still && (blinkPhase < .04 || (seed % 3 === 0 && blinkPhase > .1 && blinkPhase < .13));
    if (o.eyes === 'closed' || blinking) E.eye = 0;
    E.open = clamp(num(E.open) + clamp(num(o.talk), 0, 1) * .55);
    let look2 = [E.lookUp ? .5 : 0, E.lookUp ? -.6 : 0];
    if (o.lookAt === 'camera') look2 = [-.55, 0];
    else if (Array.isArray(o.lookAt)) { const dx = face * (o.lookAt[0] - J.head[0]), dy = o.lookAt[1] - J.head[1], n = Math.hypot(dx, dy) || 1; look2 = [clamp(dx / n, -1, 1), clamp(dy / n, -1, 1)]; }
    return {J, E, look2, h, face, d, P, rotated: !!P.rot, headAngle: ha - rot, time, breath, alpha: num(o.alpha, 1), tint: o.tint || null, shadow: o.shadow !== false};
  }
  function anchors(s) {
    const J = s.J, r = s.d.head * s.h, pt = p => ({x: p[0], y: p[1]});
    return {
      head: {x: J.head[0], y: J.head[1], r}, top: J.head[1] - r, hand: pt(J.handA), hand2: pt(J.handB), elbow: pt(J.elbowA), elbow2: pt(J.elbowB),
      chest: pt(J.chest), hip: pt(J.hip), neck: pt(J.neck), foot: pt(J.ankleA), foot2: pt(J.ankleB), knee: pt(J.kneeA), knee2: pt(J.kneeB),
      eye: {x: J.head[0] + s.face * r * .3, y: J.head[1] - r * .05}, mouth: {x: J.head[0] + s.face * r * .25, y: J.head[1] + r * .5}, h: s.h, face: s.face,
    };
  }

  const renderers = {};
  function makeActor(look, id) {
    const norm = normalizeLook(look, id);
    return {
      id: norm.id, look: norm,
      /* draw(g, {x, y, h, face, pose, phase, travel, gesture, arm, arm2, emotion, talk, lookAt, lean, crouch, headTilt, alpha, tint, shadow, still}) */
      draw(g, o) {
        o = o || {};
        const s = solve(norm, o, state.time);
        const render = renderers[o.style || state.style] || renderers.vector;
        g.save();
        try {
          if (s.alpha < 1) g.globalAlpha *= clamp(s.alpha);
          if (s.shadow && !s.tint) lib.shadow(g, (s.J.ankleA[0] + s.J.ankleB[0]) / 2, num(o.y, state.H * .8) + (state.pixel ? 0 : s.h * .012), s.h * (s.rotated ? .42 : .17), s.h * .028, .26);
          render(g, norm, s);
        } finally { g.restore(); }
        return anchors(s);
      },
      /* Фаза шага по пройденному пути: стопы не скользят. */
      stride(h) { return .36 * num(h, state.H * .34) * norm.height; },
    };
  }
  Object.assign(SE, {BUILDS, POSES, ARMS, EMOTIONS, CYCLES, HAIRS, TOPS, normalizeLook, extraLook, solve, anchors, renderers, makeActor, seedOf, poseOf, emotionOf});
})();
