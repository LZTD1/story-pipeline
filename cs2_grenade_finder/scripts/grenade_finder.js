import { Instance, CSGrenadeType, CSInputs } from "cs_script/point_script";

// CS2 Workshop prototype: target-first grenade lineup finder.
// The Hammer map supplies an optional entity named gf_ghost_grenade.

const DT = 1 / 64;
const GRAVITY = 800;
const MAX_ERROR = 48;
const SEARCH_RADIUS = 768;
const SEARCH_STEP = 96;
const ANGLE_STEP = 12;
const SPEEDS = [700, 850, 1000, 1150, 1300];

const state = {
  active: false,
  target: undefined,
  grenade: "flash",
  result: [],
  ghost: undefined,
  lastMessage: "",
};

const TYPES = {
  flash: CSGrenadeType.FLASHBANG,
  he: CSGrenadeType.HE,
  smoke: CSGrenadeType.SMOKE,
  molotov: CSGrenadeType.MOLOTOV,
  incendiary: CSGrenadeType.INCENDIARY,
  decoy: CSGrenadeType.DECOY,
};

const v = (x, y, z) => ({ x, y, z });
const add = (a, b) => v(a.x + b.x, a.y + b.y, a.z + b.z);
const sub = (a, b) => v(a.x - b.x, a.y - b.y, a.z - b.z);
const mul = (a, n) => v(a.x * n, a.y * n, a.z * n);
const len = (a) => Math.sqrt(a.x * a.x + a.y * a.y + a.z * a.z);
const norm = (a) => { const n = len(a) || 1; return mul(a, 1 / n); };
const dist = (a, b) => len(sub(a, b));
const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));

function say(text) {
  state.lastMessage = String(text);
  Instance.Msg(`[grenade_finder] ${text}`);
  Instance.DebugScreenText({ text: state.lastMessage, x: 0.04, y: 0.08, duration: 2, color: { r: 120, g: 220, b: 255, a: 255 } });
}

function player() {
  const controllers = Instance.GetAllPlayerControllers();
  for (const controller of controllers) {
    const pawn = controller.GetPlayerPawn();
    if (pawn && pawn.IsAlive()) return pawn;
  }
  return undefined;
}

function forward(angles) {
  const pitch = angles.pitch * Math.PI / 180;
  const yaw = angles.yaw * Math.PI / 180;
  const cp = Math.cos(pitch);
  return v(cp * Math.cos(yaw), cp * Math.sin(yaw), -Math.sin(pitch));
}

function right(angles) {
  const yaw = (angles.yaw + 90) * Math.PI / 180;
  return v(Math.cos(yaw), Math.sin(yaw), 0);
}

function controlledGhostPosition(pawn) {
  const eye = pawn.GetEyePosition();
  const angles = pawn.GetEyeAngles();
  let position = state.ghostPosition || add(eye, mul(forward(angles), 180));
  const f = forward(angles);
  const r = right(angles);
  const up = v(0, 0, 1);
  const speed = pawn.IsInputPressed(CSInputs.WALK) ? 360 : 180;
  if (pawn.IsInputPressed(CSInputs.FORWARD)) position = add(position, mul(f, speed * DT));
  if (pawn.IsInputPressed(CSInputs.BACK)) position = add(position, mul(f, -speed * DT));
  if (pawn.IsInputPressed(CSInputs.LEFT)) position = add(position, mul(r, -speed * DT));
  if (pawn.IsInputPressed(CSInputs.RIGHT)) position = add(position, mul(r, speed * DT));
  if (pawn.IsInputPressed(CSInputs.JUMP)) position = add(position, mul(up, speed * DT));
  if (pawn.IsInputPressed(CSInputs.DUCK)) position = add(position, mul(up, -speed * DT));
  state.ghostPosition = position;
  return position;
}

function drawGhost(position) {
  if (state.ghost && state.ghost.IsValid()) {
    state.ghost.Move({ position });
  }
  Instance.DebugSphere({ center: position, radius: 10, duration: 0.1, color: { r: 255, g: 210, b: 30, a: 255 } });
}

function simulate(start, velocity, target) {
  let p = start;
  let vel = velocity;
  let best = dist(p, target);
  let time = 0;
  const path = [];
  for (let i = 0; i < 240; i += 1) {
    const next = add(p, mul(vel, DT));
    const hit = Instance.TraceSphere({ start: p, end: next, radius: 2, ignorePlayers: true });
    if (hit && hit.didHit) {
      const normal = hit.normal || v(0, 0, 1);
      vel = sub(vel, mul(normal, 2 * (vel.x * normal.x + vel.y * normal.y + vel.z * normal.z)));
      vel = mul(vel, 0.45);
      p = hit.end || p;
    } else {
      p = next;
    }
    vel = add(vel, v(0, 0, -GRAVITY * DT));
    path.push(p);
    best = Math.min(best, dist(p, target));
    time += DT;
    if (time > 4 || p.z < -10000) break;
  }
  return { error: best, time, path, end: p };
}

