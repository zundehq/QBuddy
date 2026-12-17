'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { Model, parseWhere } = require('../lib/model');

const D = 'd'.repeat(64);
const E = 'e'.repeat(64);
const SIZE = { kind: 'shorter', item: 0, matters: true, id: 'f1', two_qubit_gates: 18, two_qubit_gates_shorter: 0,
  headline: 'Level 3 compiles this to 0 two-qubit gates, not 18', says: 'Compiled again at level 3.' };
const IDLE = { kind: 'idle_without_decoupling', item: 0, matters: true, id: 'f2', headline: '12 idle gaps' };
const LIGHT = { kind: 'outside_light_cone', item: 0, matters: false, id: 'f3' };

function watched() {
  const model = new Model();
  for (const event of [
    { event: 'cards', daily_usd: 1, spent_today_usd: 0.2, model: 'claude-opus-5-5', provider: 'Anthropic' },
    { event: 'watching', root: '/p', files: 2 },
    { event: 'build', entry: 'ansatz.py', programs: [D], where: 'ansatz.py:19' },
    { event: 'program', digest: D, entry: 'ansatz.py', where: 'ansatz.py:19', device: 'ibm_fez' },
    { event: 'reading', digest: D, analyser: 'size', findings: [SIZE] },
    { event: 'reading', digest: D, analyser: 'idle', findings: [IDLE, LIGHT] },
  ]) model.take(event);
  return model;
}

test('where is read as QBuddy writes it', () => {
  assert.deepStrictEqual(parseWhere('bell.py:14'), { file: 'bell.py', cell: null, line: 14 });
  assert.deepStrictEqual(parseWhere('run.ipynb, cell 3, line 2'), { file: 'run.ipynb', cell: 3, line: 2 });
  assert.strictEqual(parseWhere('nowhere'), null);
  assert.strictEqual(parseWhere(undefined), null);
});

test('each finding that matters of the code as it is now is shown, at where its program is made', () => {
  const model = watched();
  assert.strictEqual(model.state, 'watching');
  const items = model.items();
  assert.deepStrictEqual(items.map((i) => i.id), ['f1', 'f2']);
  assert.deepStrictEqual(items[0].where, { file: 'ansatz.py', cell: null, line: 19 });
  assert.strictEqual(items[0].severity, 'information');
});

test('a card goes from asked to written, and its edit from checking to proposed', () => {
  const model = watched();
  model.take({ event: 'card', card: 'c1', standing: 'asked', finding: 'f1', digest: D, headline: SIZE.headline,
    where: 'ansatz.py:19' });
  assert.strictEqual(model.items()[0].card.standing, 'asked');
  model.take({ event: 'proposal', card: 'c1', standing: 'checking', file: 'ansatz.py' });
  model.take({ event: 'card', card: 'c1', standing: 'written', finding: 'f1', digest: D, cost_usd: 0.06,
    card_text: { short: 'Compile at level 3.', file: 'ansatz.py', old: 'optimization_level=0', new: 'optimization_level=3' } });
  model.take({ event: 'proposal', card: 'c1', standing: 'proposed', diff: '--- a\n+++ b', evidence: [] });
  const [item] = model.items();
  assert.strictEqual(item.card.standing, 'written');
  assert.strictEqual(item.card.headline, SIZE.headline);  // kept from the asked event
  assert.strictEqual(item.proposal.standing, 'proposed');
  assert.strictEqual(item.proposal.file, 'ansatz.py');     // kept from the checking event
  assert.strictEqual(model.writtenCount(), 1);
  assert.deepStrictEqual(model.spend(), { spent: 0.2 + 0.06, limit: 1, provider: 'Anthropic' });
});

test('a card shown again is not counted again in the day\'s spend', () => {
  const model = watched();
  model.take({ event: 'card', card: 'c1', standing: 'written', finding: 'f1', cost_usd: 0.06, again: true });
  assert.strictEqual(model.spend().spent, 0.2);
});

test('a dismissed card and an applied edit are not shown', () => {
  const model = watched();
  model.take({ event: 'card', card: 'c1', standing: 'written', finding: 'f1' });
  model.take({ event: 'card', card: 'c2', standing: 'written', finding: 'f2' });
  model.take({ event: 'answer', answer: 'dismiss', card: 'c1', taken: true });
  model.take({ event: 'proposal', card: 'c2', standing: 'applied' });
  assert.deepStrictEqual(model.items(), []);
});

