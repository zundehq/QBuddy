'use strict';
// The extension, activated against a stand-in for VS Code's API and a stand-in qbuddy that prints a watch's events
// and answers what it is sent: the underline, the hover, the quick fixes, Apply, the counter, the panel, the end; and
// a job: offered from the lens above its program, asked about, sent, and its result shown beside its prediction.
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const Module = require('module');

class Position {
  constructor(line, character) { this.line = line; this.character = character; }
  compare(other) { return this.line - other.line || this.character - other.character; }
}
class Range {
  constructor(a, b, c, d) {
    if (typeof a === 'number') { this.start = new Position(a, b); this.end = new Position(c, d); }
    else { this.start = a; this.end = b; }
  }
  contains(p) { return this.start.compare(p) <= 0 && p.compare(this.end) <= 0; }
  intersection(r) { return this.start.compare(r.end) <= 0 && r.start.compare(this.end) <= 0 ? this : undefined; }
}
const told = [];
const asked = [];
const typed = [];
const modals = [];            // each modal question: {message, detail, items}
const choices = [];           // what the developer chooses in each, in turn: an item, or undefined for closing it
const pressed = [];           // the button the developer presses on each notice that has buttons, in turn
const picks = [];             // what each quick pick offered
const registered = { hover: [], actions: [], lenses: [], commands: new Map(), diagnostics: new Map() };
const terminals = [];         // each terminal the extension made: its name, what was typed into it, and whether it was run
const executed = [];          // each command the extension ran that it did not register itself: [name, ...args]
const progressed = [];        // each notice of progress: its title, and the messages it showed
const shownDocuments = [];    // each document the extension opened in an editor: [path, options]
const afterClose = [];        // what the extension did to an output or underlines VS Code had closed
const notices = [];           // each notice with buttons: {message, items}
const browsed = [];           // each address the extension opened in the browser
const status = { text: '', tooltip: '', shown: false, show() { this.shown = true; }, hide() { this.shown = false; }, dispose() {} };
const goalStatus = { text: '', tooltip: '', shown: false, show() { this.shown = true; }, hide() { this.shown = false; }, dispose() {} };
let webview = null;
const config = {};
const nothing = () => ({ dispose() {} });
class EventEmitter {
  constructor() {
    this.listeners = [];
    this.event = (fn) => {
      this.listeners.push(fn);
      return { dispose: () => { this.listeners = this.listeners.filter((listener) => listener !== fn); } };
    };
  }
  fire(value) { for (const fn of [...this.listeners]) fn(value); }
  dispose() {}
}
function message(m, ...rest) {
  const options = rest[0] && typeof rest[0] === 'object' ? rest[0] : null;
  if (options && options.modal) {
    modals.push({ message: m, detail: options.detail, items: rest.slice(1) });
    return Promise.resolve(choices.shift());
  }
  told.push(m);
  const items = rest.filter((r) => typeof r === 'string');
  if (items.length) notices.push({ message: m, items });
  return Promise.resolve(items.length && pressed.length ? pressed.shift() : undefined);
}
const vscode = {
  Position, Range,
  Uri: { file: (p) => ({ scheme: 'file', fsPath: p, toString: () => `file://${p}` }), parse: (s) => ({ toString: () => s }) },
  Diagnostic: class { constructor(range, message, severity) { Object.assign(this, { range, message, severity }); } },
  DiagnosticSeverity: { Error: 0, Warning: 1, Information: 2 },
  MarkdownString: class { constructor(value) { this.value = value; } },
  Hover: class { constructor(contents, range) { Object.assign(this, { contents, range }); } },
  CodeAction: class { constructor(title, kind) { Object.assign(this, { title, kind }); } },
  CodeActionKind: { QuickFix: 'quickfix' },
  CodeLens: class { constructor(range, command) { Object.assign(this, { range, command }); } },
  EventEmitter,
  StatusBarAlignment: { Right: 2 },
  ProgressLocation: { Notification: 15 },
  ViewColumn: { One: 1, Beside: -2 },
  window: {
    createOutputChannel: () => {
      let closed = false;
      const write = (text) => { if (closed) afterClose.push(`output: ${text}`); };
      return { appendLine: write, append: write, dispose() { closed = true; } };
    },
    createStatusBarItem: (alignment, priority) => (priority === 101 ? goalStatus : status),
    showWarningMessage: message,
    showInformationMessage: message,
    showQuickPick: (items) => { picks.push(items); return Promise.resolve(items[0]); },
    showTextDocument: (uri, options) => { shownDocuments.push([uri.fsPath, options]); return Promise.resolve({}); },
    showErrorMessage: (m) => { told.push(m); return Promise.resolve(undefined); },
    setStatusBarMessage: () => nothing(),
    showInputBox: (options) => { asked.push(options.prompt); return Promise.resolve(typed.shift()); },
    createTerminal: (options) => {
      const terminal = { name: options.name, typed: [], shown: false, show() { this.shown = true; },
        sendText(text, run) { this.typed.push([text, run]); }, dispose() {} };
      terminals.push(terminal);
      return terminal;
    },
    onDidCloseTerminal: nothing,
    withProgress: (options, task) => {
      const notice = { title: options.title, messages: [] };
      progressed.push(notice);
      return Promise.resolve(task({ report: (m) => notice.messages.push(m.message) }, { onCancellationRequested: nothing }));
    },
    createWebviewPanel: () => {
      webview = { html: '', cspSource: 'vscode-resource:', onDidReceiveMessage(fn) { this.handler = fn; } };
      return { webview, onDidDispose() {}, reveal() {} };
    },
  },
  languages: {
    createDiagnosticCollection: () => {
      let closed = false;
      return {
        set: (uri, list) => (closed ? afterClose.push('underlines: set') : registered.diagnostics.set(uri.fsPath, list)),
        clear: () => (closed ? afterClose.push('underlines: clear') : registered.diagnostics.clear()),
        dispose() { closed = true; },
      };
    },
    registerHoverProvider: (selector, provider) => { registered.hover.push(provider); return nothing(); },
    registerCodeActionsProvider: (selector, provider) => { registered.actions.push(provider); return nothing(); },
    registerCodeLensProvider: (selector, provider) => { registered.lenses.push(provider); return nothing(); },
  },
  commands: {
    registerCommand: (name, fn) => { registered.commands.set(name, fn); return nothing(); },
    executeCommand: (name, ...args) => (registered.commands.has(name) ? registered.commands.get(name)(...args)
      : (executed.push([name, ...args]), Promise.resolve())),
  },
  workspace: {
    getConfiguration: () => ({ get: (key) => config[key] }),
    workspaceFolders: [], textDocuments: [], notebookDocuments: [],
    onDidChangeWorkspaceFolders: nothing, onDidOpenTextDocument: nothing, onDidOpenNotebookDocument: nothing,
    onDidSaveTextDocument: nothing, onDidChangeConfiguration: nothing,
  },
  env: { isTelemetryEnabled: true, onDidChangeTelemetryEnabled: nothing, uriScheme: 'vscode', appRoot: null,
    openExternal: (uri) => { browsed.push(uri.toString()); return Promise.resolve(true); } },
};
const load = Module._load;
Module._load = function (name, ...rest) { return name === 'vscode' ? vscode : load.call(this, name, ...rest); };
const extension = require('../extension');
const goalform = require('../lib/goalform');

