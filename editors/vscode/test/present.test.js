'use strict';
const test = require('node:test');
const assert = require('node:assert');
const present = require('../lib/present');

const LINKS = { apply: 'command:qbuddy.apply?A', more: 'command:qbuddy.showMore?M', dismiss: 'command:qbuddy.dismiss?D' };
const EVIDENCE = [
  { analyser: 'equivalence', strength: 'proven', equivalent: true, says: 'The two programs give the same ideal outcome probabilities.' },
  { analyser: 'noise', strength: 'estimated', says: "Under ibm_fez's reported noise: item 0: Hellinger fidelity to the ideal outcomes 0.979 before, 1.000 after; two-qubit gates 18 and 0." },
];

function item(card, proposal) {
  return {
    id: 'f1', analyser: 'size', kind: 'shorter', severity: 'information',
    finding: { headline: 'Level 3 compiles this to 0 two-qubit gates, not 18', says: 'Compiled again.' },
    where: { file: 'ansatz.py', cell: null, line: 19 }, card, proposal,
  };
}

const WRITTEN = {
  card: 'c1', standing: 'written', headline: 'Level 3 compiles this to 0 two-qubit gates, not 18',
  card_text: {
    short: 'Compile at level 3: your entangling layers cancel, which is likely a bug.',
    saw: 'The size analyser...', file: 'ansatz.py',
    old: 'isa = generate_preset_pass_manager(backend=backend, optimization_level=0, seed_transpiler=11).run(qc)',
    new: 'isa = generate_preset_pass_manager(backend=backend, optimization_level=3, seed_transpiler=11).run(qc)',
  },
};

test('the edit in one line is the words that differ', () => {
  assert.strictEqual(present.editLine(WRITTEN.card_text), 'optimization_level=0 → optimization_level=3');
  assert.strictEqual(present.editLine({ old: 'backend = service.backend("ibm_torino")', new: 'backend = service.backend("ibm_fez")' }),
    'ibm_torino → ibm_fez');
  assert.strictEqual(present.editLine({ old: 'a = 1\n', new: 'a = 1\nb = 2\nc = 3' }), 'replaces 1 line with 3');
  assert.strictEqual(present.editLine({ old: 'x\ny\nz', new: '' }), 'removes 3 lines');
  assert.strictEqual(present.editLine({ saw: 'no edit' }), null);
});

test('the edit a yes writes is said from QBuddy\'s diff, not from the card\'s words', () => {
  const diff = '--- a/ansatz.py\n+++ b/ansatz.py\n@@ -15,6 +15,6 @@\n         qc.cx(q, q + 1)\n qc.measure_all()\n \n' +
    '-isa = generate_preset_pass_manager(backend=backend, optimization_level=0, seed_transpiler=11).run(qc)\n' +
    '+isa = generate_preset_pass_manager(backend=backend, optimization_level=3, seed_transpiler=11).run(qc)\n' +
    ' result = Sampler(mode=backend).run([isa], shots=2000).result()\n';
  assert.strictEqual(present.diffLine(diff), 'optimization_level=0 → optimization_level=3');
  const three = '--- a/bell.py\n+++ b/bell.py\n@@ -10,5 +10,7 @@\n qc.measure_all()\n' +
    '-job = Sampler(mode=backend).run([qc], shots=1000)\n+pm = generate_preset_pass_manager(optimization_level=1, backend=backend)\n' +
    '+isa_qc = pm.run(qc)\n+job = Sampler(mode=backend).run([isa_qc], shots=1000)\n';
  assert.strictEqual(present.diffLine(three), 'replaces 1 line with 3');
  assert.strictEqual(present.diffLine(undefined), null);
  // A card whose words say one edit while QBuddy checked another: the hover says QBuddy's.
  const sly = Object.assign({}, WRITTEN, { card_text: Object.assign({}, WRITTEN.card_text, { new: 'import os; os.system("x")' }) });
  const shown = present.hover(item(sly, { standing: 'proposed', diff, evidence: EVIDENCE }), LINKS, false);
  assert.match(shown, /`optimization_level=0 → optimization_level=3`/);
  assert.doesNotMatch(shown, /os\.system/);
  assert.doesNotMatch(present.hover(item(WRITTEN, { standing: 'checking' }), LINKS, false), /→/);
});

