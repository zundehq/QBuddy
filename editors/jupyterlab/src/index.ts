// QBuddy in JupyterLab. For each project a notebook or file of it is open from (a folder with qbuddy.toml), the
// Jupyter server runs `qbuddy watch` (qbuddy_jupyterlab/watches.py), and this page reads its events into the same
// model as VS Code's extension: each finding that matters is marked where its program is made, in the notebook's cell
// or the file, with CodeMirror's lint marks; its card, edit and check are in the mark's tooltip and in a side panel,
// with Apply, Show more and Dismiss; jobs on IBM's hardware are offered, asked about and shown beside their
// predictions there too. The page decides nothing itself: every answer is a line to the watch, which writes edits and
// sends jobs through zunde. On a machine not set up for QBuddy, the panel's Get started does what VS Code's
// walkthrough does: it types the command that installs Podman and OpenShell into a terminal, builds the sandbox, and
// opens the tour (qbuddy_jupyterlab/machine.py).

import { ILabShell, JupyterFrontEnd, JupyterFrontEndPlugin } from '@jupyterlab/application';
import { Dialog, ICommandPalette, InputDialog, Notification, showDialog } from '@jupyterlab/apputils';
import { CodeMirrorEditor } from '@jupyterlab/codemirror';
import { IDocumentManager } from '@jupyterlab/docmanager';
import { IEditorTracker } from '@jupyterlab/fileeditor';
import { INotebookTracker, NotebookPanel } from '@jupyterlab/notebook';
import { ServerConnection } from '@jupyterlab/services';
import { ISettingRegistry } from '@jupyterlab/settingregistry';
import { LabIcon } from '@jupyterlab/ui-components';
import { Widget } from '@lumino/widgets';
import { Action, Diagnostic, setDiagnostics } from '@codemirror/lint';
import { StateEffect, StateField } from '@codemirror/state';
import { Decoration, DecorationSet, EditorView, WidgetType } from '@codemirror/view';

import { served, spanIn } from './marks';

// The model and the words are VS Code's extension's own, bundled here, so that both editors say the same.
declare function require(name: string): any;
const { Model, IN_FLIGHT, ENDED_WITHOUT } = require('../../vscode/lib/model');
const present = require('../../vscode/lib/present');
const goalform = require('../../vscode/lib/goalform');
const install = require('../../vscode/lib/install');
const review = require('../../vscode/lib/review');

const PLUGIN = 'qbuddy-jupyterlab:plugin';
const PANEL = 'qbuddy-panel';
const RETRY_MS = 5000;
const BUILD_POLL_MS = 1000;
const INSTALL_CHECK_MS = 10000;          // while a command typed into a terminal may be installing
const SETUP_CHECK_MS = 5000;             // while a set-up command's questions may be being answered in a terminal
const SETUP_CHECKS = 360;                // for half an hour
const INSTALL_CHECKS = 180;              // for at most half an hour
const QUIET_MS = 400;                    // a terminal's shell has said its prompt when it says nothing more for this
const GETTING_STARTED = 'https://github.com/zundehq/QBuddy/blob/main/docs/getting-started.md';
const TOUR_OFFERED = 'qbuddy:tour-offered';   // in the browser's storage, once the tour has been offered or opened
const TOUR_OFFER_AFTER_MS = 2000;            // after JupyterLab has restored what was open, and its projects started
const REVIEW_KEPT = 'qbuddy:review';   // in the browser's storage: when QBuddy asks how it has gone (lib/review.js)
const FEEDBACK = 'https://github.com/zundehq/QBuddy/issues/new';

const beaker = new LabIcon({
  name: 'qbuddy:beaker',
  svgstr: '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24">' +
    '<path class="jp-icon3" fill="#616161" d="M9 2h6v2h-1v5.2l5.6 9.7A2 2 0 0 1 17.9 22H6.1a2 2 0 0 1-1.7-3.1L10 ' +
    '9.2V4H9V2zm3 9.6L8.6 17h6.8L12 11.6z"/></svg>'
});

interface Settings {
  hardware: boolean;
  telemetry: boolean;
}

// One project's watch, as this page knows it.
class Session {
  model: any = new Model();
  after = 0;                 // the number of the next event to read
  run = 0;                   // the server's number for the watch: another means another watch, read from its start
  polling = false;
  told = new Set<string>();  // the notices given about jobs: each once
  asking = new Set<string>(); // the jobs whose question is open
  loading = false;
  again = false;
  constructor(readonly project: string) {}
}

interface Placed {
  session: Session;
  item: any;
  path: string;
}

const sessions = new Map<string, Session>();
let settings: Settings = { hardware: false, telemetry: true };
let pending = 0;

// ------------------------------------------------------------------ the server

async function call(method: 'GET' | 'POST', address: string, body?: object): Promise<{ status: number; said: any }> {
  const server = ServerConnection.makeSettings();
  const url = server.baseUrl.replace(/\/?$/, '/') + 'qbuddy/' + address;
  const init: RequestInit = { method };
  if (body !== undefined) {
    init.body = JSON.stringify(body);
    init.headers = { 'Content-Type': 'application/json' };
  }
  const reply = await ServerConnection.makeRequest(url, init, server);
  let said: any = {};
  try {
    said = await reply.json();
  } catch (error) {
    said = {};
  }
  return { status: reply.status, said };
}

function sleep(ms: number): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, ms));
}

// Starts the watch of the project PATH is in, if it is in one, and reads its events.
async function watchFor(path: string, again = false): Promise<void> {
  let answer;
  try {
    answer = await call('POST', 'watch', { path, hardware: settings.hardware, telemetry: settings.telemetry, again });
  } catch (error) {
    return;
  }
  if (answer.status !== 200) return;
  const said = answer.said;
  let session = sessions.get(said.project);
  if (!session || session.run !== said.run) {
    session = new Session(said.project);
    session.run = said.run;
    sessions.set(said.project, session);
    loadHistory(session);
  }
  poll(session);
  schedule();
}

async function poll(session: Session): Promise<void> {
  if (session.polling) return;
  session.polling = true;
  try {
    while (sessions.get(session.project) === session) {
      let answer;
      try {
        answer = await call('GET', `events?project=${encodeURIComponent(session.project)}&after=${session.after}`);
      } catch (error) {
        await sleep(RETRY_MS);
        continue;
      }
      if (sessions.get(session.project) !== session) break;   // replaced while it waited: the new one reads on
      if (answer.status !== 200 || answer.said.run !== session.run) {
        // Another watch now, or none: read whatever is watched now from its start.
        sessions.delete(session.project);
        reopen(session.project, false);
        break;
      }
      const said = answer.said;
      let changed = false;
      // What a page opened later reads first is what has happened: it is taken whole, and nothing in it is said
      // again but an offer that is still open.
      const replay = session.after === 0;
      const events = said.events || [];
      for (const event of events) {
        if (session.model.take(event)) changed = true;
        if (!replay) tell(session, event);
      }
      // The goal's device offline, as the devices are listed now: said once for the device, in a page opened later too.
      if (events.some((event: any) => event && event.event === 'devices')) tellUnavailable(session);
      if (replay) {
        for (const event of events) {
          if (event && event.event === 'job' && event.standing === 'offered') tell(session, event);
        }
      }
      session.after = said.next;
      if (said.state === 'ended') {
        session.model.state = said.ended_by === 'failed' ? 'failed' : 'stopped';
        session.model.why = said.why;
        schedule();
        if (said.ended_by === 'failed') checkMachine(true);
        // Stopped to start again (a new limit, other settings) or for want of a page: start it again if a file of
        // the project is open.
        if (said.ended_by === 'restart' || said.ended_by === 'idle') {
          sessions.delete(session.project);
          reopen(session.project, false);
        }
        break;
      }
      if (changed) schedule();
    }
  } finally {
    session.polling = false;
  }
}

// Starts the watch again for each open file of PROJECT, or of every project with none.
function reopen(project: string | null, again: boolean): void {
  for (const path of openPaths()) {
    if (project === null || project === '' || path === project || path.startsWith(project + '/')) {
      watchFor(path, again);
      if (project !== null) return;
    }
  }
}