test('when VS Code shuts QBuddy down, nothing is written to the output or the underlines it has closed', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'qbuddy-vscode-'));
  fs.writeFileSync(path.join(root, 'qbuddy.toml'), 'device = "ibm_fez"\n');
  const fake = path.join(root, 'qbuddy');
  // A watch that takes a moment to stop, and says so, as a real one does while its sandbox is taken down.
  fs.writeFileSync(fake, `#!${process.execPath}
const fs = require('fs');
process.stdout.write(JSON.stringify({ event: 'watching', root: process.argv[3], files: 1 }) + '\\n');
process.on('SIGTERM', () => {
  process.stderr.write('qbuddy: stopping; the sandbox is being taken down\\n');
  setTimeout(() => process.exit(0), 200);
});
setInterval(() => {}, 1000);
fs.writeFileSync(require('path').join(process.argv[3], 'started'), '');
`, { mode: 0o755 });
  config.command = fake;
  vscode.workspace.workspaceFolders = [{ uri: { fsPath: root } }];
  afterClose.length = 0;
  const context = { subscriptions: [] };
  try {
    extension.activate(context);
    await until(() => fs.existsSync(path.join(root, 'started')));
    // As VS Code does: it asks QBuddy to stop, and disposes what QBuddy made without waiting for the watch to end.
    const stopping = extension.deactivate();
    for (const made of context.subscriptions) made.dispose();
    await stopping;
    await new Promise((resolve) => setTimeout(resolve, 300));
    assert.deepStrictEqual(afterClose, []);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('an edit QBuddy wrote is undone from its notice, or from the command palette, and it is said so', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'qbuddy-vscode-'));
  fs.writeFileSync(path.join(root, 'qbuddy.toml'), 'device = "ibm_fez"\n');
  const heard = path.join(root, 'heard.txt');
  const fake = path.join(root, 'qbuddy');
  // A watch that says, as it starts, an edit written before (c0), then writes one now (c1); it undoes c1 when asked,
  // and cannot undo c0, whose file has changed since.
  fs.writeFileSync(fake, `#!${process.execPath}
const fs = require('fs');
if (['jobs', 'accuracy'].includes(process.argv[2])) process.exit(0);
const say = (event) => process.stdout.write(JSON.stringify(event) + '\\n');
say({ event: 'watching', root: process.argv[3], files: 1 });
say({ event: 'proposal', card: 'c0', standing: 'applied', file: 'ghz5.py', diff: '-a\\n+b', headline: 'Idle gaps', again: true });
say({ event: 'proposal', card: 'c1', standing: 'applied', file: 'bell.py', undo: false, why: null });
process.stdin.setEncoding('utf8');
process.stdin.on('data', (chunk) => {
  for (const line of chunk.split('\\n').filter(Boolean)) {
    fs.appendFileSync(${JSON.stringify(heard)}, line + '\\n');
    const said = JSON.parse(line);
    say({ event: 'answer', answer: said.answer, card: said.card, taken: true, why: null });
    if (said.card === 'c1') say({ event: 'proposal', card: 'c1', standing: 'undone', file: 'bell.py', undo: true, why: null });
    if (said.card === 'c0') say({ event: 'proposal', card: 'c0', standing: 'applied', file: 'ghz5.py', undo: true,
      why: "the file has changed since QBuddy's edit; nothing will be written" });
  }
});
process.on('SIGTERM', () => process.exit(0));
`, { mode: 0o755 });
  config.command = fake;
  vscode.workspace.workspaceFolders = [{ uri: { fsPath: root } }];
  told.length = 0;
  picks.length = 0;
  pressed.push('Undo');
  try {
    extension.activate({ subscriptions: [] });
    await until(() => told.includes('QBuddy put bell.py back as it was before the edit.'));
    assert.ok(told.includes('QBuddy wrote the edit to bell.py.'));
    assert.deepStrictEqual(fs.readFileSync(heard, 'utf8').trim().split('\n').map((l) => JSON.parse(l)),
      [{ answer: 'undo', card: 'c1' }]);
    // From the command palette: only the edit still as written is offered, named by its file and finding.
    await vscode.commands.executeCommand('qbuddy.undoEdit');
    assert.deepStrictEqual(picks[0].map((p) => [p.label, p.description, p.detail]), [['ghz5.py', 'Idle gaps', 'a → b']]);
    await until(() => told.some((t) => t.startsWith('QBuddy did not undo the edit to ghz5.py')));
    assert.ok(told.includes("QBuddy did not undo the edit to ghz5.py: the file has changed since QBuddy's edit; " +
      'nothing will be written'));
    assert.deepStrictEqual(JSON.parse(fs.readFileSync(heard, 'utf8').trim().split('\n')[1]), { answer: 'undo', card: 'c0' });
  } finally {
    pressed.length = 0;
    await extension.deactivate();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

const D = 'd'.repeat(64);
const OLD = 'result = sampler.run([qc]).result()';
const DIFF = `--- a/bell.py\n+++ b/bell.py\n@@ -3 +3,2 @@\n-    ${OLD}\n+    isa = pm.run(qc)\n+    result = sampler.run([isa]).result()\n`;
const EVENTS = [
  { event: 'cards', most: null, daily_usd: 1, spent_today_usd: 0.1, provider: 'Anthropic' },
  { event: 'watching', root: 'ROOT', files: 2 },
  { event: 'build', entry: 'bell.py', programs: [D], where: 'bell.py:3' },
  { event: 'program', digest: D, entry: 'bell.py', where: 'bell.py:3', device: 'ibm_fez' },
  { event: 'reading', digest: D, analyser: 'correctness', findings: [{ kind: 'not_compiled_for_device', matters: true,
    id: 'g1', headline: 'Not compiled for ibm_fez: IBM refuses it' }] },
  { event: 'card', card: 'c1', standing: 'asked', finding: 'g1', digest: D, where: 'bell.py:3',
    headline: 'Not compiled for ibm_fez: IBM refuses it' },
  { event: 'card', card: 'c1', standing: 'written', finding: 'g1', digest: D, cost_usd: 0.05, card_text: {
    short: 'Transpile for ibm_fez before running.', file: 'bell.py', old: OLD,
    new: 'isa = pm.run(qc)\nresult = sampler.run([isa]).result()' } },
  { event: 'proposal', card: 'c1', standing: 'proposed', diff: DIFF, evidence: [
    { analyser: 'equivalence', strength: 'proven', equivalent: true, says: 'The same.' }] },
];

function until(check, wait = 5000) {
  const deadline = Date.now() + wait;
  // Which wait ran out is said: the line that waited, which a timer's own stack does not have.
  const from = (/extension\.test\.js:(\d+)/.exec((new Error().stack || '').split('\n').slice(2).join('\n')) || [])[1];
  return new Promise((resolve, reject) => {
    const look = () => {
      if (check()) return resolve();
      if (Date.now() > deadline) return reject(new Error(`not within the time (waited for at line ${from})`));
      setTimeout(look, 20);
    };
    look();
  });
}

test('the extension shows a watch\'s card where the code is, and sends the answer back', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'qbuddy-vscode-'));
  fs.writeFileSync(path.join(root, 'qbuddy.toml'), 'device = "ibm_fez"\n');
  fs.writeFileSync(path.join(root, 'bell.py'), `from qiskit import QuantumCircuit\nqc = QuantumCircuit(2)\n    ${OLD}\n`);
  const heard = path.join(root, 'heard.txt');
  const events = path.join(root, 'events.jsonl');
  fs.writeFileSync(events, EVENTS.map((e) => JSON.stringify(e)).join('\n') + '\n');
  const fake = path.join(root, 'qbuddy');
  fs.writeFileSync(fake, `#!${process.execPath}
const fs = require('fs');
if (['jobs', 'accuracy'].includes(process.argv[2])) process.exit(0);
fs.writeFileSync(${JSON.stringify(heard)}, JSON.stringify([...process.argv.slice(2), process.env.QBUDDY_EDITOR,
  process.env.QBUDDY_TELEMETRY || null]) + '\\n');
process.stdout.write(fs.readFileSync(${JSON.stringify(events)}, 'utf8'));
process.stdin.setEncoding('utf8');
process.stdin.on('data', (chunk) => {
  for (const line of chunk.split('\\n').filter(Boolean)) {
    fs.appendFileSync(${JSON.stringify(heard)}, line + '\\n');
    const said = JSON.parse(line);
    process.stdout.write(JSON.stringify({ event: 'answer', answer: said.answer, card: said.card, taken: said.card === 'c1',
      why: said.card === 'c1' ? null : 'no card of that name' }) + '\\n');
  }
});
process.on('SIGTERM', () => { process.stdout.write('{"event":"stopped"}\\n'); process.exit(0); });
`, { mode: 0o755 });
  config.command = fake;
  vscode.workspace.workspaceFolders = [{ uri: { fsPath: root } }];
  const context = { subscriptions: [] };
  try {
    extension.activate(context);
    const file = path.join(root, 'bell.py');
    await until(() => (registered.diagnostics.get(file) || []).length === 1 && status.text.includes('QBuddy 1'));
    assert.deepStrictEqual(JSON.parse(fs.readFileSync(heard, 'utf8').split('\n')[0]), ['watch', root, 'vscode', null]);

    // The underline: on the code the card would change, without its indentation; an error, with QBuddy's headline.
    const [diagnostic] = registered.diagnostics.get(file);
    assert.strictEqual(diagnostic.message, 'Not compiled for ibm_fez: IBM refuses it');
    assert.strictEqual(diagnostic.severity, vscode.DiagnosticSeverity.Error);
    assert.deepStrictEqual([diagnostic.range.start.line, diagnostic.range.start.character, diagnostic.range.end.character],
      [2, 4, 4 + OLD.length]);
    assert.match(status.tooltip, /Today's cards: \$0\.15 of \$1\.00\nCards are billed by Anthropic to your own API key/);
    assert.match(status.tooltip, /QBuddy itself charges nothing/);

    // The hover: the short card, the edit, the check, and three links, made by the extension and trusted for its
    // three commands only.
    const document = { uri: vscode.Uri.file(file) };
    const hover = registered.hover[0].provideHover(document, new Position(2, 10));
    assert.match(hover.contents.value, /Transpile for ibm\\_fez before running/);  // escaped, as Markdown
    assert.match(hover.contents.value, /replaces 1 line with 2/);
    assert.match(hover.contents.value, /Proven the same/);
    assert.deepStrictEqual(hover.contents.isTrusted, { enabledCommands: ['qbuddy.apply', 'qbuddy.dismiss', 'qbuddy.showMore'] });
    const apply = /\[Apply\]\(command:qbuddy\.apply\?([^)]+)\)/.exec(hover.contents.value);
    assert.deepStrictEqual(JSON.parse(decodeURIComponent(apply[1])), [root, 'c1']);
    assert.strictEqual(registered.hover[0].provideHover(document, new Position(0, 3)), undefined);

    // The quick fixes.
    const actions = registered.actions[0].provideCodeActions(document, new Range(2, 6, 2, 6));
    assert.deepStrictEqual(actions.map((a) => a.title),
      ['QBuddy: replaces 1 line with 2', 'QBuddy: show the whole card', 'QBuddy: dismiss this card']);

    // Apply: the watch is sent the yes, and the hover says the edit is being written.
    await vscode.commands.executeCommand(...[actions[0].command.command, ...actions[0].command.arguments]);
    await until(() => fs.readFileSync(heard, 'utf8').includes('"answer":"yes"'));
    assert.deepStrictEqual(JSON.parse(fs.readFileSync(heard, 'utf8').trim().split('\n').pop()), { answer: 'yes', card: 'c1' });
    await until(() => /Writing the edit/.test(registered.hover[0].provideHover(document, new Position(2, 10)).contents.value));

    // An answer the watch does not take is said, with its why.
    vscode.commands.executeCommand('qbuddy.dismiss', root, 'nope');
    await until(() => told.some((m) => m.includes('no card of that name')));

    // The panel: the whole card, escaped, and its buttons talk back.
    vscode.commands.executeCommand('qbuddy.showMore', root, 'c1');
    await until(() => webview && webview.html.includes('Transpile for ibm_fez'));
    assert.match(webview.html, /Content-Security-Policy/);
    webview.handler({ do: 'dismiss', card: 'c1' });
    await until(() => fs.readFileSync(heard, 'utf8').includes('"answer":"dismiss","card":"c1"'));
    await until(() => (registered.diagnostics.get(file) || []).length === 0);
  } finally {
    await extension.deactivate();
    fs.rmSync(root, { recursive: true, force: true });
  }
  assert.match(status.text, /QBuddy/);
});

