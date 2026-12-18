// Drives a headless Firefox through WebDriver BiDi, with Node's own WebSocket: nothing to download. Used by
// tests/test_in_firefox.py, which starts JupyterLab with QBuddy's extension and a real watch.
//
//   node test/in_firefox.mjs URL OUT.json SCREENSHOT.png [edit|job|tour|start]
//
// It opens URL (a notebook in JupyterLab), waits for QBuddy's marks in its cells, opens QBuddy's panel, hovers over a
// mark, and writes what it found to OUT.json: the marks, the panel's text, the tooltip's text and any errors the page
// logged; with no mode, it then looks at QBuddy's question of how it has gone (aReview). With `edit`, it then runs the notebook, as a developer would before saving it, waits for a card's edit to be
// checked, presses Apply the edit in QBuddy's panel, and then Undo in the notice that follows, noting the notebook's
// second cell as JupyterLab shows it after each. With `job`, it presses Run on the device in the code, above the line
// where the program is made, answers the question that follows Not now, answers it again from QBuddy's panel with Send
// to IBM, and notes what is said of the job, in the code and elsewhere, until it is measured. With `tour`, it waits
// for QBuddy's panel to list every lesson's findings, and takes a second picture with the mark's tooltip shown: the
// README's (assets/tour.png). With `start`, on a machine a stand-in says is not set up, it presses Get started in the
// notice that says so, then each step's button in QBuddy's panel, noting what the panel says after each, and takes
// its picture of Get started as it is first shown. QBUDDY_FIREFOX names Firefox, QBUDDY_FIREFOX_PROFILE a profile folder of the test's own, never the
// developer's.

import { spawn } from 'node:child_process';
import fs from 'node:fs';

const [url, out, shot] = process.argv.slice(2);
const port = Number(process.env.QBUDDY_FIREFOX_PORT || 9333);
const firefox = spawn(process.env.QBUDDY_FIREFOX || 'firefox', ['--headless', '--no-remote', '--profile',
  process.env.QBUDDY_FIREFOX_PROFILE, `--remote-debugging-port=${port}`, '--window-size=1500,950', 'about:blank'],
{ stdio: 'ignore' });
const found = { marks: [], panel: null, tooltip: null, logged: [], steps: [] };
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function connect() {
  for (let i = 0; i < 120; i++) {
    try {
      const ws = new WebSocket(`ws://127.0.0.1:${port}/session`);
      await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
      return ws;
    } catch (error) {
      await sleep(500);
    }
  }
  throw new Error('Firefox did not answer');
}