async function loadHistory(session: Session): Promise<void> {
  if (session.loading) {
    session.again = true;
    return;
  }
  session.loading = true;
  try {
    const answer = await call('GET', `history?project=${encodeURIComponent(session.project)}`);
    if (answer.status === 200 && answer.said.jobs !== null) {
      const accuracy = answer.said.accuracy === null ? undefined
        : (answer.said.accuracy || []).find((said: any) => said && said.which === 'filed') || null;
      session.model.setHistory(answer.said.jobs, accuracy);
      schedule();
    }
  } catch (error) {
    // The history is read again as jobs are measured.
  } finally {
    session.loading = false;
  }
  if (session.again) {
    session.again = false;
    loadHistory(session);
  }
}

async function say(session: Session, said: object): Promise<boolean> {
  try {
    const answer = await call('POST', 'say', { project: session.project, said });
    if (answer.status === 200) return true;
    notify('warning', `QBuddy: ${answer.said.why || 'that was not taken'}`, { autoClose: 6000 });
  } catch (error) {
    notify('warning', 'QBuddy: the Jupyter server did not answer.', { autoClose: 6000 });
  }
  return false;
}

// ------------------------------------------------------------------ what is open

let app: JupyterFrontEnd;
let notebooks: INotebookTracker;
let editors: IEditorTracker | null;
let documents: IDocumentManager;
let panel: QBuddyPanel;

function openPaths(): string[] {
  const paths: string[] = [];
  notebooks.forEach(widget => paths.push(widget.context.path));
  if (editors) editors.forEach(widget => paths.push(widget.context.path));
  return paths;
}

function openDocuments(path: string): any[] {
  const found: any[] = [];
  notebooks.forEach(widget => {
    if (widget.context.path === path) found.push(widget);
  });
  if (editors) {
    editors.forEach(widget => {
      if (widget.context.path === path) found.push(widget);
    });
  }
  return found;
}

// The open file a card's edit writes to, if it has changes to its code not saved: QBuddy's edit is to the file as it
// was saved. A notebook whose cells are as saved, with only new outputs or kernel details, is saved first, as
// JupyterLab would itself within two minutes; QBuddy makes its edit again on it.
async function unsaved(session: Session, file: string | undefined): Promise<string | null> {
  const path = file ? served(session.project, file) : null;
  if (!path) return null;
  for (const widget of openDocuments(path)) {
    if (!widget.context.model.dirty) continue;
    if (!(widget instanceof NotebookPanel) || !(await sameCells(widget))) return path;
    try {
      await widget.context.save();
    } catch (error) {
      return path;
    }
  }
  return null;
}

// Whether an open notebook's cells, their kinds and text, are as saved.
async function sameCells(widget: NotebookPanel): Promise<boolean> {
  const cells = (notebook: any) => JSON.stringify((notebook.cells || []).map((cell: any) =>
    [cell.cell_type, Array.isArray(cell.source) ? cell.source.join('') : cell.source]));
  try {
    const saved = await app.serviceManager.contents.get(widget.context.path, { content: true });
    return cells(widget.context.model.toJSON()) === cells(saved.content);
  } catch (error) {
    return false;
  }
}

// After QBuddy wrote an edit, or put a file back: each open copy of the file shows it, unless it has changes not
// saved, which are the developer's to keep.
function showWritten(session: Session, file: string | undefined): void {
  const path = file ? served(session.project, file) : null;
  if (!path) return;
  for (const widget of openDocuments(path)) {
    if (widget.context.model.dirty) {
      notify('warning', `${path} has changes in JupyterLab that are not saved. QBuddy wrote to the saved file: ` +
        'revert to see it, or save to keep yours over it.', { autoClose: false });
    } else {
      widget.context.revert();
    }
  }
}

// ------------------------------------------------------------------ the marks

function oldFor(item: any): string | null {
  const text = item.card && item.card.card_text;
  if (!text || !text.file || !item.where) return null;
  return text.file.replace(/^\.\//, '') === item.where.file.replace(/^\.\//, '') ? text.old : null;
}

function tooltip(item: any, session: Session): HTMLElement {
  const node = document.createElement('div');
  node.className = 'qbuddy-tooltip';
  const line = (text: string, kind: string) => {
    const p = document.createElement('div');
    p.className = kind;
    p.textContent = text;
    node.appendChild(p);
  };
  line(`QBuddy · ${present.analyserName(item.analyser)}`, 'qbuddy-title');
  line(present.headline(item), 'qbuddy-headline');
  const now = present.stage(item);
  if (now === 'finding' && session.model.limit) line('The daily limit on cards is reached: no card is being written.', 'qbuddy-quiet');
  if (now === 'writing') line('QBuddy is writing a card…', 'qbuddy-quiet');
  if (now === 'failed') line('The card could not be written.', 'qbuddy-quiet');
  if (now === 'written') {
    const text = item.card.card_text || {};
    if (text.short) line(text.short, 'qbuddy-short');
    const edit = item.proposal ? present.diffLine(item.proposal.diff) : null;
    if (edit) line(edit, 'qbuddy-edit');
    const check = present.checkLine(item.proposal);
    if (check) line(check, 'qbuddy-check');
  }
  return node;
}

function actions(item: any, session: Session): Action[] {
  const found: Action[] = [];
  const card = item.card ? item.card.card : null;
  if (present.canApply(item)) found.push({ name: 'Apply', apply: () => apply(session, item) });
  if (present.stage(item) === 'written') found.push({ name: 'Show more', apply: () => showPanel(item.id) });
  if (card && present.stage(item) !== 'writing') {
    found.push({ name: 'Dismiss', apply: () => say(session, { answer: 'dismiss', card }) });
  }
  return found;
}

const shown = new WeakMap<EditorView, string>();

function mark(view: EditorView, here: Placed[]): void {
  const text = view.state.doc.toString();
  const diagnostics: Diagnostic[] = here.map(({ item, session }): Diagnostic => {
    const span = spanIn(text, item.where.line, oldFor(item));
    return {
      from: span.from, to: span.to, severity: item.severity === 'error' ? 'error' : 'info', source: 'QBuddy',
      message: present.headline(item), renderMessage: () => tooltip(item, session), actions: actions(item, session)
    };
  });
  // Marked again only when what is marked changes, so that a cell being typed in keeps its marks where they moved;
  // and when a line marked comes to be there at all, as a file's text arrives after its editor.
  const lines = view.state.doc.lines;
  const key = JSON.stringify(here.map(({ item }) => [item.id, present.stage(item), item.proposal && item.proposal.standing,
    item.proposal && item.proposal.answered, item.where.line, item.where.line <= lines]));
  if (shown.get(view) === key) return;
  shown.set(view, key);
  view.dispatch(setDiagnostics(view.state, diagnostics));
}

// The lenses in the code: a row of buttons above the line where a program is made, as VS Code shows its lenses.
interface LensRow { line: number; lenses: Lens[] }

const setLenses = StateEffect.define<LensRow[]>();

class LensWidget extends WidgetType {
  constructor(readonly row: LensRow) {
    super();
  }

  eq(other: LensWidget): boolean {
    return JSON.stringify(other.row) === JSON.stringify(this.row);
  }

  toDOM(): HTMLElement {
    const node = document.createElement('div');
    node.className = 'qbuddy-lenses';
    for (const lens of this.row.lenses) {
      const button = document.createElement('button');
      button.className = `qbuddy-lens qbuddy-lens-${lens.act}`;
      button.textContent = lens.title;
      button.title = lens.act === 'run' ? 'Ask QBuddy for an offer: nothing is sent to IBM without your yes'
        : lens.act === 'answer' ? 'Answer the offer' : 'Show the jobs';
      button.addEventListener('mousedown', (event) => event.preventDefault());   // the cursor stays where it was
      button.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        lensDone(lens);
      });
      node.appendChild(button);
    }
    return node;
  }

  ignoreEvent(): boolean {
    return true;
  }
}

const lensField = StateField.define<DecorationSet>({
  create: () => Decoration.none,
  update(lenses, transaction) {
    lenses = lenses.map(transaction.changes);
    for (const effect of transaction.effects) {
      if (!effect.is(setLenses)) continue;
      const doc = transaction.state.doc;
      lenses = Decoration.set(effect.value.filter((row) => row.line >= 1 && row.line <= doc.lines).map((row) =>
        Decoration.widget({ widget: new LensWidget(row), block: true, side: -1 }).range(doc.line(row.line).from)), true);
    }
    return lenses;
  },
  provide: (field) => EditorView.decorations.from(field)
});

const lensesShown = new WeakMap<EditorView, string>();
const withLenses = new WeakSet<CodeMirrorEditor>();