test('a watch that ends by itself says why in the status bar', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'qbuddy-vscode-'));
  fs.writeFileSync(path.join(root, 'qbuddy.toml'), 'device = "ibm_fez"\n');
  const fake = path.join(root, 'qbuddy');
  fs.writeFileSync(fake, `#!${process.execPath}
process.stderr.write('qbuddy: ' + process.argv[3] + ' is watched already, by another qbuddy watch; stop that one first\\n');
process.exit(2);
`, { mode: 0o755 });
  config.command = fake;
  vscode.workspace.workspaceFolders = [{ uri: { fsPath: root } }];
  try {
    extension.activate({ subscriptions: [] });
    await until(() => status.text === '$(error) QBuddy');
    assert.strictEqual(status.tooltip, `${root} is watched already, by another qbuddy watch; stop that one first`);
  } finally {
    await extension.deactivate();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("with VS Code's telemetry off, QBuddy's is off too", async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'qbuddy-vscode-'));
  fs.writeFileSync(path.join(root, 'qbuddy.toml'), 'device = "ibm_fez"\n');
  const heard = path.join(root, 'heard.txt');
  const fake = path.join(root, 'qbuddy');
  fs.writeFileSync(fake, `#!${process.execPath}
require('fs').writeFileSync(${JSON.stringify(heard)}, String(process.env.QBUDDY_TELEMETRY));
process.exit(2);
`, { mode: 0o755 });
  config.command = fake;
  vscode.workspace.workspaceFolders = [{ uri: { fsPath: root } }];
  vscode.env.isTelemetryEnabled = false;
  try {
    extension.activate({ subscriptions: [] });
    await until(() => fs.existsSync(heard) && fs.readFileSync(heard, 'utf8') === 'off');
    vscode.env.isTelemetryEnabled = true;
    config.telemetry = false;
    await extension.deactivate();
    fs.unlinkSync(heard);
    extension.activate({ subscriptions: [] });
    await until(() => fs.existsSync(heard) && fs.readFileSync(heard, 'utf8') === 'off');
  } finally {
    vscode.env.isTelemetryEnabled = true;
    delete config.telemetry;
    await extension.deactivate();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('wherever cards cost money, it is said who is paid: the provider the watch names, never QBuddy', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'qbuddy-vscode-'));
  fs.writeFileSync(path.join(root, 'qbuddy.toml'), 'device = "ibm_fez"\n');
  const fake = path.join(root, 'qbuddy');
  fs.writeFileSync(fake, `#!${process.execPath}
if (['jobs', 'accuracy'].includes(process.argv[2])) process.exit(0);
if (process.argv[2] === 'cards') {
  process.stdout.write(JSON.stringify({ daily_usd: Number(process.argv[4]), spent_today_usd: 0.15,
    provider: 'models.example.com' }) + '\\n');
  process.exit(0);
}
process.stdout.write('{"event":"cards","most":null,"daily_usd":1,"spent_today_usd":0.95,"provider":"models.example.com"}\\n');
process.stdout.write('{"event":"card_limit","spent_usd":0.95,"limit_usd":1}\\n');
process.stdin.resume();
process.on('SIGTERM', () => process.exit(0));
`, { mode: 0o755 });
  config.command = fake;
  vscode.workspace.workspaceFolders = [{ uri: { fsPath: root } }];
  told.length = 0;
  try {
    extension.activate({ subscriptions: [] });
    // The day's limit is reached: the message says the limit, and who is paid: the provider the watch named.
    await until(() => told.some((m) => m.includes('reached your daily limit of $1.00')));
    const reached = told.find((m) => m.includes('reached your daily limit'));
    assert.match(reached, /Cards are billed by models\.example\.com to your own API key, for the model that writes them\. QBuddy itself charges nothing\./);
    assert.ok(!reached.includes('Anthropic'), reached);

    // Setting the limit: the question and the answer both say who is paid, in words, not QBuddy's JSON.
    typed.push('2');
    vscode.commands.executeCommand('qbuddy.setDailyLimit');
    await until(() => told.some((m) => m.includes('Cards may now cost up to $2.00 a day')));
    assert.match(asked.pop(), /Cards are billed by models\.example\.com to your own API key, .* QBuddy itself charges nothing/);
    const set = told.find((m) => m.includes('Cards may now cost'));
    assert.match(set, /\$0\.15 is spent today\. Cards are billed by models\.example\.com to your own API key, .* QBuddy itself charges nothing\./);
    assert.ok(!set.includes('{'), set);

    // And 0 turns them off: nothing more is spent.
    typed.push('0');
    vscode.commands.executeCommand('qbuddy.setDailyLimit');
    await until(() => told.some((m) => m.includes('nothing more is spent on them')));
  } finally {
    await extension.deactivate();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('a job is offered from the lens above its program, asked about with QBuddy\'s own figures, sent on a yes, and ' +
     'its result shown at the program, beside what was predicted', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'qbuddy-vscode-'));
  fs.writeFileSync(path.join(root, 'qbuddy.toml'), '[goal]\ndevice = "ibm_fez"\n');
  const file = path.join(root, 'bell.py');
  fs.writeFileSync(file, 'from qiskit import QuantumCircuit\nqc = QuantumCircuit(2)\n    job = sampler.run([isa])\n');
  const heard = path.join(root, 'heard.txt');
  const PREDICTED = [{ item: 0, fidelity: 0.953324, method: 'exact' }];
  const WINDOW = { ceiling_s: 60, used_s: 24, reserved_s: 0, left_s: 36 };
  const OLD = { job: 'old1', project: root, entry: 'bell.py', program: D, identity: 'I1', device: 'ibm_fez',
    estimate_s: 2.25, ceiling_s: 5, standing: 'completed', offered_at: 100, status: 'COMPLETED', usage_s: 2,
    ibm_job: 'never shown', predicted: { filed: 'at_offer', figures: 'snapshot', items: PREDICTED },
    compared: [{ item: 0, predicted: 0.9699, measured: 0.94, error_ratio: 1.996, right: true, figures: 'snapshot' }] };
  const ACCURACY = { which: 'filed', all: { predictions: 1, right: 1, interval: [0.025, 1] },
    sent: { all: { predictions: 1, right: 1, interval: [0.025, 1] } } };
  const WATCH = [
    { event: 'cards', most: 0, daily_usd: null, spent_today_usd: 0, provider: 'Anthropic' },
    { event: 'watching', root, files: 2 },
    { event: 'hardware', window: WINDOW },
    { event: 'build', entry: 'bell.py', programs: [D], where: 'bell.py:3' },
    { event: 'program', digest: D, identity: 'I1', entry: 'bell.py', where: 'bell.py:3', device: 'ibm_fez' },
  ];
  const offer = (job) => ({ event: 'job', job, standing: 'offered', entry: 'bell.py', where: 'bell.py:3', program: D,
    identity: 'I1', device: 'ibm_fez', estimate_s: 2.252, ceiling_s: 10, predicted: PREDICTED,
    predicted_says: 'Predicted under ibm_fez\'s noise as IBM reported it', resource_units: 0.167,
    predicted_figures: { source: 'reported', sha256: 'f'.repeat(64), last_update_date: '2026-12-14T17:17:35Z' },
    device_online: true, queue_length: 2, window: WINDOW });
  const SENT = [
    { event: 'job', job: 'j1', standing: 'submitted', program: D, ibm_job: 'never shown' },
    { event: 'job', job: 'j1', standing: 'submitted', program: D, status: 'QUEUED', usage_s: null, ceiling_s: 10 },
    { event: 'job', job: 'j1', standing: 'completed', program: D, status: 'COMPLETED', usage_s: 2, ceiling_s: 10 },
    { event: 'job', job: 'j1', standing: 'completed', program: D, device: 'ibm_fez', predicted: PREDICTED,
      measured: { items: [{ item: 0, fidelity: 0.947436, shots: 1000 }] }, usage_s: 2, estimate_s: 2.252,
      compared: [{ item: 0, predicted: 0.953324, measured: 0.947436, error_ratio: 1.1261, right: true, figures: 'reported' }] },
  ];
  const fake = path.join(root, 'qbuddy');
  fs.writeFileSync(fake, `#!${process.execPath}
const fs = require('fs');
const say = (e) => process.stdout.write(JSON.stringify(e) + '\\n');
if (process.argv[2] === 'jobs') { say(${JSON.stringify(OLD)}); process.exit(0); }
if (process.argv[2] === 'accuracy') { say(${JSON.stringify(ACCURACY)}); process.exit(0); }
fs.writeFileSync(${JSON.stringify(heard)}, JSON.stringify(process.argv.slice(2)) + '\\n');
for (const e of ${JSON.stringify(WATCH)}) say(e);
const OFFER = ${JSON.stringify(offer('JOB'))};
let offers = 0;
process.stdin.setEncoding('utf8');
process.stdin.on('data', (chunk) => {
  for (const line of chunk.split('\\n').filter(Boolean)) {
    fs.appendFileSync(${JSON.stringify(heard)}, line + '\\n');
    const said = JSON.parse(line);
    if (said.command === 'run') {
      offers += 1;
      const job = 'j' + offers;
      if (offers === 1) {
        // The first is held while the watch predicts the program under the figures of now, then offered.
        say({ event: 'command', command: 'run', named: said.program, taken: true, job: null, held: true,
          why: 'QBuddy is predicting this program under the figures IBM reports for ibm_fez now; the job is offered ' +
            'as soon as it has' });
        setTimeout(() => say(Object.assign({}, OFFER, { job })), 50);
      } else {
        say({ event: 'command', command: 'run', named: said.program, taken: true, job });
        say(Object.assign({}, OFFER, { job }));
      }
    } else if (said.answer) {
      say({ event: 'answer', answer: said.answer, job: said.job, taken: true, why: null });
      if (said.answer === 'yes') for (const e of ${JSON.stringify(SENT)}) say(e);
    }
  }
});
process.on('SIGTERM', () => { say({ event: 'stopped' }); process.exit(0); });
`, { mode: 0o755 });
  config.command = fake;
  config.hardware = true;
  vscode.workspace.workspaceFolders = [{ uri: { fsPath: root } }];
  told.length = 0;
  modals.length = 0;
  const document = { uri: vscode.Uri.file(file) };
  const lenses = () => registered.lenses[registered.lenses.length - 1].provideCodeLenses(document);
  const said = () => fs.readFileSync(heard, 'utf8').trim().split('\n').slice(1).map((l) => JSON.parse(l));
  try {
    extension.activate({ subscriptions: [] });
    // Hardware on: the lens above the program offers to run it, and shows its last result, from `qbuddy jobs`.
    await until(() => lenses().length === 2);
    assert.deepStrictEqual(JSON.parse(fs.readFileSync(heard, 'utf8').split('\n')[0]), ['watch', root, '--hardware']);
    const [runLens, lastLens] = lenses();
    assert.strictEqual(runLens.command.title, '$(play) Run on ibm_fez…');
    assert.strictEqual(runLens.range.start.line, 2);
    assert.strictEqual(lastLens.command.title,
      '$(graph) Last on ibm_fez: measured 0.940 · predicted 0.970 · error 2.00× the predicted · right');

    // Run: the watch is asked for an offer, and the offer is a question with QBuddy's own figures. Closing it
    // answers nothing: the offer stays, at the lens.
    choices.push(undefined);
    vscode.commands.executeCommand(runLens.command.command, ...runLens.command.arguments);
    await until(() => modals.length === 1);
    assert.deepStrictEqual(said()[0], { command: 'run', program: D });
    assert.ok(told.includes('QBuddy: QBuddy is predicting this program under the figures IBM reports for ibm_fez now; ' +
      'the job is offered as soon as it has'), told.join('\n'));
    const [question] = modals;
    assert.strictEqual(question.message, "Send bell.py to IBM's ibm_fez?");
    assert.deepStrictEqual(question.items, ['Send to IBM', "Don't send"]);
    for (const part of ['QPU time: about 2.3 s, from your own IBM plan. IBM stops the job at 10 s',
      'Predicted: fidelity 0.953 (computed exactly), under the figures IBM reported for ibm_fez, last updated ' +
      '14 Dec 2026, 17:17 UTC.', 'ibm_fez: online, 2 jobs waiting.',
      'Of the 60 s of QPU time you allow QBuddy in 28 days: 24 s used', 'QBuddy itself charges nothing.']) {
      assert.ok(question.detail.includes(part), `${part}\nnot in\n${question.detail}`);
    }
    assert.ok(!question.detail.includes('never shown'));
    await until(() => lenses()[0].command.title === '$(question) Offered on ibm_fez: about 2.3 s · answer…');
    assert.strictEqual(said().length, 1);

    // Answered from the lens: Send to IBM sends the yes for that job, and nothing else.
    choices.push('Send to IBM');
    const answerLens = lenses()[0];
    vscode.commands.executeCommand(answerLens.command.command, ...answerLens.command.arguments);
    await until(() => said().length === 2);
    assert.deepStrictEqual(said()[1], { answer: 'yes', job: 'j1' });

    // Measured: a notice, and the lens shows what was measured beside what was predicted.
    await until(() => told.some((m) => m.includes('measured 0.947')));
    assert.ok(told.includes("QBuddy: bell.py on ibm_fez measured 0.947, against 0.953 predicted: the error was 1.13× " +
      "the predicted, within QBuddy's factor of two. It used 2 s of QPU time."), told.join('\n'));
    await until(() => lenses().length === 2 && lenses()[1].command.title.includes('0.947'));
    assert.strictEqual(lenses()[1].command.title,
      '$(graph) Last on ibm_fez: measured 0.947 · predicted 0.953 · error 1.13× the predicted · right');

    // The panel's jobs: the accuracy, each job with its result, and IBM's job ids nowhere.
    vscode.commands.executeCommand('qbuddy.showJobs');
    await until(() => webview && webview.html.includes("Jobs on IBM's hardware"));
    assert.match(webview.html, /Predictions right: 1 of 1 \(95% interval 3% to 100%\) as filed with each job/);
    assert.match(webview.html, /measured 0\.947 · predicted 0\.953 · error 1\.13× the predicted · right/);
    assert.ok(!webview.html.includes('never shown'));

    // A second offer, closed, then declined from the panel: the no is sent for that job.
    choices.push(undefined);
    vscode.commands.executeCommand('qbuddy.run', root, D);
    await until(() => modals.length === 3);
    await until(() => webview.html.includes('data-do="decline" data-job="j2"'));
    webview.handler({ do: 'decline', job: 'j2' });
    await until(() => said().length === 4);
    assert.deepStrictEqual(said()[3], { answer: 'no', job: 'j2' });
    await until(() => lenses()[0].command.title === '$(play) Run on ibm_fez…');
  } finally {
    delete config.hardware;
    await extension.deactivate();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// A stand-in qbuddy whose watch prints EVENTS and whose `goal` is QBuddy's own, from this checkout: the form reads
// and writes qbuddy.toml through the real host. `model` and `hardware` print what the Cards & hardware tab reads.
function goalQbuddy(root, events) {
  const real = path.join(__dirname, '..', '..', '..', 'bin', 'qbuddy');
  const fake = path.join(root, 'qbuddy');
  const heard = path.join(root, 'heard.txt');
  fs.writeFileSync(fake, `#!${process.execPath}
const fs = require('fs');
const { spawnSync } = require('child_process');
const verb = process.argv[2];
if (verb === 'goal') {
  const done = spawnSync(${JSON.stringify(real)}, process.argv.slice(2), { encoding: 'utf8' });
  let out = done.stdout;
  // With the file old-answer beside it, a save is answered as a qbuddy before 0.1.2 answered: written, true or false.
  if (process.argv.includes('--set') && fs.existsSync(${JSON.stringify(path.join(root, 'old-answer'))})) {
    const said = JSON.parse(out);
    out = JSON.stringify(Object.assign(said, { written: Boolean(said.saved), saved: undefined })) + '\\n';
  }
  process.stdout.write(out); process.stderr.write(done.stderr); process.exit(done.status);
}
if (verb === 'model') {
  const chosen = ${JSON.stringify(path.join(root, 'chosen.txt'))};
  if (process.argv[3]) { fs.writeFileSync(chosen, process.argv[3]); fs.appendFileSync(${JSON.stringify(heard)}, JSON.stringify(process.argv.slice(2)) + '\\n'); }
  const openai = fs.existsSync(chosen) && fs.readFileSync(chosen, 'utf8') === 'openai';
  process.stdout.write(JSON.stringify({ provider: openai ? 'openai' : 'anthropic', model: openai ? 'gpt-6.2-sol' : 'claude-opus-5-5',
    provider_name: openai ? 'OpenAI' : 'Anthropic', key_kept: false,
    suggested: { anthropic: 'claude-opus-5-5', openai: 'gpt-6.2-sol' } }) + '\\n'); process.exit(0); }
if (verb === 'hardware') { process.stdout.write(JSON.stringify({ instance: 'crn:v1:never-shown', window_ceiling_seconds: 60,
  used_s: 39, reserved_s: 1, key_kept: true }) + '\\n'); process.exit(0); }
if (verb === 'doctor') { process.stdout.write(JSON.stringify({ ready: { readings: true, cards: false, jobs: true }, checks: [
  { group: 'readings', name: 'podman', ok: true, said: 'podman version 5.7.0' },
  { group: 'zunde', name: 'zunde-built', ok: false, said: "zunde's session image is not built", fix: 'qbuddy zunde build' },
  { group: 'cards', name: 'model-key', ok: false, said: 'its key is not kept', fix: 'qbuddy key model' }] }) + '\\n'); process.exit(0); }
if (verb !== 'watch') process.exit(0);
fs.appendFileSync(${JSON.stringify(heard)}, JSON.stringify(process.argv.slice(2)) + '\\n');
process.stdout.write(${JSON.stringify(events.map((e) => JSON.stringify(e)).join('\n') + '\n')});
process.stdin.setEncoding('utf8');
process.stdin.on('data', (chunk) => fs.appendFileSync(${JSON.stringify(heard)}, chunk));
process.on('SIGTERM', () => { process.stdout.write('{"event":"stopped"}\\n'); process.exit(0); });
setInterval(() => {}, 1000);
`, { mode: 0o755 });
  return { fake, heard };
}

function goalData() {
  const found = /<script type="application\/json" id="qb-goal-data">([\s\S]*?)<\/script>/.exec(webview.html);
  return found ? JSON.parse(found[1]) : null;
}

test('the goal is changed from a form: its problem is shown, it is mended in its line, and a stale form writes nothing',
  async () => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'qbuddy-vscode-'));
    const toml = path.join(root, 'qbuddy.toml');
    fs.writeFileSync(toml, '[goal]\ndevice = "ibm_fez"\nacuracy = 0.1   # close enough\n\n[build]\nrun = ["bell.py"]\n');
    fs.writeFileSync(path.join(root, 'bell.py'), 'from qiskit_ibm_runtime import SamplerV2\n');
    const { fake, heard } = goalQbuddy(root, [
      { event: 'goal', found: true, goal: null, problems: ['goal.acuracy is not a setting QBuddy knows'] },
      { event: 'watching', root, files: 2 }]);
    config.command = fake;
    vscode.workspace.workspaceFolders = [{ uri: { fsPath: root } }];
    const context = { subscriptions: [] };
    try {
      extension.activate(context);
      // The status bar's goal button says the goal has a problem, and the findings say so above them.
      await until(() => goalStatus.shown && goalStatus.text === '$(warning) QBuddy goal');
      assert.match(goalStatus.tooltip, /goal\.acuracy is not a setting QBuddy knows\. Nothing is read until it is fixed/);
      vscode.commands.executeCommand('qbuddy.showPanel');
      await until(() => webview && webview.html.includes('The goal has a problem'));
      assert.match(webview.html, /data-do="tab" data-tab="goal">Edit the goal</);

      // The form: the problem where it is, and the misspelt value read as the setting it looks like.
      webview.handler({ do: 'tab', tab: 'goal' });
      await until(() => goalData());
      const data = goalData();
      assert.strictEqual(data.mode, 'goal');
      assert.match(webview.html, /qbuddy\.toml, line 3: goal\.acuracy is not a setting QBuddy knows\. It looks like/);
      assert.match(webview.html, /id="qb-accuracy" data-field="accuracy" inputmode="decimal" placeholder="none"\s+value="0\.1"/);
      assert.strictEqual((webview.html.match(/<script nonce=/g) || []).length, 1);

      // Saved as the form sends it: the line is mended in its place, with its comment.
      const changes = goalform.changesOf(data.described, goalform.initial(data.described));
      webview.handler({ do: 'saveGoal', changes, digest: data.described.digest, mode: 'goal' });
      await until(() => fs.readFileSync(toml, 'utf8').includes('accuracy = 0.1   # close enough'));
      assert.ok(!fs.readFileSync(toml, 'utf8').includes('acuracy'));
      await until(() => goalData() && goalData().described.problems.length === 0);

      // What the form shows after a save is the file as it is now: its settings, not a yes. So a second save from
      // the same form, with the device changed and the files as they were, writes the device and asks for no file
      // (0.1.1 made the form again from `written: true`, with no device and no file chosen).
      const after = goalData().described;
      assert.deepStrictEqual(after.written.build.run, ['bell.py']);
      assert.deepStrictEqual(goalform.initial(after).run, ['bell.py']);
      assert.strictEqual(goalform.initial(after).device, 'ibm_fez');
      assert.match(webview.html, /<input type="checkbox" data-run="bell\.py" checked>/);
      const moved = goalform.changesOf(after, Object.assign(goalform.initial(after), { device: 'ibm_kingston' }));
      assert.deepStrictEqual(moved, { goal: { device: 'ibm_kingston' }, build: {} });
      webview.handler({ do: 'saveGoal', changes: moved, digest: after.digest, mode: 'goal' });
      await until(() => fs.readFileSync(toml, 'utf8').includes('device = "ibm_kingston"'));
      await until(() => goalData() && goalData().described.written.goal.device === 'ibm_kingston');
      assert.deepStrictEqual(goalform.initial(goalData().described).run, ['bell.py']);
      assert.ok(!told.some((m) => m.includes('QBuddy did not save the goal')));
      // A qbuddy that answers a save with no more than a yes is asked for the file again: the form is not made of less.
      fs.writeFileSync(path.join(root, 'old-answer'), '');
      const again = goalData().described;
      webview.handler({ do: 'saveGoal', changes: { goal: { device: 'ibm_fez' }, build: {} }, digest: again.digest, mode: 'goal' });
      await until(() => fs.readFileSync(toml, 'utf8').includes('device = "ibm_fez"'));
      await until(() => goalData() && goalData().described.written && goalData().described.written.goal.device === 'ibm_fez');
      assert.deepStrictEqual(goalform.initial(goalData().described).run, ['bell.py']);
      fs.rmSync(path.join(root, 'old-answer'));

      // A form read before the file changed writes nothing, says why, and is read again.
      const stale = goalData().described.digest;
      fs.appendFileSync(toml, '# changed by hand\n');
      webview.handler({ do: 'saveGoal', changes: { goal: { want: 'learn' }, build: {} }, digest: stale, mode: 'goal' });
      await until(() => told.some((m) => m.includes('QBuddy did not save the goal: qbuddy.toml has changed since the form read it')));
      assert.ok(!fs.readFileSync(toml, 'utf8').includes('want'));
      await until(() => goalData() && goalData().described.digest !== stale);

      // Cards & hardware: the limit, who writes the cards, the 28 days; the IBM instance is never shown.
      webview.handler({ do: 'tab', tab: 'cards' });
      await until(() => webview.html.includes('39 s used, 1 s held of 60 s · 20 s left'));
      // Who writes the cards is chosen here, Anthropic or OpenAI, each with the model QBuddy suggests.
      assert.match(webview.html, /data-do="provider" data-value="anthropic" aria-pressed="true">Anthropic <span>claude-opus-5-5<\/span>/);
      assert.match(webview.html, /data-do="provider" data-value="openai" aria-pressed="false">OpenAI <span>gpt-6\.2-sol<\/span>/);
      assert.match(webview.html, /No key is kept for Anthropic yet\./);
      assert.match(webview.html, /<button type="button" class="" data-do="setup" data-value="cards">Keep Anthropic’s key…<\/button>/);
      assert.match(webview.html, /Keys are typed in a terminal QBuddy opens, where they are not shown/);
      assert.ok(!webview.html.includes('crn:'));
      assert.match(fs.readFileSync(heard, 'utf8'), /\["watch"/);
      // What doctor says is still missing, beyond the key the tab names itself, and a button that builds it.
      await until(() => webview.html.includes('Still needed: zunde\'s session image is not built (qbuddy zunde build).')
        || webview.html.includes('Still needed: zunde&#39;s session image is not built (qbuddy zunde build).'));
      assert.match(webview.html, /data-do="setup" data-value="zunde">Build what cards and jobs run in…/);
      assert.ok(!webview.html.includes('its key is not kept'));

      // The key's button runs the command in a terminal of QBuddy's own, where QBuddy asks: nothing is typed here.
      const before = terminals.length;
      webview.handler({ do: 'setup', value: 'cards' });
      await until(() => terminals.length === before + 1 && terminals[before].typed.length === 1);
      assert.strictEqual(terminals[before].name, 'QBuddy: set up');
      assert.ok(terminals[before].shown);
      assert.deepStrictEqual(terminals[before].typed, [[`'${fake}' key model`, true]]);
      // IBM's key is kept already, by the stand-in: setting up jobs goes on to the instance and the ceiling.
      webview.handler({ do: 'setup', value: 'jobs' });
      await until(() => terminals[before].typed.length === 2);
      assert.deepStrictEqual(terminals[before].typed[1], [`'${fake}' hardware`, true]);
      assert.strictEqual(terminals.length, before + 1, 'the same terminal is used again');

      // OpenAI, chosen with one click: `qbuddy model openai`, and the tab then names OpenAI's key.
      pressed.push(undefined);
      webview.handler({ do: 'provider', value: 'openai' });
      await until(() => fs.readFileSync(heard, 'utf8').includes('["model","openai"]'));
      await until(() => told.some((m) => m.startsWith('QBuddy: cards are now written by gpt-6.2-sol.')));
      assert.ok(notices.some((n) => n.items.includes('Keep OpenAI’s key…')));
      webview.handler({ do: 'tab', tab: 'findings' });
      webview.handler({ do: 'tab', tab: 'cards' });
      await until(() => /data-value="openai" aria-pressed="true"/.test(webview.html));
      assert.match(webview.html, /No key is kept for OpenAI yet\./);
      assert.match(webview.html, /Keep OpenAI’s key…/);
      // Nothing else is taken for a provider: no command is made of what a page sends.
      webview.handler({ do: 'provider', value: 'compatible http://x' });
      webview.handler({ do: 'setup', value: 'key model; rm -rf ~' });
      assert.strictEqual(terminals[before].typed.length, 2);
    } finally {
      await extension.deactivate();
      fs.rmSync(root, { recursive: true, force: true });
    }
  });