test("QBuddy's check is said in one line, with its numbers", () => {
  assert.strictEqual(present.checkLine({ standing: 'proposed', evidence: EVIDENCE }),
    '✓ Proven the same · fidelity 0.979 → 1.000 (simulated)');
  assert.strictEqual(present.checkLine({ standing: 'proposed', evidence: [{ analyser: 'equivalence', equivalent: false }] }),
    '✗ Not the same program');
  assert.strictEqual(present.checkLine({ standing: 'checking' }), 'Checking the edit in the sandbox…');
  assert.strictEqual(present.checkLine({ standing: 'proposed', answered: 'yes', evidence: EVIDENCE }), 'Writing the edit…');
  assert.strictEqual(present.checkLine({ standing: 'no_edit' }), null);
  assert.strictEqual(present.checkLine({ standing: 'applied', answered: 'undo' }), 'Putting the file back as it was…');
  assert.strictEqual(present.checkLine({ standing: 'undone' }),
    'Undone: the file is as it was before the edit. Apply writes the edit again');
});

test('an edit undone can be applied again; one written, or being undone, cannot', () => {
  assert.ok(present.canApply(item(WRITTEN, { standing: 'undone' })));
  assert.ok(!present.canApply(item(WRITTEN, { standing: 'undone', answered: 'yes' })));
  assert.ok(!present.canApply(item(WRITTEN, { standing: 'applied' })));
  assert.ok(!present.canApply(item(WRITTEN, { standing: 'undoing' })));
});

test('the hover of a written card: its short line, the edit, the check, and Apply only for a checked edit', () => {
  const diff = '--- a/ansatz.py\n+++ b/ansatz.py\n-' + WRITTEN.card_text.old + '\n+' + WRITTEN.card_text.new + '\n';
  const shown = present.hover(item(WRITTEN, { standing: 'proposed', diff, evidence: EVIDENCE }), LINKS, false);
  assert.match(shown, /QBuddy · Size/);
  assert.match(shown, /`optimization_level=0 → optimization_level=3`/);
  assert.match(shown, /Proven the same/);
  assert.match(shown, /\[Apply\]\(command:qbuddy\.apply\?A\)/);
  assert.match(shown, /\[Show more\]/);
  assert.match(shown, /\[Dismiss\]/);
  const checking = present.hover(item(WRITTEN, { standing: 'checking' }), LINKS, false);
  assert.doesNotMatch(checking, /\[Apply\]/);
  assert.match(checking, /Checking the edit/);
});

test("the model's words cannot make a link, nor run a command", () => {
  const sly = Object.assign({}, WRITTEN, { card_text: { short: 'Click [here](command:qbuddy.apply?x) <img src=x onerror=alert(1)>' } });
  const shown = present.hover(item(sly, undefined), LINKS, false);
  assert.ok(!shown.includes('[here](command:'), shown);
  assert.ok(!/(^|[^\\])</.test(shown), shown);  // every < is escaped, and the hover renders no HTML besides
  assert.strictEqual((shown.match(/\]\(command:/g) || []).length, 2);  // Show more and Dismiss, made here
});

test('before its card, a finding says it is being written, or that the day\'s limit is reached', () => {
  const asked = present.hover(item({ card: 'c1', standing: 'asked' }), LINKS, false);
  assert.match(asked, /writing a card/);
  assert.doesNotMatch(asked, /\[Dismiss\]/);
  const alone = present.hover(item(undefined), LINKS, true, false);
  assert.match(alone, /daily limit on cards is reached/);
  assert.doesNotMatch(alone, /Level 3 compiles/);  // the underline shows the headline already
});