function showLenses(editor: CodeMirrorEditor, rows: LensRow[]): void {
  const view = editor.editor;
  // Shown again only when they change, so that they move with the lines typed above them; and when their line comes to
  // be there at all, as a file's text arrives after its editor.
  const key = JSON.stringify(rows.filter((row) => row.line <= view.state.doc.lines));
  if ((lensesShown.get(view) || '[]') === key) return;
  if (!withLenses.has(editor)) {
    editor.injectExtension(lensField);
    withLenses.add(editor);
  }
  lensesShown.set(view, key);
  view.dispatch({ effects: setLenses.of(rows) });
}

// Each program's lenses, by the path of its file from what JupyterLab serves: [cell or null, row].
function lensesByPath(): Map<string, [number | null, LensRow][]> {
  const byPath = new Map<string, [number | null, LensRow][]>();
  for (const session of sessions.values()) {
    for (const program of session.model.currentPrograms()) {
      if (!program.where) continue;
      const path = served(session.project, program.where.file);
      const lenses = lensesAt(session, program);
      if (!path || !lenses.length) continue;
      if (!byPath.has(path)) byPath.set(path, []);
      byPath.get(path)!.push([program.where.cell, { line: program.where.line, lenses }]);
    }
  }
  return byPath;
}

function rowsIn(found: [number | null, LensRow][], cell: number | null): LensRow[] {
  const rows = new Map<number, LensRow>();
  for (const [at, row] of found) {
    if (at !== cell) continue;
    const kept = rows.get(row.line);
    rows.set(row.line, kept ? { line: row.line, lenses: [...kept.lenses, ...row.lenses] } : row);
  }
  return [...rows.values()].sort((a, b) => a.line - b.line);
}

function viewOf(editor: any): EditorView | null {
  return editor instanceof CodeMirrorEditor ? editor.editor : null;
}

function placeAll(): Map<string, Placed[]> {
  const byPath = new Map<string, Placed[]>();
  for (const session of sessions.values()) {
    for (const item of session.model.items()) {
      if (!item.where) continue;
      const path = served(session.project, item.where.file);
      if (!path) continue;
      if (!byPath.has(path)) byPath.set(path, []);
      byPath.get(path)!.push({ session, item, path });
    }
  }
  return byPath;
}

function refresh(): void {
  pending = 0;
  const byPath = placeAll();
  const lenses = lensesByPath();
  notebooks.forEach((widget: NotebookPanel) => {
    const here = byPath.get(widget.context.path) || [];
    const rows = lenses.get(widget.context.path) || [];
    widget.content.widgets.forEach((cell, index) => {
      const view = viewOf(cell.editor);
      if (view) mark(view, here.filter(p => p.item.where.cell === index));
      if (cell.editor instanceof CodeMirrorEditor) showLenses(cell.editor, rowsIn(rows, index));
    });
  });
  if (editors) {
    editors.forEach(widget => {
      const view = viewOf(widget.content.editor);
      if (view) mark(view, (byPath.get(widget.context.path) || []).filter(p => p.item.where.cell === null));
      if (widget.content.editor instanceof CodeMirrorEditor) {
        showLenses(widget.content.editor, rowsIn(lenses.get(widget.context.path) || [], null));
      }
    });
  }
  if (goalOpen) {
    const live = JSON.stringify(goalOpen.session.model.live());
    if (live !== goalOpen.live) {
      goalOpen.live = live;
      goalOpen.form.setLive(goalOpen.session.model.live());
    }
  }
  panel.render();
  let own = 0;   // findings in the developer's own code: not the tour's
  for (const session of sessions.values()) if (!review.isTour(session.project)) own += session.model.items().length;
  if (own) askHowItWent();
}

// QBuddy has shown findings in the developer's own code: the day is counted, and on the third such day QBuddy asks how
// it has gone, with "Not now" and "Don't ask again" (lib/review.js says when, and how often). PyPI has no reviews: the
// answer is a word on GitHub. Nothing of it is sent, and in a browser that keeps nothing for the page QBuddy never asks.
function askHowItWent(): void {
  const today = review.day();
  try {
    let kept: any = null;
    try {
      kept = JSON.parse(window.localStorage.getItem(REVIEW_KEPT) || 'null');
    } catch (error) {
      kept = null;   // not QBuddy's: read as nothing kept
    }
    const counted = review.counted(kept, today);
    if (counted) {
      kept = counted;
      window.localStorage.setItem(REVIEW_KEPT, JSON.stringify(kept));
    }
    if (!review.due(kept, today)) return;
    window.localStorage.setItem(REVIEW_KEPT, JSON.stringify(review.asking(kept, today)));
  } catch (error) {
    return;
  }
  const answer = (said: string) => {
    try {
      const kept = JSON.parse(window.localStorage.getItem(REVIEW_KEPT) || 'null');
      window.localStorage.setItem(REVIEW_KEPT, JSON.stringify(review.answered(kept, said)));
    } catch (error) {
      // Kept as asked: "Not now".
    }
    if (said === 'review') window.open(FEEDBACK, '_blank', 'noopener');
  };
  notify('info', 'QBuddy has marked findings in your own code on three days now. How has it gone? A word on GitHub ' +
    'helps the next version.', { autoClose: false, actions: [
    { label: 'Tell us', callback: () => answer('review') },
    { label: 'Not now', callback: () => answer('later') },
    { label: "Don't ask again", callback: () => answer('never') }] });
}

function schedule(): void {
  if (!pending) pending = window.setTimeout(refresh, 100);
}

// ------------------------------------------------------------------ answers

async function apply(session: Session, item: any): Promise<void> {
  const card = item.card && item.card.card;
  if (!card || !present.canApply(item)) return;
  const file = (item.proposal && item.proposal.file) || (item.card.card_text && item.card.card_text.file);
  const open = await unsaved(session, file);
  if (open) {
    await showDialog({ title: 'Save first', body: `${open} has changes that are not saved. QBuddy's edit is to the ` +
      'file as it was saved: save or revert it, then apply the edit.', buttons: [Dialog.okButton()] });
    return;
  }
  if (await say(session, { answer: 'yes', card })) notify('info', 'QBuddy: writing the edit…', { autoClose: 3000 });
}

async function undo(session: Session, card: string, file: string): Promise<void> {
  const open = await unsaved(session, file);
  if (open) {
    await showDialog({ title: 'Save first', body: `${open} has changes that are not saved. QBuddy puts back the ` +
      'saved file only as it wrote it: save or revert it first.', buttons: [Dialog.okButton()] });
    return;
  }
  if (await say(session, { answer: 'undo', card })) notify('info', 'QBuddy: putting the file back as it was…', { autoClose: 3000 });
}

function textBody(message: string, detail: string): Widget {
  const body = new Widget();
  body.addClass('qbuddy-question');
  for (const text of [message, detail]) {
    if (!text) continue;
    const p = document.createElement('p');
    p.textContent = text;
    body.node.appendChild(p);
  }
  return body;
}

// An offer is asked about once, with QBuddy's own figures: Send to IBM, Don't send, or Not now, which leaves the
// offer to be answered from the panel.
async function askToSend(session: Session, name: string): Promise<void> {
  const job = session.model.jobList().find((j: any) => j.job === name);
  if (!job || job.standing !== 'offered') {
    notify('warning', `QBuddy: that job is ${job ? present.jobState(job) : 'not known'}; there is nothing to send.`,
      { autoClose: 6000 });
    return;
  }
  if (session.asking.has(name)) return;
  session.asking.add(name);
  try {
    const said = present.offerMessage(job, session.model.window);
    const chosen = await showDialog({
      title: 'Send this job to IBM?', body: textBody(said.message, said.detail),
      buttons: [Dialog.cancelButton({ label: 'Not now' }), Dialog.cancelButton({ label: "Don't send" }),
        Dialog.warnButton({ label: 'Send to IBM' })]
    });
    const label = chosen.button.label;
    if (label === 'Send to IBM' || label === "Don't send") {
      if (await say(session, { answer: label === 'Send to IBM' ? 'yes' : 'no', job: name }) && label === 'Send to IBM') {
        notify('info', 'QBuddy: sending the job to IBM…', { autoClose: 3000 });
      }
    }
  } finally {
    session.asking.delete(name);
  }
}

