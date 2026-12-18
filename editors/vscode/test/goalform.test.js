'use strict';
// The goal form's own parts, with no editor: the values it opens with, the changes it asks QBuddy's host to write,
// what it says saving does, the devices it offers, and its escaping. The host checks every change again (tests/host/
// test_goal_form.py); the form in a page is tried in real JupyterLab, in Firefox (./check).
const test = require('node:test');
const assert = require('node:assert');
const goalform = require('../lib/goalform');

const DESCRIBED = {
  project: '/p', file: 'qbuddy.toml', exists: true, digest: 'd'.repeat(64), editable: true, why_not: null,
  written: { goal: { device: 'ibm_fez', accuracy: 0.01, budget_resource_units: 1, deadline: '2027-02-04', want: 'apply' },
    build: { run: ['energy.py', 'loop.ipynb'] } },
  goal: {}, problems: [], comments: { 'goal.want': '# brief cards' },
  files: [{ path: 'energy.py', kind: 'script', qiskit: true, device: 'ibm_fez', primitive: 'Estimator' },
    { path: 'loop.ipynb', kind: 'notebook', qiskit: true, device: null, primitive: 'Sampler' },
    { path: 'helpers.py', kind: 'script', qiskit: false, device: null, primitive: null }],
  more_files: false,
};

test('the form opens with the goal as written, and asks for only what changed', () => {
  const values = goalform.initial(DESCRIBED);
  assert.deepStrictEqual(values, { device: 'ibm_fez', accuracy: '0.01', budget: '1', deadline: '2027-02-04',
    want: 'apply', run: ['energy.py', 'loop.ipynb'], drop: [] });
  assert.strictEqual(goalform.anyChange(goalform.changesOf(DESCRIBED, values)), false);
  const changes = goalform.changesOf(DESCRIBED, Object.assign({}, values, { accuracy: '0.05', deadline: '', want: 'learn',
    run: ['energy.py'] }));
  assert.deepStrictEqual(changes, { goal: { accuracy: 0.05, deadline: null, want: 'learn' }, build: { run: ['energy.py'] } });
  const said = goalform.effectsOf(DESCRIBED, goalform.changesOf(DESCRIBED, Object.assign({}, values,
    { run: ['energy.py', 'helpers.py'] })), null);
  assert.deepStrictEqual(said.slice(0, 2), ['read helpers.py too', 'stop reading loop.ipynb']);
});

test('what is wrong is said before anything is sent', () => {
  const wrong = goalform.parsed({ device: 'fez', accuracy: '1.5', budget: '-1', deadline: 'soon', want: '', run: [] }).wrong;
  assert.deepStrictEqual(Object.keys(wrong).sort(), ['accuracy', 'budget', 'deadline', 'device', 'run']);
  assert.deepStrictEqual(goalform.parsed({ device: 'ibm_fez', accuracy: '', budget: '', deadline: '', want: '', run: ['a.py'] }).wrong, {});
});

test('a misspelt setting is read as the one it looks like, and taken away on saving', () => {
  const described = Object.assign({}, DESCRIBED, {
    written: { goal: { device: 'ibm_fez', acuracy: 0.1, colour: 'blue' }, build: { run: ['energy.py'] } },
    problems: [{ says: 'goal.acuracy is not a setting QBuddy knows', line: 4, key: 'goal.acuracy', looks_like: 'goal.accuracy' },
      { says: 'goal.colour is not a setting QBuddy knows', line: 5, key: 'goal.colour', looks_like: null }] });
  const values = goalform.initial(described);
  assert.strictEqual(values.accuracy, '0.1');
  assert.deepStrictEqual(values.drop, ['goal.acuracy', 'goal.colour']);
  const changes = goalform.changesOf(described, values);
  assert.deepStrictEqual(changes, { goal: { accuracy: 0.1 }, build: {}, drop: ['goal.acuracy', 'goal.colour'] });
  const said = goalform.effectsOf(described, changes, null);
  assert.ok(said.includes('take goal.colour away: it is not a setting QBuddy knows'));
  assert.ok(!said.some((s) => s.startsWith('take goal.acuracy')), 'a misspelling is mended, not taken away');
  assert.strictEqual(said[0], 'mend acuracy as accuracy = 0.1');
  const page = goalform.formHtml(described, null);
  assert.match(page, /qbuddy\.toml, line 4: goal\.acuracy is not a setting QBuddy knows\. It looks like <code>accuracy<\/code>/);
  assert.match(page, />Save and fix</);
});

