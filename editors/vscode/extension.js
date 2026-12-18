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
const goalform = require('./lib/goalform');
const install = require('./lib/install');
const review = require('./lib/review');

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
let goalStatus;               // the goal's button in the status bar
let panelTab = 'findings';    // the panel's tab: findings, goal, or cards (Cards & hardware)
// The goal form: the folder it is for, 'goal' or 'setup' (a folder with no qbuddy.toml), what `qbuddy goal` printed,
// why it could not be read, whether the developer has changed anything in it, and whether it is in the panel now (it
// is then told what changes, not made again, so that what is typed stays).
const goalView = { folder: null, mode: 'goal', described: null, why: null, dirty: false, shown: false, liveSaid: null,
  preset: null };   // preset: {device}, a device the form opens with in place of the file's
// What `qbuddy model` and `qbuddy hardware` printed, and what `qbuddy doctor` says cards and jobs still need.
const cardsInfo = { model: null, hardware: null, needs: null };
const candidates = new Map(); // folder with no qbuddy.toml -> what `qbuddy goal` found: Qiskit programs to set up for
const looked = new Set();     // the folders looked in for Qiskit programs
const WALKTHROUGH = 'qbuddy.qbuddy#getStarted';
const TOUR_LESSON = '2_not_compiled.py';
const TOUR_WALKTHROUGH_WAIT_MS = 15000;   // how long after the tour opens the walkthrough may come back over it   // the tour's first lesson with a slip, opened for the developer
let bundled = null;           // the launcher of the QBuddy that came with the extension, or of the checkout it is run from
let terminalPath = null;      // what the extension adds to the integrated terminals' environment
let installing = null;        // the terminal QBuddy typed the command that installs Podman and OpenShell into
let settingUp = null;         // the terminal a set-up command of QBuddy's asks its questions in
let settingUpTimer = null;    // while it is open, what is set up is read again every few seconds
let setUpBefore = null;       // what was set up when the command was run
let building = null;          // the build of the sandbox's image, while it runs
let offered = false;          // whether getting started was offered, after a watch could not start
let memory = null;            // what VS Code keeps for the extension: whether this machine was found ready
let remembered = null;        // the workspace's memento: the folders the developer said "Not now" for
const notNowHere = new Set();
// Asking for a review (lib/review.js): its buttons, and whether its notice is open.
const REVIEW = 'Write a review';
const REVIEW_LATER = 'Not now';
const REVIEW_NEVER = "Don't ask again";
let reviewAsking = false;
let extensionId = 'qbuddy.qbuddy';
const SEND = 'Send to IBM';
const UNDO = 'Undo';
const DONT = "Don't send";

function expandHome(command) {
  return command.startsWith('~/') ? path.join(os.homedir(), command.slice(2)) : command;
}

// The qbuddy command: the setting's, if it names one; else the QBuddy that came with the extension.
function qbuddyCommand() {
  const chosen = vscode.workspace.getConfiguration('qbuddy').get('command');
  return chosen ? expandHome(chosen) : (bundled || 'qbuddy');
}

// The QBuddy that came with the extension, in its folder qbuddy/; or, for the extension run from a checkout of
// QBuddy's (editors/vscode), that checkout's.
function findBundled(extensionPath) {
  if (!extensionPath) return null;
  const inside = path.join(extensionPath, 'qbuddy', 'bin', 'qbuddy');
  if (fs.existsSync(inside)) return inside;
  const checkout = path.resolve(extensionPath, '..', '..');
  return fs.existsSync(path.join(checkout, 'host', 'qbuddy', 'cli.py')) ? path.join(checkout, 'bin', 'qbuddy') : null;
}