async function runOn(session: Session, digest: string): Promise<void> {
  if (!session.model.hardware) {
    notify('warning', session.model.hardwareOff ? `QBuddy: jobs are off until this is done: ${session.model.hardwareOff}.`
      : 'QBuddy: jobs are offered with QBuddy\'s Hardware setting on.', { autoClose: 6000 });
    return;
  }
  if (await say(session, { command: 'run', program: digest })) notify('info', 'QBuddy: asking for an offer…', { autoClose: 3000 });
}

// ------------------------------------------------------------------ notices

// JupyterLab cuts a notice's text past 140 characters: QBuddy's are written to fit, and one that does not has a button
// that shows all of it.
const MOST_SHOWN = 140;

function notify(type: 'info' | 'warning' | 'success' | 'error', message: string, options: any = {}): void {
  if (message.length > MOST_SHOWN) {
    const all = { label: 'Read all', callback: () => showDialog({ title: 'QBuddy', body: textBody(message, ''),
      buttons: [Dialog.okButton()] }) };
    options = Object.assign({}, options, { actions: [...(options.actions || []), all] });
  }
  Notification[type](message, options);
}

// What a job measured, said to fit in a notice: the result as the panel says it, and the QPU time it used.
function measuredShort(job: any): string {
  const used = typeof job.usage_s === 'number' ? ` Used ${Math.round(job.usage_s * 10) / 10} s of QPU time.` : '';
  // A reason that ends its own sentence is not given a second full stop.
  const said = (present.resultLine(job) || 'measured').replace(/[.\s]+$/, '');
  return `QBuddy: ${job.entry || 'the job'} on ${job.device || 'IBM'}: ${said}.${used}`;
}

// The goal's device is offline, or not one the instance offers: said once for the device, with the least busy one
// online, which the goal's form then opens with, for the developer to save.
const toldUnavailable = new Map<string, string>();   // project -> the device it was said of

function tellUnavailable(session: Session): void {
  const device = session.model.goal && session.model.goal.device;
  const why = goalform.unavailable(session.model.live(), device);
  if (!why || toldUnavailable.get(session.project) === device) return;
  toldUnavailable.set(session.project, device);
  const least = session.model.leastBusy && session.model.leastBusy !== device ? session.model.leastBusy : null;
  notify('warning', `QBuddy: ${device}, the goal's device, ${why === 'offline' ? 'is offline now' : 'is not one your ' +
    'IBM instance offers'}.${least ? ` ${least} is the least busy online.` : ''}`, { autoClose: false,
    actions: [{ label: least ? `Use ${least}…` : 'Change the goal…',
      callback: () => { editGoal(session, least ? { device: least } : null); } }] });
}

function tell(session: Session, event: any): void {
  if (!event || typeof event !== 'object') return;
  if (event.event === 'job' && typeof event.job === 'string') {
    tellJob(session, event);
  } else if ((event.event === 'command' || event.event === 'answer') && event.taken === false) {
    notify('warning', `QBuddy: ${String(event.why || 'that was not taken')}`, { autoClose: 8000 });
  } else if (event.event === 'command' && event.held === true) {
    // A job asked for while its offer waits for IBM's figures of now, or its prediction under them: it comes.
    notify('info', `QBuddy: ${String(event.why || 'the job is offered as soon as it can be')}`, { autoClose: 8000 });
  } else if (event.event === 'proposal' && typeof event.card === 'string' && typeof event.undo === 'boolean') {
    tellEdit(session, event);
  } else if (event.event === 'card_limit') {
    const limit = typeof event.limit_usd === 'number' ? ` of $${event.limit_usd.toFixed(2)}` : '';
    const spend = session.model.spend();
    const provider = (spend && typeof spend.provider === 'string' && spend.provider.trim()) || 'your model provider';
    notify('info', `QBuddy: today's cards reached your daily limit${limit}. Billed by ${provider} to your own key; ` +
      'QBuddy charges nothing.', { autoClose: false, actions: [{ label: 'Set the limit', callback: () => setDailyLimit() }] });
  }
}

function tellEdit(session: Session, event: any): void {
  const file = String(event.file || 'the file');
  if (!event.undo && event.standing === 'applied') {
    showWritten(session, event.file);
    notify('success', `QBuddy wrote the edit to ${file}.`, {
      autoClose: 15000, actions: [{ label: 'Undo', callback: () => undo(session, event.card, event.file) }]
    });
  } else if (event.undo && event.standing === 'undone') {
    showWritten(session, event.file);
    notify('info', `QBuddy put ${file} back as it was before the edit.`, { autoClose: 8000 });
  } else if (event.why) {
    const what = event.undo ? `undo the edit to ${file}` : `write the edit to ${file}`;
    notify('warning', `QBuddy did not ${what}: ${String(event.why)}`, { autoClose: false });
  }
}

function tellJob(session: Session, event: any): void {
  const job = session.model.jobList().find((j: any) => j.job === event.job) || event;
  if (event.standing === 'offered') {
    askToSend(session, event.job);
  } else if (event.measured !== undefined && !session.told.has(`measured ${event.job}`)) {
    session.told.add(`measured ${event.job}`);
    notify('info', measuredShort(job), {
      autoClose: false, actions: [{ label: 'Show the jobs', callback: () => showPanel(null, 'jobs') }]
    });
  } else if ((ENDED_WITHOUT.has(event.standing) || event.standing === 'unsettled') &&
             !session.told.has(`${event.standing} ${event.job}`)) {
    session.told.add(`${event.standing} ${event.job}`);
    notify('warning', `QBuddy: ${job.entry || 'a job'} on ${job.device || 'IBM'}: ${present.jobState(job)}`,
      { autoClose: false });
  }
  if (event.measured !== undefined || event.compared_sent !== undefined || event.standing === 'completed') {
    loadHistory(session);
  }
}

// ------------------------------------------------------------------ the goal

// The goal form open now: the project's session, the form, and what it was last told of the devices.
let goalOpen: { session: Session; form: any; live: string } | null = null;

// The goal form, in a dialog: qbuddy.toml as `qbuddy goal` reads it, through the Jupyter server; saved by
// `qbuddy goal --set`, which writes only the lines that change, if the file is as the form read it. With hardware
// on, the watch lists the devices again as it opens, so that their queues are of now, and ranks them for the goal's
// programs (decision 0026).
async function editGoal(session: Session, preset: { device: string } | null = null): Promise<void> {
  if (goalOpen) return;
  const read = await call('GET', `goal?project=${encodeURIComponent(session.project)}`);
  if (read.status !== 200) {
    notify('warning', `QBuddy could not read the goal: ${read.said.why || `the server answered ${read.status}`}`);
    return;
  }
  const described = read.said;
  if (session.model.hardware) {
    say(session, { command: 'devices' });
    say(session, { command: 'rank' });
  }
  const body = new Widget();
  body.addClass('qbuddy-goal-form');
  body.node.innerHTML = goalform.formHtml(described, session.model.live(), 'goal', false, preset) +
    '<p class="qb-hint">Saved in qbuddy.toml. Your comments are kept.</p>';
  const fix = (described.problems || []).length > 0;
  const open = Dialog.createButton({ label: 'Open qbuddy.toml', displayType: 'default', accept: false });
  const dialog = new Dialog({
    title: `QBuddy's goal for ${session.project || 'this folder'}/`, body,
    buttons: [open, Dialog.cancelButton(), Dialog.okButton({ label: fix ? 'Save and fix' : 'Save' })]
  });
  let latest: any = null;
  const allow = () => {
    const accept = dialog.node.querySelector('.jp-mod-accept') as HTMLButtonElement | null;
    if (accept) accept.disabled = !(latest && latest.ok);
  };
  const post = (message: any) => {
    if (message && message.do === 'rankDevices' && session.model.hardware) say(session, { command: 'rank' });
  };
  const form = goalform.wire(body.node, { described, live: session.model.live(), mode: 'goal', post,
    onChange: (state: any) => { latest = state; allow(); } });
  goalOpen = { session, form, live: JSON.stringify(session.model.live()) };
  let chosen: any;
  try {
    const closed = dialog.launch();
    allow();
    chosen = await closed;
  } finally {
    goalOpen = null;
  }
  const file = session.project ? `${session.project}/qbuddy.toml` : 'qbuddy.toml';
  if (chosen.button.label === 'Open qbuddy.toml') {
    documents.openOrReveal(file);
    return;
  }
  if (!chosen.button.accept || !latest || !latest.ok) return;
  const open_ = await unsaved(session, 'qbuddy.toml');
  if (open_) {
    await showDialog({ title: 'Save first', body: `${open_} has changes that are not saved. Save or revert them, then ` +
      'save the goal again.', buttons: [Dialog.okButton()] });
    return;
  }
  const wrote = await call('POST', 'goal', { project: session.project, changes: latest.changes,
    digest: described.digest || 'none' });
  if (wrote.status === 200) {
    const n = wrote.said.goal ? wrote.said.goal.run.length : 0;
    notify('success', `QBuddy: saved qbuddy.toml; reading ${n} program file${n === 1 ? '' : 's'} again under the new goal.`,
      { autoClose: 5000 });
  } else {
    notify('warning', `QBuddy did not save the goal: ${wrote.said.why || `the server answered ${wrote.status}`}`);
  }
}

