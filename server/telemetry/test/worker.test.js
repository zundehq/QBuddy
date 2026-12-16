// The telemetry server: it takes QBuddy's events as the allow-list has them, refuses an upload with anything else
// in it, stores no address and no time of day, stores an upload sent again once, and holds one installation to so
// many uploads a day. node --no-warnings --test test/worker.test.js
import assert from 'node:assert';
import { test } from 'node:test';
import worker from '../worker.js';
import { d1 } from './d1.js';

const INSTALL = '0123456789abcdef0123456789abcdef';
const OTHER = 'fedcba9876543210fedcba9876543210';
const RUN = '0123456789abcdef';
const DAY = '2026-12-14';
const at = (event) => ({ v: 1, install: INSTALL, run: RUN, day: DAY, ...event });
// One watch's events, as host/qbuddy/telemetry.py keeps them.
const EVENTS = [
  at({ event: 'started', qbuddy: '0.1.0.dev0', python: '3.14', os: 'linux', machine: 'x86_64', editor: 'vscode' }),
  at({ event: 'watch_started', since_start_ms: 4121, files: 3 }),
  at({ event: 'reading', analyser: 'idle', version: 1, took_ms: 212, failed: false, cached: false,
    findings: { found: 2, matter: 1, kinds: ['idle_without_decoupling'] } }),
  at({ event: 'analysed', since_noticed_ms: 611 }),
  at({ event: 'card', standing: 'written', kind: 'idle_without_decoupling', analyser: 'idle', took_s: 24.4,
    cost_usd: 0.061, cost_from: 'harness' }),
  at({ event: 'proposal', standing: 'proposed', evidence: { equivalent: true, strength: 'proven' } }),
  at({ event: 'answer', answer: 'yes', taken: true }),
  at({ event: 'job', standing: 'completed', status: 'COMPLETED', usage_s: 3, usage_final: true, estimate_s: 2.3,
    ceiling_s: 10, predicted_filed: 'at_offer',
    compared: [{ method: 'digital', type: '11 to 20 qubits', technique: null, right: true }] }),
  at({ event: 'watch_stopped' }),
];

function post(body, headers = {}) {
  const text = typeof body === 'string' ? body : JSON.stringify(body);
  return new Request('https://telemetry.example/v1/events', {
    method: 'POST', body: text, headers: { 'Content-Type': 'application/json', ...headers },
  });
}

async function sent(body, env, headers) {
  const reply = await worker.fetch(post(body, headers), env);
  return { status: reply.status, said: (await reply.text()).trim() };
}

test("a watch's events are taken, and stored as one upload, with the day it came and nothing of who sent it", async () => {
  const env = { DB: d1() };
  const reply = await sent({ v: 1, events: EVENTS }, env, { 'CF-Connecting-IP': '203.0.113.7', 'User-Agent': 'qbuddy-telemetry/1' });
  assert.strictEqual(reply.status, 204);
  const rows = env.DB.db.prepare('SELECT * FROM uploads').all();
  assert.strictEqual(rows.length, 1);
  assert.strictEqual(rows[0].install, INSTALL);
  assert.strictEqual(rows[0].events, EVENTS.length);
  assert.match(rows[0].day, /^\d{4}-\d{2}-\d{2}$/);
  assert.deepStrictEqual(JSON.parse(rows[0].body), EVENTS);
  assert.ok(!JSON.stringify(rows).includes('203.0.113.7'));
  assert.ok(!JSON.stringify(rows).includes('qbuddy-telemetry/1'));
  // Each event, one row each, for SQL.
  const kinds = env.DB.db.prepare("SELECT json_extract(event, '$.event') AS kind, COUNT(*) AS n FROM events GROUP BY kind").all();
  assert.strictEqual(kinds.reduce((sum, row) => sum + row.n, 0), EVENTS.length);
});

test('an upload sent again is stored once', async () => {
  const env = { DB: d1() };
  assert.strictEqual((await sent({ v: 1, events: EVENTS }, env)).status, 204);
  assert.strictEqual((await sent({ v: 1, events: EVENTS }, env)).status, 204);
  assert.strictEqual(env.DB.db.prepare('SELECT COUNT(*) AS n FROM uploads').get().n, 1);
});

