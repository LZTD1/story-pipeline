const fs = require('node:fs');
const assert = require('node:assert/strict');

const app = fs.readFileSync(__dirname + '/app.js', 'utf8');
const timeline = fs.readFileSync(__dirname + '/audio-timeline.js', 'utf8');

// Visual recording must never wait for an AudioContext: a suspended context
// used to freeze the whole export on its first frame.
assert.match(app, /const t = Math\.max\(0, \(performance\.now\(\) - start\)/);
assert.doesNotMatch(app, /const t = audioCtx \?/);
assert.doesNotMatch(app, /await sceneAudio\.play/);
assert.match(app, /exportCtx\.currentTime \+ lead/);
assert.match(app, /videoTrack\?\.requestFrame\?\.\(\)/);
assert.match(app, /rafRender = setTimeout\(loop/);

// One audio mix: voice, music and effects share the recorded destination.
assert.match(app, /sceneAudio\.prepareExport\(exportCtx, audio\.dest\)/);
assert.match(app, /for \(const item of audio\.pending\) item\.node\.start\(audioStart \+ item\.start\)/);
assert.match(timeline, /function prepareExport\(context,target\)/);
assert.doesNotMatch(timeline, /async function play\(t=0/);

console.log('Export contract: performance clock, explicit frames and one shared audio mix passed');