test('saving says each line it writes, and what QBuddy then does', () => {
  const changes = goalform.changesOf(DESCRIBED, Object.assign(goalform.initial(DESCRIBED),
    { device: 'ibm_marrakesh', want: 'learn' }));
  const said = goalform.effectsOf(DESCRIBED, changes, { hardware: true });
  assert.deepStrictEqual(said.slice(0, 3), ['write device = "ibm_marrakesh", not "ibm_fez"', 'write want = "learn", not "apply"',
    'keep the comment on want, "# brief cards": check it still says what you mean']);
  assert.ok(said.includes('check each program against ibm_marrakesh, and fetch the figures IBM reports for it, at no cost'));
  assert.ok(said.includes('write new cards for it; cards written before stay as they are'));
});

test('with hardware on, the devices are offered with their queues and the least busy is named', () => {
  const live = { hardware: true, leastBusy: 'ibm_marrakesh', programs: [], devices: [
    { name: 'ibm_fez', qubits: 156, online: true, queue_length: 3 },
    { name: 'ibm_marrakesh', qubits: 156, online: true, queue_length: 1 },
    { name: 'ibm_torino', qubits: 133, online: false, queue_length: 0 }] };
  assert.deepStrictEqual(goalform.deviceChoices(DESCRIBED, live, 'ibm_fez').map((c) => c.label), [
    'ibm_fez · 156 qubits · 3 jobs waiting', 'ibm_marrakesh · 156 qubits · 1 job waiting · least busy',
    'ibm_torino · 133 qubits · offline']);
  // With the instance's list not known, the goal's and the code's come first, then the devices QBuddy knows.
  assert.deepStrictEqual(goalform.deviceChoices(DESCRIBED, null, 'ibm_fez').map((c) => c.label),
    ['ibm_fez · the goal’s', ...goalform.KNOWN.filter((name) => name !== 'ibm_fez')]);
  assert.ok(goalform.KNOWN.length && goalform.KNOWN.every((name) => /^ibm_[a-z0-9_]+$/.test(name)));
});

const LISTED = { hardware: true, leastBusy: 'ibm_kingston', programs: [], devices: [
  { name: 'ibm_fez', qubits: 156, online: false, queue_length: 29 },
  { name: 'ibm_kingston', qubits: 156, online: true, queue_length: 1 },
  { name: 'ibm_marrakesh', qubits: 156, online: true, queue_length: 7 }] };

test('a new folder starts on a device that is online: its code\'s, else the least busy', () => {
  const names = (device) => ({ files: [{ path: 'a.py', kind: 'script', qiskit: true, device, primitive: 'Sampler' }] });
  // The code's device, while it is online or nothing says it is not.
  assert.strictEqual(goalform.defaultDevice(names('ibm_marrakesh'), LISTED), 'ibm_marrakesh');
  assert.strictEqual(goalform.defaultDevice(names('ibm_fez'), null), 'ibm_fez');
  assert.strictEqual(goalform.defaultDevice(names('ibm_fez'), { hardware: false, devices: null, leastBusy: null }), 'ibm_fez');
  // The code's device is offline, or not one the instance offers: the least busy one online.
  assert.strictEqual(goalform.defaultDevice(names('ibm_fez'), LISTED), 'ibm_kingston');
  assert.strictEqual(goalform.defaultDevice(names('ibm_brisbane'), LISTED), 'ibm_kingston');
  // The code names none (service.least_busy()): the least busy one online; with no list, the first QBuddy knows.
  assert.strictEqual(goalform.defaultDevice(names(null), LISTED), 'ibm_kingston');
  assert.strictEqual(goalform.defaultDevice(names(null), null), goalform.KNOWN[0]);
  assert.strictEqual(goalform.setupValues(names(null), null).device, goalform.KNOWN[0]);
  // Nothing online at all: the code's device stays, and the form says it is offline.
  const none = { hardware: true, leastBusy: null, devices: [{ name: 'ibm_fez', online: false, queue_length: 0 }] };
  assert.strictEqual(goalform.defaultDevice(names('ibm_fez'), none), 'ibm_fez');
  // So a new folder's form is never one the developer has to type a device into before it can be saved.
  const html = goalform.formHtml(names(null), null, 'setup', true);
  assert.match(html, new RegExp(`<option value="${goalform.KNOWN[0]}" selected>`));
  assert.doesNotMatch(html, /Another device…<\/option>\s*<\/select>[^]*selected>Another device/);
});