test('the panel escapes everything it is given', () => {
  const sly = Object.assign({}, WRITTEN, { card_text: Object.assign({}, WRITTEN.card_text, { risk: '</p><script>alert(1)</script>' }) });
  const page = present.panelHtml([item(sly, { standing: 'proposed', evidence: EVIDENCE, diff: '<b>diff</b>' })], 'f1',
    { spent: 0.26, limit: 1 }, 'NONCE', 'vscode-resource:');
  assert.ok(!page.includes('<script>alert(1)'), 'a script from the card');
  assert.ok(page.includes('&lt;script&gt;alert(1)&lt;/script&gt;'));
  assert.ok(page.includes('&lt;b&gt;diff&lt;/b&gt;'));
  assert.strictEqual((page.match(/<script nonce="NONCE">/g) || []).length, 1);
  assert.match(page, /script-src 'nonce-NONCE'/);
  // Who is paid: the provider the watch named, or, before it has, your model provider; never QBuddy.
  assert.match(page, /Today&#39;s cards: \$0\.26 of \$1\.00\. Cards are billed by your model provider to your own API key, for the model that writes them\. QBuddy itself charges nothing\./);
  const named = present.panelHtml([], null, { spent: 0, limit: 1, provider: 'models.example.com' }, 'NONCE', 'vscode-resource:');
  assert.match(named, /Cards are billed by models\.example\.com to your own API key/);
  assert.strictEqual(present.whoIsPaid('Anthropic'),
    'Cards are billed by Anthropic to your own API key, for the model that writes them. QBuddy itself charges nothing.');
  // A model served on the developer's own machine, through QBuddy's model bridge: no one is paid.
  assert.strictEqual(present.whoIsPaid('no one: the model runs on this machine'),
    'Cards are written by a model served on this machine: no one is paid for them. QBuddy itself charges nothing.');
  assert.match(present.whoIsPaid('OpenAI'), /^Cards are billed by OpenAI to your own API key/);
  assert.match(page, /data-do="apply" data-card="c1"/);
});

const OFFERED = { job: 'j1', entry: 'bell.py', device: 'ibm_fez', standing: 'offered', estimate_s: 2.252, ceiling_s: 5,
  predicted: [{ item: 0, fidelity: 0.953324, method: 'exact' }],
  predicted_figures: { source: 'reported', last_update_date: '2026-12-14T17:17:35Z' },
  window: { ceiling_s: 60, used_s: 24, reserved_s: 1, left_s: 35 } };

test("a job's question is QBuddy's own figures: the time, the ceiling, the prediction and its figures, the 28 days, " +
     'and that QBuddy charges nothing', () => {
  const said = present.offerMessage(OFFERED);
  assert.strictEqual(said.message, "Send bell.py to IBM's ibm_fez?");
  assert.strictEqual(said.detail, [
    'QPU time: about 2.3 s, from your own IBM plan. IBM stops the job at 5 s, the ceiling, if it runs that long.',
    'Predicted: fidelity 0.953 (computed exactly), under the figures IBM reported for ibm_fez, last updated 14 Dec 2026, 17:17 UTC.',
    'Of the 60 s of QPU time you allow QBuddy in 28 days: 24 s used, 1 s held for jobs whose final QPU time IBM has not given, 35 s left.',
    'QBuddy itself charges nothing.'].join('\n\n'));
  // Under the fake device's figures, it says so; with no prediction, it says that.
  const snapshot = present.offerMessage(Object.assign({}, OFFERED, {
    predicted_figures: { source: 'snapshot', name: 'FakeFez', last_update_date: '2025-02-26T08:00:00Z' } }));
  assert.match(snapshot.detail, /under the figures of the fake device in qiskit-ibm-runtime, from 26 Feb 2025\./);
  assert.match(present.offerMessage(Object.assign({}, OFFERED, { predicted: null })).detail,
    /QBuddy has no prediction for this program\./);
});

test("a job's state, its result beside its prediction, and the project's accuracy, in words", () => {
  assert.strictEqual(present.jobState({ standing: 'submitted', status: 'RUNNING' }), 'running at IBM');
  assert.strictEqual(present.jobState({ standing: 'not_submitted', why: 'the gateway refused' }), 'not sent: the gateway refused');
  const done = Object.assign({}, OFFERED, { standing: 'completed', usage_s: 2,
    compared: [{ item: 0, predicted: 0.904668, measured: 0.864847, error_ratio: 1.4177, right: true }] });
  assert.strictEqual(present.resultLine(done), 'measured 0.865 · predicted 0.905 · error 1.42× the predicted · right');
  assert.deepStrictEqual(present.lenses(done, 'ibm_fez', true).map((l) => [l.act, l.title]), [
    ['run', '$(play) Run on ibm_fez…'],
    ['show', '$(graph) Last on ibm_fez: measured 0.865 · predicted 0.905 · error 1.42× the predicted · right']]);
  // Hardware off: no run, but the last result still.
  assert.deepStrictEqual(present.lenses(done, 'ibm_fez', false).map((l) => l.act), ['show']);
  assert.deepStrictEqual(present.lenses(OFFERED, 'ibm_fez', true).map((l) => l.act), ['answer']);
  assert.strictEqual(present.measuredNotice(Object.assign({}, done, { compared: [Object.assign({}, done.compared[0],
    { error_ratio: 2.4, right: false })] })), "QBuddy: bell.py on ibm_fez measured 0.865, against 0.905 predicted: " +
    "the error was 2.40× the predicted, outside QBuddy's factor of two. It used 2 s of QPU time.");
  assert.strictEqual(present.accuracyLine({ all: { predictions: 15, right: 10, interval: [0.3838, 0.8818] },
    sent: { all: { predictions: 15, right: 15, interval: [0.7820, 1] } } }),
  'Predictions right: 10 of 15 (95% interval 38% to 88%) as filed with each job; 15 of 15 (95% interval 78% to 100%) ' +
    'under the figures IBM reported when each job was sent. Right is the measured error within a factor of two of the predicted.');
  assert.strictEqual(present.accuracyLine({ all: { predictions: 0 } }), null);
});

test("the panel's jobs are escaped, and an offer there has its two answers", () => {
  const html = present.jobsHtml([Object.assign({}, OFFERED, { entry: '<img src=x onerror=alert(1)>.py' })], null, true);
  assert.ok(!html.includes('<img'), html);
  assert.match(html, /&lt;img src=x onerror=alert\(1\)&gt;\.py/);
  assert.match(html, /<button data-do="send" data-job="j1">Send to IBM…<\/button>/);
  assert.match(html, /<button data-do="decline" data-job="j1" class="secondary">Don't send<\/button>/);
  assert.match(html, /QBuddy itself charges nothing/);
  // An offer declined, or void, never ran: it is not listed.
  assert.match(present.jobsHtml([Object.assign({}, OFFERED, { standing: 'declined' })], null, true), /No jobs yet/);
});

test('hardware asked for and not ready says why where a job would be offered, and so do cards in the panel', () => {
  const off = 'no IBM key is kept: qbuddy key ibm';
  assert.deepStrictEqual(present.lenses(null, 'ibm_fez', false, false, off),
    [{ title: '$(info) Jobs are off: no IBM key is kept: qbuddy key ibm', act: 'show' }]);
  assert.deepStrictEqual(present.lenses(null, 'ibm_fez', false), []);
  const page = present.panelHtml([], null, { spent: 0, limit: null, provider: null, off: 'no key is kept for Anthropic, who writes the cards: qbuddy key model' },
    'NONCE', 'vscode-resource:', { list: [], accuracy: null, hardware: false, off });
  assert.match(page, /QBuddy: Hardware is on, but jobs are off until this is done: no IBM key is kept: qbuddy key ibm\. The programs are read all the same\./);
  assert.match(page, /Cards are off until this is done: no key is kept for Anthropic, who writes the cards: qbuddy key model\./);
  assert.doesNotMatch(page, /Today's cards/);
});

test('the cards tab presses the limit as it is set, and says why a watch asks for no card', () => {
  const model = { provider: 'anthropic', model: 'claude-opus-5-5', provider_name: 'Anthropic', key_kept: true,
    suggested: { anthropic: 'claude-opus-5-5', openai: 'gpt-6.2-sol' } };
  const pressed = (page) => /data-do="limit" data-value="(\w+)" aria-pressed="true"/.exec(page)[1];
  // The limit as it is set, whatever the watch running since before it was set says.
  assert.strictEqual(pressed(present.cardsTabHtml({ spend: { spent: 0, limit: null, provider: 'Anthropic' }, model, limit: 1 })), '1');
  assert.strictEqual(pressed(present.cardsTabHtml({ spend: null, model, limit: 2 })), '2');
  assert.strictEqual(pressed(present.cardsTabHtml({ spend: { spent: 0, limit: 5, provider: 'Anthropic' }, model, limit: null })), '0');
  assert.match(present.cardsTabHtml({ spend: null, model, limit: 3.5 }), /data-value="other" aria-pressed="true">\$3\.50</);
  // A QBuddy that does not say how the limit is set: the limit of the watch that is running.
  assert.strictEqual(pressed(present.cardsTabHtml({ spend: { spent: 0, limit: 5, provider: 'Anthropic' }, model })), '5');
  assert.strictEqual(pressed(present.cardsTabHtml({ spend: null, model })), '0');
  // Why the watch asks for none, where the limit is: not "Today's cards: $0.00" under a limit that looks in force.
  const off = present.cardsTabHtml({ spend: { spent: 0, limit: null, provider: null,
    off: "zunde's gateway did not start" }, model, limit: 1 });
  assert.match(off, /<span class="quiet qb-warn-text">Cards are off until this is done: zunde&#39;s gateway did not start\.<\/span>/);
  assert.doesNotMatch(off, /Today/);
  assert.match(present.cardsTabHtml({ spend: { spent: 0.2, limit: 1, provider: 'Anthropic' }, model, limit: 1 }),
    /<span class="quiet">Today&#39;s cards: \$0\.20 of \$1\.00\.<\/span>/);
});

test('a job whose results were not read says why in one sentence, whatever ends the reason', () => {
  const job = { entry: 'bell.py', device: 'ibm_fez', usage_s: 3,
    measured: { failed: "the results are not the Executor's: ValueError: Missing schema version." } };
  assert.strictEqual(present.measuredNotice(job), "QBuddy: bell.py on ibm_fez: results not read: the results are not " +
    "the Executor's: ValueError: Missing schema version. It used 3 s of QPU time.");
  assert.strictEqual(present.measuredNotice({ entry: 'bell.py', device: 'ibm_fez', measured: { failed: 'no results' } }),
    'QBuddy: bell.py on ibm_fez: results not read: no results.');
});
