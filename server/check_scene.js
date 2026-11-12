'use strict';
/* Проверка одной функции сцены за один запуск Node:
   1) синтаксис; 2) необъявленные имена (ESLint no-undef); 3) пробный прогон на движке без браузера —
   исключения, нечисловые координаты, «сцена ничего не рисует».
   Вход (stdin, JSON): {code, style, duration, cast, palette, run}. Выход: {errors: [...], warnings: [...]}. */
const fs = require('fs');
const vm = require('vm');
const path = require('path');

const input = JSON.parse(fs.readFileSync(0, 'utf8') || '{}');
const code = String(input.code || '');
const out = {errors: [], warnings: []};
const finish = () => { process.stdout.write(JSON.stringify(out)); process.exit(0); };

/* 1. Синтаксис */
let script;
try { script = new vm.Script('(' + code + '\n)', {filename: 'scene.js'}); }
catch (error) {
  const line = String(error.stack || '').match(/scene\.js:(\d+)/);
  out.errors.push('JavaScript не компилируется' + (line ? `, строка ${line[1]}` : '') + ': ' + error.message);
  finish();
}

/* 2. Необъявленные имена */
try {
  const {Linter} = require('eslint');
  const results = new Linter().verify('const __scene = (' + code + ');', {
    languageOptions: {ecmaVersion: 2020, sourceType: 'script', globals: {Infinity: 'readonly', NaN: 'readonly', undefined: 'readonly', console: 'readonly'}},
    rules: {'no-undef': 'error'},
  });
  for (const issue of results) {
    if (issue.fatal) out.errors.push(`JavaScript не компилируется, строка ${issue.line}: ${issue.message}`);
    else out.errors.push(`Неопределённое имя в сцене, строка ${issue.line}: ${issue.message}`);
  }
} catch (error) {
  if (error && error.code !== 'MODULE_NOT_FOUND') out.warnings.push('Проверка имён пропущена: ' + String(error.message || error).slice(0, 200));
}
if (out.errors.length || input.run === false) finish();

/* 3. Пробный прогон */
const ENGINE = path.join(__dirname, 'engine');
const style = ['flat', 'vector', 'pixel', 'anime', '3d', 'stickman'].includes(input.style) ? input.style : 'vector';
const duration = Math.max(.1, Number(input.duration) || 8);
const stats = {draws: 0, bad: null, time: 0};
const DRAW = new Set(['fill', 'stroke', 'fillRect', 'strokeRect', 'fillText', 'strokeText', 'drawImage', 'putImageData']);
const NUMERIC = new Set(['moveTo', 'lineTo', 'quadraticCurveTo', 'bezierCurveTo', 'arc', 'arcTo', 'ellipse', 'rect', 'fillRect', 'strokeRect', 'clearRect',
  'translate', 'scale', 'rotate', 'transform', 'setTransform', 'fillText', 'strokeText', 'createLinearGradient', 'createRadialGradient', 'roundRect']);
function fakeContext(canvas) {
  const store = {canvas, globalAlpha: 1, lineWidth: 1, font: '10px sans-serif', fillStyle: '#000', strokeStyle: '#000'};
  const gradient = {addColorStop(offset) { if (!(offset >= 0 && offset <= 1)) throw new RangeError('addColorStop: позиция цвета вне диапазона 0..1 (' + offset + ')'); }};
  const methods = {
    measureText(text) { const size = parseFloat(String(store.font).match(/(\d+(?:\.\d+)?)px/)?.[1] || 10); return {width: String(text).length * size * .56, actualBoundingBoxAscent: size * .8, actualBoundingBoxDescent: size * .2}; },
    createLinearGradient: () => gradient, createRadialGradient: () => gradient, createConicGradient: () => gradient, createPattern: () => ({}),
    getImageData: (x, y, w, h) => ({width: Math.max(1, w | 0), height: Math.max(1, h | 0), data: new Uint8ClampedArray(Math.max(1, w | 0) * Math.max(1, h | 0) * 4)}),
    getTransform: () => ({a: 1, b: 0, c: 0, d: 1, e: 0, f: 0}), getLineDash: () => [], isPointInPath: () => false,
  };
  return new Proxy(store, {
    get(target, prop) {
      if (prop in target) return target[prop];
      if (typeof prop === 'symbol') return undefined;
      if (methods[prop]) return function (...args) { check(prop, args); return methods[prop](...args); };
      return function (...args) { check(prop, args); if (DRAW.has(prop)) stats.draws++; };
    },
    set(target, prop, value) { target[prop] = value; return true; },
  });
  function check(name, args) {
    if (!NUMERIC.has(name) || stats.bad) return;
    for (const value of args) if (typeof value === 'number' && !Number.isFinite(value)) { stats.bad = `в g.${name}(…) передано нечисловое значение (${value}) при t=${stats.time.toFixed(2)} с`; return; }
  }
}
function fakeCanvas(width = 540, height = 960) {
  const canvas = {width, height, style: {}, getAttribute: name => (name === 'width' ? String(canvas.width) : name === 'height' ? String(canvas.height) : null), addEventListener() {}};
  let ctx = null;
  canvas.getContext = type => (type === '2d' ? (ctx || (ctx = fakeContext(canvas))) : null);
  return canvas;
}
const sandbox = {console: {log() {}, warn() {}, error() {}}, Math, JSON, Number, String, Array, Object, Date, RegExp, Map, Set, WeakMap, Symbol, Promise, Error, TypeError, RangeError,
  Uint8Array, Uint8ClampedArray, Float32Array, Uint16Array, Uint32Array, Int32Array, Float64Array, ArrayBuffer, parseFloat, parseInt, isFinite, isNaN, Infinity, NaN};