test('a device that is offline is said, with the least busy one online to use in its place', () => {
  assert.strictEqual(goalform.unavailable(LISTED, 'ibm_fez'), 'offline');
  assert.strictEqual(goalform.unavailable(LISTED, 'ibm_brisbane'), 'not offered');
  assert.strictEqual(goalform.unavailable(LISTED, 'ibm_kingston'), null);
  assert.strictEqual(goalform.unavailable(null, 'ibm_fez'), null);
  assert.strictEqual(goalform.unavailable({ hardware: false, devices: null }, 'ibm_fez'), null);
  const said = goalform.unavailableHtml(LISTED, 'ibm_fez');
  assert.match(said, /ibm_fez is offline now: IBM runs no job on it until it is back\./);
  assert.match(said, /<button type="button" class="qb-pill" data-use="ibm_kingston">Use ibm_kingston, the least busy online<\/button>/);
  assert.match(goalform.unavailableHtml(LISTED, 'ibm_brisbane'), /ibm_brisbane is not a device your IBM instance offers\./);
  assert.strictEqual(goalform.unavailableHtml(LISTED, 'ibm_kingston'), '');
  assert.strictEqual(goalform.unavailableHtml(null, 'ibm_fez'), '');
  // The form with the goal on the offline device says so where the device is chosen.
  const html = goalform.formHtml(DESCRIBED, LISTED, 'goal', true);
  assert.match(html, /<div class="qb-offline" data-offline><span class="qb-warn">ibm_fez is offline now/);
  assert.match(goalform.formHtml(DESCRIBED, null, 'goal', true), /<div class="qb-offline" data-offline hidden><\/div>/);
});

test('the form can open with another device than the file\'s, for the developer to save or not', () => {
  const html = goalform.formHtml(DESCRIBED, LISTED, 'goal', true, { device: 'ibm_kingston' });
  assert.match(html, /<option value="ibm_kingston" selected>/);
  assert.doesNotMatch(html, /<option value="ibm_fez" selected>/);
  assert.match(html, /<div class="qb-offline" data-offline hidden><\/div>/);
  // Not a device as IBM names one: the file's stays.
  assert.match(goalform.formHtml(DESCRIBED, LISTED, 'goal', true, { device: '"><script>' }), /<option value="ibm_fez" selected>/);
});

const RANKED = { state: 'ranked', best: 'ibm_marrakesh', close: ['ibm_kingston'], goal_device: 'ibm_fez',
  devices: [{ device: 'ibm_marrakesh', log_chance: -0.05, programs: 1, not_for: [], queue_length: 11 },
    { device: 'ibm_kingston', log_chance: -0.051, programs: 1, not_for: [], queue_length: 0 },
    { device: 'ibm_fez', log_chance: -0.0632, programs: 1, not_for: [], queue_length: 3 },
    { device: 'ibm_torino', log_chance: null, programs: 0, queue_length: 0,
      not_for: [{ entry: 'energy.py', why: 'item 0: it uses 140 qubits, more than the device has (133)' }] },
    { device: 'ibm_boston', why: 'its figures could not be had: IBM refused (404)' }],
  programs: [{ entry: 'energy.py', digest: 'a'.repeat(64), as_built: { device: 'ibm_fez', log_chance: -0.107 } }] };

