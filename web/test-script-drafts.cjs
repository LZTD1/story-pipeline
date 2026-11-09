const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const app = fs.readFileSync(__dirname + '/app.js', 'utf8');
const helpersStart = app.indexOf('function capturePartDrafts(');
const helpersEnd = app.indexOf('function renderParts(', helpersStart);
const actionStart = app.indexOf('async function partAction(');
const actionEnd = app.indexOf("\n$('#btnAddScriptManual')", actionStart);
assert(helpersStart >= 0 && helpersEnd > helpersStart);
assert(actionStart >= 0 && actionEnd > actionStart);

function field(part, value, revision, savedValue) {
  return {value, dataset: {part: String(part), revision: String(revision), savedValue}};
}

function draftContext() {
  const context = vm.createContext({});
  vm.runInContext(app.slice(helpersStart, helpersEnd), context);
  return context;
}

function testDraftCaptureAndRestore() {
  const context = draftContext();
  const textareas = [field(1, 'edited from history', 7, 'historical baseline'), field(2, 'part two draft', 20, 'part two saved')];
  const instructions = [field(1, 'make it quieter'), field(2, 'keep the ending')];
  const drafts = context.capturePartDrafts(textareas, instructions);
  const freshTextareas = [field(1, 'latest server text', 10, 'latest server text'), field(2, 'new server text', 21, 'new server text')];
  const freshInstructions = [field(1, ''), field(2, '')];
  context.restorePartDrafts(drafts, null, freshTextareas, freshInstructions);
  assert.equal(freshTextareas[0].value, 'edited from history');
  assert.equal(freshTextareas[0].dataset.revision, '7');
  assert.equal(freshTextareas[0].dataset.savedValue, 'historical baseline');
  assert.equal(freshInstructions[0].value, 'make it quieter');
  assert.equal(freshTextareas[1].value, 'part two draft');
  assert.equal(freshInstructions[1].value, 'keep the ending');

  context.restorePartDrafts(drafts, {
    part: 1, body: 'sent to server', revisionId: 30, requestRevisionId: '7',
  }, freshTextareas, freshInstructions);
  assert.equal(freshTextareas[0].value, 'edited from history');
  assert.equal(freshTextareas[0].dataset.revision, '30');
  assert.equal(freshTextareas[0].dataset.savedValue, 'sent to server');
  assert.notEqual(freshTextareas[0].value, freshTextareas[0].dataset.savedValue, 'edits newer than the saved request stay dirty');
  assert.equal(freshTextareas[1].value, 'part two draft', 'refreshing one part keeps other parts');

  const unchangedSaveDraft = [field(1, 'sent to server', 7, 'old baseline')];
  const unchangedSaveResult = [field(1, 'sent to server', 30, 'sent to server')];
  context.restorePartDrafts(context.capturePartDrafts(unchangedSaveDraft, []), {
    part: 1, body: 'sent to server', revisionId: 30, requestRevisionId: '7',
  }, unchangedSaveResult, []);
  assert.equal(unchangedSaveResult[0].value, 'sent to server');
  assert.equal(unchangedSaveResult[0].dataset.revision, '30');
  assert.equal(unchangedSaveResult[0].dataset.savedValue, 'sent to server', 'an unchanged save becomes clean');

  const historical = [field(1, 'selected old version', 7, 'selected old version')];
  historical[0].dataset.explicitRevisionSelection = 'true';
  context.restorePartDrafts(context.capturePartDrafts(historical, instructions.slice(0, 1)), {
    part: 1, body: 'sent to server', revisionId: 30, requestRevisionId: '6',
  }, freshTextareas.slice(0, 1), freshInstructions.slice(0, 1));
  assert.equal(freshTextareas[0].dataset.revision, '7', 'a historical selection made during the request remains selected');
  assert.equal(freshTextareas[0].dataset.savedValue, 'selected old version', 'the selected historical revision remains the clean baseline');

  const untouchedLatest = [field(1, 'old latest text', 10, 'old latest text')];
  const untouchedLatestDrafts = context.capturePartDrafts(untouchedLatest, []);
  const latestAfterRefresh = [field(1, 'new generated result', 12, 'new generated result')];
  context.restorePartDrafts(untouchedLatestDrafts, null, latestAfterRefresh, []);
  assert.equal(latestAfterRefresh[0].value, 'new generated result', 'untouched latest follows a newly generated server revision');
  assert.equal(latestAfterRefresh[0].dataset.revision, '12');
  assert.equal(latestAfterRefresh[0].dataset.savedValue, 'new generated result');

  const selectedOld = [field(1, 'selected v10', 10, 'selected v10')];
  selectedOld[0].dataset.explicitRevisionSelection = 'true';
  const afterSelectionRefresh = [field(1, 'new generated result', 12, 'new generated result')];
  context.restorePartDrafts(context.capturePartDrafts(selectedOld, []), null, afterSelectionRefresh, []);
  assert.equal(afterSelectionRefresh[0].value, 'selected v10', 'an explicitly selected version survives a new server revision');
  assert.equal(afterSelectionRefresh[0].dataset.revision, '10');
  assert.equal(afterSelectionRefresh[0].dataset.savedValue, 'selected v10');
}

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return {promise, resolve};
}

