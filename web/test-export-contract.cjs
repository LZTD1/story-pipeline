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

// The legacy real-time MediaRecorder path is gone: video is rendered frame by
// frame on the server or on the user's PC, never recorded from the screen.
assert.doesNotMatch(app, /new MediaRecorder|captureStream|requestFrame|exportFps/);
assert.match(offline, /api\/stories\/\$\{sid\}\/exports`, \{method: 'POST'/);
assert.match(offline, /audioProject, target: where/);

// The timeline keeps one shared audio graph for preview and export helpers.
assert.match(timeline, /function prepareExport\(context,target\)/);
// Every play re-reads the selected stems (from the shared decode cache) and drops deselected ones.
assert.match(timeline, /pause\(\);const revision=playbackRevision;await loadStems\(\);/);
assert.match(timeline, /if\(!urls\.some\(\(\[k\]\)=>k===key\)\)stemBuffers\.delete\(key\)/);
assert.match(timeline, /window\.__studioAudioCache/);

console.log('Export contract: frame-exact offline export, no screen recording, one shared audio mix passed');