test('a folder with Qiskit programs and no qbuddy.toml is offered QBuddy, set up in four questions, and watched',
  async () => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'qbuddy-vscode-'));
    fs.writeFileSync(path.join(root, 'bell.py'), 'from qiskit_ibm_runtime import SamplerV2\n' +
      'backend = service.backend("ibm_fez")\nSamplerV2(mode=backend)\n');
    fs.writeFileSync(path.join(root, 'helpers.py'), 'print(1)\n');
    const { fake, heard } = goalQbuddy(root, [{ event: 'watching', root, files: 2 }]);
    config.command = fake;
    vscode.workspace.workspaceFolders = [{ uri: { fsPath: root } }];
    pressed.push('Set up QBuddy');
    const context = { subscriptions: [] };
    try {
      extension.activate(context);
      await until(() => told.some((m) => m.includes('QBuddy found 1 Qiskit program in')));
      assert.ok(told.some((m) => m.endsWith('Set it up to read them on every save?')));
      await until(() => goalData() && goalData().mode === 'setup');
      assert.match(webview.html, /Set up QBuddy · 4 questions/);
      assert.match(webview.html, /bell\.py<\/span><span class="qb-note">script · uses a Sampler · ibm_fez/);
      const data = goalData();
      const values = goalform.setupValues(data.described, data.live);
      assert.deepStrictEqual([values.device, values.run], ['ibm_fez', ['bell.py']]);
      webview.handler({ do: 'saveGoal', changes: goalform.changesOf(null, values), digest: 'none', mode: 'setup' });
      await until(() => fs.existsSync(path.join(root, 'qbuddy.toml')) && fs.existsSync(heard));
      assert.match(fs.readFileSync(path.join(root, 'qbuddy.toml'), 'utf8'), /\[goal\]\ndevice = "ibm_fez"\naccuracy = 0\.1\nwant = "learn"\n/);
      assert.deepStrictEqual(JSON.parse(fs.readFileSync(heard, 'utf8').split('\n')[0]), ['watch', root]);
      await until(() => told.some((m) => m.startsWith('QBuddy is set up for')));
    } finally {
      await extension.deactivate();
      fs.rmSync(root, { recursive: true, force: true });
    }
  });