function search(target, pawn) {
  const base = pawn.GetAbsOrigin();
  const eyeZ = pawn.GetEyePosition().z - base.z;
  const found = [];
  for (let radius = 96; radius <= SEARCH_RADIUS; radius += SEARCH_STEP) {
    for (let yaw = 0; yaw < 360; yaw += ANGLE_STEP) {
      const radians = yaw * Math.PI / 180;
      const origin = add(target, v(Math.cos(radians) * radius, Math.sin(radians) * radius, 0));
      const start = add(origin, v(0, 0, eyeZ));
      const look = norm(sub(target, start));
      for (const speed of SPEEDS) {
        for (const jumpthrow of [false, true]) {
          const velocity = add(mul(look, speed), jumpthrow ? v(0, 0, 260) : v(0, 0, 0));
          const result = simulate(start, velocity, target);
          found.push({ origin, start, velocity, jumpthrow, error: result.error, time: result.time, path: result.path });
        }
      }
    }
  }
  found.sort((a, b) => a.error - b.error);
  return found.slice(0, 5);
}

function drawResult(result) {
  for (let i = 1; i < result.path.length; i += 2) {
    Instance.DebugLine({ start: result.path[i - 1], end: result.path[i], duration: 8, color: { r: 60, g: 255, b: 100, a: 255 } });
  }
  Instance.DebugSphere({ center: result.origin, radius: 18, duration: 8, color: { r: 60, g: 255, b: 100, a: 255 } });
}

function formatResult(result, index) {
  const yaw = Math.atan2(result.velocity.y, result.velocity.x) * 180 / Math.PI;
  const pitch = -Math.atan2(result.velocity.z, Math.sqrt(result.velocity.x ** 2 + result.velocity.y ** 2)) * 180 / Math.PI;
  return `${index + 1}: ${result.jumpthrow ? "JUMPTHROW" : "обычный"} | pos ${result.origin.x.toFixed(0)} ${result.origin.y.toFixed(0)} | view ${pitch.toFixed(1)} ${yaw.toFixed(1)} | ошибка ${result.error.toFixed(1)}u`;
}

Instance.RegisterCheatCommand("grenade_finder_start", () => {
  state.active = true;
  state.target = undefined;
  state.result = [];
  state.ghost = Instance.FindEntityByName("gf_ghost_grenade");
  say("режим полёта включён: W/S A/D Space/Ctrl; grenade_finder_target — сохранить цель");
});

Instance.RegisterCheatCommand("grenade_finder_target", () => {
  if (!state.ghostPosition) return say("сначала включи grenade_finder_start");
  state.target = state.ghostPosition;
  say(`цель сохранена: ${state.target.x.toFixed(0)} ${state.target.y.toFixed(0)} ${state.target.z.toFixed(0)}; команда grenade_finder_search flash`);
});

Instance.RegisterCheatCommand("grenade_finder_search", (args) => {
  const type = String(args || "flash").trim().split(/\s+/)[0].toLowerCase();
  if (!TYPES[type]) return say("тип: flash, he, smoke, molotov, incendiary, decoy");
  const pawn = player();
  if (!pawn || !state.target) return say("нужны живой игрок и сохранённая цель");
  state.grenade = type;
  say("ищу варианты; это может занять несколько секунд...");
  state.result = search(state.target, pawn);
  for (let i = 0; i < state.result.length; i += 1) {
    drawResult(state.result[i]);
    Instance.DebugScreenText({ text: formatResult(state.result[i], i), x: 0.04, y: 0.14 + i * 0.035, duration: 12, color: { r: 80, g: 255, b: 120, a: 255 } });
  }
  say(state.result[0] && state.result[0].error <= MAX_ERROR ? "готово: лучший вариант отмечен зелёным" : "точного варианта не найдено; попробуй другую цель");
});

Instance.RegisterCheatCommand("grenade_finder_test", (args) => {
  const index = clamp(Number.parseInt(String(args || "0"), 10) || 0, 0, state.result.length - 1);
  const result = state.result[index];
  const pawn = player();
  if (!result || !pawn) return say("сначала выполни grenade_finder_search");
  const projectile = Instance.SpawnGrenadeProjectile({ type: TYPES[state.grenade], thrower: pawn, position: result.start, velocity: result.velocity });
  if (projectile) say(`тест ${index + 1} запущен; ошибка модели ${result.error.toFixed(1)}u`);
});

Instance.RegisterCheatCommand("grenade_finder_reset", () => {
  state.active = false;
  state.target = undefined;
  state.result = [];
  state.ghostPosition = undefined;
  say("сброшено");
});

Instance.SetThink(() => {
  const pawn = player();
  if (state.active && pawn) drawGhost(controlledGhostPosition(pawn));
  Instance.SetNextThink(Instance.GetGameTime() + DT);
});

Instance.OnActivate(() => {
  state.ghost = Instance.FindEntityByName("gf_ghost_grenade");
  Instance.SetNextThink(Instance.GetGameTime() + DT);
  say("готово: grenade_finder_start");
});