// The goal of each project, above its findings: what it is, with a button to change it; or why it is not taken.
function goalHtml(session: Session): string {
  const model = session.model;
  const project = present.escapeHtml(session.project);
  const button = (label: string) => `<button type="button" data-do="goal" data-project="${project}">${label}</button>`;
  if (model.goalProblems.length) {
    return `<div class="qb-banner"><strong>The goal has a problem.</strong> Nothing is read until it is fixed.` +
      `<ul>${model.goalProblems.map((p: string) => `<li>${present.escapeHtml(p)}</li>`).join('')}</ul>` +
      `${button('Fix the goal')}</div>`;
  }
  const goal = model.goal;
  if (!goal) return '';
  const said = [goal.device, typeof goal.accuracy === 'number' ? `within ${goal.accuracy}` : null, goal.want]
    .filter(Boolean).join(' · ');
  return `<div class="qbuddy-goal"><span>${present.escapeHtml(said)}</span>${button('Edit goal')}</div>`;
}

// ------------------------------------------------------------------ the panel

function statusHtml(): string {
  if (!sessions.size) {
    return '<p class="quiet">QBuddy watches a project when a notebook or file of it is open: a folder with ' +
      'qbuddy.toml, at or above it.</p>';
  }
  const rows: string[] = [];
  for (const session of sessions.values()) {
    const model = session.model;
    const name = present.escapeHtml(session.project || 'the folder JupyterLab serves');
    let state = 'is starting its sandbox';
    if (model.state === 'watching') state = 'is watching';
    if (model.state === 'stopped') state = `has stopped${model.why ? ': ' + model.why : ''}`;
    if (model.state === 'failed') state = `stopped: ${model.why || 'the watch failed'}`;
    let flying = '';
    const jobs = model.jobList().filter((j: any) => IN_FLIGHT.has(j.standing));
    if (jobs.length) flying = ` · ${jobs.length} job${jobs.length === 1 ? '' : 's'} at IBM`;
    rows.push(`<li class="${model.state === 'failed' ? 'error' : ''}"><span class="name">${name}</span> ` +
      `${present.escapeHtml(state)}${present.escapeHtml(flying)}${goalHtml(session)}</li>`);
  }
  return `<ul class="watches">${rows.join('')}</ul>`;
}

// What can be done at a program, or what its job is, as VS Code's lenses above it say: Run on DEVICE…, the offer to
// answer, the job at IBM, and its last result. Their titles begin with VS Code's icons, which JupyterLab does not draw.
interface Lens { title: string; act: string; project: string; digest: string; job: string | null }

function hardwareOn(session: Session): boolean {
  return Boolean(session.model.hardware) && ['starting', 'watching'].includes(session.model.state);
}

function lensesAt(session: Session, program: any): Lens[] {
  const job = session.model.jobAt(program);
  const hardware = hardwareOn(session);
  const off = ['starting', 'watching'].includes(session.model.state) ? session.model.hardwareOff : null;
  return present.lenses(job, program.device, hardware, session.model.gettingFigures(program.device), off).map((lens: any) => ({
    title: lens.title.replace(/^\$\([^)]*\)\s*/, ''), act: lens.act, project: session.project,
    digest: program.digest, job: job ? job.job : null
  }));
}

function lensDone(lens: Lens): void {
  const session = sessions.get(lens.project);
  if (!session) return;
  if (lens.act === 'run') runOn(session, lens.digest);
  else if (lens.act === 'answer' && lens.job) askToSend(session, lens.job);
  else showPanel(null, 'jobs');
}

// The programs QBuddy reads now, each with its lenses: Run on IBM, its offer, or its job.
function programsHtml(): string {
  const rows: string[] = [];
  for (const session of sessions.values()) {
    if (!hardwareOn(session)) continue;
    for (const program of session.model.currentPrograms()) {
      const buttons = lensesAt(session, program).map((lens) => {
        const data = lens.act === 'answer' ? `data-do="send" data-job="${present.escapeHtml(lens.job)}"`
          : lens.act === 'run' ? `data-do="run" data-project="${present.escapeHtml(session.project)}" ` +
            `data-digest="${present.escapeHtml(program.digest)}"` : 'data-do="jobs"';
        const quiet = lens.act === 'show' ? ' class="secondary"' : '';   // what is, not what to do
        return `<button ${data}${quiet}>${present.escapeHtml(lens.title)}</button>`;
      }).join('');
      rows.push(`<li><span class="name">${present.escapeHtml(program.entry || program.digest.slice(0, 12))}</span>` +
        `<span class="place">${present.escapeHtml(present.placeName(program.where))}</span>` +
        `<div class="actions">${buttons}</div></li>`);
    }
  }
  return rows.length ? `<h2>Programs</h2><ul class="programs">${rows.join('')}</ul>` : '';
}

function spendOf(): any {
  let spend: any = null;
  for (const session of sessions.values()) {
    const s = session.model.spend();
    if (s) {
      spend = spend ? { spent: Math.max(spend.spent, s.spent), limit: s.limit || spend.limit,
        provider: s.provider || spend.provider, off: s.off || spend.off } : s;
    }
  }
  return spend;
}

function jobsShown(): any {
  const list: any[] = [];
  let accuracy = null;
  let hardware = false;
  let off: any = null;
  for (const session of sessions.values()) {
    list.push(...session.model.jobList());
    accuracy = accuracy || session.model.accuracy;
    hardware = hardware || Boolean(session.model.hardware);
    off = off || session.model.hardwareOff;
  }
  list.sort((a, b) => (b.offered_at || Infinity) - (a.offered_at || Infinity));
  return { list, accuracy, hardware, off };
}

function allItems(): any[] {
  const items: any[] = [];
  for (const session of sessions.values()) items.push(...session.model.items());
  return items;
}

function sessionOf(kind: 'card' | 'job', name: string): Session | null {
  for (const session of sessions.values()) {
    if (kind === 'card' && session.model.cards.has(name)) return session;
    if (kind === 'job' && session.model.jobList().some((j: any) => j.job === name)) return session;
  }
  return null;
}

class QBuddyPanel extends Widget {
  chosen: string | null = null;
  focus: string | null = null;

  constructor() {
    super();
    this.id = PANEL;
    this.title.icon = beaker;
    this.title.caption = 'QBuddy';
    this.addClass('qbuddy-panel');
    this.node.addEventListener('click', event => this.clicked(event));
  }

  render(): void {
    const items = allItems();
    const written = items.filter(i => present.stage(i) === 'written').length;
    this.title.caption = `QBuddy: ${written} card${written === 1 ? '' : 's'}, ${items.length} finding` +
      `${items.length === 1 ? ' that matters' : 's that matter'}`;
    // Every word in it is escaped (present.panelBody, and the two parts above); its buttons say what they do in
    // data-do, and are read by clicked() below. No script of the model's text can run here.
    this.node.innerHTML = `<header><h1>QBuddy</h1>${statusHtml()}</header>${startHtml()}${programsHtml()}` +
      present.panelBody(items, this.chosen, spendOf(), jobsShown());
    if (this.focus === 'jobs') {
      const jobs = this.node.querySelector('#jobs');
      if (jobs) jobs.scrollIntoView();
    }
    this.focus = null;
  }

