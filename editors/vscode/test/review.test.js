'use strict';
// When QBuddy asks how it has gone (lib/review.js): on the third day with findings in the developer's own code, never
// for the tour, at most twice, and never again once answered for good.
const test = require('node:test');
const assert = require('node:assert');
const review = require('../lib/review');

test('a day is the developer\'s own calendar day, and days are counted across months and years', () => {
  assert.strictEqual(review.day(new Date(2026, 11, 17, 23, 59)), '2026-12-17');
  assert.strictEqual(review.day(new Date(2026, 0, 5, 0, 1)), '2026-01-05');
  assert.strictEqual(review.later('2026-12-17', 14), '2026-12-31');
  assert.strictEqual(review.later('2026-12-25', 14), '2027-01-08');
  assert.strictEqual(review.later('2027-02-20', 14), '2027-03-06');
});

test('the tour is told apart, as VS Code and JupyterLab name its folder', () => {
  assert.ok(review.isTour('/home/dev/qbuddy-tour'));
  assert.ok(review.isTour('/home/dev/qbuddy-tour/'));
  assert.ok(review.isTour('qbuddy-tour'));
  assert.ok(review.isTour('C:\\Users\\dev\\qbuddy-tour'));
  assert.ok(!review.isTour('/home/dev/qbuddy-tour-notes'));
  assert.ok(!review.isTour('/home/dev/bell'));
  assert.ok(!review.isTour(''));        // the folder JupyterLab serves, as a project
  assert.ok(!review.isTour(null));
});

test('each day with findings is counted once, and QBuddy asks only on the third', () => {
  let kept;
  for (const [today, asks] of [['2026-12-17', false], ['2026-12-17', false], ['2026-12-18', false], ['2026-12-21', true]]) {
    kept = review.counted(kept, today) || kept;
    assert.strictEqual(review.due(kept, today), asks, today);
  }
  assert.deepStrictEqual(kept.days, ['2026-12-17', '2026-12-18', '2026-12-21']);
  assert.strictEqual(review.counted(kept, '2026-12-22'), null);   // enough are counted: nothing more is kept
});

test('"Not now", or the notice closed, asks once more two weeks later, and that is the last time', () => {
  let kept = { days: ['2026-12-17', '2026-12-18', '2026-12-21'] };
  kept = review.asking(kept, '2026-12-21');
  assert.deepStrictEqual(kept, { days: ['2026-12-17', '2026-12-18', '2026-12-21'], asked: 1, next: '2027-01-04',
    done: false });
  kept = review.answered(kept, undefined);          // closed, or never answered
  assert.strictEqual(review.due(kept, '2026-12-22'), false);
  assert.strictEqual(review.due(kept, '2027-01-03'), false);
  assert.strictEqual(review.due(kept, '2027-01-04'), true);
  kept = review.answered(review.asking(kept, '2027-01-04'), 'later');
  assert.strictEqual(kept.done, true);
  assert.strictEqual(review.due(kept, '2027-06-01'), false);
  assert.strictEqual(review.counted(kept, '2027-06-01'), null);
});

test('a review written, or "Don\'t ask again", ends it the first time', () => {
  const ready = { days: ['2026-12-17', '2026-12-18', '2026-12-21'] };
  for (const answer of ['review', 'never']) {
    const kept = review.answered(review.asking(ready, '2026-12-21'), answer);
    assert.strictEqual(kept.done, true, answer);
    assert.strictEqual(review.due(kept, '2027-01-04'), false, answer);
  }
});

test('anything else kept under its name is read as nothing kept', () => {
  for (const kept of [undefined, null, 'yes', 7, [], { days: 'today', asked: -1, next: 5, done: 'true' }]) {
    assert.strictEqual(review.due(kept, '2026-12-17'), false);
    assert.deepStrictEqual(review.counted(kept, '2026-12-17'),
      { days: ['2026-12-17'], asked: 0, next: null, done: false });
  }
});