test('the goal\'s device offline is said once, and one click changes the goal to the least busy one online', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'qbuddy-vscode-'));
  const toml = path.join(root, 'qbuddy.toml');
  fs.writeFileSync(toml, '[goal]\ndevice = "ibm_fez"   # the lessons\' device\naccuracy = 0.1\n\n[build]\nrun = ["bell.py"]\n');
  fs.writeFileSync(path.join(root, 'bell.py'), 'from qiskit_ibm_runtime import SamplerV2\n');
  const listed = { event: 'devices', least_busy: 'ibm_kingston', devices: [
    { name: 'ibm_fez', qubits: 156, online: false, queue_length: 29 },
    { name: 'ibm_kingston', qubits: 156, online: true, queue_length: 1 }] };
  const { fake } = goalQbuddy(root, [
    { event: 'goal', found: true, goal: { device: 'ibm_fez', accuracy: 0.1, run: ['bell.py'] }, problems: [] },
    { event: 'watching', root, files: 1 },
    { event: 'hardware', gateway_port: 1, adapter_port: 2, window: { ceiling_s: 60, used_s: 0, reserved_s: 0 } },
    listed, Object.assign({ again: true }, listed)]);
  config.command = fake;
  vscode.workspace.workspaceFolders = [{ uri: { fsPath: root } }];
  pressed.push('Use ibm_kingston');
  const context = { subscriptions: [] };
  try {
    extension.activate(context);
    const said = 'QBuddy: ibm_fez, the goal\'s device, is offline now: IBM runs no job on it until it is back. ' +
      'ibm_kingston is the least busy device online.';
    await until(() => told.includes(said));
    assert.deepStrictEqual(notices.find((n) => n.message === said).items, ['Use ibm_kingston', 'Open the goal']);
    // One click: the device's line is written, its comment kept, and nothing else changes.
    await until(() => fs.readFileSync(toml, 'utf8').includes('device = "ibm_kingston"'));
    assert.strictEqual(fs.readFileSync(toml, 'utf8'),
      '[goal]\ndevice = "ibm_kingston"   # the lessons\' device\naccuracy = 0.1\n\n[build]\nrun = ["bell.py"]\n');
    // Said once for the device, though the devices were listed twice.
    await new Promise((resolve) => setTimeout(resolve, 200));
    assert.strictEqual(told.filter((m) => m === said).length, 1);
  } finally {
    await extension.deactivate();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------------------------------------------------------------- getting started

// An extension's folder with QBuddy inside it, as the package has it, whose qbuddy is a stand-in: `doctor --json`
// prints what DOCTOR returns for the files the stand-in has written; `image build` prints a step and writes the image;
// `watch` says what it was started with, and ends as WATCH says.
function withQBuddyInside(watch = 'stay') {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'qbuddy-inside-'));
  const ext = path.join(root, 'ext');
  fs.mkdirSync(path.join(ext, 'qbuddy', 'bin'), { recursive: true });
  fs.mkdirSync(path.join(ext, 'qbuddy', 'tour'), { recursive: true });
  fs.writeFileSync(path.join(ext, 'qbuddy', 'tour', 'qbuddy.toml'), '[goal]\ndevice = "ibm_fez"\n');
  fs.writeFileSync(path.join(ext, 'qbuddy', 'tour', '1_bell.ipynb'), '{}\n');
  const marks = path.join(root, 'marks');
  fs.mkdirSync(marks);
  fs.writeFileSync(path.join(ext, 'qbuddy', 'bin', 'qbuddy'), `#!${process.execPath}
const fs = require('fs');
const path = require('path');
const marks = ${JSON.stringify(marks)};
const [command, what] = process.argv.slice(2);
const has = (name) => fs.existsSync(path.join(marks, name));
if (command === 'doctor') {
  const check = (name, ok, fix) => ({ group: 'readings', name, ok, said: name + (ok ? ' is there' : ' is not there'),
    fix: ok ? null : fix });
  const checks = [check('python', true), check('podman', has('podman'), 'sudo apt install -y podman'),
    check('openshell', has('openshell'), 'curl -LsSf https://example/install.sh | OPENSHELL_VERSION=v0.1.10 sh'),
    check('landlock', true), check('image', has('image'), 'qbuddy image build')];
  if (has('openshell')) checks.splice(3, 0, check('gateway', true));
  const readings = checks.every((c) => c.ok);
  process.stdout.write(JSON.stringify({ checks, ready: { readings, cards: false, jobs: false } }) + '\\n');
  process.exit(readings ? 0 : 1);
} else if (command === 'image' && what === 'build') {
  process.stdout.write('STEP 1/6: FROM python\\n');
  fs.writeFileSync(path.join(marks, 'image'), '');
} else if (command === 'watch') {
  fs.writeFileSync(path.join(marks, 'watched'), process.argv.slice(2).join(' '));
  ${watch === 'fail' ? "process.stderr.write('qbuddy: the sandbox runtime, openshell, is not installed\\\\n'); process.exit(2);"
    : "process.stdout.write(JSON.stringify({ event: 'watching', root: process.argv[3], files: 1 }) + '\\\\n'); " +
      "process.on('SIGTERM', () => process.exit(0)); setInterval(() => {}, 1000);"}
}
`, { mode: 0o755 });
  const mark = (name) => fs.writeFileSync(path.join(marks, name), '');
  return { root, ext, marks, mark };
}