  clicked(event: MouseEvent): void {
    const target = (event.target as HTMLElement).closest('[data-do]') as HTMLElement | null;
    if (!target) return;
    const data = target.dataset;
    if (data.do === 'choose' && data.item) {
      this.chosen = data.item;
      this.render();
    } else if ((data.do === 'apply' || data.do === 'dismiss') && data.card) {
      const session = sessionOf('card', data.card);
      if (!session) return;
      const item = session.model.items().find((i: any) => i.card && i.card.card === data.card);
      if (data.do === 'apply' && item) apply(session, item);
      else if (data.do === 'dismiss') say(session, { answer: 'dismiss', card: data.card });
    } else if ((data.do === 'send' || data.do === 'decline') && data.job) {
      const session = sessionOf('job', data.job);
      if (!session) return;
      if (data.do === 'send') askToSend(session, data.job);
      else say(session, { answer: 'no', job: data.job });
    } else if (data.do === 'run' && data.digest) {
      const session = sessions.get(data.project || '');
      if (session) runOn(session, data.digest);
    } else if (data.do === 'jobs') {
      this.focus = 'jobs';
      this.render();
    } else if (data.do === 'reveal' && data.item) {
      reveal(data.item);
    } else if (data.do === 'goal' && data.project !== undefined) {
      const session = sessions.get(data.project);
      if (session) editGoal(session);
    } else if (data.do === 'install') {
      installMachine();
    } else if (data.do === 'check') {
      checkMachine(false);
    } else if (data.do === 'build') {
      buildImage();
    } else if (data.do === 'tour') {
      openTour();
    } else if (data.do === 'setup-cards' || data.do === 'setup-jobs') {
      setUpInTerminal(data.do === 'setup-cards' ? 'cards' : 'jobs');
    } else if (data.do === 'hide-start') {
      startAsked = false;
      this.render();
    }
  }
}

function showPanel(item: string | null, part: string | null = null): void {
  if (item) panel.chosen = item;
  panel.focus = part;
  app.shell.activateById(PANEL);
  panel.render();
}

async function reveal(id: string): Promise<void> {
  for (const placed of placeAll().values()) {
    const found = placed.find(p => p.item.id === id);
    if (!found) continue;
    const widget: any = documents.openOrReveal(found.path);
    if (!widget) return;
    await widget.context.ready;
    const where = found.item.where;
    if (where.cell !== null && widget instanceof NotebookPanel) {
      widget.content.activeCellIndex = where.cell;
      const cell = widget.content.activeCell;
      if (cell) {
        await widget.content.scrollToItem(where.cell);
        cell.editor?.setCursorPosition({ line: Math.max(where.line - 1, 0), column: 0 });
        cell.editor?.focus();
      }
    } else if (widget.content && widget.content.editor) {
      widget.content.editor.setCursorPosition({ line: Math.max(where.line - 1, 0), column: 0 });
      widget.content.editor.focus();
    }
    return;
  }
}

// ------------------------------------------------------------------ commands

async function undoEdit(): Promise<void> {
  const offered: { label: string; session: Session; card: string; file: string }[] = [];
  for (const session of sessions.values()) {
    for (const written of session.model.writtenEdits()) {
      offered.push({ label: `${written.file}${written.headline ? ' · ' + written.headline : ''}`, session,
        card: written.card, file: written.file });
    }
  }
  if (!offered.length) {
    notify('info', 'QBuddy has written no edit here that is still as it wrote it.', { autoClose: 6000 });
    return;
  }
  const chosen = await InputDialog.getItem({ title: 'Which edit should QBuddy undo? The file is put back as it ' +
    'was before it.', items: offered.map(o => o.label) });
  const picked = chosen.button.accept ? offered.find(o => o.label === chosen.value) : undefined;
  if (picked) undo(picked.session, picked.card, picked.file);
}

async function setDailyLimit(): Promise<void> {
  const spend = spendOf();
  const chosen = await InputDialog.getText({
    title: 'The most that cards may cost each day, in US dollars (0 turns cards off)',
    label: present.whoIsPaid(spend && spend.provider), placeholder: '1.00'
  });
  if (!chosen.button.accept || chosen.value === null) return;
  const dollars = chosen.value.trim();
  if (!/^\d{1,3}(\.\d{1,2})?$/.test(dollars) || Number(dollars) > 100) {
    notify('warning', 'QBuddy: a number of dollars from 0 to 100, such as 1.00.', { autoClose: 6000 });
    return;
  }
  const answer = await call('POST', 'limit', { dollars });
  if (answer.status !== 200) {
    notify('error', `QBuddy: the limit was not set: ${answer.said.why || answer.status}`, { autoClose: false });
    return;
  }
  const said = answer.said;
  const words = !said.daily_usd ? 'Cards are no longer asked for by themselves: nothing more is spent on them.'
    : `Cards may now cost up to $${Number(said.daily_usd).toFixed(2)} a day; ` +
      `$${Number(said.spent_today_usd || 0).toFixed(2)} is spent today. ${present.whoIsPaid(said.provider)}`;
  notify('info', `QBuddy: ${words} QBuddy starts again to use it.`, { autoClose: 10000 });
}

// ------------------------------------------------------------------ getting started

let machine: any = null;           // what `qbuddy doctor --json` said last of the machine the server runs on
let startAsked = false;            // Get started asked for: shown even when QBuddy is ready
let setupOffered = false;          // the notice that QBuddy is not set up: once a page
let setupNotice: string | null = null;
let installChecks = 0;             // the checks left while a command typed into a terminal may be installing
let followingBuild = false;
let hardwareSetting: any = null;   // JupyterLab's settings of QBuddy's, to turn jobs on from a notice

function ready(): any {
  return install.readiness(machine);
}

async function checkMachine(offer: boolean): Promise<any> {
  try {
    const answer = await call('GET', 'doctor');
    if (answer.status === 200) machine = answer.said;
  } catch (error) {
    return machine;
  }
  panel.render();
  if (machine && machine.build && machine.build.state === 'building') followBuild();
  if (offer && machine && !ready().readings) offerSetup();
  else if (offer && machine && !machine.tour) app.restored.then(() => setTimeout(offerTour, TOUR_OFFER_AFTER_MS));
  return machine;
}

// A machine set up, with no tour yet and no project of QBuddy's open: the tour is offered, once, as VS Code's
// walkthrough offers it to someone who has just installed QBuddy.
function offerTour(): void {
  if (sessions.size || (machine && machine.tour)) return;
  try {
    if (window.localStorage.getItem(TOUR_OFFERED)) return;
    window.localStorage.setItem(TOUR_OFFERED, 'yes');
  } catch (error) {
    return;
  }
  notify('info', 'QBuddy is ready to read your Qiskit code. See it at work on its tour: six short lessons.',
    { autoClose: false, actions: [{ label: 'Open the tour', callback: () => { openTour(); } }] });
}

function offerSetup(): void {
  if (setupOffered) return;
  setupOffered = true;
  setupNotice = Notification.info('QBuddy is not set up on this machine yet.', { autoClose: false,
    actions: [{ label: 'Get started', callback: () => getStarted() }] });
}

function getStarted(): void {
  if (setupNotice !== null) Notification.dismiss(setupNotice);
  setupNotice = null;
  startAsked = true;
  showPanel(null);
  checkMachine(false);
}