sandbox.window = sandbox; sandbox.globalThis = sandbox; sandbox.self = sandbox;
sandbox.document = {createElement: () => fakeCanvas(300, 150), fonts: {addEventListener() {}}};
vm.createContext(sandbox);
try {
  const files = ['lib.js', 'actors-core.js', 'actors-vector.js', 'actors-head.js', 'actors-flat.js', 'actors-simple.js', 'soft.js', 'runtime.js'];
  if (style === '3d') {
    sandbox.THREE = require(path.join(ENGINE, 'vendor', 'three.min.js'));
    files.push('stage3d.js');
  }
  for (const file of files) vm.runInContext(fs.readFileSync(path.join(ENGINE, file), 'utf8'), sandbox, {filename: file});
  vm.runInContext('SE.headless = true;', sandbox);
} catch (error) {
  out.warnings.push('Пробный прогон пропущен: движок не загрузился (' + String(error.message || error).slice(0, 200) + ')');
  finish();
}
/* Подсказки вместо молчаливых подстановок: неизвестная функция библиотеки, поза, жест, эмоция, персонаж. */
const notes = new Set();
sandbox.__note = text => notes.add(String(text));
vm.runInContext(`(() => {
  const strict = (target, label) => new Proxy(target, {get(t, prop) {
    if (prop in t || typeof prop === 'symbol') return t[prop];
    throw new Error('В ' + label + ' нет «' + String(prop) + '». Доступно: ' + Object.keys(t).join(', '));
  }});
  const fx = strict(SE.lib.fx, 'env.lib.fx');
  SE.strictLib = strict(Object.assign({}, SE.lib, {fx}), 'env.lib');
  SE.note = __note;
})();`, sandbox);
const cast = Array.isArray(input.cast) ? input.cast : [];
sandbox.__config = {duration, style, detail: input.detail || 'medium', palette: input.palette || {}, cast};
sandbox.__canvas = fakeCanvas(540, 960);
let render;
try {
  sandbox.__scene = script.runInContext(sandbox, {timeout: 3000});
  if (typeof sandbox.__scene !== 'function') { out.errors.push('Ответ должен быть одним выражением function(g,t,p,env){...}'); finish(); }
  render = vm.runInContext('SE.start({canvas: __canvas, duration: __config.duration, timings: [{start: 0, end: __config.duration}], scenes: [__scene], style: __config.style, detail: __config.detail, palette: __config.palette, cast: __config.cast})', sandbox);
} catch (error) { out.errors.push('Сцена не запускается: ' + String(error.message || error).slice(0, 300)); finish(); }
sandbox.__render = render;
const times = [0, .04, .13, .29, .5, .71, .87, .96, .999].map(k => k * duration);
let drawn = 0;
for (const time of times) {
  stats.draws = 0; stats.bad = null; stats.time = time; sandbox.__time = time;
  try { vm.runInContext('__render(__time)', sandbox, {timeout: 5000}); }
  catch (error) { out.errors.push(`Сцена зависает или падает при t=${time.toFixed(2)} с: ${String(error.message || error).slice(0, 200)}`); break; }
  const failure = sandbox.STA_SCENE_ERRORS && sandbox.STA_SCENE_ERRORS[0];
  if (failure) {
    const hint = /is not a function/.test(failure) ? ' Проверьте имя функции: используйте только помощники из описания env.lib, env.actor и g.' : /Cannot read prop|undefined/.test(failure) ? ' Проверьте, что значение существует до обращения к его полям.' : '';
    out.errors.push(`Ошибка выполнения при t=${time.toFixed(2)} с: ${failure.slice(0, 400)}.${hint}`);
    break;
  }
  if (stats.bad) { out.errors.push('Нечисловая координата: ' + stats.bad + '. Проверьте деление на ноль, Math.sqrt/acos от недопустимого значения и неопределённые переменные в формулах.'); break; }
  if (stats.draws > (style === 'pixel' ? 3 : 2)) drawn++;
}
if (!out.errors.length && style === '3d' && !vm.runInContext('!!SE.rendered3d', sandbox)) out.errors.push('3D-сцена не вызвала env.stage3d(build) и env.render3d(): кадр останется пустым.');
if (!out.errors.length && !drawn && style !== '3d') out.errors.push('Сцена ничего не рисует: после фона нет ни одной фигуры. Нарисуйте фон, окружение и персонажей.');
for (const note of notes) out.warnings.push(note);
finish();