function aCollection() {
  return { description: '', prepended: [], clear() { this.prepended = []; }, prepend(name, value) { this.prepended.push([name, value]); } };
}

test('with qbuddy.command empty, the QBuddy inside the extension is run, and VS Code\'s terminals find it', async () => {
  const { root, ext, marks } = withQBuddyInside();
  const project = path.join(root, 'project');
  fs.mkdirSync(project);
  fs.writeFileSync(path.join(project, 'qbuddy.toml'), '[goal]\ndevice = "ibm_fez"\n');
  config.command = '';
  vscode.workspace.workspaceFolders = [{ uri: { fsPath: project } }];
  const collection = aCollection();
  try {
    extension.activate({ subscriptions: [], extensionPath: ext, environmentVariableCollection: collection });
    await until(() => fs.existsSync(path.join(marks, 'watched')));
    assert.strictEqual(fs.readFileSync(path.join(marks, 'watched'), 'utf8'), `watch ${project}`);
    assert.deepStrictEqual(collection.prepended, [['PATH', path.join(ext, 'qbuddy', 'bin') + path.delimiter]]);
    await extension.deactivate();
    // The developer's own qbuddy, named in the setting, is run instead, and the terminals are left as they were.
    config.command = '/nowhere/qbuddy';
    vscode.workspace.workspaceFolders = [];
    extension.activate({ subscriptions: [], extensionPath: ext, environmentVariableCollection: collection });
    assert.deepStrictEqual(collection.prepended, []);
  } finally {
    await extension.deactivate();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('Install Podman and OpenShell types what the machine lacks into a terminal, and does not run it', async () => {
  const { root, ext } = withQBuddyInside();
  config.command = '';
  vscode.workspace.workspaceFolders = [];
  told.length = 0;
  executed.length = 0;
  terminals.length = 0;
  try {
    extension.activate({ subscriptions: [], extensionPath: ext });
    await vscode.commands.executeCommand('qbuddy.install.machine');
    assert.strictEqual(terminals.length, 1);
    assert.strictEqual(terminals[0].name, 'QBuddy: install');
    assert.ok(terminals[0].shown);
    assert.deepStrictEqual(terminals[0].typed, [['sudo apt install -y podman && curl -LsSf https://example/install.sh | ' +
      'OPENSHELL_VERSION=v0.1.10 sh', false]]);
    assert.ok(told.some((t) => t.startsWith('QBuddy typed the command that installs what this machine lacks')));
    assert.ok(executed.some((e) => e[0] === 'setContext' && e[1] === 'qbuddy.ready.machine' && e[2] === false));
  } finally {
    await extension.deactivate();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('Build the sandbox shows how far the build has got, and says when QBuddy can read', async () => {
  const { root, ext, mark } = withQBuddyInside();
  mark('podman');
  mark('openshell');
  config.command = '';
  vscode.workspace.workspaceFolders = [];
  told.length = 0;
  executed.length = 0;
  progressed.length = 0;
  try {
    extension.activate({ subscriptions: [], extensionPath: ext });
    await vscode.commands.executeCommand('qbuddy.install.image');
    assert.deepStrictEqual(progressed.map((p) => p.title), ['QBuddy: building its sandbox, once']);
    assert.ok(progressed[0].messages.includes('STEP 1/6: FROM python'));
    assert.ok(told.includes("QBuddy's sandbox is built: QBuddy can read your programs."));
    assert.ok(executed.some((e) => e[0] === 'setContext' && e[1] === 'qbuddy.ready.image' && e[2] === true));
  } finally {
    await extension.deactivate();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('the tour is copied to ~/qbuddy-tour the first time, kept after that, and opened', async () => {
  const { root, ext } = withQBuddyInside();
  const home = process.env.HOME;
  process.env.HOME = path.join(root, 'home');
  fs.mkdirSync(process.env.HOME);
  const tour = path.join(process.env.HOME, 'qbuddy-tour');
  config.command = '';
  vscode.workspace.workspaceFolders = [];
  executed.length = 0;
  try {
    extension.activate({ subscriptions: [], extensionPath: ext });
    await vscode.commands.executeCommand('qbuddy.install.tour');
    assert.deepStrictEqual(fs.readdirSync(tour).sort(), ['1_bell.ipynb', 'qbuddy.toml']);
    const opened = executed.filter((e) => e[0] === 'vscode.openFolder');
    assert.deepStrictEqual(opened.map((e) => [e[1].fsPath, e[2]]), [[tour, { forceNewWindow: false }]]);
    fs.writeFileSync(path.join(tour, '1_bell.ipynb'), 'changed\n');
    await vscode.commands.executeCommand('qbuddy.install.tour');
    assert.strictEqual(fs.readFileSync(path.join(tour, '1_bell.ipynb'), 'utf8'), 'changed\n');
  } finally {
    process.env.HOME = home;
    await extension.deactivate();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('before the tour opens, what VS Code will ask is said, once; once its folder is trusted, the first lesson opens', async () => {
  const { root, ext } = withQBuddyInside();
  const home = process.env.HOME;
  process.env.HOME = path.join(root, 'home');
  fs.mkdirSync(process.env.HOME);
  const tour = path.join(process.env.HOME, 'qbuddy-tour');
  const kept = new Map();
  const globalState = { get: (key) => kept.get(key), update: (key, value) => { kept.set(key, value); return Promise.resolve(); } };
  config.command = '';
  vscode.workspace.workspaceFolders = [];
  executed.length = 0;
  modals.length = 0;
  told.length = 0;
  shownDocuments.length = 0;
  try {
    extension.activate({ subscriptions: [], extensionPath: ext, globalState });
    // Closed: nothing is opened, and it is said again next time.
    choices.push(undefined);
    await vscode.commands.executeCommand('qbuddy.install.tour');
    assert.strictEqual(executed.filter((e) => e[0] === 'vscode.openFolder').length, 0);
    choices.push('Open the tour');
    await vscode.commands.executeCommand('qbuddy.install.tour', 'walkthrough');
    assert.strictEqual(modals.length, 2);
    assert.strictEqual(modals[1].message, 'QBuddy opens its tour in a folder of its own, ~/qbuddy-tour.');
    assert.match(modals[1].detail, /trust the authors of its files: say yes/);
    assert.deepStrictEqual(executed.filter((e) => e[0] === 'vscode.openFolder').map((e) => e[1].fsPath), [tour]);
    assert.strictEqual(kept.get('tourOpening'), tour);
    assert.strictEqual(kept.get('tourFromWalkthrough'), true);
    await vscode.commands.executeCommand('qbuddy.install.tour', 'walkthrough');
    assert.strictEqual(modals.length, 2);
    await extension.deactivate();

    // The window now holds the tour, trusted: the extension starts there and opens its first lesson, once; and when
    // VS Code brings the walkthrough back over it, shows it again.
    fs.writeFileSync(path.join(tour, '2_not_compiled.py'), 'print(1)\n');
    vscode.workspace.workspaceFolders = [{ uri: { fsPath: tour } }];
    const tabsChanged = new EventEmitter();
    const tabGroups = { onDidChangeTabs: tabsChanged.event, activeTabGroup: { activeTab: null } };
    vscode.window.tabGroups = tabGroups;
    const front = (tab) => { tabGroups.activeTabGroup.activeTab = tab; tabsChanged.fire({ opened: [], closed: [], changed: [tab] }); };
    extension.activate({ subscriptions: [], extensionPath: ext, globalState });
    await new Promise((resolve) => setTimeout(resolve, 50));
    const lesson = [path.join(tour, '2_not_compiled.py'), { preview: false }];
    assert.deepStrictEqual(shownDocuments, [lesson]);
    assert.ok(told.some((t) => t.startsWith("QBuddy's tour: in a few seconds, the lesson's slip is underlined")));
    assert.strictEqual(kept.get('tourOpening'), undefined);
    front({ label: 'Welcome' });   // the walkthrough, restored before the lesson: nothing to do yet
    front({ input: { uri: { fsPath: lesson[0] } } });
    assert.deepStrictEqual(shownDocuments, [lesson]);
    front({ label: 'Welcome' });   // and brought over it
    assert.deepStrictEqual(shownDocuments, [lesson, lesson]);
    front({ input: { uri: { fsPath: lesson[0] } } });
    front({ label: 'Welcome' });   // once only: after that, what comes to the front is the developer's choice
    assert.deepStrictEqual(shownDocuments, [lesson, lesson]);
    assert.strictEqual(kept.get('tourFromWalkthrough'), undefined);
    delete vscode.window.tabGroups;
    await extension.deactivate();
    extension.activate({ subscriptions: [], extensionPath: ext, globalState });
    await new Promise((resolve) => setTimeout(resolve, 50));
    assert.strictEqual(shownDocuments.length, 2);   // the lesson, and once again over the walkthrough: no more
  } finally {
    process.env.HOME = home;
    vscode.workspace.workspaceFolders = [];
    await extension.deactivate();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('a watch that cannot start, on a machine not set up, offers getting started, once', async () => {
  const { root, ext } = withQBuddyInside('fail');
  const project = path.join(root, 'project');
  fs.mkdirSync(project);
  fs.writeFileSync(path.join(project, 'qbuddy.toml'), '[goal]\ndevice = "ibm_fez"\n');
  config.command = '';
  vscode.workspace.workspaceFolders = [{ uri: { fsPath: project } }];
  told.length = 0;
  executed.length = 0;
  pressed.push('Get started');
  try {
    extension.activate({ subscriptions: [], extensionPath: ext });
    await until(() => executed.some((e) => e[0] === 'workbench.action.openWalkthrough'));
    assert.deepStrictEqual(executed.filter((e) => e[0] === 'workbench.action.openWalkthrough'),
      [['workbench.action.openWalkthrough', 'qbuddy.qbuddy#getStarted', false]]);
    assert.strictEqual(told.filter((t) => t === 'QBuddy is not set up on this machine yet.').length, 1);
  } finally {
    pressed.length = 0;
    await extension.deactivate();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// A folder QBuddy watches, whose stand-in watch shows one finding that matters, and stays until it is stopped.
function watchedWithAFinding(root) {
  fs.mkdirSync(root, { recursive: true });
  fs.writeFileSync(path.join(root, 'qbuddy.toml'), 'device = "ibm_fez"\n');
  fs.writeFileSync(path.join(root, 'bell.py'), `from qiskit import QuantumCircuit\nqc = QuantumCircuit(2)\n    ${OLD}\n`);
  const events = path.join(root, 'events.jsonl');
  fs.writeFileSync(events, EVENTS.slice(0, 5).map((e) => JSON.stringify(e)).join('\n') + '\n');
  const fake = path.join(root, 'qbuddy');
  fs.writeFileSync(fake, `#!${process.execPath}
const fs = require('fs');
if (process.argv[2] !== 'watch') process.exit(0);
process.stdout.write(fs.readFileSync(${JSON.stringify(events)}, 'utf8'));
process.stdin.resume();
process.on('SIGTERM', () => { process.stdout.write('{"event":"stopped"}\\n'); process.exit(0); });
`, { mode: 0o755 });
  return fake;
}

const reviewSays = 'QBuddy has marked findings in your own code on three days now. If it has helped, a review tells ' +
  'the next developer what to expect.';

test('the tour\'s findings never count toward asking for a review, and a first day of the developer\'s own is only ' +
  'counted', async () => {
  const review = require('../lib/review');
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'qbuddy-vscode-'));
  const kept = new Map([['readyForReadings', true]]);
  const globalState = { get: (key) => kept.get(key), update: (key, value) => { kept.set(key, value); return Promise.resolve(); } };
  notices.length = 0;
  try {
    for (const folder of [path.join(root, 'qbuddy-tour'), path.join(root, 'bell')]) {
      config.command = watchedWithAFinding(folder);
      vscode.workspace.workspaceFolders = [{ uri: { fsPath: folder } }];
      extension.activate({ subscriptions: [], globalState });
      await until(() => (registered.diagnostics.get(path.join(folder, 'bell.py')) || []).length === 1);
      await new Promise((resolve) => setTimeout(resolve, 300));   // refreshed more than once
      await extension.deactivate();
      if (folder.endsWith('qbuddy-tour')) assert.strictEqual(kept.get('review'), undefined);
    }
    assert.deepStrictEqual(kept.get('review'), { days: [review.day()], asked: 0, next: null, done: false });
    assert.deepStrictEqual(notices.filter((n) => n.message === reviewSays), []);
  } finally {
    await extension.deactivate();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('on the third day with findings in the developer\'s own code, QBuddy asks for a review, once; Write a review ' +
  'opens the page VS Code links an extension\'s stars to', async () => {
  const review = require('../lib/review');
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'qbuddy-vscode-'));
  const today = review.day();
  const app = path.join(root, 'app');
  fs.mkdirSync(app);
  fs.writeFileSync(path.join(app, 'product.json'), JSON.stringify({ extensionsGallery: {
    itemUrl: 'https://gallery.example/items' } }));
  vscode.env.appRoot = app;
  const asks = () => notices.filter((n) => n.message === reviewSays);
  try {
    for (const [scheme, opened] of [
      ['vscode', { browsed: ['https://gallery.example/items?itemName=qbuddy.qbuddy&ssr=false#review-details'], executed: [] }],
      // An editor built from VS Code's code, with a gallery of its own: QBuddy's page in its Extensions view.
      ['vscodium', { browsed: [], executed: [['extension.open', 'qbuddy.qbuddy']] }]]) {
      const folder = path.join(root, scheme);
      const kept = new Map([['readyForReadings', true],
        ['review', { days: [review.later(today, -5), review.later(today, -1)] }]]);
      const globalState = { get: (key) => kept.get(key), update: (key, value) => { kept.set(key, value); return Promise.resolve(); } };
      vscode.env.uriScheme = scheme;
      config.command = watchedWithAFinding(folder);
      vscode.workspace.workspaceFolders = [{ uri: { fsPath: folder } }];
      notices.length = 0;
      browsed.length = 0;
      executed.length = 0;
      pressed.push('Write a review');
      extension.activate({ subscriptions: [], globalState });
      await until(() => kept.get('review').done === true);
      assert.deepStrictEqual(asks().map((n) => n.items), [['Write a review', 'Not now', "Don't ask again"]]);
      assert.deepStrictEqual(kept.get('review'), { days: [review.later(today, -5), review.later(today, -1), today],
        asked: 1, next: review.later(today, review.AGAIN_DAYS), done: true });
      assert.deepStrictEqual({ browsed, executed: executed.filter((e) => e[0] === 'extension.open') }, opened);
      await new Promise((resolve) => setTimeout(resolve, 300));   // refreshed again: not asked again
      await extension.deactivate();
      assert.strictEqual(asks().length, 1);
    }
  } finally {
    await extension.deactivate();
    vscode.env.uriScheme = 'vscode';
    vscode.env.appRoot = null;
    pressed.length = 0;
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('"Not now", or the review\'s notice closed, keeps quiet for two weeks', async () => {
  const review = require('../lib/review');
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'qbuddy-vscode-'));
  const today = review.day();
  const kept = new Map([['readyForReadings', true],
    ['review', { days: [review.later(today, -2), review.later(today, -1)] }]]);
  const globalState = { get: (key) => kept.get(key), update: (key, value) => { kept.set(key, value); return Promise.resolve(); } };
  config.command = watchedWithAFinding(path.join(root, 'bell'));
  vscode.workspace.workspaceFolders = [{ uri: { fsPath: path.join(root, 'bell') } }];
  notices.length = 0;
  browsed.length = 0;
  pressed.push('Not now');
  try {
    extension.activate({ subscriptions: [], globalState });
    await until(() => kept.get('review') && kept.get('review').asked === 1 && pressed.length === 0);
    await new Promise((resolve) => setTimeout(resolve, 300));
    await extension.deactivate();
    assert.deepStrictEqual(kept.get('review'), { days: [review.later(today, -2), review.later(today, -1), today],
      asked: 1, next: review.later(today, review.AGAIN_DAYS), done: false });
    assert.strictEqual(notices.filter((n) => n.message === reviewSays).length, 1);
    assert.deepStrictEqual(browsed, []);
  } finally {
    await extension.deactivate();
    pressed.length = 0;
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// A stand-in qbuddy that says what is set up as the file set-up.json beside it says: {limit, key, at}. Its watch
// says the limit it started with, as a watch does.
function settingUpQbuddy(root) {
  const fake = path.join(root, 'qbuddy');
  const heard = path.join(root, 'heard.txt');
  const state = path.join(root, 'set-up.json');
  fs.writeFileSync(fake, `#!${process.execPath}
const fs = require('fs');
const set = JSON.parse(fs.readFileSync(${JSON.stringify(state)}, 'utf8'));
const verb = process.argv[2];
const say = (what) => { process.stdout.write(JSON.stringify(what) + '\\n'); process.exit(0); };
if (verb === 'model') say({ provider: 'anthropic', model: 'claude-opus-5-5', provider_name: 'Anthropic', key_kept: set.key,
  suggested: { anthropic: 'claude-opus-5-5', openai: 'gpt-6.2-sol' } });
if (verb === 'hardware') say({ instance: null, window_ceiling_seconds: null, used_s: 0, reserved_s: 0, key_kept: false });
if (verb === 'doctor') say(Object.assign({ ready: { readings: true, cards: set.key, jobs: false }, checks: [
  { group: 'readings', name: 'podman', ok: true, said: 'podman version 5.7.0' },
  { group: 'cards', name: 'model-key', ok: set.key, said: set.key ? 'its key is kept' : 'its key is not kept', fix: 'qbuddy key model' }] },
  set.old ? {} : { daily_usd: set.limit, keys_kept_at: { cards: set.at, jobs: null } }));
if (verb !== 'watch') process.exit(0);
fs.appendFileSync(${JSON.stringify(heard)}, JSON.stringify(['watch', set.key && set.limit ? set.limit : null]) + '\\n');
process.stdout.write(JSON.stringify(set.key && set.limit
  ? { event: 'cards', most: null, daily_usd: set.limit, spent_today_usd: 0, provider: 'Anthropic' }
  : { event: 'cards', most: 0, daily_usd: null, asking: false, off: 'no key is kept for Anthropic, who writes the cards: qbuddy key model' }) + '\\n');
process.stdin.resume();
process.on('SIGTERM', () => process.exit(0));
`, { mode: 0o755 });
  const set = (what) => fs.writeFileSync(state, JSON.stringify(what));
  const watches = () => (fs.existsSync(heard) ? fs.readFileSync(heard, 'utf8').trim().split('\n').filter(Boolean).map((l) => JSON.parse(l)[1]) : []);
  return { fake, set, watches };
}

const rest = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
// Every command typed into a terminal so far, whichever terminal: the set-up terminal is one, used again.
const typedSoFar = () => terminals.flatMap((t) => t.typed.map(([text]) => text));

test('Set up cards: the watch runs on while the questions are answered, starts again once when cards are whole, ' +
  'and the limit set is the limit said and shown', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'qbuddy-vscode-'));
  fs.writeFileSync(path.join(root, 'qbuddy.toml'), 'device = "ibm_fez"\n');
  const { fake, set, watches } = settingUpQbuddy(root);
  set({ limit: null, key: false, at: null });
  config.command = fake;
  vscode.workspace.workspaceFolders = [{ uri: { fsPath: root } }];
  told.length = 0;
  try {
    extension.activate({ subscriptions: [] });
    await until(() => watches().length === 1);
    vscode.commands.executeCommand('qbuddy.showPanel');
    await until(() => webview);
    webview.handler({ do: 'tab', tab: 'cards' });
    await until(() => webview.html.includes('No key is kept for Anthropic yet.'));
    assert.match(webview.html, /data-do="limit" data-value="0" aria-pressed="true"/);
    const before = typedSoFar().length;
    webview.handler({ do: 'setup', value: 'cards' });
    await until(() => typedSoFar().length === before + 1);
    assert.strictEqual(typedSoFar()[before], `'${fake}' key model`);

    // The limit is answered first: nothing a watch could use has changed, and the watch is left running.
    set({ limit: 1, key: false, at: null });
    await extension.setUpChanged();
    await rest(400);
    assert.deepStrictEqual(watches(), [null]);
    assert.ok(!told.some((m) => m.includes('cards are set up')));

    // The key is kept: cards are whole. One restart, with the limit; the notice says the limit that is set.
    set({ limit: 1, key: true, at: 1766000000000 });
    await extension.setUpChanged();
    await until(() => watches().length === 2);
    assert.deepStrictEqual(watches(), [null, 1]);
    await until(() => told.some((m) => m === 'QBuddy: cards are set up. QBuddy has started again to use them: a card ' +
      'is written for each finding that matters, up to $1.00 a day.'));
    webview.handler({ do: 'tab', tab: 'cards' });
    await until(() => /data-do="limit" data-value="1" aria-pressed="true"/.test(webview.html));
    await until(() => webview.html.includes('A key is kept for Anthropic.'));
    await until(() => /Today(&#39;|')s cards: \$0\.00 of \$1\.00\./.test(webview.html));

    // Nothing changed: nothing starts again, and nothing is said twice.
    await extension.setUpChanged();
    await rest(400);
    assert.strictEqual(watches().length, 2);
    assert.strictEqual(told.filter((m) => m.includes('cards are set up')).length, 1);

    // Another key kept from the same terminal: the watch takes it up, and cards were set up already.
    set({ limit: 1, key: true, at: 1766000060000 });
    await extension.setUpChanged();
    await until(() => watches().length === 3);
    assert.strictEqual(told.filter((m) => m.includes('cards are set up')).length, 1);
  } finally {
    await extension.deactivate();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('Set up cards with no daily limit says that none is asked for by itself; a QBuddy that does not say the limit ' +
  'is not made to', async () => {
  for (const [old, said] of [[false, 'QBuddy: cards are set up, and none is asked for by itself: no daily limit is set. ' +
    'Choose one under Cards & hardware.'], [true, 'QBuddy: cards are set up. QBuddy has started again to use them: a ' +
    'card is written for each finding that matters, up to your daily limit.']]) {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'qbuddy-vscode-'));
    fs.writeFileSync(path.join(root, 'qbuddy.toml'), 'device = "ibm_fez"\n');
    const { fake, set, watches } = settingUpQbuddy(root);
    set({ limit: null, key: false, at: null, old });
    config.command = fake;
    vscode.workspace.workspaceFolders = [{ uri: { fsPath: root } }];
    told.length = 0;
    try {
      extension.activate({ subscriptions: [] });
      await until(() => watches().length === 1);
      const before = typedSoFar().length;
      vscode.commands.executeCommand('qbuddy.setup.cards');
      await until(() => typedSoFar().length === before + 1);
      set({ limit: null, key: true, at: 1766000000000, old });
      await extension.setUpChanged();
      await until(() => watches().length === 2);
      await until(() => told.includes(said));
    } finally {
      await extension.deactivate();
      fs.rmSync(root, { recursive: true, force: true });
    }
  }
});