let ws;
let next = 0;
const pending = new Map();
function call(method, params = {}) {
  return new Promise((resolve, reject) => {
    const id = ++next;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
}

async function main() {
  ws = await connect();
  ws.onmessage = (message) => {
    const said = JSON.parse(message.data);
    if (said.id && pending.has(said.id)) {
      const waiting = pending.get(said.id);
      pending.delete(said.id);
      if (said.type === 'success') waiting.resolve(said.result);
      else waiting.reject(new Error(`${said.error}: ${said.message}`));
    } else if (said.method === 'log.entryAdded' && ['error', 'warn'].includes(said.params.level)) {
      found.logged.push(`${said.params.level}: ${said.params.text}`);
    }
  };
  await call('session.new', { capabilities: {} });
  await call('session.subscribe', { events: ['log.entryAdded'] });
  const context = (await call('browsingContext.getTree')).contexts[0].context;
  const evaluate = async (expression) => {
    const said = await call('script.evaluate', { expression, target: { context }, awaitPromise: true });
    if (said.type === 'exception') throw new Error(said.exceptionDetails.text);
    return said.result.value;
  };
  const waitFor = async (expression, ms, step) => {
    const deadline = Date.now() + ms;
    while (Date.now() < deadline) {
      if (await evaluate(`Boolean(${expression})`)) {
        found.steps.push(step);
        return true;
      }
      await sleep(250);
    }
    found.steps.push(`not within ${ms / 1000} s: ${step}`);
    return false;
  };

  await call('browsingContext.navigate', { context, url, wait: 'complete' });
  if (process.argv[5] === 'start') {
    await aStart(evaluate, waitFor, call, context);
    return;
  }
  await waitFor("document.querySelector('.jp-Notebook .jp-Cell .cm-content')", 60000, 'the notebook is shown');
  // A program compiled for its device, as the job's is, has no finding to mark.
  if (process.argv[5] !== 'job' &&
      await waitFor("document.querySelector('.jp-Notebook .cm-lintRange')", 90000, "QBuddy's marks are in a cell")) {
    found.marks = JSON.parse(await evaluate(`JSON.stringify([...document.querySelectorAll('.jp-Notebook .jp-Cell')]
      .map((cell, index) => [...cell.querySelectorAll('.cm-lintRange')].map((mark) => ({ cell: index,
        text: mark.textContent, kind: [...mark.classList].find((c) => c.startsWith('cm-lintRange-')) }))).flat())`));
    const box = JSON.parse(await evaluate(`JSON.stringify(document.querySelector('.jp-Notebook .cm-lintRange')
      .getBoundingClientRect())`));
    await call('input.performActions', { context, actions: [{ type: 'pointer', id: 'mouse', actions: [
      { type: 'pointerMove', x: Math.round(box.x + Math.min(box.width / 2, 20)), y: Math.round(box.y + box.height / 2) },
      { type: 'pause', duration: 800 }] }] });
    if (await waitFor("document.querySelector('.cm-tooltip-lint')", 5000, "the mark's tooltip is shown")) {
      found.tooltip = await evaluate("document.querySelector('.cm-tooltip-lint').innerText");
    }
    await call('input.performActions', { context, actions: [{ type: 'pointer', id: 'mouse', actions: [
      { type: 'pointerMove', x: 5, y: 5 }] }] });
  }
  await evaluate("window.jupyterapp.commands.execute('qbuddy:show-panel')");
  if (await waitFor("document.getElementById('qbuddy-panel') && document.getElementById('qbuddy-panel').offsetWidth > 0" +
    " && document.getElementById('qbuddy-panel').innerText.includes('is watching')", 30000, "QBuddy's panel is open")) {
    found.panel = await evaluate("document.getElementById('qbuddy-panel').innerText");
  }
  if (!process.argv[5]) {
    // A Python file of the project, opened in JupyterLab's file editor: marked as a cell is.
    await evaluate("window.jupyterapp.commands.execute('docmanager:open', { path: 'proj/refused.py' })");
    const mark = "document.querySelector('.jp-FileEditor .cm-lintRange')";
    if (await waitFor(mark, 60000, "QBuddy's marks are in a Python file")) {
      found.fileMarks = JSON.parse(await evaluate(`JSON.stringify([...document.querySelectorAll('.jp-FileEditor .cm-lintRange')]
        .map((m) => ({ text: m.textContent, kind: [...m.classList].find((c) => c.startsWith('cm-lintRange-')) })))`));
    }
  }
  if (!process.argv[5]) await aGoal(evaluate, waitFor, call, context);
  if (process.argv[5] === 'edit') await anEdit(evaluate, waitFor);
  if (process.argv[5] === 'job') await aJob(evaluate, waitFor, call, context);
  if (process.argv[5] === 'tour') await aTour(evaluate, waitFor, call, context);
  // What the watch said of commands, answers and jobs, as the server keeps it: to say why, when a step was not done.
  found.events = JSON.parse(await evaluate(`fetch('/qbuddy/events?project=proj&after=0').then((r) => r.json())
    .then((said) => JSON.stringify(said.events.filter((e) => ['command', 'answer', 'job', 'failed'].includes(e.event))
      .slice(-12)))`));
  // Whether the notebook has changes not saved, and which: QBuddy's marks change nothing in it.
  await sleep(3000);
  found.notebook = JSON.parse(await evaluate(`(async () => {
    const widget = [...window.jupyterapp.shell.widgets('main')].find((w) => w.context && w.context.path.endsWith('.ipynb'));
    const model = widget.context.model;
    const saved = await window.jupyterapp.serviceManager.contents.get(widget.context.path, { content: true });
    const now = model.toJSON();
    const sources = (nb) => nb.cells.map((c) => [c.cell_type, Array.isArray(c.source) ? c.source.join('') : c.source]);
    return JSON.stringify({ dirty: model.dirty,
      metadata_added: Object.keys(now.metadata).filter((k) => !(k in saved.content.metadata)),
      same_cells: JSON.stringify(sources(now)) === JSON.stringify(sources(saved.content)) });
  })()`));
  const image = await call('browsingContext.captureScreenshot', { context });
  fs.writeFileSync(shot, Buffer.from(image.data, 'base64'));
  if (!process.argv[5]) await aReview(evaluate, waitFor, call, context);
}

// How it has gone: the first day QBuddy marks findings in the developer's own project is counted, and nothing is asked.
// With two earlier days kept, the page opened again asks, once; "Don't ask again" answers it, and ends it.
async function aReview(evaluate, waitFor, call, context) {
  const review = found.review = {};
  const kept = "JSON.parse(localStorage.getItem('qbuddy:review') || 'null')";
  const asks = "[...document.querySelectorAll('.Toastify__toast')].find((t) => t.innerText.includes('How has it gone?'))";
  review.first = await evaluate(`JSON.stringify(${kept})`).then(JSON.parse);
  review.asked_first = await evaluate(`Boolean(${asks})`);
  await evaluate(`(() => {
    const day = (back) => {
      const d = new Date();
      d.setDate(d.getDate() - back);
      return [d.getFullYear(), String(d.getMonth() + 1).padStart(2, '0'), String(d.getDate()).padStart(2, '0')].join('-');
    };
    localStorage.setItem('qbuddy:review', JSON.stringify({ days: [day(5), day(1)] }));
    return true;
  })()`);
  await call('browsingContext.reload', { context, wait: 'complete' });
  if (!await waitFor(asks, 90000, 'QBuddy asks how it has gone')) return;
  review.notice = await evaluate(`${asks}.innerText`);
  review.buttons = JSON.parse(await evaluate(`JSON.stringify([...${asks}.querySelectorAll('button')]
    .map((b) => b.innerText.trim()).filter(Boolean))`));
  review.asked = await evaluate(`JSON.stringify(${kept})`).then(JSON.parse);
  await evaluate(`[...${asks}.querySelectorAll('button')].find((b) => b.innerText.includes("Don't ask again")).click()`);
  await waitFor(`!(${asks})`, 10000, 'the question is gone once answered');
  review.answered = await evaluate(`JSON.stringify(${kept})`).then(JSON.parse);
}

// The tour, as the README shows it: QBuddy's panel open beside the lesson, and the mark's tooltip over it.
async function aTour(evaluate, waitFor, call, context) {
  const tour = found.tour = {};
  // The panel, once it has every lesson's findings: those it says, said again until they stop changing.
  let before = '';
  for (let tries = 0; tries < 40; tries += 1) {
    const now = await evaluate("document.getElementById('qbuddy-panel').innerText");
    if (now === before && now.includes('idle gaps')) break;
    before = now;
    await sleep(500);
  }
  found.panel = await evaluate("document.getElementById('qbuddy-panel').innerText");
  const box = JSON.parse(await evaluate(`JSON.stringify(document.querySelector('.jp-Notebook .cm-lintRange')
    .getBoundingClientRect())`));
  await call('input.performActions', { context, actions: [{ type: 'pointer', id: 'mouse', actions: [
    { type: 'pointerMove', x: Math.round(box.x + Math.min(box.width / 2, 40)), y: Math.round(box.y + box.height / 2) },
    { type: 'pause', duration: 800 }] }] });
  if (await waitFor("document.querySelector('.cm-tooltip-lint')", 5000, "the lesson's tooltip is shown")) {
    tour.tooltip = await evaluate("document.querySelector('.cm-tooltip-lint').innerText");
    const image = await call('browsingContext.captureScreenshot', { context });
    fs.writeFileSync(shot.replace(/\.png$/, '-hover.png'), Buffer.from(image.data, 'base64'));
  }
  await call('input.performActions', { context, actions: [{ type: 'pointer', id: 'mouse', actions: [
    { type: 'pointerMove', x: 5, y: 5 }] }] });
}

// Get started, from the notice that QBuddy is not set up to the tour's first lesson open.
async function aStart(evaluate, waitFor, call, context) {
  const start = found.start = { notices: [] };
  const section = "document.querySelector('#qbuddy-panel .qbuddy-start')";
  const done = "JSON.stringify([...document.querySelectorAll('#qbuddy-panel .qbuddy-start ol > li')]" +
    ".map((li) => li.classList.contains('done')))";
  const notices = async () => {
    const now = JSON.parse(await evaluate("JSON.stringify([...document.querySelectorAll('.Toastify__toast')]" +
      '.map((t) => t.innerText))'));
    for (const notice of now) if (!start.notices.includes(notice)) start.notices.push(notice);
  };
  const press = (selector) => evaluate(`document.querySelector('${selector}').click()`);
  const getStarted = "[...document.querySelectorAll('.Toastify__toast button')].find((b) => b.innerText.includes('Get started'))";
  if (await waitFor(getStarted, 60000, 'a notice says QBuddy is not set up')) {
    start.notice = await evaluate(`${getStarted}.closest('.Toastify__toast').innerText`);
    await evaluate(`${getStarted}.click()`);
  }
  if (!(await waitFor(`${section} && ${section}.offsetWidth > 0`, 15000, 'Get started is shown in the panel'))) return;
  start.before = await evaluate(`${section}.innerText`);
  start.before_whole = await evaluate(`${section}.textContent`);
  start.done_before = JSON.parse(await evaluate(done));
  const image = await call('browsingContext.captureScreenshot', { context });
  fs.writeFileSync(shot, Buffer.from(image.data, 'base64'));

  await press('#qbuddy-panel [data-do="install"]');
  await waitFor("[...document.querySelectorAll('.lm-TabBar-tabLabel')].some((t) => t.innerText === 'QBuddy: install')",
    20000, 'a terminal named QBuddy: install is open');
  start.tabs = await evaluate("[...document.querySelectorAll('.lm-TabBar-tabLabel')].map((t) => t.innerText).join('\\n')");
  await notices();
  // The stand-in plays the command run once it is typed: the panel checks again by itself.
  await waitFor("document.querySelector('#qbuddy-panel .qbuddy-start ol > li.done')", 30000,
    'the first step is ticked by itself');
  start.done_installed = JSON.parse(await evaluate(done));
  await notices();

  await press('#qbuddy-panel [data-do="build"]');
  if (await waitFor(`${section}.innerText.includes('Building: STEP')`, 15000, 'the build says how it goes')) {
    start.building = await evaluate(`${section}.innerText`);
  }
  await waitFor(`document.querySelectorAll('#qbuddy-panel .qbuddy-start ol > li.done').length === 2`, 30000,
    'the second step is ticked');
  start.done_built = JSON.parse(await evaluate(done));
  await waitFor("[...document.querySelectorAll('.Toastify__toast')].some((t) => t.innerText.includes('sandbox is built'))",
    10000, 'a notice says the sandbox is built');
  await notices();

  // Cards and IBM's hardware, for later: each button runs QBuddy's own command in a terminal, where it asks for what
  // it needs. The stand-in plays the questions answered once the command is run: the panel checks again by itself.
  const offers = `JSON.stringify([...document.querySelectorAll('#qbuddy-panel .qbuddy-start [data-do^="setup-"]')]` +
    '.map((b) => b.innerText))';
  const setUpTabs = "[...document.querySelectorAll('.lm-TabBar-tabLabel')].filter((t) => t.innerText === 'QBuddy: set up').length";
  if (await waitFor(`${offers} !== '[]'`, 10000, 'Get started offers to set up cards and hardware')) {
    start.later = JSON.parse(await evaluate(offers));
    await press('#qbuddy-panel [data-do="setup-cards"]');
    await waitFor(`${setUpTabs} === 1`, 20000, 'a terminal named QBuddy: set up is open');
    await notices();
    await waitFor("[...document.querySelectorAll('.Toastify__toast')].some((t) => t.innerText.includes('cards are set up'))",
      30000, 'a notice says cards are set up');
    await notices();
    await press('#qbuddy-panel [data-do="setup-jobs"]');
    await waitFor(`${setUpTabs} === 2`, 20000, 'a second terminal named QBuddy: set up is open');
    await waitFor("[...document.querySelectorAll('.Toastify__toast')].some((t) => t.innerText.includes('hardware is set up'))",
      30000, "a notice says IBM's hardware is set up");
    await notices();
    start.later_after = JSON.parse(await evaluate(offers));
  }

  await press('#qbuddy-panel [data-do="tour"]');
  const lesson = "[...window.jupyterapp.shell.widgets('main')].find((w) => w.context && " +
    "w.context.path.startsWith('qbuddy-tour/'))";
  if (await waitFor(lesson, 30000, "the tour's first lesson is open")) {
    start.opened = await evaluate(`${lesson}.context.path`);
  }
  // With the tour open, Get started steps aside for the project's findings.
  await waitFor(`!${section}`, 10000, 'Get started steps aside');
  start.after = (await evaluate(`${section} ? ${section}.innerText : null`)) ?? null;   // BiDi gives null no value
  await waitFor("[...document.querySelectorAll('.Toastify__toast')].some((t) => t.innerText.includes(\"QBuddy's tour\"))",
    10000, "a notice says what to look for in the tour");
  await notices();
}

// The notebook's second cell, as JupyterLab holds it: its text, and how many outputs it has.
const CELL = `(() => {
  const widget = [...window.jupyterapp.shell.widgets('main')].find((w) => w.context && w.context.path.endsWith('.ipynb'));
  const cell = widget.context.model.toJSON().cells[1];
  return JSON.stringify({ source: Array.isArray(cell.source) ? cell.source.join('') : cell.source,
    outputs: cell.outputs.length, dirty: widget.context.model.dirty });
})()`;

// The goal, changed from its dialog: a preset and a choice, what saving does said, a wrong value refused before it is
// sent, and the goal saved, said, and shown in the panel once the watch has read it.
async function aGoal(evaluate, waitFor, call, context) {
  const goal = found.goal = {};
  const button = `document.querySelector('#qbuddy-panel [data-do="goal"]')`;
  if (!(await waitFor(button, 30000, 'the panel shows the goal'))) return;
  goal.line = await evaluate("document.querySelector('#qbuddy-panel .qbuddy-goal').innerText");
  await evaluate(`${button}.click()`);
  if (!(await waitFor("document.querySelector('.qbuddy-goal-form form.qb-goal')", 15000, 'the goal form is open'))) return;
  const accept = "document.querySelector('.jp-Dialog .jp-mod-accept')";
  goal.saveAtFirst = await evaluate(`${accept}.disabled`);
  await evaluate(`document.querySelector('.qbuddy-goal-form [data-preset="0.05"]').click()`);
  await evaluate(`document.querySelector('.qbuddy-goal-form input[name="qb-want"][value="learn"]').click()`);
  goal.pressed = await evaluate(`document.querySelector('.qbuddy-goal-form [data-preset="0.05"]').getAttribute('aria-pressed')`);
  goal.effects = await evaluate("document.querySelector('.qbuddy-goal-form .qb-effects').innerText");
  await evaluate(`(() => { const a = document.getElementById('qb-accuracy'); a.value = '2';
    a.dispatchEvent(new Event('input', { bubbles: true })); })()`);
  goal.wrongHint = await evaluate(`document.querySelector('.qbuddy-goal-form [data-hint="accuracy"]').innerText`);
  goal.saveWhenWrong = await evaluate(`${accept}.disabled`);
  await evaluate(`document.querySelector('.qbuddy-goal-form [data-preset="0.05"]').click()`);
  goal.saveWhenRight = await evaluate(`${accept}.disabled`);
  const image = await call('browsingContext.captureScreenshot', { context });
  fs.writeFileSync(shot.replace(/\.png$/, '-goal.png'), Buffer.from(image.data, 'base64'));
  await evaluate(`${accept}.click()`);
  await waitFor("[...document.querySelectorAll('.Toastify__toast')].some((t) => t.innerText.includes('saved qbuddy.toml'))",
    15000, 'the goal is saved, and it is said');
  if (await waitFor("document.querySelector('#qbuddy-panel .qbuddy-goal') && " +
    "document.querySelector('#qbuddy-panel .qbuddy-goal').innerText.includes('within 0.05')", 60000,
  'the panel shows the new goal')) {
    goal.after = await evaluate("document.querySelector('#qbuddy-panel .qbuddy-goal').innerText");
  }
}

async function anEdit(evaluate, waitFor) {
  const edit = found.edit = {};
  await evaluate("window.jupyterapp.commands.execute('notebook:run-all-cells')");
  await waitFor("document.querySelector('.jp-Notebook .jp-Cell:nth-child(2) .jp-OutputArea-output')", 60000,
    'the notebook has run');
  edit.ran = JSON.parse(await evaluate(CELL));
  // The finding's card, once its edit is checked, has Apply the edit in the panel's detail of it.
  const deadline = Date.now() + 240000;
  while (Date.now() < deadline && !(await evaluate("Boolean(document.querySelector('#qbuddy-panel [data-do=\"apply\"]'))"))) {
    await evaluate(`(() => { const items = [...document.querySelectorAll('#qbuddy-panel li[data-do="choose"]')];
      const next = items.find((li) => !li.classList.contains('chosen')); if (next) next.click(); })()`);
    await sleep(1000);
  }
  edit.offered = await evaluate("document.getElementById('qbuddy-panel').innerText");
  if (!(await waitFor("document.querySelector('#qbuddy-panel [data-do=\"apply\"]')", 1000, 'a card offers its edit'))) return;
  await evaluate("document.querySelector('#qbuddy-panel [data-do=\"apply\"]').click()");
  if (await waitFor(`JSON.parse(${CELL}).source.includes('optimization_level=3')`, 120000,
    'the edit is written and the notebook shows it')) {
    edit.applied = JSON.parse(await evaluate(CELL));
  }
  const undo = "[...document.querySelectorAll('button')].find((b) => b.innerText.trim() === 'Undo')";
  if (await waitFor(undo, 15000, 'the notice offers Undo')) {
    await evaluate(`${undo}.click()`);
    if (await waitFor(`JSON.parse(${CELL}).source.includes('optimization_level=1')`, 120000,
      'the edit is undone and the notebook shows it')) {
      edit.undone = JSON.parse(await evaluate(CELL));
    }
  }
  edit.panel = await evaluate("document.getElementById('qbuddy-panel').innerText");
}

async function aJob(evaluate, waitFor, call, context) {
  const job = found.job = {};
  const button = (what) => `document.querySelector('#qbuddy-panel [data-do="${what}"]')`;
  const dialog = "document.querySelector('.jp-Dialog')";
  const press = (label) => evaluate(`[...document.querySelectorAll('.jp-Dialog button')]
    .find((b) => b.innerText.trim() === ${JSON.stringify(label)}).click()`);
  const notices = "[...document.querySelectorAll('[class*=\"Toastify__toast\"]')].map((t) => t.innerText)";
  // In the code: the lenses above the line where the program is made. Until the watch has said the program's device,
  // Run says IBM.
  const inCode = (act) => `document.querySelector('.jp-Notebook .qbuddy-lens-${act}')`;
  const where = (act) => `(() => { const lens = ${inCode(act)}; const cells = [...document.querySelectorAll('.jp-Notebook .jp-Cell')];
    const row = lens.closest('.qbuddy-lenses'); return JSON.stringify({ text: lens.innerText,
      cell: cells.indexOf(lens.closest('.jp-Cell')), below: row.nextElementSibling && row.nextElementSibling.textContent }); })()`;
  if (!(await waitFor(`${inCode('run')} && ${inCode('run')}.innerText.includes('ibm_fez')`, 240000,
    'the code offers to run the program on its device, above it'))) return;
  job.inCode = { run: JSON.parse(await evaluate(where('run'))) };
  job.lens = await evaluate(`${button('run')}.innerText`);
  await evaluate(`${inCode('run')}.click()`);
  if (!(await waitFor(dialog, 120000, 'the offer is asked about'))) return;
  job.asked = await evaluate(`${dialog}.innerText`);
  await press('Not now');
  await waitFor(`!${dialog}`, 10000, 'Not now closes the question');
  if (await waitFor(inCode('answer'), 15000, 'the offer waits in the code')) {
    job.inCode.answer = JSON.parse(await evaluate(where('answer')));
  }
  if (!(await waitFor(button('send'), 15000, 'the offer waits in the panel'))) return;
  job.waiting = await evaluate(`${button('send')}.innerText`);
  await evaluate(`${button('send')}.click()`);
  if (!(await waitFor(dialog, 15000, 'the offer is asked about again, from the panel'))) return;
  await press('Send to IBM');
  const measured = `${notices}.find((t) => t.includes(': measured ') && t.includes('predicted'))`;
  if (await waitFor(measured, 240000, 'the result is told beside the prediction')) job.measured = await evaluate(measured);
  job.notices = JSON.parse(await evaluate(`JSON.stringify(${notices})`));
  if (await waitFor(`${inCode('show')} && ${inCode('show')}.innerText.startsWith('Last on')`, 15000,
    'the code shows the result above the program')) {
    job.inCode.last = JSON.parse(await evaluate(where('show')));
  }
  await evaluate("window.jupyterapp.commands.execute('qbuddy:show-jobs')");
  await waitFor("document.getElementById('qbuddy-panel').innerText.includes('Predictions right')", 30000,
    'the panel shows the job and the accuracy');
  job.panel = await evaluate("document.getElementById('qbuddy-panel').innerText");
  // A Python file of the project, opened in JupyterLab's file editor: its program has its own lenses.
  await evaluate("window.jupyterapp.commands.execute('docmanager:open', { path: 'proj/bell.py' })");
  const inFile = "document.querySelector('.jp-FileEditor .qbuddy-lens-run')";
  if (await waitFor(`${inFile} && ${inFile}.innerText.includes('ibm_fez')`, 60000,
    'a Python file offers to run its program, above it')) {
    job.inFile = JSON.parse(await evaluate(`(() => { const lens = ${inFile}; const row = lens.closest('.qbuddy-lenses');
      return JSON.stringify({ text: lens.innerText, below: row.nextElementSibling && row.nextElementSibling.textContent }); })()`));
  } else {
    job.fileMissing = JSON.parse(await evaluate(`JSON.stringify({
      current: window.jupyterapp.shell.currentWidget && window.jupyterapp.shell.currentWidget.node.className,
      fileEditors: document.querySelectorAll('.jp-FileEditor').length,
      lensRows: [...document.querySelectorAll('.qbuddy-lenses')].map((r) => r.closest('.jp-FileEditor') ? 'file' : 'notebook'),
      programs: (document.querySelector('#qbuddy-panel .programs') || {}).innerText })`));
  }
  await aRanking(evaluate, waitFor, call, context);
}

// The devices ranked for the goal's programs, in the goal's dialog, as it opens with hardware on; the best chosen
// from it, and the device the code compiles for warned of. Nothing is saved.
async function aRanking(evaluate, waitFor, call, context) {
  const rank = found.rank = {};
  await evaluate("window.jupyterapp.commands.execute('qbuddy:edit-goal')");
  const table = "document.querySelector('.qbuddy-goal-form .qb-rank-table')";
  if (!(await waitFor(table, 120000, 'the devices are ranked for the goal\'s programs'))) {
    rank.box = await evaluate("(document.querySelector('.qbuddy-goal-form [data-rank]') || {}).innerText || null");
    return;
  }
  rank.head = await evaluate("document.querySelector('.qbuddy-goal-form .qb-rank-head').innerText");
  rank.rows = JSON.parse(await evaluate(`JSON.stringify([...${table}.querySelectorAll('tbody tr')]
    .map((r) => [...r.querySelectorAll('td')].map((d) => d.innerText)))`));
  rank.option = await evaluate("[...document.querySelectorAll('#qb-device option')].map((o) => o.innerText).join('\\n')");
  await evaluate("document.querySelector('.qbuddy-goal-form [data-use]').click()");
  rank.chosen = await evaluate("document.getElementById('qb-device').value");
  rank.warned = await evaluate("document.querySelector('.qbuddy-goal-form [data-warn=\"device\"]').innerText");
  rank.button = await evaluate("Boolean(document.querySelector('.qbuddy-goal-form [data-use]'))");
  const image = await call('browsingContext.captureScreenshot', { context });
  fs.writeFileSync(shot.replace(/\.png$/, '-ranked.png'), Buffer.from(image.data, 'base64'));
  // A device IBM lists as not online is warned of as it is chosen, and the least busy one online is one press away.
  await evaluate(`(() => { const select = document.getElementById('qb-device'); select.value = 'ibm_torino';
    select.dispatchEvent(new Event('change', { bubbles: true })); })()`);
  rank.offline = await evaluate("document.querySelector('.qbuddy-goal-form [data-offline]').innerText");
  await evaluate("document.querySelector('.qbuddy-goal-form [data-offline] [data-use]').click()");
  rank.instead = await evaluate("document.getElementById('qb-device').value");
  rank.offline_after = await evaluate("document.querySelector('.qbuddy-goal-form [data-offline]').innerText");
  await evaluate("[...document.querySelectorAll('.jp-Dialog button')].find((b) => b.innerText.trim() === 'Cancel').click()");
}

main().catch((error) => { found.error = String(error && error.stack || error); }).finally(async () => {
  fs.writeFileSync(out, JSON.stringify(found, null, 2));
  try {
    await Promise.race([call('browser.close'), sleep(3000)]);
  } catch (error) {
    // It is killed below.
  }
  firefox.kill('SIGTERM');
  setTimeout(() => process.exit(0), 1000);
});