// The integrated terminals find the qbuddy the extension runs, when it is the one that came with it: so that
// `qbuddy key model` and the rest can be typed there.
function putOnPath() {
  if (!terminalPath) return;
  terminalPath.clear();
  if (bundled && !vscode.workspace.getConfiguration('qbuddy').get('command')) {
    terminalPath.description = 'Puts qbuddy, as it came with the QBuddy extension, on the PATH';
    terminalPath.prepend('PATH', path.dirname(bundled) + path.delimiter);
  }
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
        'command, such as ~/qbuddy/bin/qbuddy, or leave it empty for the QBuddy that came with the extension.';
      log(`QBuddy: ${this.model.why}\n`);
      schedule();
      offerSetup();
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
        offerSetup();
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
      if (event.event === 'devices') this.tellUnavailable();
      this.tell(event);
    }
    if (changed) schedule();
  }

  // The goal's device is offline, or not one the instance offers, as IBM lists its devices now: said once for the
  // device, with the least busy one online to use in its place. One click writes it in qbuddy.toml.
  async tellUnavailable() {
    const device = this.model.goal && this.model.goal.device;
    const why = goalform.unavailable(this.model.live(), device);
    if (!why || this.toldUnavailable === device) return;
    this.toldUnavailable = device;
    const least = this.model.leastBusy && this.model.leastBusy !== device ? this.model.leastBusy : null;
    const use = least ? `Use ${least}` : null;
    const choice = await vscode.window.showWarningMessage(`QBuddy: ${device}, the goal's device, ` +
      `${why === 'offline' ? 'is offline now: IBM runs no job on it until it is back' : 'is not a device your IBM instance offers'}.` +
      `${least ? ` ${least} is the least busy device online.` : ''}`, ...[use, 'Open the goal'].filter(Boolean));
    if (use && choice === use) useDevice(this.folder, least);
    else if (choice === 'Open the goal') openGoal(this.folder, 'goal', least ? { device: least } : null);
  }

  // What needs saying to the developer, beyond what is shown: an offer's question, a job's result or end, a line
  // the watch did not take, and the day's limit.
  tell(event) {
    if (!event || typeof event !== 'object') return;
    if (event.event === 'goal' && this.folder === goalView.folder && panelTab === 'goal' && goalView.mode === 'goal' &&
        !goalView.dirty) {
      loadGoal();   // the file changed: the form shows it as it is now, unless the developer is changing it
    }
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
  let own = 0;                 // findings in the developer's own code: not the tour's
  for (const session of sessions.values()) {
    const tour = review.isTour(session.folder);
    for (const item of session.model.items()) {
      found += 1;
      if (!tour) own += 1;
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
  if (own) askForReview();
}

// QBuddy has shown findings in the developer's own code: the day is counted, and on the third such day QBuddy asks for
// a review, with "Not now" and "Don't ask again" (lib/review.js says when, and how often). Nothing of it is sent.
function askForReview() {
  if (!memory || reviewAsking || ending) return;
  const today = review.day();
  const counted = review.counted(memory.get('review'), today);
  if (counted) memory.update('review', counted);
  const kept = counted || memory.get('review');
  if (!review.due(kept, today)) return;
  reviewAsking = true;
  memory.update('review', review.asking(kept, today));
  vscode.window.showInformationMessage('QBuddy has marked findings in your own code on three days now. If it has ' +
    'helped, a review tells the next developer what to expect.', REVIEW, REVIEW_LATER, REVIEW_NEVER)
    .then((choice) => {
      reviewAsking = false;
      const answer = choice === REVIEW ? 'review' : choice === REVIEW_NEVER ? 'never' : 'later';
      memory.update('review', review.answered(memory.get('review'), answer));
      if (answer === 'review') openReviewPage();
    }, () => { reviewAsking = false; });
}

// Where a review is written: the page VS Code itself links an extension's stars to, made from the gallery its product
// file names. In an editor built from VS Code's code with a gallery of its own, or with no such file, QBuddy's page
// in the editor's Extensions view is opened instead.
function openReviewPage() {
  let items = null;
  if (['vscode', 'vscode-insiders'].includes(vscode.env.uriScheme)) {
    try {
      const product = JSON.parse(fs.readFileSync(path.join(vscode.env.appRoot, 'product.json'), 'utf8'));
      items = product.extensionsGallery && product.extensionsGallery.itemUrl;
    } catch (error) {
      items = null;
    }
  }
  if (typeof items === 'string' && items.startsWith('https://')) {
    vscode.env.openExternal(vscode.Uri.parse(`${items}?itemName=${extensionId}&ssr=false#review-details`));
  } else {
    vscode.commands.executeCommand('extension.open', extensionId);
  }
}

function spendOf() {
  let spend = null;
  for (const session of sessions.values()) {
    const s = session.model.spend();
    if (s) spend = spend ? { spent: Math.max(spend.spent, s.spent), limit: s.limit || spend.limit,
      provider: s.provider || spend.provider, off: s.off || spend.off } : s;
  }
  return spend;
}

function showStatus(found, written, writing) {
  showGoalStatus();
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

// The goal's button: the goal of the folder worked in, its problem, or the offer to set QBuddy up.
function showGoalStatus() {
  const folder = defaultGoalFolder();
  const session = folder && sessions.get(folder);
  const broken = [...sessions.values()].find((s) => s.model.goalProblems.length);
  goalStatus.backgroundColor = undefined;
  if (broken) {
    goalStatus.text = '$(warning) QBuddy goal';
    goalStatus.tooltip = `The goal of ${path.basename(broken.folder)} has a problem: ${broken.model.goalProblems.join('; ')}. ` +
      'Nothing is read until it is fixed. Click to fix it.';
    if (vscode.ThemeColor) goalStatus.backgroundColor = new vscode.ThemeColor('statusBarItem.warningBackground');
  } else if (session && session.model.goal) {
    const goal = session.model.goal;
    goalStatus.text = `$(target) ${goal.device}` + (typeof goal.accuracy === 'number' ? ` · within ${goal.accuracy}` : '') +
      (goal.want ? ` · ${goal.want}` : '');
    goalStatus.tooltip = `QBuddy's goal for ${path.basename(folder)}. Click to change it.`;
  } else if (!sessions.size && candidates.size) {
    goalStatus.text = '$(target) Set up QBuddy';
    goalStatus.tooltip = `QBuddy found Qiskit programs in ${[...candidates.keys()].map((f) => path.basename(f)).join(', ')}. ` +
      'Click to set it up.';
  } else {
    goalStatus.hide();
    return;
  }
  goalStatus.show();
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
  let off = null;
  for (const session of sessions.values()) {
    list.push(...session.model.jobList());
    accuracy = accuracy || session.model.accuracy;
    hardware = hardware || Boolean(session.model.hardware);
    off = off || session.model.hardwareOff;
  }
  list.sort((a, b) => (b.offered_at || Infinity) - (a.offered_at || Infinity));
  return { list, accuracy, hardware, off };
}

function renderPanel() {
  if (!panel) return;
  if (panelTab === 'goal' && goalView.shown) {
    const live = liveFor(goalView.folder);
    const said = JSON.stringify(live);
    if (said !== goalView.liveSaid && panel.webview.postMessage) panel.webview.postMessage({ type: 'live', live });
    goalView.liveSaid = said;
    return;
  }
  const nonce = crypto.randomBytes(16).toString('base64');
  panel.webview.html = present.panelHtml(allItems(), chosen, spendOf(), nonce, panel.webview.cspSource, jobsShown(),
    focus, partsNow());
  goalView.shown = panelTab === 'goal' && Boolean(goalView.described);
  goalView.liveSaid = goalView.shown ? JSON.stringify(liveFor(goalView.folder)) : null;
  focus = null;
}

// What the goal form is told by the folder's watch: the devices and their queues, and each program's device.
function liveFor(folder) {
  const session = folder && sessions.get(folder);
  if (session) return session.model.live();
  // A folder not watched yet, being set up: the devices are the IBM instance's, not a folder's, so those another
  // watch of this window listed are the ones this folder would be offered too.
  const listed = [...sessions.values()].map((s) => s.model.live()).find((live) => live.hardware && Array.isArray(live.devices));
  return { hardware: Boolean(listed), devices: listed ? listed.devices : null, leastBusy: listed ? listed.leastBusy : null,
    programs: [] };
}

// The tabs' parts: the goal's problems above the findings, the goal form, and Cards & hardware.
function partsNow() {
  const several = sessions.size > 1;
  const problems = [];
  for (const session of sessions.values()) {
    for (const p of session.model.goalProblems) problems.push(several ? `${path.basename(session.folder)}: ${p}` : p);
  }
  return { tab: panelTab, problems, goal: goalPart(),
    cards: { spend: spendOf(), model: cardsInfo.model, hardware: hardwareInfo(), needs: cardsInfo.needs,
      limit: cardsInfo.needs ? cardsInfo.needs.daily_usd : undefined } };
}

function goalPart() {
  const folder = goalView.folder;
  const setup = goalView.mode === 'setup';
  const name = present.escapeHtml(folder ? path.basename(folder) : '');
  const head = setup
    ? `<div class="qb-goal-head"><h2>Set up QBuddy · 4 questions</h2><p class="quiet">What QBuddy should look for in ${name}</p></div>`
    : `<div class="qb-goal-head"><h2>Goal${sessions.size > 1 ? ` · ${name}` : ''}</h2><p class="quiet">What QBuddy reads ` +
      'your programs for. Saved in qbuddy.toml.</p></div>';
  const all = [...new Set([...sessions.keys(), ...candidates.keys()])];
  const pick = all.length > 1 ? `<select data-choose="goalFolder" aria-label="The folder">${all.map((f) =>
    `<option value="${present.escapeHtml(f)}"${f === folder ? ' selected' : ''}>${present.escapeHtml(path.basename(f))}` +
    `${sessions.has(f) ? '' : ' (not set up)'}</option>`).join('')}</select>` : '';
  let body;
  if (!folder) {
    body = '<p class="quiet">No folder of this workspace has a qbuddy.toml, and none has a Qiskit program QBuddy could ' +
      'be set up for.</p>';
  } else if (goalView.why) {
    body = `<p class="qb-warn">${present.escapeHtml(goalView.why)}</p>`;
  } else if (!goalView.described) {
    body = '<p class="quiet">Reading qbuddy.toml…</p>';
  } else {
    body = goalform.formHtml(goalView.described, liveFor(folder), goalView.mode, true, goalView.preset);
  }
  return { html: `<section class="qb-tab">${head}${pick}${body}</section>`,
    data: goalView.described && !goalView.why ? { described: goalView.described, live: liveFor(folder), mode: goalView.mode } : null };
}

function hardwareInfo() {
  const on = Boolean(vscode.workspace.getConfiguration('qbuddy').get('hardware'));
  const window = [...sessions.values()].map((s) => s.model.window).find(Boolean);
  const said = cardsInfo.hardware || {};
  if (window && typeof window.ceiling_s === 'number') {
    // A watch with hardware on has IBM's key and an instance, or it would not be on.
    return { on, ceiling_s: window.ceiling_s, used_s: window.used_s, reserved_s: window.reserved_s,
      key_kept: said.key_kept, instance_set: said.instance_set };
  }
  return Object.assign({ on }, said);
}

// The folder the goal form is for: the one worked in, else the first QBuddy watches, else one to set up.
function defaultGoalFolder() {
  const editor = vscode.window.activeTextEditor;
  const active = editor && editor.document && editor.document.uri && editor.document.uri.fsPath;
  const all = [...sessions.keys(), ...candidates.keys()];
  return (active && all.find((f) => active === f || active.startsWith(f + path.sep))) || all[0] || null;
}

// Opens the goal form for FOLDER: the goal as qbuddy.toml says it, or the setup of a folder that has none. With
// hardware on, the watch lists the devices again, so that their queues are of now, and ranks them for the goal's
// programs (decision 0026).
function openGoal(folder, mode, preset = null) {
  folder = folder || defaultGoalFolder();
  Object.assign(goalView, { folder, mode: mode || (folder && !sessions.has(folder) && candidates.has(folder) ? 'setup' : 'goal'),
    described: null, why: null, dirty: false, shown: false, preset });
  const session = folder && sessions.get(folder);
  if (session && session.model.hardware) {
    session.send({ command: 'devices' });
    session.send({ command: 'rank' });
  }
  showPanel(null, null, 'goal');
  loadGoal();
}

function loadGoal() {
  const folder = goalView.folder;
  if (!folder) return;
  qbuddyRun(['goal', folder]).then((done) => {
    if (goalView.folder !== folder) return;
    let said = null;
    try { said = JSON.parse(done.stdout); } catch (error) { /* said below */ }
    goalView.described = said && typeof said === 'object' ? said : null;
    goalView.why = goalView.described ? null : `QBuddy could not read the goal of ${folder}: ` +
      `${(done.stderr || done.error || '').trim().replace(/^qbuddy: /, '') || 'qbuddy goal printed nothing'}`;
    goalView.dirty = false;
    goalView.shown = false;
    schedule();
  });
}

// The developer saves the form: `qbuddy goal --set` writes the changes, or says why not. Setting a folder up
// starts its watch.
async function saveGoal(changes, digest, setup) {
  const folder = goalView.folder;
  if (!folder) return;
  const file = path.join(folder, 'qbuddy.toml');
  if (vscode.workspace.textDocuments.some((d) => d.uri.scheme === 'file' && d.uri.fsPath === file && d.isDirty)) {
    vscode.window.showWarningMessage('QBuddy: qbuddy.toml has changes that are not saved in its editor. Save or ' +
      'revert them, then save the goal again.');
    return;
  }
  const done = await qbuddyRun(['goal', folder, '--set', JSON.stringify(changes), '--digest', digest]);
  let said = null;
  try { said = JSON.parse(done.stdout); } catch (error) { /* said below */ }
  if (!said || said.saved === false || said.written === false) {
    const why = (said && said.why) || (done.stderr || done.error || 'qbuddy goal printed nothing').trim().replace(/^qbuddy: /, '');
    vscode.window.showWarningMessage(`QBuddy did not save the goal: ${why}`);
    if (/since the form read it|is gone|was made/.test(why)) loadGoal();
    return;
  }
  const n = said.goal && Array.isArray(said.goal.run) ? said.goal.run.length : 0;
  goalView.dirty = false;
  goalView.shown = false;
  goalView.preset = null;
  // The answer is the file as it is now, which the form shows next. A qbuddy that answers without it (one from
  // before 0.1.2, named in the settings) is asked for the file again: the form is never made from less.
  if (said.written && typeof said.written === 'object') goalView.described = said;
  else loadGoal();
  if (setup) {
    candidates.delete(folder);
    goalView.mode = 'goal';
    vscode.window.showInformationMessage(`QBuddy is set up for ${path.basename(folder)}: it reads ` +
      `${n} program file${n === 1 ? '' : 's'} on every save. Change the goal from its button in the status bar.`);
    startAll();
  } else if (said.changed && said.changed.length) {
    vscode.window.setStatusBarMessage(`QBuddy: saved qbuddy.toml; reading ${n} program file${n === 1 ? '' : 's'} ` +
      'again under the new goal', 6000);
  }
  schedule();
}

// What `qbuddy model` and `qbuddy hardware` print, for the Cards & hardware tab: who writes the cards and whether
// their key is kept, the ceiling of QPU time, and whether IBM's key and an instance are set. The IBM instance itself
// is not kept or shown. And what `qbuddy doctor` says cards and jobs still need. Resolves when all is read.
function loadCardsInfo() {
  const read = Promise.all([qbuddyRun(['model']), qbuddyRun(['hardware'])]).then(([model, hardware]) => {
    try {
      const m = JSON.parse(model.stdout);
      cardsInfo.model = { provider: m.provider, model: m.model, provider_name: m.provider_name, key_kept: m.key_kept,
        suggested: m.suggested && typeof m.suggested === 'object' ? m.suggested : {} };
    } catch (error) { cardsInfo.model = null; }
    try {
      const h = JSON.parse(hardware.stdout);
      cardsInfo.hardware = { ceiling_s: h.window_ceiling_seconds, used_s: h.used_s, reserved_s: h.reserved_s,
        key_kept: typeof h.key_kept === 'boolean' ? h.key_kept : undefined, instance_set: Boolean(h.instance) };
    } catch (error) { cardsInfo.hardware = null; }
    if (panelTab === 'cards') schedule();
  });
  const examined = examine(false).then((said) => {
    cardsInfo.needs = said ? install.needs(said) : null;
    if (panelTab === 'cards') schedule();
  });
  return Promise.all([read, examined]);
}

// Who writes the cards, chosen in the tab: `qbuddy model anthropic` or `qbuddy model openai`, each with the model
// QBuddy suggests. Every watch starts again to use it.
async function chooseProvider(provider) {
  const done = await qbuddyRun(['model', provider]);
  let said = null;
  try { said = JSON.parse(done.stdout); } catch (error) { /* said below */ }
  if (!said || done.error) {
    vscode.window.showWarningMessage(`QBuddy: who writes the cards was not changed: ${(done.stderr || done.error ||
      'qbuddy model printed nothing').trim().replace(/^qbuddy: /, '')}`);
    return;
  }
  await loadCardsInfo();
  stopAll().then(startAll);
  const keep = `Keep ${provider === 'openai' ? 'OpenAI' : 'Anthropic'}’s key…`;
  const choice = await vscode.window.showInformationMessage(`QBuddy: cards are now written by ${said.model}. ` +
    `${present.whoIsPaid(said.provider_name)}${said.key_kept ? '' : ' No key is kept for it yet.'}`,
    ...(said.key_kept ? [] : [keep]));
  if (choice === keep) setUpInTerminal('cards');
}

// What is set up for cards and jobs, in a line: read when a set-up command is run, and again while its terminal is
// open, to see when it has changed.
const SETUP_CHECK_MS = 4000;   // while a set-up command's questions may be being answered in a terminal

// What a watch would take of what is set up, as one text to compare: of each part only once it is ready, so that
// a watch is not started again for a key kept before its daily limit, or for IBM's key before its instance.
function setUpNow() {
  const m = cardsInfo.model || {};
  const h = cardsInfo.hardware || {};
  const needs = cardsInfo.needs || {};
  const ready = needs.ready || {};
  return JSON.stringify([needs.in_use || null, ready.cards ? [m.provider, m.model] : null,
    ready.jobs ? [h.ceiling_s] : null, ready]);
}

// One of QBuddy's set-up commands, run in a terminal of its own, where QBuddy asks its questions one at a time: who
// writes the cards, the daily limit, the key (typed there, not shown, and never seen by the extension); or IBM's key,
// the instance's CRN and the ceiling. While the terminal is open, what is set up is read again every few seconds:
// when it changes, every watch starts again to use it, and the developer is told what is ready.
async function setUpInTerminal(what) {
  await loadCardsInfo();
  const kept = cardsInfo.hardware && cardsInfo.hardware.key_kept;
  const command = what === 'cards' ? 'key model' : what === 'zunde' ? 'zunde build' : kept ? 'hardware' : 'key ibm';
  const mine = bundled && !vscode.workspace.getConfiguration('qbuddy').get('command');
  const quoted = `'${qbuddyCommand().replace(/'/g, "'\\''")}'`;
  if (!settingUp || settingUp.exitStatus !== undefined) {
    settingUp = vscode.window.createTerminal({ name: 'QBuddy: set up', env: mine
      ? { PATH: `${path.dirname(bundled)}${path.delimiter}${process.env.PATH || ''}` } : undefined });
  }
  setUpBefore = setUpNow();
  settingUp.show();
  settingUp.sendText(`${mine ? 'qbuddy' : quoted} ${command}`, true);
  clearInterval(settingUpTimer);
  let ticks = 0;
  settingUpTimer = setInterval(() => {
    if (!settingUp || ++ticks > 450) {   // half an hour
      clearInterval(settingUpTimer);
      return;
    }
    setUpChanged();
  }, SETUP_CHECK_MS);
  if (settingUpTimer.unref) settingUpTimer.unref();
}

// What is set up is read again; if it differs from when the set-up command was run, the watches start again, and
// what has become ready is said, each part once.
async function setUpChanged() {
  const before = setUpBefore;
  if (before === null) return;
  const was = JSON.parse(before)[3] || {};
  await loadCardsInfo();
  const now = setUpNow();
  if (now === before || setUpBefore !== before) return;
  setUpBefore = now;
  stopAll().then(startAll);
  const ready = (cardsInfo.needs && cardsInfo.needs.ready) || {};
  if (ready.cards && !was.cards) {
    const limit = cardsInfo.needs.daily_usd;
    vscode.window.showInformationMessage(limit === null
      ? 'QBuddy: cards are set up, and none is asked for by itself: no daily limit is set. Choose one under Cards & ' +
        'hardware.'
      : 'QBuddy: cards are set up. QBuddy has started again to use them: a card is written for each finding that ' +
        `matters, up to ${typeof limit === 'number' ? `$${limit.toFixed(2)} a day` : 'your daily limit'}.`,
    'Show Cards & hardware').then((choice) => { if (choice) showPanel(null, null, 'cards'); });
  }
  if (ready.jobs && !was.jobs) {
    const on = Boolean(vscode.workspace.getConfiguration('qbuddy').get('hardware'));
    vscode.window.showInformationMessage('QBuddy: IBM’s hardware is set up. ' + (on ? 'Jobs are on: each is sent only ' +
      'after your yes.' : 'Jobs stay off until you turn them on; each is then sent only after your yes.'),
      ...(on ? [] : ['Turn on jobs'])).then((choice) => { if (choice && !vscode.workspace.getConfiguration('qbuddy').get('hardware')) toggleHardware(); });
  }
}

// The goal's device changed to DEVICE with one click, from the notice that the goal's is offline: written by
// `qbuddy goal --set`, as the form's own save is.
async function useDevice(folder, device) {
  const file = path.join(folder, 'qbuddy.toml');
  if (vscode.workspace.textDocuments.some((d) => d.uri.scheme === 'file' && d.uri.fsPath === file && d.isDirty)) {
    openGoal(folder, 'goal', { device });   // the file has changes not saved in its editor: the form says so on saving
    return;
  }
  const read = await qbuddyRun(['goal', folder]);
  let described = null;
  try { described = JSON.parse(read.stdout); } catch (error) { /* said below */ }
  const done = described && described.digest ? await qbuddyRun(['goal', folder, '--set',
    JSON.stringify({ goal: { device } }), '--digest', described.digest]) : null;
  let said = null;
  try { said = done ? JSON.parse(done.stdout) : null; } catch (error) { /* said below */ }
  if (!said || said.saved === false || said.written === false) {
    vscode.window.showWarningMessage(`QBuddy did not change the device: ${(said && said.why) || 'the goal could not be ' +
      'read'}. Change it in the goal's form.`, 'Open the goal').then((choice) => { if (choice) openGoal(folder, 'goal', { device }); });
    return;
  }
  vscode.window.setStatusBarMessage(`QBuddy: the goal's device is now ${device}; reading the programs again`, 6000);
  if (goalView.folder === folder && panelTab === 'goal' && !goalView.dirty) loadGoal();
}

function toggleHardware() {
  const config = vscode.workspace.getConfiguration('qbuddy');
  const where = config.inspect ? config.inspect('hardware') : null;
  const targets = vscode.ConfigurationTarget || { Global: 1, Workspace: 2, WorkspaceFolder: 3 };
  const target = where && where.workspaceFolderValue !== undefined ? targets.WorkspaceFolder
    : where && where.workspaceValue !== undefined ? targets.Workspace : targets.Global;
  Promise.resolve(config.update('hardware', !config.get('hardware'), target)).then(() => schedule());
}

function showPanel(item, part = null, tab = null) {
  if (item) chosen = item;
  if (tab) panelTab = tab;
  else if (item || part === 'jobs') panelTab = 'findings';
  if (panelTab !== 'goal') goalView.shown = false;
  focus = part;
  if (!panel) {
    panel = vscode.window.createWebviewPanel('qbuddy.cards', 'QBuddy', { viewColumn: vscode.ViewColumn.Beside,
      preserveFocus: true }, { enableScripts: true, localResourceRoots: [] });
    panel.onDidDispose(() => { panel = null; goalView.shown = false; });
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
  if (message.do === 'tab' && ['findings', 'goal', 'cards'].includes(message.tab)) {
    if (message.tab === panelTab) return;
    if (message.tab === 'goal') return openGoal(goalView.folder, null);
    panelTab = message.tab;
    goalView.shown = false;
    if (message.tab === 'cards') loadCardsInfo();
    renderPanel();
  } else if (message.do === 'goalFolder' && typeof message.value === 'string') {
    openGoal(message.value, null);
  } else if (message.do === 'goalDirty') {
    goalView.dirty = Boolean(message.dirty);
  } else if (message.do === 'saveGoal' && message.changes && typeof message.changes === 'object' &&
             typeof message.digest === 'string') {
    saveGoal(message.changes, message.digest, message.mode === 'setup');
  } else if (message.do === 'cancelGoal') {
    if (goalView.mode === 'setup') {
      notNow(goalView.folder);
      panelTab = 'findings';
    }
    goalView.shown = false;   // made again from the file: what was typed is gone
    goalView.dirty = false;
    goalView.preset = null;
    renderPanel();
  } else if (message.do === 'rankDevices' && goalView.folder) {
    const session = sessions.get(goalView.folder);
    if (session && session.model.hardware) session.send({ command: 'rank' });
  } else if (message.do === 'openGoalFile' && goalView.folder) {
    vscode.window.showTextDocument(vscode.Uri.file(path.join(goalView.folder, 'qbuddy.toml')));
  } else if (message.do === 'limit' && typeof message.value === 'string') {
    if (message.value === 'other') setDailyLimit();
    else if (/^\d+$/.test(message.value)) applyLimit(message.value);
  } else if (message.do === 'hardware') {
    toggleHardware();
  } else if (message.do === 'provider' && ['anthropic', 'openai'].includes(message.value)) {
    chooseProvider(message.value);
  } else if (message.do === 'setup' && ['cards', 'jobs', 'zunde'].includes(message.value)) {
    setUpInTerminal(message.value);
  } else if (message.do === 'choose' && typeof message.item === 'string') {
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
    vscode.window.showWarningMessage(session && session.model.hardwareOff
      ? `QBuddy: jobs are off until this is done: ${session.model.hardwareOff}.`
      : 'QBuddy: jobs are offered with QBuddy: Hardware (qbuddy.hardware) on.');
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
    const live = ['starting', 'watching'].includes(session.model.state);
    const hardware = Boolean(session.model.hardware) && live;
    const off = live ? session.model.hardwareOff : null;
    for (const program of session.model.currentPrograms()) {
      if (!program.where) continue;
      const target = locate(session, { where: program.where });
      if (!target || target.uri.toString() !== uri) continue;
      const job = session.model.jobAt(program);
      for (const lens of present.lenses(job, program.device, hardware, session.model.gettingFigures(program.device), off)) {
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

// What qbuddy ARGS printed, failed or not: {stdout, stderr, error}.
function qbuddyRun(args) {
  return new Promise((resolve) => {
    childProcess.execFile(qbuddyCommand(), args, { env: qbuddyEnv(), timeout: 30000, maxBuffer: 32 << 20 },
      (error, stdout, stderr) => resolve({ stdout: stdout || '', stderr: stderr || '', error: error ? error.message : null }));
  });
}

// ---------------------------------------------------------------- getting started, from the walkthrough

// What `qbuddy doctor` says of this machine; the walkthrough's steps are marked done from it. With SHOW, each check
// is written to QBuddy's output too.
async function examine(show) {
  const done = await qbuddyRun(['doctor', '--json']);
  let said = null;
  try { said = JSON.parse(done.stdout); } catch (error) { said = null; }
  if (said && !Array.isArray(said.checks)) said = null;
  const ready = install.readiness(said);
  for (const [part, value] of Object.entries(ready)) {
    try {
      Promise.resolve(vscode.commands.executeCommand('setContext', `qbuddy.ready.${part}`, value)).catch(() => {});
    } catch (error) { /* a context VS Code did not take leaves its step as it was */ }
  }
  if (said && ready.readings && memory) memory.update('readyForReadings', true);
  if (show) {
    log(`QBuddy: what this machine has of what QBuddy needs\n${(said ? install.lines(said)
      : [`  ${done.error || 'qbuddy doctor said nothing QBuddy could read'}`, done.stderr.trim()]).join('\n')}\n`);
    if (output && output.show) output.show(true);
  }
  return said;
}

async function checkMachine() {
  const said = await examine(true);
  const ready = install.readiness(said);
  if (!said) {
    vscode.window.showWarningMessage(`QBuddy could not check this machine with ${qbuddyCommand()}: its output says why.`);
  } else if (!ready.machine) {
    const choice = await vscode.window.showInformationMessage('This machine needs Podman and OpenShell for QBuddy\'s ' +
      'sandbox.', 'Install them');
    if (choice) installMachine();
  } else if (!ready.image) {
    const choice = await vscode.window.showInformationMessage('QBuddy\'s sandbox is not built yet.', 'Build it');
    if (choice) buildImage();
  } else {
    vscode.window.showInformationMessage('QBuddy is ready to read your programs.' + (ready.cards && ready.jobs ? ''
      : ` For ${[ready.cards ? null : 'cards', ready.jobs ? null : 'jobs on IBM\'s hardware'].filter(Boolean)
        .join(' and ')}, QBuddy's output says what is still needed.`));
  }
}

// The command that installs what the machine lacks, typed into a terminal and not run: the developer reads it, and
// presses Enter, and gives their password to sudo there.
async function installMachine() {
  const said = await examine(true);
  const command = install.machineCommand(said);
  if (!command.text) {
    vscode.window.showInformationMessage(`QBuddy: ${command.why}`);
    return;
  }
  if (installing) installing.dispose();
  installing = vscode.window.createTerminal({ name: 'QBuddy: install' });
  installing.show();
  installing.sendText(command.text, false);
  const choice = await vscode.window.showInformationMessage('QBuddy typed the command that installs what this ' +
    'machine lacks into a terminal. Read it, press Enter there, and give your password when sudo asks.', 'Check again');
  if (choice) checkMachine();
}

// QBuddy's sandbox image, built with a notice that shows how far it has got and can stop it.
function buildImage() {
  if (building) return building;
  building = (async () => {
    const said = await examine(false);
    if (!install.readiness(said).machine) {
      const choice = await vscode.window.showWarningMessage('QBuddy\'s sandbox is built with Podman, for OpenShell: ' +
        'install them first.', 'Install them');
      if (choice) installMachine();
      return;
    }
    const ended = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification,
      title: 'QBuddy: building its sandbox, once', cancellable: true }, (progress, token) => new Promise((resolve) => {
      log(`QBuddy: ${qbuddyCommand()} image build\n`);
      const child = childProcess.spawn(qbuddyCommand(), ['image', 'build'], { env: qbuddyEnv() });
      token.onCancellationRequested(() => child.kill('SIGTERM'));
      const each = (chunk) => {
        const text = String(chunk);
        log(text);
        const last = text.split('\n').map((line) => line.trim()).filter(Boolean).pop();
        if (last) progress.report({ message: last.slice(0, 80) });
      };
      child.stdout.on('data', each);
      child.stderr.on('data', each);
      child.on('error', (error) => resolve({ why: error.message }));
      child.on('exit', (code, signal) => resolve({ code, signal }));
    }));
    if (install.readiness(await examine(false)).image) {
      stopAll().then(startAll);
      const choice = await vscode.window.showInformationMessage('QBuddy\'s sandbox is built: QBuddy can read your ' +
        'programs.', 'Open the tour');
      if (choice) openTour();
    } else {
      vscode.window.showWarningMessage(`QBuddy's sandbox was not built${ended.why ? ` (${ended.why})` : ''}: ` +
        'QBuddy\'s output says why.');
    }
  })().finally(() => { building = null; });
  return building;
}

// The tour that came with QBuddy, copied to ~/qbuddy-tour the first time, and opened. VS Code asks whether to trust a
// folder it has not seen, and QBuddy reads none until it is trusted: that is said first, the first time. Once the
// folder is trusted, the extension starts in it and opens the first lesson (openTourLesson). FROM_WALKTHROUGH: asked
// from the walkthrough, which VS Code then brings back in the tour's window.
async function openTour(fromWalkthrough = false) {
  const root = bundled ? path.dirname(path.dirname(bundled)) : null;
  const source = root && path.join(root, 'tour');
  if (!source || !fs.existsSync(path.join(source, 'qbuddy.toml'))) {
    vscode.window.showWarningMessage('QBuddy: the tour is not where the extension looked for it. It is in QBuddy\'s ' +
      'repository on GitHub, in tour/.');
    return;
  }
  const target = path.join(os.homedir(), 'qbuddy-tour');
  if (!fs.existsSync(target)) fs.cpSync(source, target, { recursive: true });
  if ((vscode.workspace.workspaceFolders || []).some((folder) => folder.uri.fsPath === target)) {
    await openTourLesson(target);
    return;
  }
  if (memory && !memory.get('tourTrustSaid')) {
    const choice = await vscode.window.showInformationMessage('QBuddy opens its tour in a folder of its own, ' +
      '~/qbuddy-tour.', { modal: true, detail: 'VS Code then asks whether you trust the authors of its files: say ' +
      'yes. QBuddy runs a folder\'s programs, in its sandbox, only in a folder you trust.' }, 'Open the tour');
    if (choice !== 'Open the tour') return;
    await memory.update('tourTrustSaid', true);
  }
  if (memory) await memory.update('tourOpening', target);
  if (memory) await memory.update('tourFromWalkthrough', fromWalkthrough);
  await vscode.commands.executeCommand('vscode.openFolder', vscode.Uri.file(target),
    { forceNewWindow: (vscode.workspace.workspaceFolders || []).length > 0 });
}

// The tour's folder, opened from the walkthrough and now trusted: its first lesson with a slip is opened, once.
async function tourOpened() {
  const target = memory && memory.get('tourOpening');
  if (!target || !(vscode.workspace.workspaceFolders || []).some((folder) => folder.uri.fsPath === target)) return;
  const fromWalkthrough = memory.get('tourFromWalkthrough');
  await memory.update('tourOpening', undefined);
  await memory.update('tourFromWalkthrough', undefined);
  // Opened from the walkthrough, the folder gets the walkthrough back, over the lesson, a moment after the extension
  // starts: the first time something else comes in front of the lesson, the lesson is shown again.
  const lesson = path.join(target, TOUR_LESSON);
  const tabs = vscode.window.tabGroups;
  if (fromWalkthrough && tabs && tabs.onDidChangeTabs) {
    const isLesson = (tab) => Boolean(tab && tab.input && tab.input.uri && tab.input.uri.fsPath === lesson);
    let shown = false;
    const watching = tabs.onDidChangeTabs(() => {
      const front = tabs.activeTabGroup && tabs.activeTabGroup.activeTab;
      if (isLesson(front)) shown = true;
      else if (front && shown) {
        watching.dispose();
        clearTimeout(waited);
        vscode.window.showTextDocument(vscode.Uri.file(lesson), { preview: false });
      }
    });
    const waited = setTimeout(() => watching.dispose(), TOUR_WALKTHROUGH_WAIT_MS);
  }
  await openTourLesson(target);
}

async function openTourLesson(target) {
  const lesson = path.join(target, TOUR_LESSON);
  if (!fs.existsSync(lesson)) return;
  await vscode.window.showTextDocument(vscode.Uri.file(lesson), { preview: false });
  const choice = await vscode.window.showInformationMessage('QBuddy\'s tour: in a few seconds, the lesson\'s slip is ' +
    'underlined where it was made. Hover over it. README.md says what each lesson has.', 'Show the findings',
    'Open README.md');
  if (choice === 'Show the findings') showPanel(null);
  else if (choice) vscode.commands.executeCommand('markdown.showPreview', vscode.Uri.file(path.join(target, 'README.md')));
}

function openWalkthrough() {
  return vscode.commands.executeCommand('workbench.action.openWalkthrough', WALKTHROUGH, false);
}

// After a watch could not start: if the machine is not ready, getting started is offered, once.
async function offerSetup() {
  if (offered || ending) return;
  offered = true;
  const said = await examine(false);
  if (!said || install.readiness(said).readings) return;
  const choice = await vscode.window.showWarningMessage('QBuddy is not set up on this machine yet.', 'Get started');
  if (choice) openWalkthrough();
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
    candidates.delete(folder);
    const session = new Session(folder);
    sessions.set(folder, session);
    session.start();
  }
  lookForPrograms();
  schedule();
}

function notNow(folder) {
  if (!folder) return;
  notNowHere.add(folder);
  if (remembered) remembered.update('qbuddy.notNow', [...new Set([...(remembered.get('qbuddy.notNow') || []), folder])]);
}

function saidNotNow(folder) {
  return notNowHere.has(folder) || Boolean(remembered && (remembered.get('qbuddy.notNow') || []).includes(folder));
}

// Each folder of the workspace with no qbuddy.toml is looked in once, without running anything: if it has Qiskit
// programs, QBuddy offers to set itself up there, unless the developer said "Not now" for it.
function lookForPrograms() {
  for (const folder of (vscode.workspace.workspaceFolders || []).map((f) => f.uri.fsPath)) {
    if (looked.has(folder) || fs.existsSync(path.join(folder, 'qbuddy.toml'))) continue;
    looked.add(folder);
    qbuddyRun(['goal', folder]).then((done) => {
      let said = null;
      try { said = JSON.parse(done.stdout); } catch (error) { return; }
      if (!said || said.exists || !Array.isArray(said.files) || sessions.has(folder)) return;
      const programs = said.files.filter((f) => f.qiskit && f.primitive);
      if (!programs.length) return;
      candidates.set(folder, said);
      schedule();
      if (saidNotNow(folder)) return;
      vscode.window.showInformationMessage(`QBuddy found ${programs.length} Qiskit program${programs.length === 1 ? '' : 's'} ` +
        `in ${path.basename(folder)}. Set it up to read them on every save?`, 'Set up QBuddy', 'Not now')
        .then((chosen) => {
          if (chosen === 'Set up QBuddy') openGoal(folder, 'setup');
          else if (chosen === 'Not now') notNow(folder);
        });
    });
  }
}

// QBuddy: Set up this folder. A folder with no qbuddy.toml, chosen if there are several, is looked in and set up.
async function setUp() {
  const bare = (vscode.workspace.workspaceFolders || []).map((f) => f.uri.fsPath)
    .filter((f) => !fs.existsSync(path.join(f, 'qbuddy.toml')));
  if (!bare.length) {
    vscode.window.showInformationMessage('QBuddy is set up for every folder of this workspace: each has a qbuddy.toml. ' +
      'Change a goal from its button in the status bar.');
    return;
  }
  const folder = bare.length === 1 ? bare[0] : ((await vscode.window.showQuickPick(bare.map((f) => ({ label: path.basename(f),
    description: f, folder: f })), { placeHolder: 'The folder to set QBuddy up for' })) || {}).folder;
  if (!folder) return;
  if (!candidates.has(folder)) {
    const done = await qbuddyRun(['goal', folder]);
    try { candidates.set(folder, JSON.parse(done.stdout)); } catch (error) { /* the form says it could not read it */ }
  }
  openGoal(folder, 'setup');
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
    applyLimit(value.trim());
  });
}

// Sets the daily limit with `qbuddy cards --daily-usd`, and starts every watch again to use it.
function applyLimit(value) {
  childProcess.execFile(qbuddyCommand(), ['cards', '--daily-usd', value], (error, stdout, stderr) => {
    if (error) {
      vscode.window.showErrorMessage(`QBuddy: the limit was not set: ${stderr || error.message}`);
      return;
    }
    vscode.window.showInformationMessage(`QBuddy: ${limitSaid(stdout)} QBuddy starts again to use it.`);
    stopAll().then(startAll);
    // The tab shows the limit as it is set; and a set-up terminal still open does not start the watches a second
    // time for it.
    loadCardsInfo().then(() => { if (setUpBefore !== null) setUpBefore = setUpNow(); });
  });
}

function activate(context) {
  ending = false;
  output = vscode.window.createOutputChannel('QBuddy');
  diagnostics = vscode.languages.createDiagnosticCollection('qbuddy');
  status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 100);
  status.command = 'qbuddy.showPanel';
  goalStatus = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 101);
  goalStatus.command = 'qbuddy.editGoal';
  remembered = context.workspaceState || null;
  memory = context.globalState || null;
  extensionId = (context.extension && context.extension.id) || 'qbuddy.qbuddy';
  reviewAsking = false;
  offered = false;
  bundled = findBundled(context.extensionPath);
  terminalPath = context.environmentVariableCollection || null;
  putOnPath();
  context.subscriptions.push(output, diagnostics, status, goalStatus);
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
    vscode.commands.registerCommand('qbuddy.editGoal', () => openGoal(null, null)),
    vscode.commands.registerCommand('qbuddy.setUp', () => setUp()),
    vscode.commands.registerCommand('qbuddy.cardsAndHardware', () => { loadCardsInfo(); showPanel(null, null, 'cards'); }),
    vscode.commands.registerCommand('qbuddy.getStarted', () => openWalkthrough()),
    vscode.commands.registerCommand('qbuddy.install.check', () => checkMachine()),
    vscode.commands.registerCommand('qbuddy.install.machine', () => installMachine()),
    vscode.commands.registerCommand('qbuddy.install.image', () => buildImage()),
    vscode.commands.registerCommand('qbuddy.install.tour', (from) => openTour(from === 'walkthrough')),
    vscode.commands.registerCommand('qbuddy.setup.cards', () => setUpInTerminal('cards')),
    vscode.commands.registerCommand('qbuddy.setup.jobs', () => setUpInTerminal('jobs')),
    vscode.window.onDidCloseTerminal((terminal) => {
      if (terminal === installing) {
        installing = null;
        examine(false);
      }
      if (terminal === settingUp) {
        settingUp = null;
        clearInterval(settingUpTimer);
        setUpChanged().then(() => { setUpBefore = null; });
      }
    }),
    vscode.workspace.onDidChangeWorkspaceFolders(() => startAll()),
    vscode.env.onDidChangeTelemetryEnabled(() => stopAll().then(startAll)),
    vscode.workspace.onDidChangeConfiguration((change) => {
      if (change.affectsConfiguration('qbuddy')) {
        putOnPath();
        stopAll().then(startAll);
      }
    }),
    vscode.workspace.onDidOpenTextDocument(() => schedule()),
    vscode.workspace.onDidOpenNotebookDocument(() => schedule()),
    vscode.workspace.onDidSaveTextDocument(() => schedule()),
  );
  startAll();
  tourOpened();
  // Until this machine is found ready, the walkthrough's steps are checked as the extension starts.
  if (memory && !memory.get('readyForReadings')) examine(false);
}

// VS Code disposes the output, the underlines and the status bar item as soon as this returns, while the watches
// are still stopping: from here, nothing more is shown.
function deactivate() {
  ending = true;
  clearTimeout(pending);
  pending = null;
  // What is set up is no longer read again: a watch is not started for an extension that has ended. Its set-up
  // terminal is VS Code's to keep or close; a QBuddy activated again opens its own.
  clearInterval(settingUpTimer);
  settingUpTimer = null;
  setUpBefore = null;
  settingUp = null;
  return stopAll();
}

// setUpChanged: what the set-up terminal's timer does, for a test to do without waiting for it.
module.exports = { activate, deactivate, setUpChanged };
