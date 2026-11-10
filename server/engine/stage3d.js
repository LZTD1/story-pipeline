/* Story Engine · stage3d — настоящая 3D-сцена (three.js) внутри общего 2D-кадра.
   Сцена один раз строит мир в env.stage3d(build), каждый кадр задаёт положения из t и вызывает env.render3d().
   Готовое 3D-изображение кладётся в основной холст; поверх можно рисовать 2D-интерфейс через g. */
(() => {
  'use strict';
  const {lib, state, num} = SE, {clamp} = lib, RAD = Math.PI / 180;
  const T = typeof THREE !== 'undefined' ? THREE : null;
  let renderer = null, glCanvas = null, failure = null;
  const stages = new Map();
  let current = null, target = null;

  function ensureRenderer(canvas) {
    if (renderer || failure || SE.headless) return;
    try {
      const scale = clamp(Math.round((+canvas.getAttribute('width') || 540) / 540), 1, 4);
      glCanvas = document.createElement('canvas');
      renderer = new T.WebGLRenderer({canvas: glCanvas, antialias: true, alpha: false, preserveDrawingBuffer: true, powerPreference: 'high-performance'});
      renderer.setPixelRatio(1); renderer.setSize(540 * scale, 960 * scale, false);
      renderer.outputEncoding = T.sRGBEncoding; renderer.shadowMap.enabled = true; renderer.shadowMap.type = T.PCFSoftShadowMap;
    } catch (error) { failure = error || new Error('WebGL'); renderer = null; }
  }
  const col = c => new T.Color(lib.mix(c || '#888888', c || '#888888', 0));
  function mat(color, o) {
    o = o || {};
    const params = {color: col(color)};
    if (o.opacity !== undefined && o.opacity < 1) { params.transparent = true; params.opacity = o.opacity; }
    if (o.emissive) { params.emissive = col(o.emissive); params.emissiveIntensity = num(o.glow, 1); }
    if (o.toon) return new T.MeshToonMaterial(params);
    if (o.basic) return new T.MeshBasicMaterial({color: params.color, transparent: !!params.transparent, opacity: num(params.opacity, 1)});
    params.roughness = num(o.rough, .82); params.metalness = num(o.metal, 0); params.flatShading = !!o.flat;
    return new T.MeshStandardMaterial(params);
  }
  function place(obj, o) {
    o = o || {};
    if (o.pos) obj.position.set(num(o.pos[0]), num(o.pos[1]), num(o.pos[2]));
    if (o.rot) obj.rotation.set(num(o.rot[0]) * RAD, num(o.rot[1]) * RAD, num(o.rot[2]) * RAD);
    if (o.scale !== undefined) { if (Array.isArray(o.scale)) obj.scale.set(num(o.scale[0], 1), num(o.scale[1], 1), num(o.scale[2], 1)); else obj.scale.setScalar(num(o.scale, 1)); }
    if (o.name) obj.name = o.name;
    return obj;
  }
  function mesh(geometry, color, o) {
    o = o || {};
    const m = new T.Mesh(geometry, color && color.isMaterial ? color : mat(color, o));
    m.castShadow = o.cast !== false; m.receiveShadow = o.receive !== false;
    return place(m, o);
  }
  /* Набор готовых деталей. Всё возвращает объект three.js — его добавляют в scene или group. */
  const kit = {
    mat,
    box: (w, h, d, color, o) => mesh(new T.BoxGeometry(w, h, d), color, o),
    sphere: (r, color, o) => mesh(new T.SphereGeometry(r, 24, 16), color, o),
    cyl: (rTop, rBottom, h, color, o) => mesh(new T.CylinderGeometry(rTop, rBottom, h, 20), color, o),
    cone: (r, h, color, o) => mesh(new T.ConeGeometry(r, h, (o && o.sides) || 16), color, o),
    capsule: (r, len, color, o) => mesh(new T.CapsuleGeometry(r, len, 4, 12), color, o),
    torus: (r, tube, color, o) => mesh(new T.TorusGeometry(r, tube, 10, 28), color, o),
    plane: (w, d, color, o) => { const m = mesh(new T.PlaneGeometry(w, d), color, Object.assign({cast: false}, o)); m.rotation.x = -Math.PI / 2; return place(m, {pos: o && o.pos}); },
    ground: (size, color, o) => { const m = mesh(new T.PlaneGeometry(size || 80, size || 80), color, Object.assign({cast: false, rough: 1}, o)); m.rotation.x = -Math.PI / 2; return m; },
    group: (...children) => { const g = new T.Group(); children.flat().forEach(c => c && g.add(c)); return g; },
    place,
    /* Свет: ключевой (с тенями), заполняющий небесный и контровой. */
    lights(scene, o) {
      o = Object.assign({key: '#fff1d6', keyPower: .82, sky: '#b9c9ff', groundColor: '#3a3340', fill: .4, rim: null, rimPower: .5, dir: [5, 9, 6], shadows: true, area: 14}, o || {});
      const hemi = new T.HemisphereLight(col(o.sky), col(o.groundColor), o.fill); scene.add(hemi);
      const key = new T.DirectionalLight(col(o.key), o.keyPower); key.position.set(o.dir[0], o.dir[1], o.dir[2]);
      if (o.shadows) { key.castShadow = true; key.shadow.mapSize.set(2048, 2048); const c = key.shadow.camera; c.left = c.bottom = -o.area; c.right = c.top = o.area; c.near = .5; c.far = 60; key.shadow.bias = -.0012; key.shadow.normalBias = .06; }
      scene.add(key); scene.add(key.target);
      let rim = null;
      if (o.rim) { rim = new T.DirectionalLight(col(o.rim), o.rimPower); rim.position.set(-o.dir[0], o.dir[1] * .6, -o.dir[2]); scene.add(rim); }
      return {hemi, key, rim};
    },
    /* Точечный свет: лампа, костёр, экран. */
    lamp(color, power, distance, o) { const l = new T.PointLight(col(color), num(power, 1.2), num(distance, 9), 2); return place(l, o); },
    sky(scene, top, bottom) {
      if (!bottom || typeof document === 'undefined') { scene.background = col(top); return; }
      const c = document.createElement('canvas'); c.width = 4; c.height = 256;
      const g = c.getContext('2d'), grd = g.createLinearGradient(0, 0, 0, 256);
      grd.addColorStop(0, top); grd.addColorStop(1, bottom); g.fillStyle = grd; g.fillRect(0, 0, 4, 256);
      const tex = new T.CanvasTexture(c); tex.encoding = T.sRGBEncoding; scene.background = tex;
    },
    fog(scene, color, near, far) { scene.fog = new T.Fog(col(color), num(near, 12), num(far, 60)); },
    tree(h, leaf, trunk, o) {
      h = num(h, 3);
      return place(kit.group(kit.cyl(h * .05, h * .075, h * .45, trunk || '#6b4a35', {pos: [0, h * .225, 0]}),
        kit.sphere(h * .3, leaf || '#4f8a4a', {pos: [0, h * .62, 0], flat: true}), kit.sphere(h * .22, leaf || '#4f8a4a', {pos: [h * .16, h * .82, h * .05], flat: true}), kit.sphere(h * .2, leaf || '#4f8a4a', {pos: [-h * .17, h * .78, -h * .04], flat: true})), o);
    },
    pine(h, leaf, trunk, o) {
      h = num(h, 4);
      return place(kit.group(kit.cyl(h * .04, h * .06, h * .3, trunk || '#5a4030', {pos: [0, h * .15, 0]}),
        kit.cone(h * .3, h * .45, leaf || '#2f5d50', {pos: [0, h * .45, 0], sides: 9, flat: true}), kit.cone(h * .23, h * .4, leaf || '#2f5d50', {pos: [0, h * .68, 0], sides: 9, flat: true}), kit.cone(h * .15, h * .32, leaf || '#2f5d50', {pos: [0, h * .86, 0], sides: 9, flat: true})), o);
    },
    rock(size, color, o) { const m = mesh(new T.DodecahedronGeometry(num(size, .6), 0), color || '#77788a', Object.assign({flat: true}, o)); m.scale.y = .7; return m; },
    bush(size, color, o) { size = num(size, .6); return place(kit.group(kit.sphere(size, color || '#4f8a4a', {pos: [0, size * .7, 0], flat: true}), kit.sphere(size * .7, color || '#4f8a4a', {pos: [size * .7, size * .5, .1], flat: true}), kit.sphere(size * .65, color || '#4f8a4a', {pos: [-size * .7, size * .45, -.1], flat: true})), o); },
    house(o) {
      o = Object.assign({w: 4, h: 2.6, d: 4, wall: '#b08968', roof: '#7a3b2e', door: '#4a3324', windows: '#ffd98a'}, o || {});
      const glass = o.windows;                         /* слово window в коде сцен запрещено проверкой, поэтому параметр — windows */
      const roof = mesh(new T.ConeGeometry(Math.hypot(o.w, o.d) * .62, o.h * .7, 4), o.roof, {flat: true, pos: [0, o.h + o.h * .35, 0], rot: [0, 45, 0]});
      return place(kit.group(kit.box(o.w, o.h, o.d, o.wall, {pos: [0, o.h / 2, 0]}), roof,
        kit.box(o.w * .22, o.h * .62, .08, o.door, {pos: [0, o.h * .31, o.d / 2 + .02]}),
        kit.box(o.w * .2, o.h * .26, .06, glass, {pos: [o.w * .3, o.h * .6, o.d / 2 + .02], emissive: glass, glow: .7}), kit.box(o.w * .2, o.h * .26, .06, glass, {pos: [-o.w * .3, o.h * .6, o.d / 2 + .02], emissive: glass, glow: .7})), o);
    },
    campfire(o) {
      const g = kit.group();
      for (let i = 0; i < 4; i++) g.add(kit.cyl(.07, .07, .8, '#5a3a26', {pos: [0, .08, 0], rot: [90, i * 45, 0]}));
      const flames = [kit.cone(.24, .78, '#ff6a1f', {pos: [0, .47, 0], emissive: '#ff4a12', glow: 1.3, cast: false, sides: 7}), kit.cone(.17, .56, '#ffb22e', {pos: [.13, .36, .12], emissive: '#ffa01f', glow: 1.5, cast: false, sides: 7}), kit.cone(.13, .44, '#ffe27a', {pos: [-.12, .3, .16], emissive: '#ffd24a', glow: 1.7, cast: false, sides: 7})];
      flames.forEach(f => g.add(f));
      const light = kit.lamp('#ff9a4a', 1.6, 11, {pos: [0, .7, 0]}); g.add(light);
      g.userData.animate = t => { flames.forEach((f, i) => { f.scale.set(1 + Math.sin(t * (9 + i * 4)) * .1, 1 + Math.sin(t * (11 + i * 3) + i) * .16, 1 + Math.cos(t * 8 + i) * .1); f.rotation.z = Math.sin(t * 6 + i) * .08; }); light.intensity = 1.5 + Math.sin(t * 13) * .2 + Math.sin(t * 7.3) * .15; };
      return place(g, o);
    },
    cloud(size, color, o) { size = num(size, 1.5); return place(kit.group(kit.sphere(size * .5, color || '#ffffff', {pos: [0, 0, 0], cast: false}), kit.sphere(size * .38, color || '#ffffff', {pos: [size * .5, -.05 * size, 0], cast: false}), kit.sphere(size * .34, color || '#ffffff', {pos: [-size * .5, -.08 * size, .1], cast: false})), o); },
    actor: ref => actor3d(ref),
  };

  /* ---------- 3D-персонаж: тот же скелет и те же позы, что в 2D ---------- */
  function actor3d(ref) {
    const base = SE.getActor(ref);
    const look = base.look, d = look.dims, H = 1.75 * look.height, group = new T.Group(), body = new T.Group();
    group.add(body);
    const M = (c, o) => mat(c, Object.assign({rough: .78}, o)), skin = M(look.skin), top = M(look.top.color), topDark = M(lib.shade(look.top.color, -.18));
    const pantsColor = look.bottom.type === 'pants' ? look.bottom.color : look.skin, leg = M(pantsColor), shoe = M(look.shoes), hairM = M(look.hair.color), dark = M('#2a2028', {rough: .5});
    const seg = (r, m) => { const s = new T.Mesh(new T.CapsuleGeometry(r, 1, 4, 10), m); s.castShadow = true; s.userData.r = r; body.add(s); return s; };
    const ball = (r, m) => { const s = new T.Mesh(new T.SphereGeometry(r, 16, 12), m); s.castShadow = true; body.add(s); return s; };
    const armR = d.arm * H * .64, legR = d.legw * H * .66, longSleeve = look.sleeves === 'long';
    const parts = {
      torso: seg(d.shW * H * 1.08, top), uaA: seg(armR, top), faA: seg(armR * .9, longSleeve ? top : skin), uaB: seg(armR, top), faB: seg(armR * .9, longSleeve ? top : skin),
      thA: seg(legR, leg), shA: seg(legR * .9, leg), thB: seg(legR, leg), shB: seg(legR * .9, leg),
      handA: ball(armR * 1.25, skin), handB: ball(armR * 1.25, skin), neck: seg(d.head * H * .3, skin),
    };
    parts.torso.scale.z = .7;
    const foot = () => { const f = new T.Mesh(new T.BoxGeometry(legR * 1.9, legR * 1.3, legR * 4.2), shoe); f.castShadow = true; body.add(f); return f; };
    parts.footA = foot(); parts.footB = foot();
    /* подол: платье, мантия, туника, юбка */
    const skirtLen = num({tunic: .1, coat: .18, dress: .27, robe: .43, cloak: .4}[look.top.type], look.bottom.type === 'skirt' ? .2 : 0) * H;
    let skirt = null;
    if (skirtLen > .05) { skirt = new T.Mesh(new T.CylinderGeometry(d.shW * H * .8, d.shW * H * (1.05 + skirtLen / H * 1.6), skirtLen, 16, 1, true), look.bottom.type === 'skirt' && !['dress', 'robe'].includes(look.top.type) ? M(look.bottom.color) : topDark); skirt.material.side = T.DoubleSide; skirt.castShadow = true; body.add(skirt); }
    /* голова */
    const head = new T.Group(), hr = d.head * H * 1.12; body.add(head);
    const skull = new T.Mesh(new T.SphereGeometry(hr, 24, 18), skin); skull.castShadow = true; skull.scale.set(.94, 1, .96); head.add(skull);
    const style = look.hair.style, wear = look.headwear;
    if (style !== 'bald' && !['helmet', 'hood', 'kerchief', 'beanie'].includes(wear)) {
      const cap = new T.Mesh(new T.SphereGeometry(hr * 1.06, 20, 14, 0, Math.PI * 2, 0, Math.PI * .56), hairM); cap.rotation.x = -.42; cap.castShadow = true; head.add(cap);
      if (['long', 'bob', 'braid', 'ponytail'].includes(style)) { const len = hr * (style === 'bob' ? 1.3 : 2.4), back = new T.Mesh(new T.CapsuleGeometry(hr * (style === 'ponytail' || style === 'braid' ? .28 : .7), len, 4, 10), hairM); back.position.set(0, -len * .45, -hr * .62); back.scale.z = .5; back.castShadow = true; head.add(back); }
      if (style === 'bun') { const b = new T.Mesh(new T.SphereGeometry(hr * .4, 12, 10), hairM); b.position.set(0, hr * .85, -hr * .55); head.add(b); }
      if (style === 'afro' || style === 'curly') { const b = new T.Mesh(new T.SphereGeometry(hr * (style === 'afro' ? 1.45 : 1.18), 16, 12), hairM); b.position.set(0, hr * .3, -hr * .2); head.add(b); }
      if (style === 'spiky' || style === 'messy') for (let i = 0; i < 5; i++) { const sp = new T.Mesh(new T.ConeGeometry(hr * .26, hr * (style === 'spiky' ? .8 : .5), 6), hairM); sp.position.set((i - 2) * hr * .36, hr * 1.02, hr * .1 - Math.abs(i - 2) * hr * .12); sp.rotation.z = -(i - 2) * .3; head.add(sp); }
    }
    const wc = M(look.headwearColor);
    if (wear === 'hat' || wear === 'wizard') { const brim = new T.Mesh(new T.CylinderGeometry(hr * 1.5, hr * 1.5, hr * .08, 24), wc); brim.position.y = hr * .62; head.add(brim); const crown = wear === 'wizard' ? new T.Mesh(new T.ConeGeometry(hr * .8, hr * 2, 16), wc) : new T.Mesh(new T.CylinderGeometry(hr * .72, hr * .8, hr * .8, 20), wc); crown.position.y = hr * (wear === 'wizard' ? 1.6 : 1.02); crown.castShadow = true; head.add(crown); }
    else if (['helmet', 'beanie', 'cap', 'kerchief', 'hood'].includes(wear)) { const dome = new T.Mesh(new T.SphereGeometry(hr * 1.1, 20, 14, 0, Math.PI * 2, 0, Math.PI * (wear === 'hood' || wear === 'kerchief' ? .7 : .52)), wear === 'helmet' ? M(look.headwearColor, {metal: .6, rough: .4}) : wc); dome.rotation.x = wear === 'cap' ? -.15 : -.35; dome.castShadow = true; head.add(dome); if (wear === 'cap') { const v = new T.Mesh(new T.BoxGeometry(hr * 1.3, hr * .08, hr * .9), wc); v.position.set(0, hr * .35, hr * 1.2); head.add(v); } }
    else if (wear === 'crown') { const c = new T.Mesh(new T.CylinderGeometry(hr * .72, hr * .66, hr * .42, 8, 1, true), M(look.accent, {metal: .7, rough: .3})); c.material.side = T.DoubleSide; c.position.y = hr * .95; head.add(c); }
    const eyeGeo = new T.SphereGeometry(hr * .13, 12, 10), eyes = [-1, 1].map(sx => { const e = new T.Mesh(eyeGeo, dark); e.position.set(sx * hr * .34, hr * .08, hr * .86); head.add(e); return e; });
    const brows = [-1, 1].map(sx => { const b = new T.Mesh(new T.BoxGeometry(hr * .34, hr * .07, hr * .06), M(lib.shade(look.hair.color, -.3))); b.position.set(sx * hr * .34, hr * .36, hr * .9); head.add(b); return b; });
    const mouth = new T.Mesh(new T.SphereGeometry(hr * .2, 12, 8), M('#4a1a26', {rough: .6})); mouth.position.set(0, -hr * .42, hr * .86); mouth.scale.set(1, .2, .3); head.add(mouth);
    const smile = new T.Mesh(new T.TorusGeometry(hr * .26, hr * .035, 6, 14, Math.PI), dark); smile.position.set(0, -hr * .3, hr * .88); head.add(smile);
    if (['beard', 'longbeard'].includes(look.facial)) { const b = new T.Mesh(new T.SphereGeometry(hr * .78, 16, 12, 0, Math.PI * 2, Math.PI * .5, Math.PI * .5), M(look.facialColor)); b.position.set(0, -hr * .2, hr * .28); b.scale.set(1, look.facial === 'longbeard' ? 1.9 : 1.15, .9); head.add(b); }
    if (look.accessories.some(a => a.includes('cape')) || look.top.type === 'cloak') { const cape = new T.Mesh(new T.PlaneGeometry(d.shW * H * 2.3, H * .5), M(look.top.type === 'cloak' ? lib.shade(look.top.color, -.15) : look.accent)); cape.material.side = T.DoubleSide; cape.castShadow = true; cape.userData.cape = true; body.add(cape); parts.cape = cape; }
    const up = new T.Vector3(0, 1, 0), a3 = new T.Vector3(), b3 = new T.Vector3(), dir = new T.Vector3();
    function link(m, p0, p1) {
      a3.set(p0[0], p0[1], p0[2]); b3.set(p1[0], p1[1], p1[2]); dir.subVectors(b3, a3);
      const len = Math.max(1e-4, dir.length());
      m.position.copy(a3).addScaledVector(dir, .5); m.quaternion.setFromUnitVectors(up, dir.normalize()); m.scale.y = Math.max(.05, len);
    }
    const world = new T.Vector3();
    const handle = {
      group, look, height: H,
      /* pose({x, z, y, heading, pose, phase, travel, gesture, arm, arm2, emotion, talk, lean, crouch, headTilt, scale}) — вызывать каждый кадр.
         heading: 0 — лицом к камере (+Z), 90 — вправо (+X), -90 — влево, 180 — спиной. */
      pose(o) {
        o = o || {};
        const scale = num(o.scale, 1), S = SE.solve(look, Object.assign({}, o, {x: 0, y: 0, h: 1, face: 1, travel: o.travel !== undefined ? num(o.travel) / (H * scale) : undefined, arm: Array.isArray(o.arm) && typeof o.arm[0] === 'number' ? undefined : o.arm, arm2: Array.isArray(o.arm2) && typeof o.arm2[0] === 'number' ? undefined : o.arm2, lookAt: null}), state.time);
        const J = S.J, sx = d.shW * H * .92, hx = .05 * H, P = (pt, side) => [side, -pt[1] * H, pt[0] * H];
        group.position.set(num(o.x), num(o.y), num(o.z)); group.rotation.y = num(o.heading, 0) * RAD; group.scale.setScalar(scale);
        link(parts.torso, P(J.hip, 0), P(J.chest, 0)); link(parts.neck, P(J.chest, 0), P(J.neck, 0));
        link(parts.uaA, P(J.shA, sx), P(J.elbowA, sx * 1.12)); link(parts.faA, P(J.elbowA, sx * 1.12), P(J.handA, sx * 1.05));
        link(parts.uaB, P(J.shB, -sx), P(J.elbowB, -sx * 1.12)); link(parts.faB, P(J.elbowB, -sx * 1.12), P(J.handB, -sx * 1.05));
        link(parts.thA, P(J.hipA, hx), P(J.kneeA, hx)); link(parts.shA, P(J.kneeA, hx), P(J.ankleA, hx));
        link(parts.thB, P(J.hipB, -hx), P(J.kneeB, -hx)); link(parts.shB, P(J.kneeB, -hx), P(J.ankleB, -hx));
        const hA = P(J.handA, sx * 1.05), hB = P(J.handB, -sx * 1.05); parts.handA.position.set(hA[0], hA[1], hA[2]); parts.handB.position.set(hB[0], hB[1], hB[2]);
        for (const [f, ankle, toe, side] of [[parts.footA, J.ankleA, J.toeA, hx], [parts.footB, J.ankleB, J.toeB, -hx]]) { const p = P(ankle, side), q = P(toe, side); f.position.set(p[0], Math.max(legR * .65, (p[1] + q[1]) / 2 - legR * .2), (p[2] + q[2]) / 2); f.rotation.x = -Math.atan2(q[1] - p[1], q[2] - p[2]) * .6; }
        if (skirt) { const p = P(J.hip, 0); skirt.position.set(p[0], p[1] - skirtLen / 2 + .02 * H, p[2]); skirt.rotation.x = S.rotated ? Math.PI / 2 : 0; }
        if (parts.cape) { const p = P(J.chest, 0); parts.cape.position.set(0, p[1] - H * .26, p[2] - d.shW * H * .75); parts.cape.rotation.x = .12 + Math.sin(state.time * 1.7 + look.seed) * .05; }
        const hp = P(J.head, 0); head.position.set(hp[0], hp[1], hp[2]); head.rotation.set(S.headAngle, clamp(num(o.turn), -70, 70) * RAD, 0);
        const E = S.E, open = clamp(num(E.eye, 1), .08, 1.4);
        eyes.forEach((e, i) => e.scale.set(1, E.wink && i === 0 ? .1 : open, 1));
        brows.forEach((b, i) => { b.rotation.z = (i ? -1 : 1) * num(E.brow) * RAD; b.position.y = hr * (.36 + num(E.browY) * .12); });
        const op = num(E.open), curve = num(E.curve);
        mouth.visible = op > .12; mouth.scale.set(num(E.mw, 1), .25 + op * 1.1, .3);
        smile.visible = !mouth.visible; smile.rotation.z = curve >= 0 ? Math.PI : 0; smile.scale.set(num(E.mw, 1), Math.max(.15, Math.abs(curve)), 1); smile.position.y = -hr * (curve >= 0 ? .3 : .52);
        handle.S = S;
        return handle;
      },
      /* Мировая точка частей тела: 'head' | 'hand' | 'hand2' | 'chest' | 'top'. */
      point(name) {
        group.updateMatrixWorld(true);
        const src = name === 'hand' ? parts.handA : name === 'hand2' ? parts.handB : name === 'chest' ? parts.torso : head;
        src.getWorldPosition(world);
        if (name === 'top') world.y += hr * 1.25 * group.scale.y;
        return [world.x, world.y, world.z];
      },
    };
    handle.pose({});
    return handle;
  }

  function stageFor(index, build) {
    let st = stages.get(index);
    if (!st) {
      const scene = new T.Scene(), camera = new T.PerspectiveCamera(36, 540 / 960, .1, 300);
      camera.position.set(0, 1.7, 8); camera.lookAt(0, 1, 0);
      scene.background = col(state.pal.bg);
      const refs = (typeof build === 'function' ? build(T, scene, kit) : null) || {};
      let lit = false; scene.traverse(o => { if (o.isLight) lit = true; });
      if (!lit) kit.lights(scene, {});                       // сцена без света была бы чёрной
      const animated = []; scene.traverse(o => { if (o.userData && typeof o.userData.animate === 'function') animated.push(o); });
      st = {scene, camera, refs, animated};
      refs.scene = scene; refs.camera = camera;
      stages.set(index, st);
    }
    return st;
  }
  const api = {
    extend(env, index, g, canvas) {
      target = {g, canvas}; current = null;
      env.three = T; env.kit = kit;
      env.stage3d = build => { current = stageFor(index, build); return current.refs; };
      /* Камера. Надёжный способ — автокадрирование: cam3d({fit: [объекты], yaw, pitch, zoom, offset, fov}):
         камера сама встаёт так, чтобы перечисленные объекты целиком были в кадре. yaw — с какой стороны смотрим
         (0 — спереди, 90 — справа, -90 — слева, 180 — сзади), pitch — высота над горизонтом, zoom > 1 — ближе.
         Ручной способ: cam3d({pos: [x,y,z], look: [x,y,z], fov, roll}). */
      env.cam3d = o => {
        if (!current) throw new Error('Сначала вызовите env.stage3d(build)');
        o = o || {}; const c = current.camera;
        if (o.fov) { c.fov = clamp(num(o.fov, 36), 8, 100); c.updateProjectionMatrix(); }
        c.up.set(0, 1, 0);
        const targets = (Array.isArray(o.fit) ? o.fit : o.fit ? [o.fit] : []).filter(Boolean);
        if (targets.length) {
          const box = new T.Box3(), part = new T.Box3(), point = new T.Vector3();
          current.scene.updateMatrixWorld(true);
          for (const item of targets) {
            const obj = item.isObject3D ? item : item.group && item.group.isObject3D ? item.group : null;
            if (obj) { part.setFromObject(obj); if (!part.isEmpty()) box.union(part); }
            else if (Array.isArray(item)) box.expandByPoint(point.set(num(item[0]), num(item[1]), num(item[2])));
          }
          if (!box.isEmpty()) {
            const center = box.getCenter(new T.Vector3()), size = box.getSize(new T.Vector3());
            const radius = Math.max(.6, Math.hypot(size.x, size.y, size.z) / 2);
            const fovV = c.fov * RAD / 2, fovH = Math.atan(Math.tan(fovV) * c.aspect);
            const yaw = num(o.yaw, 20) * RAD, pitch = clamp(num(o.pitch, 10), -10, 80) * RAD;
            // Высокому объекту хватает вертикального угла, широкому нужен горизонтальный: берём большее расстояние.
            const wide = Math.max(size.x, size.z) / 2 + .3, tall = size.y / 2 + .3;
            const dist = Math.max(tall / Math.tan(fovV), wide / Math.tan(fovH), radius * .9) * 1.12 / clamp(num(o.zoom, 1), .3, 6);
            const off = o.offset || [0, 0, 0];
            center.x += num(off[0]); center.y += num(off[1]); center.z += num(off[2]);
            c.position.set(center.x + Math.sin(yaw) * Math.cos(pitch) * dist, Math.max(.35, center.y + Math.sin(pitch) * dist), center.z + Math.cos(yaw) * Math.cos(pitch) * dist);
            c.lookAt(center);
            if (o.roll) c.rotateZ(num(o.roll) * RAD);
            return c;
          }
        }
        if (o.pos) c.position.set(num(o.pos[0]), Math.max(.2, num(o.pos[1], 1.7)), num(o.pos[2], 8));
        const l = o.look || [0, 1, 0]; c.lookAt(num(l[0]), num(l[1], 1), num(l[2]));
        if (o.roll) c.rotateZ(num(o.roll) * RAD);
        return c;
      };
      /* Экранная точка для 2D-подписей и облачков: project([x,y,z]) → {x, y, visible}. */
      env.project = p => {
        if (!current) return {x: 270, y: 480, visible: false};
        const v = new T.Vector3(num(p[0]), num(p[1]), num(p[2])); current.camera.updateMatrixWorld(); v.project(current.camera);
        return {x: (v.x * .5 + .5) * 540, y: (-v.y * .5 + .5) * 960, visible: v.z > -1 && v.z < 1};
      };
      env.render3d = () => {
        if (!current) throw new Error('Сначала вызовите env.stage3d(build)');
        current.animated.forEach(o => o.userData.animate(state.time));
        if (SE.headless) { current.scene.updateMatrixWorld(true); SE.rendered3d = true; return; }
        ensureRenderer(target.canvas);
        if (!renderer) throw new Error('WebGL недоступен: 3D-стиль нельзя показать в этом браузере (' + String(failure && failure.message || failure).slice(0, 120) + ')');
        renderer.render(current.scene, current.camera);
        const g2 = target.g; g2.save(); g2.setTransform(1, 0, 0, 1, 0, 0); g2.globalAlpha = 1; g2.globalCompositeOperation = 'source-over';
        g2.drawImage(glCanvas, 0, 0, 540, 960); g2.restore();
      };
    },
    kit, stages,
  };
  SE.stage3d = api;
})();