test('with the devices ranked for the goal\'s programs, the best is named and each device said', () => {
  const live = { hardware: true, leastBusy: 'ibm_kingston', ranking: RANKED,
    programs: [{ entry: 'energy.py', device: 'ibm_fez', digest: 'a'.repeat(64) }],
    devices: [{ name: 'ibm_fez', qubits: 156, online: true, queue_length: 3 },
      { name: 'ibm_marrakesh', qubits: 156, online: true, queue_length: 11 }] };
  assert.deepStrictEqual(goalform.deviceChoices(DESCRIBED, live, 'ibm_fez').map((c) => c.label), [
    'ibm_fez · 156 qubits · 3 jobs waiting', 'ibm_marrakesh · 156 qubits · 11 jobs waiting · best for your programs']);
  const html = goalform.rankingHtml(live, 'ibm_fez');
  assert.match(html, /<strong>Best for your programs: ibm_marrakesh<\/strong> <span class="qb-hint">about the same: ibm_kingston<\/span>/);
  assert.match(html, /<button type="button" class="qb-pill" data-use="ibm_marrakesh">Use ibm_marrakesh<\/button>/);
  assert.match(html, /<tr class="qb-best"><td>ibm_marrakesh<\/td><td>95% of runs with no error<\/td><td>11<\/td><\/tr>/);
  assert.match(html, /<td>ibm_kingston <span class="qb-hint">least busy<\/span><\/td>/);
  assert.match(html, /<td>ibm_fez <span class="qb-hint">the goal’s<\/span><\/td><td>94% of runs with no error<\/td>/);
  assert.match(html, /does not run energy.py \(it uses 140 qubits, more than the device has \(133\)\)/);
  assert.match(html, /not ranked: its figures could not be had: IBM refused \(404\)/);
  assert.match(html, /As your code compiles it for ibm_fez: 90% of runs with no error\./);
  assert.doesNotMatch(html, /changed since/);
  // Chosen, the best needs no button; the code changed since, it is said, with a way to rank again.
  assert.doesNotMatch(goalform.rankingHtml(live, 'ibm_marrakesh'), /data-use/);
  const moved = Object.assign({}, live, { programs: [{ entry: 'energy.py', device: 'ibm_fez', digest: 'b'.repeat(64) }] });
  assert.match(goalform.rankingHtml(moved, 'ibm_fez'), /Your code has changed since.<\/span> <a href="#" data-act="rank">Rank again<\/a>/);
  // Asked for, failed, or with hardware off.
  assert.match(goalform.rankingHtml(Object.assign({}, live, { ranking: { state: 'asked', fetching: ['ibm_marrakesh'] } }), 'ibm_fez'),
    /QBuddy gets the figures IBM reports for 1 device, at no cost, then compiles each program for each device/);
  assert.match(goalform.rankingHtml(Object.assign({}, live, { ranking: { state: 'failed', why: 'no device the instance offers is online' } }), 'ibm_fez'),
    /Not ranked: no device the instance offers is online\. <a href="#" data-act="rank">Rank again<\/a>/);
  assert.strictEqual(goalform.rankingHtml(Object.assign({}, live, { hardware: false }), 'ibm_fez'), '');
  assert.deepStrictEqual([-0.001, -0.05, -3.0, -6.2].map((x) => goalform.shareOf(x, 1)),
    ['99.9% of runs with no error', '95% of runs with no error', '5% of runs with no error', 'about 6.2 errors a run']);
  assert.strictEqual(goalform.shareOf(-0.25, 3), '78% of runs with no error, on average');
  assert.strictEqual(goalform.shareOf(-6.2, 3), 'about 6.2 errors a run, on average');
});

test('a device other than the one the code compiles for is warned of', () => {
  const live = { programs: [{ entry: 'energy.py', device: 'ibm_fez' }] };
  assert.deepStrictEqual(goalform.otherDevices(DESCRIBED, live, 'ibm_marrakesh', ['energy.py', 'loop.ipynb']),
    [{ device: 'ibm_fez', files: ['energy.py'] }]);
  assert.deepStrictEqual(goalform.otherDevices(DESCRIBED, live, 'ibm_fez', ['energy.py']), []);
  // Before any program is read, the device the code names is used.
  assert.deepStrictEqual(goalform.otherDevices(DESCRIBED, null, 'ibm_kingston', ['energy.py']),
    [{ device: 'ibm_fez', files: ['energy.py'] }]);
});

test('a new folder is offered the files that use a primitive, and the device its code names', () => {
  const fresh = Object.assign({}, DESCRIBED, { exists: false, written: null, digest: null });
  const values = goalform.setupValues(fresh, null);
  assert.deepStrictEqual([values.device, values.accuracy, values.want, values.run],
    ['ibm_fez', '0.1', 'learn', ['energy.py', 'loop.ipynb']]);
  const changes = goalform.changesOf(null, values);
  assert.deepStrictEqual(goalform.previewLines(changes), ['[goal]', 'device = "ibm_fez"', 'accuracy = 0.1', 'want = "learn"',
    '', '[build]', 'run = ["energy.py", "loop.ipynb"]']);
  assert.match(goalform.formHtml(fresh, null, 'setup'), /1\. What are you here for\?[\s\S]*4\. Which files make your programs\?/);
});

test('every word in the form is escaped', () => {
  const sly = Object.assign({}, DESCRIBED, {
    files: [{ path: '<img src=x onerror=alert(1)>.py', kind: 'script', qiskit: false, device: null, primitive: null }],
    problems: [{ says: '<script>alert(1)</script>', line: 2, key: null, looks_like: null }] });
  const page = goalform.formHtml(sly, null);
  assert.ok(!page.includes('<img src=x') && !page.includes('<script>alert'));
  assert.match(page, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
  const locked = goalform.formHtml(Object.assign({}, DESCRIBED, { editable: false, why_not: 'qbuddy.toml is a link: change it in the file' }), null);
  assert.match(locked, /qbuddy\.toml is a link/);
  assert.match(locked, /<select id="qb-device" data-field="device" disabled>/);
});
