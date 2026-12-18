'use strict';
// Getting started, from what `qbuddy doctor --json` says: what is ready, and the one command for what is not.
const test = require('node:test');
const assert = require('node:assert');
const install = require('../lib/install');

const PODMAN = 'sudo apt install -y podman';
const OPENSHELL = 'curl -LsSf https://raw.githubusercontent.com/ai-openshell/openshell/v0.1.10/install.sh | ' +
  'OPENSHELL_VERSION=v0.1.10 sh';

function doctor(failing = [], ready = {}) {
  const fixes = { podman: PODMAN, openshell: OPENSHELL, gateway: 'systemctl --user enable --now openshell-gateway',
    landlock: "a kernel with Landlock: Ubuntu's has it", image: 'qbuddy image build' };
  const names = ['python', 'podman', 'openshell', ...(failing.includes('openshell') ? [] : ['gateway']), 'landlock', 'image'];
  return { checks: names.map((name) => ({ group: 'readings', name, ok: !failing.includes(name),
    said: `${name} ${failing.includes(name) ? 'is not there' : 'is there'}`, fix: failing.includes(name) ? fixes[name] : null })),
  ready: Object.assign({ readings: failing.length === 0, cards: false, jobs: false }, ready) };
}

test('a machine with Podman, OpenShell, its gateway and Landlock is ready, whatever the image', () => {
  assert.deepStrictEqual(install.readiness(doctor(['image'])),
    { machine: true, image: false, readings: false, cards: false, jobs: false });
  assert.deepStrictEqual(install.readiness(doctor([], { cards: true })),
    { machine: true, image: true, readings: true, cards: true, jobs: false });
});

test('nothing said, or something not doctor\'s, is ready for nothing', () => {
  for (const said of [null, {}, { checks: 'no' }]) {
    assert.deepStrictEqual(install.readiness(said), { machine: false, image: false, readings: false, cards: false, jobs: false });
  }
  assert.ok(install.machineCommand(null).why.includes('could not check'));
});

test('the command installs what the machine lacks, and only that', () => {
  assert.deepStrictEqual(install.machineCommand(doctor(['podman', 'openshell', 'image'])), { text: `${PODMAN} && ${OPENSHELL}` });
  assert.deepStrictEqual(install.machineCommand(doctor(['openshell'])), { text: OPENSHELL });
  assert.deepStrictEqual(install.machineCommand(doctor(['gateway'])), { text: 'systemctl --user enable --now openshell-gateway' });
  assert.ok(install.machineCommand(doctor(['image'])).why.startsWith('Podman and OpenShell are installed'));
});

test('no command is typed for a kernel without Landlock: it says why', () => {
  const said = install.machineCommand(doctor(['podman', 'landlock']));
  assert.strictEqual(said.text, undefined);
  assert.strictEqual(said.why, "landlock is not there. QBuddy's sandbox needs it: a kernel with Landlock: Ubuntu's has it.");
});

test('each check is a line, as qbuddy doctor prints it, under its group', () => {
  const lines = install.lines(doctor(['image']));
  assert.deepStrictEqual(lines.slice(0, 3), ['', 'Readings', '  ✓ python is there']);
  assert.deepStrictEqual(lines.slice(-2), ['  ✗ image is not there', '      qbuddy image build']);
});

test('the daily limit is what doctor says is set: dollars, none, or not said by a QBuddy from before it did', () => {
  assert.strictEqual(install.dailyLimit({ checks: [], daily_usd: 2.5 }), 2.5);
  assert.strictEqual(install.dailyLimit({ checks: [], daily_usd: null }), null);
  assert.strictEqual(install.dailyLimit({ checks: [], daily_usd: 0 }), null);
  assert.strictEqual(install.dailyLimit({ checks: [] }), undefined);
  assert.strictEqual(install.dailyLimit(null), undefined);
  assert.strictEqual(install.needs({ checks: [], ready: { cards: true }, daily_usd: 1 }).daily_usd, 1);
});

test('what a watch takes of what is set up changes only with a part that is ready', () => {
  const said = (ready, more) => Object.assign({ checks: [], ready }, more);
  const at = (cards, jobs = null) => ({ cards, jobs });
  const nothing = install.inUse(said({ readings: true, cards: false, jobs: false }, { daily_usd: null, keys_kept_at: at(null) }));
  // The limit answered, or a key kept, before its part is whole: nothing a watch could use has changed.
  assert.strictEqual(install.inUse(said({ cards: false, jobs: false }, { daily_usd: 1, keys_kept_at: at(null) })), nothing);
  assert.strictEqual(install.inUse(said({ cards: false, jobs: false }, { daily_usd: null, keys_kept_at: at(7, 7) })), nothing);
  assert.strictEqual(install.inUse(null), nothing);
  // Cards whole: it changes once, and again with another limit or another key of theirs.
  const cards = install.inUse(said({ cards: true, jobs: false }, { daily_usd: 1, keys_kept_at: at(7) }));
  assert.notStrictEqual(cards, nothing);
  assert.strictEqual(install.inUse(said({ cards: true, jobs: false }, { daily_usd: 1, keys_kept_at: at(7) })), cards);
  assert.notStrictEqual(install.inUse(said({ cards: true, jobs: false }, { daily_usd: 2, keys_kept_at: at(7) })), cards);
  assert.notStrictEqual(install.inUse(said({ cards: true, jobs: false }, { daily_usd: 1, keys_kept_at: at(8) })), cards);
  // Jobs are apart: IBM's key kept, or jobs made ready, changes nothing for cards.
  assert.strictEqual(install.inUse(said({ cards: true, jobs: false }, { daily_usd: 1, keys_kept_at: at(7, 9) })), cards);
  const [ofCards, ofJobs] = JSON.parse(install.inUse(said({ cards: true, jobs: true }, { daily_usd: 1, keys_kept_at: at(7, 9) })));
  assert.deepStrictEqual(JSON.parse(cards), [ofCards, null]);
  assert.deepStrictEqual(ofJobs, [9]);
  assert.strictEqual(install.needs(said({ cards: true }, { daily_usd: 1, keys_kept_at: at(7) })).in_use, cards);
  // A QBuddy that does not say when a key was kept: ready or not is still told apart.
  assert.notStrictEqual(install.inUse(said({ cards: true })), install.inUse(said({ cards: false })));
  // Never a key: only when one was last kept.
  assert.doesNotMatch(cards, /sk-|key/);
});