test('anything not in the allow-list is refused, and the whole upload with it', async () => {
  const env = { DB: d1() };
  const refused = [
    [{ v: 1, events: [at({ event: 'reading', analyser: 'Turn on dynamical decoupling' })] }, /analyser is not of its kind/],
    [{ v: 1, events: [at({ event: 'reading', analyser: '/home/someone/bell.py' })] }, /analyser/],
    [{ v: 1, events: [at({ event: 'card', standing: 'written', card_text: 'the words of a card' })] }, /card_text is not kept/],
    [{ v: 1, events: [at({ event: 'job', status: 'COMPLETED', ibm_job: 'd4f00ba5' })] }, /ibm_job is not kept/],
    [{ v: 1, events: [at({ event: 'build', entry: 'bell.py' })] }, /not an event that is kept/],
    [{ v: 1, events: [at({ event: 'answer', answer: 'maybe' })] }, /answer is not of its kind/],
    [{ v: 1, events: [at({ event: 'job', compared: [{ method: 'digital', right: true, measured: 0.026 }] })] }, /compared/],
    [{ v: 1, events: [at({ event: 'reading', findings: { found: 1, matter: 1, kinds: ['a finding, in words'] } })] }, /findings/],
    [{ v: 1, events: [{ ...EVENTS[1], install: 'someone@example.com' }] }, /install is not of its kind/],
    [{ v: 1, events: [{ ...EVENTS[1], day: '2026-12-14T22:41:07Z' }] }, /day is not of its kind/],
    [{ v: 1, events: [{ event: 'watch_stopped', v: 1, install: INSTALL, day: DAY }] }, /run is missing/],
    [{ v: 1, events: [EVENTS[0], { ...EVENTS[1], install: OTHER }] }, /another installation/],
    [{ v: 1, events: EVENTS, sender: 'someone' }, /nothing else/],
    [{ v: 2, events: EVENTS }, /not a version/],
    [{ v: 1, events: [] }, /from 1 to 1000 events/],
    [{ v: 1, events: Array.from({ length: 1001 }, () => EVENTS[8]) }, /from 1 to 1000 events/],
  ];
  for (const [upload, why] of refused) {
    const reply = await sent(upload, env);
    assert.strictEqual(reply.status, 422, JSON.stringify(upload).slice(0, 200));
    assert.match(reply.said, why);
  }
  assert.strictEqual(env.DB.db.prepare('SELECT COUNT(*) AS n FROM uploads').get().n, 0);
});

test('what is not an upload, too large, or not a POST to /v1/events is turned away', async () => {
  const env = { DB: d1() };
  assert.strictEqual((await sent('{"v": 1, "events": [', env)).status, 400);
  assert.strictEqual((await sent({ v: 1 }, env)).status, 400);
  assert.strictEqual((await sent([EVENTS], env)).status, 400);
  const large = JSON.stringify({ v: 1, events: EVENTS }) + ' '.repeat(262145);
  assert.strictEqual((await sent(large, env)).status, 413);
  assert.strictEqual((await worker.fetch(new Request('https://telemetry.example/v1/events'), env)).status, 405);
  assert.strictEqual((await worker.fetch(new Request('https://telemetry.example/'), env)).status, 404);
  assert.strictEqual((await worker.fetch(new Request('https://telemetry.example/v1/events/x', { method: 'POST', body: '{}' }), env)).status, 404);
});

test('one installation is held to 48 uploads a day; another is not held by it', async () => {
  const env = { DB: d1() };
  for (let n = 0; n < 48; n += 1) {
    const reply = await sent({ v: 1, events: [at({ event: 'analysed', since_noticed_ms: n })] }, env);
    assert.strictEqual(reply.status, 204);
  }
  assert.strictEqual((await sent({ v: 1, events: [at({ event: 'analysed', since_noticed_ms: 48 })] }, env)).status, 429);
  const other = { ...at({ event: 'analysed', since_noticed_ms: 1 }), install: OTHER };
  assert.strictEqual((await sent({ v: 1, events: [other] }, env)).status, 204);
});

test('when the database cannot store it, QBuddy is told to send it again later', async () => {
  const env = { DB: d1() };
  env.DB.fail();
  assert.strictEqual((await sent({ v: 1, events: EVENTS }, env)).status, 503);
});