function until(test) {
  return new Promise((resolve, reject) => {
    const started = Date.now();
    const check = () => {
      if (test()) return resolve();
      if (Date.now() - started > 1000) return reject(new Error('Timed out waiting for script action'));
      setImmediate(check);
    };
    check();
  });
}

async function testActionRefresh(act) {
  const textareas = [field(1, 'request text', 11, 'original text'), field(2, 'part two draft', 20, 'part two saved')];
  const instructions = [field(1, 'request instruction'), field(2, 'part two instruction')];
  const requests = [];
  const refresh = deferred();
  let openStarted;
  const openSignal = new Promise((resolve) => { openStarted = resolve; });
  let refreshedTextareas;
  let refreshedInstructions;
  let context;
  const $ = (selector) => {
    if (selector.startsWith('[data-role="text"]')) return textareas.find((ta) => ta.dataset.part === '1');
    if (selector.startsWith('[data-role="instr"]')) return instructions.find((input) => input.dataset.part === '1');
    if (selector === '#animPart') return {value: '1'};
    return {value: '', textContent: ''};
  };
  context = vm.createContext({
    $,
    S: {story: {id: 'story-1', revisions: {1: [{id: 11, body: 'original text', isFinal: false}]}}},
    api(path, options) {
      const request = deferred();
      requests.push({path, options, resolve: request.resolve, promise: request.promise});
      return request.promise;
    },
    busy() {},
    uiConfirm: async () => true,
    localStorage: {setItem() {}},
    async openStory(id, options) {
      assert.equal(id, 'story-1');
      this.savedPart = options.savedPart;
      openStarted();
      await refresh.promise;
      const drafts = context.capturePartDrafts(textareas, instructions);
      refreshedTextareas = [field(1, options.savedPart.body, options.savedPart.revisionId, options.savedPart.body), field(2, 'part two saved', 21, 'part two saved')];
      refreshedInstructions = [field(1, ''), field(2, '')];
      context.restorePartDrafts(drafts, options.savedPart, refreshedTextareas, refreshedInstructions);
    },
    goToStep() {},
    toast() {},
  });
  vm.runInContext(app.slice(helpersStart, helpersEnd), context);
  vm.runInContext(app.slice(actionStart, actionEnd), context);

  const action = context.partAction({dataset: {part: '1', act}});
  await until(() => requests.length === 1);
  assert.equal(requests[0].options.body.body, 'request text', `${act} sends the request-time text`);
  textareas[0].value = 'typed while request is pending';

  if (act === 'approve') {
    requests[0].resolve({id: 30});
    await until(() => requests.length === 2);
    assert.match(requests[1].path, /\/script\/final$/);
    textareas[0].value = 'typed while approval is pending';
    requests[1].resolve({});
  } else {
    requests[0].resolve({id: 30});
  }

  await openSignal;
  textareas[0].value = 'typed while refresh is pending';
  instructions[0].value = 'new instruction during refresh';
  refresh.resolve();
  await action;

  assert.equal(refreshedTextareas[0].value, 'typed while refresh is pending');
  assert.equal(refreshedTextareas[0].dataset.savedValue, 'request text');
  assert.equal(refreshedTextareas[0].dataset.revision, '30');
  assert.equal(refreshedTextareas[1].value, 'part two draft');
  assert.equal(refreshedInstructions[0].value, 'new instruction during refresh');
  assert.equal(refreshedInstructions[1].value, 'part two instruction');
}

