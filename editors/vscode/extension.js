'use strict';
// QBuddy in VS Code. For each folder of the workspace with a qbuddy.toml it runs `qbuddy watch FOLDER`, reads the
// events it prints, and shows them where the developer works: an underline for each finding that matters, a hover
// with the card's short version, quick fixes, a counter in the status bar, and a panel with the whole card. With
// hardware on, a lens above each program offers to run it on IBM's device; each offer is a question with QBuddy's
// own figures, and each job's result is shown at its program and in the panel, beside what was predicted. The
// developer's answers go back to the watch as lines on its standard input. It decides nothing itself.

const vscode = require('vscode');
const childProcess = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { Model, IN_FLIGHT, ENDED_WITHOUT } = require('./lib/model');
const present = require('./lib/present');

const LINKED = ['qbuddy.apply', 'qbuddy.dismiss', 'qbuddy.showMore'];
const sessions = new Map();   // folder -> Session
let placed = [];              // {uri, range, item, session}: where each item is shown now
let diagnostics;
let status;
let output;
let panel = null;
let chosen = null;
let pending = null;
let focus = null;             // the part of the panel to show: 'jobs', or null
let lensesChanged = null;
let ending = false;           // whether VS Code is shutting QBuddy down: its output and underlines are gone
const SEND = 'Send to IBM';
const UNDO = 'Undo';
const DONT = "Don't send";

function expandHome(command) {
  return command.startsWith('~/') ? path.join(os.homedir(), command.slice(2)) : command;
}

function qbuddyCommand() {
  return expandHome(vscode.workspace.getConfiguration('qbuddy').get('command') || 'qbuddy');
}

// The environment for qbuddy: QBuddy's telemetry is off when VS Code's is, or when the developer turns QBuddy's off.
function qbuddyEnv() {
  const env = Object.assign({}, process.env, { QBUDDY_EDITOR: 'vscode' });
  if (!vscode.env.isTelemetryEnabled || vscode.workspace.getConfiguration('qbuddy').get('telemetry') === false) {
    env.QBUDDY_TELEMETRY = 'off';
  }
  return env;
}

class Session {
  constructor(folder) {
    this.folder = folder;
    this.model = new Model();
    this.child = null;
    this.buffer = '';
    this.said = '';      // the last line the watch wrote to its standard error
    this.told = new Set();     // the notices given about jobs: each once
    this.asking = new Set();   // the jobs whose question is open
    this.loading = false;      // whether `qbuddy jobs` is being read
    this.again = false;        // whether to read it again once it is read
  }

  start() {
    const config = vscode.workspace.getConfiguration('qbuddy');
    const command = qbuddyCommand();
    const args = ['watch', this.folder];
    if (config.get('hardware')) args.push('--hardware');
    const env = qbuddyEnv();
    log(`QBuddy: ${command} ${args.join(' ')}\n`);
    const child = childProcess.spawn(command, args, { cwd: this.folder, env, stdio: ['pipe', 'pipe', 'pipe'] });
    this.child = child;
    child.on('error', (error) => {
      this.model.state = 'failed';
      this.model.why = `${command} could not be started (${error.message}). Set "qbuddy.command" to the qbuddy ` +
        'command, such as ~/qbuddy/bin/qbuddy.';
      log(`QBuddy: ${this.model.why}\n`);
      schedule();
    });
    child.stdout.setEncoding('utf8');
    child.stdout.on('data', (chunk) => this.read(chunk));
    child.stderr.setEncoding('utf8');
    child.stderr.on('data', (chunk) => {
      log(chunk);
      const lines = chunk.split('\n').map((l) => l.trim()).filter(Boolean);
      if (lines.length) this.said = lines[lines.length - 1];
    });
    child.on('exit', (code, signal) => {
      if (this.model.state !== 'failed' && code) {
        // It ended before it was asked to: what it said last is why, such as a folder watched already.
        this.model.state = 'failed';
        this.model.why = this.said.replace(/^qbuddy: /, '') || `qbuddy watch ended with ${code}`;
      } else if (this.model.state !== 'failed') {
        this.model.state = 'stopped';
      }
      log(`QBuddy: the watch of ${this.folder} ended (${signal || code})\n`);
      if (this.child === child) this.child = null;
      schedule();
    });
    loadHistory(this);
  }