test('an edit QBuddy wrote can be undone; undone, its finding is back, and it can be said yes to again', () => {
  const model = watched();
  model.take({ event: 'card', card: 'c1', standing: 'written', finding: 'f1', headline: SIZE.headline });
  model.take({ event: 'proposal', card: 'c1', standing: 'proposed', file: 'ansatz.py', diff: '--- a\n+++ b' });
  model.take({ event: 'answer', answer: 'yes', card: 'c1', taken: true });
  assert.strictEqual(model.items()[0].proposal.answered, 'yes');
  model.take({ event: 'proposal', card: 'c1', standing: 'applied', file: 'ansatz.py', undo: false, why: null });
  assert.deepStrictEqual(model.items().map((i) => i.id), ['f2']);
  // An edit written in an earlier watch, said as this one starts.
  model.take({ event: 'proposal', card: 'c0', standing: 'applied', file: 'bell.py', diff: '-a\n+b', headline: 'Idle',
    again: true });
  assert.deepStrictEqual(model.writtenEdits().map((e) => [e.card, e.file, e.headline]),
    [['c0', 'bell.py', 'Idle'], ['c1', 'ansatz.py', SIZE.headline]]);
  model.take({ event: 'answer', answer: 'undo', card: 'c1', taken: true });
  assert.deepStrictEqual(model.writtenEdits().map((e) => e.card), ['c0']);
  model.take({ event: 'proposal', card: 'c1', standing: 'undone', file: 'ansatz.py', undo: true, why: null });
  const [back] = model.items();
  assert.strictEqual(back.proposal.standing, 'undone');
  assert.strictEqual(back.proposal.answered, undefined);   // answered no longer: Apply can be said again
  // An undo that could not be done leaves the edit, answered no longer, to be undone again.
  model.take({ event: 'answer', answer: 'undo', card: 'c0', taken: true });
  model.take({ event: 'proposal', card: 'c0', standing: 'applied', undo: true, why: 'the file has changed' });
  assert.deepStrictEqual(model.writtenEdits().map((e) => e.card), ['c0']);
});

test('an answer not taken changes nothing', () => {
  const model = watched();
  model.take({ event: 'card', card: 'c1', standing: 'written', finding: 'f1' });
  model.take({ event: 'answer', answer: 'dismiss', card: 'c1', taken: false, why: 'no card of that name' });
  assert.strictEqual(model.items().length, 2);
});

test('when the code moves on, the findings of the program it no longer makes go, and a void card with them', () => {
  const model = watched();
  model.take({ event: 'card', card: 'c1', standing: 'written', finding: 'f1' });
  model.take({ event: 'build', entry: 'ansatz.py', programs: [E] });
  model.take({ event: 'program', digest: E, entry: 'ansatz.py', where: 'ansatz.py:20' });
  model.take({ event: 'reading', digest: E, analyser: 'size', findings: [] });
  model.take({ event: 'card', card: 'c1', standing: 'void' });
  assert.deepStrictEqual(model.items(), []);
  assert.strictEqual(model.cardFor('f1'), undefined);
});

test('a correctness finding is an error', () => {
  const model = new Model();
  model.take({ event: 'build', entry: 'bell.py', programs: [D] });
  model.take({ event: 'program', digest: D, entry: 'bell.py', where: 'bell.py:13' });
  model.take({ event: 'reading', digest: D, analyser: 'correctness',
    findings: [{ kind: 'not_compiled_for_device', matters: true, id: 'g1' }] });
  assert.strictEqual(model.items()[0].severity, 'error');
});

test('the devices ranked for the goal\'s programs are kept as the watch last said them, with hardware on', () => {
  const model = new Model();
  model.take({ event: 'hardware' });
  model.take({ event: 'ranking', state: 'asked', devices: ['ibm_fez'], fetching: ['ibm_fez'] });
  assert.deepStrictEqual(model.live().ranking, { state: 'asked', devices: ['ibm_fez'], fetching: ['ibm_fez'] });
  model.take({ event: 'ranking', state: 'ranked', best: 'ibm_fez', goal_device: 'ibm_fez', devices: [{ device: 'ibm_fez' }],
    programs: [], says: 'Best for your programs: ibm_fez' });
  assert.deepStrictEqual(model.live().ranking, { state: 'ranked', best: 'ibm_fez', close: [], goal_device: 'ibm_fez',
    devices: [{ device: 'ibm_fez' }], programs: [], says: 'Best for your programs: ibm_fez' });
  model.take({ event: 'ranking', state: 'failed', why: 'no device the instance offers is online' });
  assert.deepStrictEqual(model.live().ranking, { state: 'failed', why: 'no device the instance offers is online' });
});

test('what is not an event of the watch\'s is passed over', () => {
  const model = new Model();
  for (const odd of [null, 'text', 7, { event: 'card' }, { event: 'reading', digest: 3 }, { event: 'unknown' }]) {
    assert.strictEqual(model.take(odd), false);
  }
});