async function testRefineDoesNotReplaceNewerTyping() {
  const text = field(1, 'request text', 11, 'request text');
  const instruction = field(1, 'rewrite this');
  const response = deferred();
  const context = vm.createContext({
    $(selector) { return selector.startsWith('[data-role="text"]') ? text : instruction; },
    S: {story: {id: 'story-1', revisions: {1: [{id: 11, body: 'request text'}]}}},
    api: () => response.promise,
    busy() {}, toast() {},
  });
  vm.runInContext(app.slice(actionStart, actionEnd), context);
  const action = context.partAction({dataset: {part: '1', act: 'refine'}});
  text.value = 'newer manual edit';
  response.resolve({body: 'generated result'});
  await action;
  assert.equal(text.value, 'newer manual edit');
}

async function testActionsStayWithOriginalStory(act) {
  const text = field(1, 'request text', 11, 'request text');
  const instruction = field(1, 'rewrite this');
  const requests = [];
  const localPartWrites = [];
  const animationPartWrites = [];
  const stepChanges = [];
  let openCalls = 0;
  const context = vm.createContext({
    $(selector) {
      if (selector.startsWith('[data-role="text"]')) return text;
      if (selector.startsWith('[data-role="instr"]')) return instruction;
      if (selector === '#animPart') return {set value(value) { animationPartWrites.push(value); }};
      return {};
    },
    S: {story: {id: 'story-1', revisions: {1: [{id: 11, body: 'request text', isFinal: false}]}}},
    api(path, options) {
      const request = deferred();
      requests.push({path, options, resolve: request.resolve});
      return request.promise;
    },
    busy() {},
    toast() {},
    goToStep(step) { stepChanges.push(step); },
    localStorage: {setItem(key, value) { localPartWrites.push([key, value]); }},
    async openStory() { openCalls++; },
  });
  vm.runInContext(app.slice(actionStart, actionEnd), context);

  const action = context.partAction({dataset: {part: '1', act}});
  await until(() => requests.length === 1);
  assert.match(requests[0].path, /^\/api\/stories\/story-1\/script\//);
  context.S.story = {id: 'story-2', revisions: {}};
  requests[0].resolve(act === 'regen' ? {body: 'generated text'} : {id: 30});

  if (act === 'regen') {
    await until(() => requests.length === 2);
    assert.equal(requests[1].path, '/api/stories/story-1/script/save');
    requests[1].resolve({id: 31});
  }
  await action;
  assert.equal(openCalls, 0, `${act} must not reopen the original story after navigation`);
  assert.ok(requests.every((request) => request.path.includes('/stories/story-1/')));
  if (act === 'approve') {
    assert.deepEqual(animationPartWrites, [], 'approval must not change another story’s selected part');
    assert.deepEqual(localPartWrites, [], 'approval must not persist another story’s selected part');
    assert.deepEqual(stepChanges, [], 'approval must not navigate another story to the next step');
  }
}

const openStoryStart = app.indexOf('async function openStory(');
const openStoryEnd = app.indexOf('\nasync function reloadAll()', openStoryStart);
const openStorySource = app.slice(openStoryStart, openStoryEnd);
assert.match(openStorySource, /const story = await api\([\s\S]*const drafts = S\.story\?\.id === id \? capturePartDrafts\(\) : null;[\s\S]*renderParts\(drafts, options\.savedPart\)/);

(async () => {
  testDraftCaptureAndRestore();
  await testActionRefresh('save');
  await testActionRefresh('approve');
  await testRefineDoesNotReplaceNewerTyping();
  await testActionsStayWithOriginalStory('save');
  await testActionsStayWithOriginalStory('approve');
  await testActionsStayWithOriginalStory('regen');
  console.log('Script drafts: latest refresh, explicit history, in-flight edits and story-bound actions passed');
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