  read(chunk) {
    this.buffer += chunk;
    let changed = false;
    let at = this.buffer.indexOf('\n');
    while (at >= 0) {
      const line = this.buffer.slice(0, at);
      this.buffer = this.buffer.slice(at + 1);
      at = this.buffer.indexOf('\n');
      if (!line.trim()) continue;
      let event;
      try {
        event = JSON.parse(line);
      } catch (error) {
        continue;
      }
      if (this.model.take(event)) changed = true;
      // The lens waits for the figures of now two minutes at most: look again then, in case nothing else changes.
      if (event.event === 'hardware') setTimeout(schedule, 121000).unref();
      this.tell(event);
    }
    if (changed) schedule();
  }

  // What needs saying to the developer, beyond what is shown: an offer's question, a job's result or end, a line
  // the watch did not take, and the day's limit.
  tell(event) {
    if (!event || typeof event !== 'object') return;
    if (event.event === 'job' && typeof event.job === 'string') {
      this.tellJob(event);
    } else if (event.event === 'command' && event.taken === false) {
      vscode.window.showWarningMessage(`QBuddy: ${String(event.why || 'that was not taken')}`);
    } else if (event.event === 'command' && event.held === true) {
      // A job asked for while its offer waits for IBM's figures of now, or its prediction under them: it comes.
      vscode.window.showInformationMessage(`QBuddy: ${String(event.why || 'the job is offered as soon as it can be')}`);
    } else if (event.event === 'answer' && event.taken === false) {
      vscode.window.showWarningMessage(`QBuddy: ${String(event.why || 'that answer was not taken')}`);
    } else if (event.event === 'proposal' && typeof event.card === 'string' && typeof event.undo === 'boolean') {
      this.tellEdit(event);
    } else if (event.event === 'card_limit') {
      const limit = typeof event.limit_usd === 'number' ? ` of $${event.limit_usd.toFixed(2)}` : '';
      const spend = this.model.spend();
      vscode.window.showInformationMessage(`QBuddy: today's cards have reached your daily limit${limit}. ` +
        `${present.whoIsPaid(spend && spend.provider)} Findings are still shown; new cards wait for tomorrow, or for a ` +
        'higher limit.',
      'Set the limit')
        .then((chosen) => { if (chosen) vscode.commands.executeCommand('qbuddy.setDailyLimit'); });
    }
  }

  // An edit's session has ended: written, undone, or neither, with why. A written edit can be undone from its notice.
  tellEdit(event) {
    const file = String(event.file || 'the file');
    if (!event.undo && event.standing === 'applied') {
      vscode.window.showInformationMessage(`QBuddy wrote the edit to ${file}.`, UNDO)
        .then((chosen) => { if (chosen === UNDO) answer(this.folder, event.card, 'undo'); });
    } else if (event.undo && event.standing === 'undone') {
      vscode.window.showInformationMessage(`QBuddy put ${file} back as it was before the edit.`);
    } else if (event.why) {
      const what = event.undo ? `undo the edit to ${file}` : `write the edit to ${file}`;
      vscode.window.showWarningMessage(`QBuddy did not ${what}: ${String(event.why)}`);
    }
  }