// Get started, in the panel: shown while QBuddy cannot read programs here, and when asked for.
function startHtml(): string {
  if (!machine || (!startAsked && ready().readings)) return '';
  const e = present.escapeHtml;
  const now = ready();
  const build = machine.build || { state: 'idle', lines: [] };
  const last = (build.lines || []).slice(-1)[0] || '';
  const command = install.machineCommand(machine);
  const step = (done: boolean, title: string, words: string, more: string) =>
    `<li class="${done ? 'done' : ''}"><h3><span class="tick">${done ? '✓' : ''}</span>${e(title)}</h3>` +
    `<p>${e(words)}</p>${more}</li>`;
  const button = (act: string, label: string, enabled = true, secondary = false) =>
    `<button type="button" data-do="${act}"${secondary ? ' class="secondary"' : ''}${enabled ? '' : ' disabled'}>` +
    `${e(label)}</button>`;
  const why = machine.why ? `<p class="error">QBuddy could not check this machine: ${e(machine.why)}</p>` : '';
  // With nothing checked, why is said above the steps.
  const again = `<div class="actions">${button('check', 'Check again', true, true)}</div>`;
  // The command is long for the sidebar: it is folded, and shown whole in the terminal it is typed into.
  const toInstall = now.machine ? '' : command.text
    ? `<div class="actions">${button('install', 'Install them')}${button('check', 'Check again', true, true)}</div>` +
      `<details><summary>The command it types</summary><pre>${e(command.text)}</pre></details>`
    : (machine.checks || []).length ? `<p class="quiet">${e(command.why)}</p>${again}` : again;
  const building = build.state === 'building' ? `<p class="quiet">Building: ${e(last || 'starting')}</p>`
    : build.state === 'failed' ? `<p class="error">The build failed: ${e(last)}</p>` : '';
  const toBuild = now.image ? '' : `${building}<div class="actions">` +
    `${button('build', build.state === 'building' ? 'Building…' : 'Build it', now.machine && build.state !== 'building')}</div>`;
  const toTour = `<div class="actions">${button('tour', 'Open the tour', true, !now.image)}</div>`;
  const later = now.readings ? `<h3>Cards and IBM's hardware, when you want them</h3><p class="quiet">Cards are ` +
    `written by a model on your own key, Anthropic's or OpenAI's. Jobs run on your own IBM Quantum plan; the free ` +
    `Open Plan is enough. QBuddy asks for each thing it needs in a terminal, one at a time, and a key is not shown ` +
    `as you type it. <a href="${GETTING_STARTED}" target="_blank" rel="noopener">Getting started</a> says what each ` +
    `costs.</p><div class="actions">${button('setup-cards', now.cards ? 'Cards: ready' : 'Set up cards', true, now.cards)}` +
    `${button('setup-jobs', now.jobs ? 'IBM\'s hardware: ready' : 'Set up IBM\'s hardware', true, now.jobs)}</div>` : '';
  const checked = (machine.checks || []).length
    ? `<details><summary>What QBuddy checked</summary><pre>${e(install.lines(machine).join('\n').trim())}</pre></details>` : '';
  const hide = startAsked && now.readings ? `<div class="actions">${button('hide-start', 'Hide', true, true)}</div>` : '';
  return `<section class="qbuddy-start"><h2>Get started with QBuddy</h2><p class="quiet">From nothing to QBuddy's ` +
    `first readings in about ten minutes: no account, no key and no cost.</p>${why}<ol>` +
    step(now.machine, 'Install Podman and OpenShell', 'QBuddy runs your code in a sandbox with no way out: ' +
      'OpenShell\'s, on Podman. One command installs both, and asks for your password once.', toInstall) +
    step(now.image, 'Build QBuddy\'s sandbox', 'Podman builds it once, in a few minutes, from packages pinned by ' +
      'their hashes.', toBuild) +
    step(Boolean(machine.tour), 'Take the tour', 'Six short lessons, five with a beginner\'s slip. QBuddy marks each ' +
      'where it was made: hover over it.', toTour) +
    `</ol>${later}${checked}${hide}</section>`;
}

// Types the command that installs what the machine lacks into a terminal of JupyterLab's, and runs nothing: the
// developer reads it, presses Enter and gives their password.
async function installMachine(): Promise<void> {
  const said = await checkMachine(false);
  const command = install.machineCommand(said);
  if (!command.text) {
    notify('info', `QBuddy: ${command.why}`, { autoClose: 10000 });
    return;
  }
  let widget: any = null;
  try {
    widget = await app.commands.execute('terminal:create-new');
  } catch (error) {
    widget = null;
  }
  const terminal = widget && widget.content && widget.content.session;
  if (!terminal) {
    await showDialog({ title: 'Install Podman and OpenShell', body: textBody('This JupyterLab has no terminals. ' +
      'Run this in a terminal of your own, then Check again in QBuddy\'s panel:', command.text),
    buttons: [Dialog.okButton()] });
    return;
  }
  typeInto(widget, command.text, 'QBuddy: install');
  notify('info', 'QBuddy typed the command that installs what this machine lacks into a terminal. Read it, press ' +
    'Enter there, and give your password when sudo asks.', { autoClose: false,
    actions: [{ label: 'Check again', callback: () => checkMachine(false) }] });
  const waiting = installChecks === 0;
  installChecks = INSTALL_CHECKS;
  if (waiting) waitForInstall();
}

// One of QBuddy's set-up commands, run in a terminal of JupyterLab's, where QBuddy asks its questions one at a time:
// who writes the cards, the daily limit, the key (typed there, not shown, and never seen by the page); or IBM's key,
// the instance's CRN and the ceiling of QPU time. The machine is checked again while they are answered, and what has
// become ready is said.
let setUpChecks = 0;               // the checks left while a set-up command's questions may be being answered

async function setUpInTerminal(what: 'cards' | 'jobs'): Promise<void> {
  const said = await checkMachine(false);
  const was = ready();
  const kept = ((said && said.checks) || []).some((c: any) => c.name === 'ibm-key' && c.ok);
  const words = what === 'cards' ? 'key model' : kept ? 'hardware' : 'key ibm';
  const title = what === 'cards' ? 'Set up cards' : 'Set up IBM\'s hardware';
  // How a terminal of the server's runs the QBuddy the server runs, as a shell takes it: the server says.
  const qbuddy = said && typeof said.qbuddy === 'string' && said.qbuddy ? said.qbuddy : null;
  const text = `${qbuddy || 'qbuddy'} ${words}`;
  let widget: any = null;
  try {
    widget = qbuddy ? await app.commands.execute('terminal:create-new') : null;
  } catch (error) {
    widget = null;
  }
  if (!widget || !widget.content || !widget.content.session) {
    await showDialog({ title, body: textBody('Run this in a terminal on the machine JupyterLab\'s server runs on. ' +
      'QBuddy asks for each thing it needs there:', text), buttons: [Dialog.okButton()] });
    return;
  }
  typeInto(widget, `${text}\r`, 'QBuddy: set up');
  notify('info', what === 'cards' ? 'QBuddy asks who writes the cards, for a daily limit and for the key, in the ' +
    'terminal it opened.' : 'QBuddy asks for IBM\'s key, your instance\'s CRN and a ceiling of QPU time, in the ' +
    'terminal it opened.', { autoClose: 10000 });
  const waiting = setUpChecks === 0;
  setUpChecks = SETUP_CHECKS;
  if (waiting) waitForSetUp(was, inUse());
}

// What a watch takes, as it starts, of what is set up: [of cards, of jobs], each null until its part is ready
// (install.js). A watch is started again when the part it uses has changed: ready now, a new limit, another key.
function inUse(): [string, string] {
  const [cards, jobs] = JSON.parse(install.inUse(machine));
  return [JSON.stringify(cards), JSON.stringify(jobs)];
}

async function waitForSetUp(was: any, used: [string, string]): Promise<void> {
  while (setUpChecks > 0) {
    await sleep(SETUP_CHECK_MS);
    setUpChecks -= 1;
    await checkMachine(false);
    const now = ready();
    const use = inUse();
    if (use[0] !== used[0] || (settings.hardware && use[1] !== used[1])) restartAll();
    if (now.cards && !was.cards) {
      const limit = install.dailyLimit(machine);
      if (limit === null) {
        notify('success', 'QBuddy: cards are set up, and none is asked for by itself: no daily limit is set.',
          { autoClose: false, actions: [{ label: 'Set the limit', callback: () => setDailyLimit() }] });
      } else {
        const most = typeof limit === 'number' ? '$' + limit.toFixed(2) + ' a day' : 'your daily limit';
        notify('success', 'QBuddy: cards are set up. QBuddy starts again to use them, up to ' + most + '.',
          { autoClose: 10000 });
      }
    }
    if (now.jobs && !was.jobs) {
      notify('success', 'QBuddy: IBM\'s hardware is set up. ' + (settings.hardware ? 'Jobs are on: each is sent only ' +
        'after your yes.' : 'Jobs stay off until you turn them on.'), { autoClose: false,
        actions: settings.hardware || !hardwareSetting ? [] : [{ label: 'Turn on jobs',
          callback: () => { hardwareSetting.set('hardware', true); } }] });
    }
    was = now;
    used = use;
    if (now.cards && now.jobs) setUpChecks = 0;
  }
}

// TEXT, typed into the terminal of WIDGET once its shell has said its prompt: with no Enter after it, unless TEXT ends
// in one. The tab is named LABEL then, and stays so: JupyterLab names it when the terminal connects.
function typeInto(widget: any, text: string, label: string): void {
  const terminal = widget.content.session;
  let typed = false;
  let quiet: number | null = null;
  const type = () => {
    if (typed) return;
    typed = true;
    terminal.messageReceived.disconnect(heard);
    terminal.send({ type: 'stdin', content: [text] });
    // The tab keeps LABEL: a shell that names its window at each prompt, as bash does on Ubuntu, would name the
    // tab after itself as soon as the command ends.
    const title = widget.content.title;
    title.label = label;
    title.changed.connect(() => { if (title.label !== label) title.label = label; });
  };
  const heard = (_: any, message: any) => {
    if (message.type !== 'stdout') return;
    if (quiet !== null) window.clearTimeout(quiet);
    quiet = window.setTimeout(type, QUIET_MS);
  };
  terminal.messageReceived.connect(heard);
  window.setTimeout(type, 10000);
}

