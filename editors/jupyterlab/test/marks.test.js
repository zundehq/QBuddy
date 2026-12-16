// The marks' places, and CodeMirror's lint state given them with no editor on a page: run with `npm test`.
const test = require('node:test');
const assert = require('node:assert');
const { spanIn, served } = require('../lib/marks.js');

const CELL = 'from qiskit import QuantumCircuit\nqc = QuantumCircuit(2)\n    isa = pm.run(qc)\n';

test('a mark is on the edit\'s old text if the cell has it', () => {
  const at = CELL.indexOf('pm.run(qc)');
  assert.deepStrictEqual(spanIn(CELL, 1, 'pm.run(qc)\n'), { from: at, to: at + 'pm.run(qc)'.length });
});

test('else on the line QBuddy names, without its indentation; a line past the end is the last', () => {
  const third = CELL.indexOf('isa');
  assert.deepStrictEqual(spanIn(CELL, 3, 'not here'), { from: third, to: third + 'isa = pm.run(qc)'.length });
  assert.deepStrictEqual(spanIn(CELL, 1, null), { from: 0, to: 'from qiskit import QuantumCircuit'.length });
  const last = spanIn('x = 1\n', 9, null);
  assert.ok(last.from <= last.to && last.to <= 'x = 1\n'.length);
  assert.deepStrictEqual(spanIn('', 1, null), { from: 0, to: 0 });
});

test('a file named from the project is found from the folder JupyterLab serves, never outside the project', () => {
  assert.strictEqual(served('', 'bell.py'), 'bell.py');
  assert.strictEqual(served('work/circuits', 'notebooks/mirror.ipynb'), 'work/circuits/notebooks/mirror.ipynb');
  assert.strictEqual(served('work/circuits', './a/../bell.py'), 'work/circuits/bell.py');
  assert.strictEqual(served('work/circuits', '../secret.py'), null);
  assert.strictEqual(served('', '../x.py'), null);
});

test("CodeMirror's lint state takes QBuddy's marks, with no page", () => {
  const { EditorState } = require('@codemirror/state');
  const { setDiagnostics, forEachDiagnostic } = require('@codemirror/lint');
  let state = EditorState.create({ doc: CELL });
  const span = spanIn(CELL, 3, null);
  state = state.update(setDiagnostics(state, [{ ...span, severity: 'error', source: 'QBuddy', message: 'Not compiled' }])).state;
  const found = [];
  forEachDiagnostic(state, (d, from, to) => found.push([d.message, from, to]));
  assert.deepStrictEqual(found, [['Not compiled', span.from, span.to]]);
  // The marks move with the text typed before them, until the watch reads the saved cell again.
  state = state.update({ changes: { from: 0, insert: '# a note\n' } }).state;
  const moved = [];
  forEachDiagnostic(state, (d, from) => moved.push(from));
  assert.deepStrictEqual(moved, [span.from + '# a note\n'.length]);
});