  tellJob(event) {
    const job = this.model.jobList().find((j) => j.job === event.job) || event;
    if (event.standing === 'offered') {
      askToSend(this, event.job);
    } else if (event.measured !== undefined && !this.told.has(`measured ${event.job}`)) {
      this.told.add(`measured ${event.job}`);
      vscode.window.showInformationMessage(present.measuredNotice(job), 'Show the jobs')
        .then((chosen) => { if (chosen) showPanel(null, 'jobs'); });
    } else if ((ENDED_WITHOUT.has(event.standing) || event.standing === 'unsettled') &&
               !this.told.has(`${event.standing} ${event.job}`)) {
      this.told.add(`${event.standing} ${event.job}`);
      vscode.window.showWarningMessage(`QBuddy: ${job.entry || 'a job'} on ${job.device || 'IBM'}: ${present.jobState(job)}`);
    }
    if (event.measured !== undefined || event.compared_sent !== undefined || event.standing === 'completed') {
      loadHistory(this);
    }
  }

  send(said) {
    if (!this.child || !this.child.stdin.writable) return false;
    this.child.stdin.write(JSON.stringify(said) + '\n');
    return true;
  }

  stop() {
    return new Promise((resolve) => {
      const child = this.child;
      if (!child) return resolve();
      // A watch asked to stop lets a session under way in zunde's sandbox end, for at most 60 s, then takes its
      // sandbox down: it is killed only if it has not stopped well after that.
      const timer = setTimeout(() => { child.kill('SIGKILL'); resolve(); }, 100000);
      child.once('exit', () => { clearTimeout(timer); resolve(); });
      child.kill('SIGTERM');
    });
  }
}

// ------------------------------------------------------------------ where an item is shown

function readText(file) {
  const open = vscode.workspace.textDocuments.find((d) => d.uri.scheme === 'file' && d.uri.fsPath === file);
  if (open) return open.getText();
  try {
    return fs.readFileSync(file, 'utf8');
  } catch (error) {
    return null;
  }
}

function positionAt(text, offset) {
  const before = text.slice(0, offset).split('\n');
  return new vscode.Position(before.length - 1, before[before.length - 1].length);
}

// The edit's old text if it is in this file, else the line QBuddy names, without its indentation.
function rangeIn(text, line, old) {
  if (old) {
    const trimmed = old.replace(/\s+$/, '');
    const at = trimmed ? text.indexOf(trimmed) : -1;
    if (at >= 0) return new vscode.Range(positionAt(text, at), positionAt(text, at + trimmed.length));
  }
  const lines = text.split('\n');
  const index = Math.min(Math.max(line - 1, 0), Math.max(lines.length - 1, 0));
  const content = lines[index] || '';
  const start = content.length - content.trimStart().length;
  return new vscode.Range(index, start, index, Math.max(content.trimEnd().length, start + 1));
}