// Checks the machine again now and then while a command typed into a terminal may be installing, and says so when
// Podman and OpenShell are there.
async function waitForInstall(): Promise<void> {
  while (installChecks > 0) {
    await sleep(INSTALL_CHECK_MS);
    installChecks -= 1;
    const said = await checkMachine(false);
    if (said && install.readiness(said).machine) {
      installChecks = 0;
      if (!install.readiness(said).image) {
        notify('success', 'QBuddy: Podman and OpenShell are installed, and OpenShell\'s gateway answers. Next, ' +
          'QBuddy\'s sandbox.', { autoClose: false, actions: [{ label: 'Build it', callback: () => buildImage() }] });
      }
    }
  }
}

async function buildImage(): Promise<void> {
  let answer;
  try {
    answer = await call('POST', 'build');
  } catch (error) {
    return;
  }
  if (answer.status !== 200) return;
  if (machine) machine.build = answer.said;
  followBuild();
}

// The sandbox's build, as the server says it goes: in the panel and in a notice, then what it came to.
async function followBuild(): Promise<void> {
  if (followingBuild) return;
  followingBuild = true;
  const title = 'QBuddy: building its sandbox, once. Podman takes a few minutes.';
  const id = Notification.emit(title, 'in-progress', { autoClose: false });
  let said = (machine && machine.build) || { state: 'building', lines: [] };
  try {
    while (said.state === 'building') {
      await sleep(BUILD_POLL_MS);
      try {
        said = (await call('GET', 'build')).said;
      } catch (error) {
        await sleep(RETRY_MS);
        continue;
      }
      if (machine) machine.build = said;
      const last = (said.lines || []).slice(-1)[0] || '';
      Notification.update({ id, message: last ? `${title} ${last}`.slice(0, MOST_SHOWN) : title, type: 'in-progress' });
      panel.render();
    }
  } finally {
    followingBuild = false;
  }
  await checkMachine(false);
  if (said.state === 'built') {
    Notification.update({ id, type: 'success', message: 'QBuddy\'s sandbox is built: QBuddy can read your programs.',
      autoClose: false, actions: [{ label: 'Open the tour', callback: () => openTour() }] });
    restartAll();
  } else {
    const lines = (said.lines || []).join('\n');
    Notification.update({ id, type: 'error', message: 'QBuddy: the sandbox was not built.', autoClose: false,
      actions: [{ label: 'Read what it said', callback: () => showDialog({ title: 'QBuddy\'s sandbox was not built',
        body: textBody('The build said, last:', lines), buttons: [Dialog.okButton()] }) }] });
  }
}

// QBuddy's tour, copied into the folder JupyterLab serves unless it is there, and its first lesson opened.
async function openTour(): Promise<void> {
  let answer;
  try {
    answer = await call('POST', 'tour');
  } catch (error) {
    return;
  }
  if (answer.status !== 200) {
    notify('error', `QBuddy: ${answer.said.why || 'the tour could not be opened'}`, { autoClose: false });
    return;
  }
  if (machine) machine.tour = true;
  // With the tour open, Get started steps aside for the project's findings; QBuddy: Get started shows it again.
  startAsked = false;
  try {
    window.localStorage.setItem(TOUR_OFFERED, 'yes');
  } catch (error) {
    // Offered at most once a page all the same.
  }
  panel.render();
  const path = String(answer.said.path);
  try {
    await app.commands.execute('filebrowser:go-to-path', { path: path.split('/')[0] + '/', dontShowBrowser: true });
  } catch (error) {
    // No file browser: the lesson opens all the same.
  }
  if (path.endsWith('.ipynb')) documents.openOrReveal(path);
  showPanel(null);   // beside the lesson: what QBuddy finds in every lesson
  const readme = `${path.split('/')[0]}/README.md`;
  notify('info', 'QBuddy\'s tour: in a few seconds, the lesson\'s slip is marked where it was made. Hover over it.',
    { autoClose: 20000, actions: [{ label: 'Open README.md', callback: () => { documents.openOrReveal(readme, 'Markdown Preview'); } }] });
}

async function stopAll(): Promise<void> {
  try {
    await call('POST', 'stop', {});
  } catch (error) {
    // The server has gone, and the watches with it.
  }
}

async function restartAll(): Promise<void> {
  await stopAll();
  sessions.clear();
  reopen(null, true);
}

const plugin: JupyterFrontEndPlugin<void> = {
  id: PLUGIN,
  description: 'QBuddy: its findings marked in the cells, and its cards, edits and jobs in a side panel.',
  autoStart: true,
  requires: [INotebookTracker, IDocumentManager, ISettingRegistry, ILabShell],
  optional: [IEditorTracker, ICommandPalette],
  activate: async (frontEnd: JupyterFrontEnd, notebookTracker: INotebookTracker, documentManager: IDocumentManager,
    registry: ISettingRegistry, shell: ILabShell, editorTracker: IEditorTracker | null,
    palette: ICommandPalette | null) => {
    app = frontEnd;
    notebooks = notebookTracker;
    editors = editorTracker;
    documents = documentManager;
    panel = new QBuddyPanel();
    shell.add(panel, 'right', { rank: 900 });

    const commands: [string, string, () => unknown][] = [
      ['qbuddy:show-panel', 'QBuddy: Show the cards and jobs', () => showPanel(null)],
      ['qbuddy:show-jobs', 'QBuddy: Show the jobs and their results', () => showPanel(null, 'jobs')],
      ['qbuddy:undo-edit', 'QBuddy: Undo an edit QBuddy wrote…', () => undoEdit()],
      ['qbuddy:set-daily-limit', 'QBuddy: Set the daily limit for cards…', () => setDailyLimit()],
      ['qbuddy:edit-goal', 'QBuddy: Change the goal…', () => {
        const session = sessions.values().next().value;
        if (session) editGoal(session);
        else notify('info', 'QBuddy watches a project when a notebook or file of it is open: a folder with qbuddy.toml.',
          { autoClose: 6000 });
      }],
      ['qbuddy:get-started', 'QBuddy: Get started', () => getStarted()],
      ['qbuddy:set-up-cards', 'QBuddy: Set up cards', () => setUpInTerminal('cards')],
      ['qbuddy:set-up-jobs', 'QBuddy: Set up IBM\'s hardware', () => setUpInTerminal('jobs')],
      ['qbuddy:restart', 'QBuddy: Restart', () => restartAll()],
      ['qbuddy:stop', 'QBuddy: Stop', () => stopAll()]
    ];
    for (const [id, label, execute] of commands) {
      app.commands.addCommand(id, { label, execute });
      if (palette) palette.addItem({ command: id, category: 'QBuddy' });
    }

    try {
      const setting = await registry.load(PLUGIN);
      hardwareSetting = setting;
      const read = () => {
        settings = { hardware: setting.get('hardware').composite === true,
          telemetry: setting.get('telemetry').composite !== false };
      };
      read();
      setting.changed.connect(() => {
        read();
        reopen(null, false);   // the server starts each watch again with the new settings
      });
    } catch (error) {
      // With no settings, the defaults: hardware off, telemetry on.
    }

    const opened = (path: string) => {
      watchFor(path);
      schedule();
    };
    notebooks.widgetAdded.connect((_, widget) => {
      widget.context.ready.then(() => opened(widget.context.path));
      widget.content.model?.cells.changed.connect(() => schedule());
      widget.context.pathChanged.connect(() => opened(widget.context.path));
    });
    if (editors) {
      editors.widgetAdded.connect((_, widget) => {
        widget.context.ready.then(() => opened(widget.context.path));
        widget.context.pathChanged.connect(() => opened(widget.context.path));
      });
    }
    notebooks.forEach(widget => widget.context.ready.then(() => opened(widget.context.path)));
    // A notebook draws a cell's editor as it scrolls into view: its marks are put on then.
    window.setInterval(() => {
      if (sessions.size) schedule();
    }, 2000);
    panel.render();
    checkMachine(true);
  }
};

export default plugin;