test("a job's events are merged, and its row from `qbuddy jobs` is under them", () => {
  const model = watched();
  model.take({ event: 'program', digest: D, identity: 'I1', entry: 'ansatz.py', where: 'ansatz.py:19', device: 'ibm_fez' });
  model.setHistory([
    { job: 'old', identity: 'I1', program: E, entry: 'ansatz.py', device: 'ibm_fez', standing: 'completed', offered_at: 5,
      predicted: { filed: 'at_offer', figures: 'snapshot', items: [{ item: 0, fidelity: 0.97 }] },
      compared: [{ item: 0, predicted: 0.97, measured: 0.94, error_ratio: 2, right: true }] },
    { event: 'job', job: 'not a row' },
  ], { which: 'filed', all: { predictions: 1, right: 1 } });
  assert.deepStrictEqual(model.jobList().map((j) => j.job), ['old']);
  assert.deepStrictEqual(model.jobList()[0].predicted, [{ item: 0, fidelity: 0.97 }]);
  assert.deepStrictEqual(model.jobList()[0].predicted_figures, { source: 'snapshot' });
  assert.strictEqual(model.accuracy.all.right, 1);
  const program = model.currentPrograms()[0];
  assert.deepStrictEqual([program.digest, program.identity, program.where.line], [D, 'I1', 19]);
  // The newest measured job of the same program (by its identity) is the one shown, until one is offered.
  assert.strictEqual(model.jobAt(program).job, 'old');

  model.take({ event: 'job', job: 'j1', standing: 'offered', program: D, identity: 'I1', entry: 'ansatz.py',
    device: 'ibm_fez', estimate_s: 2.25, ceiling_s: 5, window: { ceiling_s: 60, used_s: 30 } });
  assert.strictEqual(model.jobAt(program).job, 'j1');
  assert.strictEqual(model.window.used_s, 30);
  // A yes taken: being sent. Later events leave out what the offer said, and it is kept.
  model.take({ event: 'answer', answer: 'yes', job: 'j1', taken: true });
  assert.strictEqual(model.jobList()[0].standing, 'submitting');
  model.take({ event: 'job', job: 'j1', standing: 'submitted', program: D, status: 'QUEUED', ibm_job: 'x' });
  const j1 = model.jobList()[0];
  assert.deepStrictEqual([j1.job, j1.standing, j1.status, j1.entry, j1.estimate_s], ['j1', 'submitted', 'QUEUED', 'ansatz.py', 2.25]);
  assert.strictEqual(j1.ibm_job, undefined);
  assert.strictEqual(model.jobAt(program).job, 'j1');
  // A no taken: declined; the measured one is shown again.
  model.take({ event: 'job', job: 'j2', standing: 'offered', program: D, identity: 'I1' });
  model.take({ event: 'answer', answer: 'no', job: 'j2', taken: true });
  assert.strictEqual(model.jobList().find((j) => j.job === 'j2').standing, 'declined');
  model.take({ event: 'job', job: 'j1', standing: 'completed', program: D, status: 'COMPLETED',
    compared: [{ item: 0, predicted: 0.95, measured: 0.94, error_ratio: 1.2, right: true }] });
  assert.strictEqual(model.jobAt(program).job, 'j1');
});

test("an offer waits for the figures of now of the goal's device: the lens says so until they come, or two minutes", () => {
  const model = watched();
  assert.strictEqual(model.gettingFigures('ibm_fez'), false);              // hardware off
  model.take({ event: 'goal', goal: { device: 'ibm_fez', run: ['ansatz.py'] } });
  model.take({ event: 'hardware', window: { ceiling_s: 60, used_s: 30 } });
  assert.strictEqual(model.gettingFigures('ibm_fez'), true);
  assert.strictEqual(model.gettingFigures('ibm_marrakesh'), false);       // not the goal's: never fetched
  assert.strictEqual(model.gettingFigures('ibm_fez', Date.now() + 121000), false);
  model.take({ event: 'figures', device: 'ibm_fez', before: null, jobs: ['j1'], figures: 'f'.repeat(64) });
  assert.strictEqual(model.gettingFigures('ibm_fez'), true);              // a job's, of when it was sent
  model.take({ event: 'figures', device: 'ibm_fez', before: null, jobs: null, figures: null, why: 'IBM is down' });
  assert.strictEqual(model.gettingFigures('ibm_fez'), false);             // tried: offers go on, and say which figures
});

test('hardware or cards asked for and not ready: the watch reads on, and the model keeps why', () => {
  const model = new Model();
  model.take({ event: 'hardware', off: 'no IBM key is kept: qbuddy key ibm' });
  assert.strictEqual(model.hardware, null);
  assert.strictEqual(model.hardwareOff, 'no IBM key is kept: qbuddy key ibm');
  model.take({ event: 'cards', most: 0, daily_usd: null, asking: false, off: 'no key is kept for Anthropic, who writes the cards: qbuddy key model' });
  assert.strictEqual(model.spend().off, 'no key is kept for Anthropic, who writes the cards: qbuddy key model');
  // Once ready, in a later watch: on, and nothing is off.
  model.take({ event: 'hardware', window: { ceiling_s: 60, used_s: 0 } });
  model.take({ event: 'cards', most: null, daily_usd: 1, spent_today_usd: 0, provider: 'Anthropic' });
  assert.ok(model.hardware);
  assert.strictEqual(model.hardwareOff, null);
  assert.strictEqual('off' in model.spend(), false);
});