function locate(session, item) {
  const where = item.where;
  if (!where) return null;
  const file = path.join(session.folder, where.file);
  const text = item.card && item.card.card_text;
  const old = text && text.file && path.normalize(text.file.replace(/^\.\//, '')) === path.normalize(where.file)
    ? text.old : null;
  if (where.cell === null) {
    const content = readText(file);
    if (content === null) return null;
    return { uri: vscode.Uri.file(file), range: rangeIn(content, where.line, old) };
  }
  const notebook = vscode.workspace.notebookDocuments.find((n) => n.uri.fsPath === file);
  if (!notebook || where.cell >= notebook.cellCount) return null;
  const cell = notebook.cellAt(where.cell);
  return { uri: cell.document.uri, range: rangeIn(cell.document.getText(), where.line, old) };
}

// ------------------------------------------------------------------ showing

// Text in QBuddy's output, unless VS Code is shutting QBuddy down: it closes the output before the watches end.
function log(text) {
  if (!ending) output.append(text);
}

function schedule() {
  if (pending || ending) return;
  pending = setTimeout(() => { pending = null; refresh(); }, 100);
}

function refresh() {
  if (lensesChanged) lensesChanged.fire();
  placed = [];
  const byUri = new Map();
  let written = 0;
  let writing = 0;
  let found = 0;
  for (const session of sessions.values()) {
    for (const item of session.model.items()) {
      found += 1;
      const now = present.stage(item);
      if (now === 'written') written += 1;
      if (now === 'writing') writing += 1;
      const target = locate(session, item);
      if (!target) continue;
      placed.push({ uri: target.uri.toString(), range: target.range, item, session });
      const diagnostic = new vscode.Diagnostic(target.range, present.headline(item),
        item.severity === 'error' ? vscode.DiagnosticSeverity.Error : vscode.DiagnosticSeverity.Information);
      diagnostic.source = 'QBuddy';
      diagnostic.code = item.kind;
      const key = target.uri.toString();
      if (!byUri.has(key)) byUri.set(key, { uri: target.uri, list: [] });
      byUri.get(key).list.push(diagnostic);
    }
  }
  diagnostics.clear();
  for (const { uri, list } of byUri.values()) diagnostics.set(uri, list);
  showStatus(found, written, writing);
  renderPanel();
}

function spendOf() {
  let spend = null;
  for (const session of sessions.values()) {
    const s = session.model.spend();
    if (s) spend = spend ? { spent: Math.max(spend.spent, s.spent), limit: s.limit || spend.limit,
      provider: s.provider || spend.provider } : s;
  }
  return spend;
}

function showStatus(found, written, writing) {
  if (!sessions.size) {
    status.hide();
    return;
  }
  const models = [...sessions.values()].map((s) => s.model);
  const failed = models.find((m) => m.state === 'failed');
  const spend = spendOf();
  const money = spend ? `${present.moneyLine(spend)}\n${present.whoIsPaid(spend.provider)}` : 'Cards are off';
  if (failed) {
    status.text = '$(error) QBuddy';
    status.tooltip = failed.why || 'QBuddy stopped';
  } else if (models.every((m) => m.state === 'stopped')) {
    status.text = '$(debug-stop) QBuddy';
    status.tooltip = 'QBuddy is not watching. Run "QBuddy: Restart" to start it again.';
  } else if (models.some((m) => m.state === 'starting')) {
    status.text = '$(sync~spin) QBuddy';
    status.tooltip = 'QBuddy is starting its sandbox';
  } else {
    status.text = `$(beaker) QBuddy ${written}` + (writing ? ' $(sync~spin)' : '');
    status.tooltip = `${written} card${written === 1 ? '' : 's'}, ${found} finding${found === 1 ? ' that matters' : 's that matter'}` +
      (writing ? `, ${writing} being written` : '') + `\n${money}`;
  }
  const flying = [];
  for (const session of sessions.values()) {
    for (const job of session.model.jobList()) if (IN_FLIGHT.has(job.standing)) flying.push(job);
  }
  if (flying.length && !failed) {
    status.text += ` $(cloud-upload) ${flying.length}`;
    status.tooltip += `\n${flying.length} job${flying.length === 1 ? '' : 's'} at IBM: ` +
      flying.map((j) => `${j.entry || 'a program'}, ${present.jobState(j)}`).join('; ');
  }
  const window = models.map((m) => m.window).find(Boolean);
  if (window && !failed && typeof window.ceiling_s === 'number') {
    status.tooltip += `\nQPU time in 28 days: ${window.used_s} of the ${window.ceiling_s} s you allow QBuddy used`;
  }
  status.show();
}

function link(command, session, card) {
  return `command:${command}?${encodeURIComponent(JSON.stringify([session.folder, card]))}`;
}

function provideHover(document, position) {
  const here = placed.filter((p) => p.uri === document.uri.toString() && p.range.contains(position));
  if (!here.length) return undefined;
  const text = here.map((p) => {
    const card = p.item.card ? p.item.card.card : '';
    const links = { apply: link('qbuddy.apply', p.session, card), more: link('qbuddy.showMore', p.session, card),
      dismiss: link('qbuddy.dismiss', p.session, card) };
    return present.hover(p.item, links, Boolean(p.session.model.limit), false);
  }).join('\n\n---\n\n');
  const markdown = new vscode.MarkdownString(text);
  markdown.isTrusted = { enabledCommands: LINKED };
  markdown.supportHtml = false;
  return new vscode.Hover(markdown, here[0].range);
}

function provideCodeActions(document, range) {
  const actions = [];
  for (const p of placed) {
    if (p.uri !== document.uri.toString() || !p.range.intersection(range)) continue;
    const card = p.item.card ? p.item.card.card : null;
    if (!card) continue;
    if (present.canApply(p.item)) {
      const edit = present.diffLine(p.item.proposal.diff);
      const action = new vscode.CodeAction(`QBuddy: ${edit || 'apply the edit'}`, vscode.CodeActionKind.QuickFix);
      action.command = { command: 'qbuddy.apply', title: 'Apply', arguments: [p.session.folder, card] };
      action.isPreferred = true;
      actions.push(action);
    }
    if (present.stage(p.item) === 'written') {
      const more = new vscode.CodeAction('QBuddy: show the whole card', vscode.CodeActionKind.QuickFix);
      more.command = { command: 'qbuddy.showMore', title: 'Show more', arguments: [p.session.folder, card] };
      actions.push(more);
    }
    if (present.stage(p.item) !== 'writing') {
      const away = new vscode.CodeAction('QBuddy: dismiss this card', vscode.CodeActionKind.QuickFix);
      away.command = { command: 'qbuddy.dismiss', title: 'Dismiss', arguments: [p.session.folder, card] };
      actions.push(away);
    }
  }
  return actions;
}

// ------------------------------------------------------------------ the panel

function allItems() {
  const items = [];
  for (const session of sessions.values()) for (const item of session.model.items()) items.push(item);
  return items;
}

function jobsShown() {
  const list = [];
  let accuracy = null;
  let hardware = false;
  for (const session of sessions.values()) {
    list.push(...session.model.jobList());
    accuracy = accuracy || session.model.accuracy;
    hardware = hardware || Boolean(session.model.hardware);
  }
  list.sort((a, b) => (b.offered_at || Infinity) - (a.offered_at || Infinity));
  return { list, accuracy, hardware };
}

function renderPanel() {
  if (!panel) return;
  const nonce = crypto.randomBytes(16).toString('base64');
  panel.webview.html = present.panelHtml(allItems(), chosen, spendOf(), nonce, panel.webview.cspSource, jobsShown(),
    focus);
  focus = null;
}

function showPanel(item, part = null) {
  if (item) chosen = item;
  focus = part;
  if (!panel) {
    panel = vscode.window.createWebviewPanel('qbuddy.cards', 'QBuddy', { viewColumn: vscode.ViewColumn.Beside,
      preserveFocus: true }, { enableScripts: true, localResourceRoots: [] });
    panel.onDidDispose(() => { panel = null; });
    panel.webview.onDidReceiveMessage((message) => onPanelMessage(message));
  } else {
    panel.reveal(vscode.ViewColumn.Beside, true);
  }
  renderPanel();
}

function sessionOfCard(card) {
  for (const session of sessions.values()) if (session.model.cards.has(card)) return session;
  return null;
}

function sessionOfJob(job) {
  for (const session of sessions.values()) if (session.model.jobList().some((j) => j.job === job)) return session;
  return null;
}

function onPanelMessage(message) {
  if (!message || typeof message.do !== 'string') return;
  if (message.do === 'choose' && typeof message.item === 'string') {
    chosen = message.item;
    renderPanel();
  } else if ((message.do === 'apply' || message.do === 'dismiss') && typeof message.card === 'string') {
    const session = sessionOfCard(message.card);
    if (session) answer(session.folder, message.card, message.do === 'apply' ? 'yes' : 'dismiss');
  } else if ((message.do === 'send' || message.do === 'decline') && typeof message.job === 'string') {
    const session = sessionOfJob(message.job);
    if (!session) return;
    if (message.do === 'send') askToSend(session, message.job);
    else if (!session.send({ answer: 'no', job: message.job })) vscode.window.showWarningMessage('QBuddy is not watching that folder now.');
  } else if (message.do === 'reveal' && typeof message.item === 'string') {
    const p = placed.find((x) => x.item.id === message.item);
    if (p) vscode.window.showTextDocument(vscode.Uri.parse(p.uri), { selection: p.range, viewColumn: vscode.ViewColumn.One });
  }
}

// ------------------------------------------------------------------ answers and commands

function answer(folder, card, word) {
  const session = sessions.get(folder);
  if (!session || typeof card !== 'string' || !session.send({ answer: word, card })) {
    vscode.window.showWarningMessage('QBuddy is not watching that folder now.');
    return;
  }
  if (word === 'yes') vscode.window.setStatusBarMessage('QBuddy: writing the edit…', 4000);
  if (word === 'undo') vscode.window.setStatusBarMessage('QBuddy: putting the file back as it was…', 4000);
}

// The edits QBuddy wrote that are still as it wrote them, in every folder watched: one is chosen, and undone.
async function undoEdit() {
  const offered = [];
  for (const session of sessions.values()) {
    for (const written of session.model.writtenEdits()) {
      offered.push({ label: written.file, description: written.headline || '',
        detail: present.diffLine(written.diff) || '', folder: session.folder, card: written.card });
    }
  }
  if (!offered.length) {
    vscode.window.showInformationMessage('QBuddy has written no edit here that is still as it wrote it.');
    return;
  }
  const chosen = await vscode.window.showQuickPick(offered,
    { placeHolder: 'Which edit should QBuddy undo? The file is put back as it was before it.' });
  if (chosen) answer(chosen.folder, chosen.card, 'undo');
}

// ------------------------------------------------------------------ jobs

// The question that sends a job: a modal dialog with QBuddy's own figures, and two answers. Closing it answers
// nothing: the offer stays, to be answered from its lens or the panel.
function askToSend(session, name) {
  const job = session.model.jobList().find((j) => j.job === name);
  if (!job || job.standing !== 'offered') {
    vscode.window.showWarningMessage(`QBuddy: that job is ${job ? present.jobState(job) : 'not known'}; there is nothing to send.`);
    return Promise.resolve();
  }
  if (session.asking.has(name)) return Promise.resolve();
  session.asking.add(name);
  const said = present.offerMessage(job, session.model.window);
  return Promise.resolve(vscode.window.showWarningMessage(said.message, { modal: true, detail: said.detail }, SEND, DONT))
    .then((chosen) => {
      session.asking.delete(name);
      if (chosen !== SEND && chosen !== DONT) return;
      if (!session.send({ answer: chosen === SEND ? 'yes' : 'no', job: name })) {
        vscode.window.showWarningMessage('QBuddy is not watching that folder now.');
      } else if (chosen === SEND) {
        vscode.window.setStatusBarMessage('QBuddy: sending the job to IBM…', 4000);
      }
    });
}

// Asks the watch to offer a job for a program: an offer only, which is then asked about. FOLDER and DIGEST name the
// program; without them, the developer picks one.
async function run(folder, digest) {
  if (!folder || !digest) {
    const choices = [];
    for (const session of sessions.values()) {
      if (!session.model.hardware) continue;
      for (const program of session.model.currentPrograms()) {
        choices.push({ label: program.entry || program.digest.slice(0, 12),
          description: `${program.device || ''} · ${present.placeName(program.where)}`, folder: session.folder,
          digest: program.digest });
      }
    }
    if (!choices.length) {
      vscode.window.showWarningMessage('QBuddy: no program can be run now. Jobs are offered with QBuddy: Hardware ' +
        '(qbuddy.hardware) on, once the code is read.');
      return;
    }
    const picked = await vscode.window.showQuickPick(choices, { placeHolder: 'The program to be offered a job for' });
    if (!picked) return;
    folder = picked.folder;
    digest = picked.digest;
  }
  const session = sessions.get(folder);
  if (!session || !session.model.hardware) {
    vscode.window.showWarningMessage('QBuddy: jobs are offered with QBuddy: Hardware (qbuddy.hardware) on.');
    return;
  }
  if (!session.send({ command: 'run', program: digest })) {
    vscode.window.showWarningMessage('QBuddy is not watching that folder now.');
    return;
  }
  vscode.window.setStatusBarMessage('QBuddy: asking for an offer…', 4000);
}

function provideCodeLenses(document) {
  const found = [];
  const uri = document.uri.toString();
  for (const session of sessions.values()) {
    const hardware = Boolean(session.model.hardware) && ['starting', 'watching'].includes(session.model.state);
    for (const program of session.model.currentPrograms()) {
      if (!program.where) continue;
      const target = locate(session, { where: program.where });
      if (!target || target.uri.toString() !== uri) continue;
      const job = session.model.jobAt(program);
      for (const lens of present.lenses(job, program.device, hardware, session.model.gettingFigures(program.device))) {
        const command = lens.act === 'answer' ? { command: 'qbuddy.answerJob', arguments: [session.folder, job.job] }
          : lens.act === 'run' ? { command: 'qbuddy.run', arguments: [session.folder, program.digest] }
            : { command: 'qbuddy.showJobs', arguments: [] };
        found.push(new vscode.CodeLens(target.range, Object.assign({ title: lens.title }, command)));
      }
    }
  }
  return found;
}

// What `qbuddy jobs FOLDER` and `qbuddy accuracy FOLDER` print, read into the session's model: every job of the
// project, and its accuracy. Read at the start, and again as jobs are measured.
function qbuddyOut(args) {
  return new Promise((resolve) => {
    childProcess.execFile(qbuddyCommand(), args, { env: qbuddyEnv(), timeout: 30000, maxBuffer: 32 << 20 },
      (error, stdout) => resolve(error ? null : stdout));
  });
}

function jsonLines(text) {
  const found = [];
  for (const line of String(text || '').split('\n')) {
    if (!line.trim()) continue;
    try { found.push(JSON.parse(line)); } catch (error) { /* not a line of QBuddy's */ }
  }
  return found;
}

function loadHistory(session) {
  if (session.loading) {
    session.again = true;
    return;
  }
  session.loading = true;
  Promise.all([qbuddyOut(['jobs', session.folder]), qbuddyOut(['accuracy', session.folder])]).then(([jobs, accuracy]) => {
    session.loading = false;
    if (jobs !== null) {
      session.model.setHistory(jsonLines(jobs), accuracy === null ? undefined
        : jsonLines(accuracy).find((said) => said && said.which === 'filed') || null);
      schedule();
    }
    if (session.again) {
      session.again = false;
      loadHistory(session);
    }
  });
}

function folders() {
  return (vscode.workspace.workspaceFolders || []).map((f) => f.uri.fsPath)
    .filter((folder) => fs.existsSync(path.join(folder, 'qbuddy.toml')));
}

function startAll() {
  for (const folder of folders()) {
    if (sessions.has(folder)) continue;
    const session = new Session(folder);
    sessions.set(folder, session);
    session.start();
  }
  schedule();
}

async function stopAll() {
  const stopping = [...sessions.values()].map((s) => s.stop());
  sessions.clear();
  await Promise.all(stopping);
  schedule();
}

// What `qbuddy cards --daily-usd` answered, in words: the limit, and who is paid.
function limitSaid(stdout) {
  let said = {};
  try { said = JSON.parse(stdout); } catch (error) { return stdout.trim(); }
  if (!said.daily_usd) return 'Cards are no longer asked for by themselves: nothing more is spent on them.';
  return `Cards may now cost up to $${Number(said.daily_usd).toFixed(2)} a day; ` +
    `$${Number(said.spent_today_usd || 0).toFixed(2)} is spent today. ${present.whoIsPaid(said.provider)}`;
}

function setDailyLimit() {
  const spend = spendOf();
  vscode.window.showInputBox({ prompt: 'The most that cards may cost each day, in US dollars (0 turns cards off). ' +
    present.whoIsPaid(spend && spend.provider),
    placeHolder: '1.00', validateInput: (v) => (/^\d+(\.\d{1,2})?$/.test(v.trim()) && Number(v) <= 100 ? null :
      'A number of dollars from 0 to 100, such as 1.00') }).then((value) => {
    if (value === undefined) return;
    childProcess.execFile(qbuddyCommand(), ['cards', '--daily-usd', value.trim()], (error, stdout, stderr) => {
      if (error) {
        vscode.window.showErrorMessage(`QBuddy: the limit was not set: ${stderr || error.message}`);
        return;
      }
      vscode.window.showInformationMessage(`QBuddy: ${limitSaid(stdout)} QBuddy starts again to use it.`);
      stopAll().then(startAll);
    });
  });
}

function activate(context) {
  ending = false;
  output = vscode.window.createOutputChannel('QBuddy');
  diagnostics = vscode.languages.createDiagnosticCollection('qbuddy');
  status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 100);
  status.command = 'qbuddy.showPanel';
  context.subscriptions.push(output, diagnostics, status);
  const selector = [{ scheme: 'file', language: 'python' }, { scheme: 'vscode-notebook-cell', language: 'python' }];
  lensesChanged = new vscode.EventEmitter();
  context.subscriptions.push(lensesChanged,
    vscode.languages.registerCodeLensProvider(selector, { provideCodeLenses, onDidChangeCodeLenses: lensesChanged.event }),
    vscode.commands.registerCommand('qbuddy.run', (folder, digest) => run(folder, digest)),
    vscode.commands.registerCommand('qbuddy.answerJob', (folder, job) => {
      const session = sessions.get(folder);
      if (session) askToSend(session, job);
    }),
    vscode.commands.registerCommand('qbuddy.showJobs', () => showPanel(null, 'jobs')),
    vscode.commands.registerCommand('qbuddy.undoEdit', () => undoEdit()),
    vscode.languages.registerHoverProvider(selector, { provideHover }),
    vscode.languages.registerCodeActionsProvider(selector, { provideCodeActions },
      { providedCodeActionKinds: [vscode.CodeActionKind.QuickFix] }),
    vscode.commands.registerCommand('qbuddy.apply', (folder, card) => answer(folder, card, 'yes')),
    vscode.commands.registerCommand('qbuddy.dismiss', (folder, card) => answer(folder, card, 'dismiss')),
    vscode.commands.registerCommand('qbuddy.showMore', (folder, card) => {
      const session = sessions.get(folder);
      const item = session && session.model.items().find((i) => i.card && i.card.card === card);
      showPanel(item ? item.id : null);
    }),
    vscode.commands.registerCommand('qbuddy.showPanel', () => showPanel(null)),
    vscode.commands.registerCommand('qbuddy.restart', () => stopAll().then(startAll)),
    vscode.commands.registerCommand('qbuddy.stop', () => stopAll()),
    vscode.commands.registerCommand('qbuddy.setDailyLimit', setDailyLimit),
    vscode.workspace.onDidChangeWorkspaceFolders(() => startAll()),
    vscode.env.onDidChangeTelemetryEnabled(() => stopAll().then(startAll)),
    vscode.workspace.onDidChangeConfiguration((change) => {
      if (change.affectsConfiguration('qbuddy')) stopAll().then(startAll);
    }),
    vscode.workspace.onDidOpenTextDocument(() => schedule()),
    vscode.workspace.onDidOpenNotebookDocument(() => schedule()),
    vscode.workspace.onDidSaveTextDocument(() => schedule()),
  );
  startAll();
}

// VS Code disposes the output, the underlines and the status bar item as soon as this returns, while the watches
// are still stopping: from here, nothing more is shown.
function deactivate() {
  ending = true;
  clearTimeout(pending);
  pending = null;
  return stopAll();
}

module.exports = { activate, deactivate };
