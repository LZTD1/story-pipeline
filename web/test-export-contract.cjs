const fs = require('node:fs');
const assert = require('node:assert/strict');

const app = fs.readFileSync(__dirname + '/app.js', 'utf8');
const timeline = fs.readFileSync(__dirname + '/audio-timeline.js', 'utf8');
const offline = fs.readFileSync(__dirname + '/export-client.js', 'utf8');
const runtime = fs.readFileSync(__dirname + '/export-runtime.js', 'utf8');
const server = fs.readFileSync(__dirname + '/../server/video_export.py', 'utf8');
assert.doesNotMatch(offline, /new MediaRecorder|captureStream|performance\.now/);
assert.match(offline, /timeMap: w.STA_TIME_MAP/);
assert.match(offline, /effectiveCueVolume/);
assert.match(runtime, /render\(mapTime\(t\)\)/);
assert.match(server, /index \/ FPS/);
assert.match(server, /WIDTH, HEIGHT = 1080, 1920/);
assert.match(server, /nb_read_frames/);

// Visual recording must never wait for an AudioContext: a suspended context
// used to freeze the whole export on its first frame.
assert.match(app, /const t = Math\.max\(0, \(performance\.now\(\) - start\)/);
assert.doesNotMatch(app, /const t = audioCtx \?/);
assert.doesNotMatch(app, /await sceneAudio\.play/);
assert.match(app, /exportCtx\.currentTime \+ lead/);
assert.match(app, /videoTrack\?\.requestFrame\?\.\(\)/);
assert.match(app, /const exportFps = 60/);
assert.match(app, /out\.captureStream\(exportFps\)/);
assert.match(app, /rafRender = setTimeout\(loop,1000 \/exportFps\)/);
assert.match(app, /Конвертирую запись в MP4/);
assert.match(app, /api\/exports/);

// One audio mix: voice, music and effects share the recorded destination.
assert.match(app, /sceneAudio\.prepareExport\(exportCtx, audio\.dest\)/);
assert.match(app, /for \(const item of audio\.pending\) item\.node\.start\(audioStart \+ item\.start\)/);
assert.match(timeline, /function prepareExport\(context,target\)/);
// Every play re-reads the selected stems (from the shared decode cache) and drops deselected ones.
assert.match(timeline, /pause\(\);const revision=playbackRevision;await loadStems\(\);/);
assert.match(timeline, /if\(!urls\.some\(\(\[k\]\)=>k===key\)\)stemBuffers\.delete\(key\)/);
assert.match(timeline, /window\.__studioAudioCache/);

console.log('Export contract: performance clock, explicit frames and one shared audio mix passed');
