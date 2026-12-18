'use strict';
// QBuddy's goal form: qbuddy.toml as `qbuddy goal PROJECT` reads it, shown as a form, and the changes the developer
// makes, which `qbuddy goal PROJECT --set CHANGES --digest DIGEST` writes. The form decides nothing: QBuddy's host
// checks every change, writes only the lines that change, and refuses what is not a goal it takes. VS Code shows it
// in its panel, and on setting up a folder; JupyterLab in a dialog. No VS Code and no JupyterLab here.
//
// All of it is one function, so that VS Code's webview runs the very same code as its script (script() below).

function goalForm() {
  const PRESETS = [['Rough', '0.1'], ['Good', '0.05'], ['Strict', '0.01']];
  const WANTS = [
    ['learn', 'Learn the techniques', 'Cards explain what they propose, step by step.', "I'm learning",
      'Cards explain each idea, step by step.'],
    ['apply', 'Have them applied', 'Cards are brief: the change, its evidence, its cost.', "I'm running an experiment",
      'Cards are brief: change, evidence, cost.'],
  ];
  const DEVICE = /^ibm_[a-z0-9_]{1,60}$/;
  // Devices of IBM's that QBuddy's sandbox has a stand-in for, offered while the instance's own list is not known:
  // with jobs on, the list is the instance's, with which of them is online.
  const KNOWN = ['ibm_kingston', 'ibm_fez', 'ibm_marrakesh', 'ibm_torino'];
  const DATE = /^\d{4}-\d{2}-\d{2}$/;
  const OTHER = '\u0000other';
  const NAMES = { device: 'device', accuracy: 'accuracy', budget_resource_units: 'budget_resource_units',
    deadline: 'deadline', want: 'want', run: 'run' };

  function escapeHtml(text) {
    const named = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
    return String(text == null ? '' : text).replace(/[&<>"']/g, (c) => named[c]);
  }

  function plural(n, one, many) {
    return `${n} ${n === 1 ? one : many || `${one}s`}`;
  }

  // The values the form opens with, from what `qbuddy goal` printed: as written, with a setting QBuddy does not
  // know taken away on saving, and a misspelt one's value read as the setting it looks like.
  function initial(described) {
    const written = (described && described.written) || {};
    const goal = Object.assign({}, written.goal || {});
    const build = Object.assign({}, written.build || {});
    const drop = [];
    for (const problem of (described && described.problems) || []) {
      if (!problem.key || !/is not a setting QBuddy knows/.test(problem.says || '')) continue;
      drop.push(problem.key);
      const [table, key] = problem.key.split('.');
      const meant = problem.looks_like ? problem.looks_like.split('.')[1] : null;
      const from = table === 'goal' ? goal : build;
      if (meant && from[meant] === undefined && from[key] !== undefined) from[meant] = from[key];
    }
    return {
      device: typeof goal.device === 'string' ? goal.device : '',
      accuracy: typeof goal.accuracy === 'number' ? String(goal.accuracy) : '',
      budget: Number.isInteger(goal.budget_resource_units) ? String(goal.budget_resource_units) : '',
      deadline: typeof goal.deadline === 'string' ? goal.deadline : '',
      want: WANTS.some(([w]) => w === goal.want) ? goal.want : '',
      run: Array.isArray(build.run) ? build.run.filter((r) => typeof r === 'string') : [],
      drop,
    };
  }

  // The devices the instance offers that are online now, by name; null while its list is not known.
  function onlineNow(live) {
    return live && Array.isArray(live.devices) ? new Set(live.devices.filter((d) => d.online).map((d) => d.name)) : null;
  }

  // Why DEVICE runs no job now, with the instance's list known: 'offline', 'not offered', or null.
  function unavailable(live, device) {
    const online = onlineNow(live);
    if (!online || !device || online.has(device)) return null;
    return live.devices.some((d) => d.name === device) ? 'offline' : 'not offered';
  }

  // The device a new folder starts with: the one its code names most, if it is online or the instance's list is
  // not known; else the least busy one online; else, with no list, the first QBuddy knows.
  function defaultDevice(described, live) {
    const named = new Map();
    for (const f of (described && described.files) || []) if (f.device) named.set(f.device, (named.get(f.device) || 0) + 1);
    const most = [...named.entries()].sort((a, b) => b[1] - a[1])[0];
    const least = (live && live.leastBusy) || null;
    if (most && !(unavailable(live, most[0]) && least)) return most[0];
    return least || KNOWN[0];
  }

  // A new folder's values: the files that use a primitive of Qiskit's, and the device (defaultDevice).
  function setupValues(described, live) {
    const files = (described && described.files) || [];
    const run = files.filter((f) => f.qiskit && f.primitive).map((f) => f.path);
    return { device: defaultDevice(described, live), accuracy: '0.1', budget: '', deadline: '', want: 'learn',
      run: run.length ? run : files.filter((f) => f.qiskit).map((f) => f.path), drop: [] };
  }

  // The values as settings, and what is wrong with each: {goal, build, wrong: {field: why}}. QBuddy's host checks
  // them again before it writes anything.
  function parsed(values) {
    const wrong = {};
    const goal = {};
    const build = {};
    if (!DEVICE.test(values.device || '')) wrong.device = 'Type a device as IBM names it, such as ibm_kingston.';
    goal.device = values.device || '';
    const accuracy = String(values.accuracy || '').trim();
    goal.accuracy = accuracy === '' ? null : Number(accuracy);
    if (accuracy !== '' && !(goal.accuracy > 0 && goal.accuracy < 1)) wrong.accuracy = 'A number between 0 and 1, such as 0.05.';
    const budget = String(values.budget || '').trim();
    goal.budget_resource_units = budget === '' ? null : Number(budget);
    if (budget !== '' && !(Number.isInteger(goal.budget_resource_units) && goal.budget_resource_units >= 0)) {
      wrong.budget = 'A whole number of QPU minutes, 0 or more.';
    }
    const deadline = String(values.deadline || '').trim();
    goal.deadline = deadline === '' ? null : deadline;
    if (deadline !== '' && !DATE.test(deadline)) wrong.deadline = 'A date, such as 2027-02-01.';
    goal.want = values.want || null;
    build.run = (values.run || []).slice();
    if (!build.run.length) wrong.run = 'Choose at least one file.';
    return { goal, build, wrong };
  }

  function same(before, after) {
    if ((before === undefined || before === null) && after === null) return true;
    return JSON.stringify(before) === JSON.stringify(after);
  }

  // What `qbuddy goal --set` is to write: only the settings that differ from the file, null for one taken away.
  function changesOf(described, values) {
    const written = (described && described.written) || {};
    const now = parsed(values);
    const changes = { goal: {}, build: {} };
    for (const [key, value] of Object.entries(now.goal)) {
      if (!same((written.goal || {})[key], value)) changes.goal[key] = value;
    }
    if (!same((written.build || {}).run, now.build.run)) changes.build.run = now.build.run;
    if ((values.drop || []).length) changes.drop = values.drop.slice();
    return changes;
  }

  function anyChange(changes) {
    return Object.keys(changes.goal).length + Object.keys(changes.build).length + (changes.drop || []).length > 0;
  }

  function tomlValue(value) {
    if (typeof value === 'string' && DATE.test(value)) return value;
    if (Array.isArray(value)) return `[${value.map(tomlValue).join(', ')}]`;
    return typeof value === 'string' ? JSON.stringify(value) : String(value);
  }

  // What saving does, in words: each line of the file that changes, and what QBuddy does then.
  function effectsOf(described, changes, live) {
    const said = [];
    const written = (described && described.written) || {};
    const comments = (described && described.comments) || {};
    const mended = new Map();   // the setting -> the misspelt one written in its place, which saving mends
    for (const p of (described && described.problems) || []) {
      if (p.looks_like && (changes.drop || []).includes(p.key)) mended.set(p.looks_like, p.key);
    }
    for (const table of ['goal', 'build']) {
      for (const [key, value] of Object.entries(changes[table])) {
        const before = (written[table] || {})[key];
        const name = NAMES[key] || key;
        const misspelt = mended.get(`${table}.${key}`);
        if (value === null) said.push(`take ${name} away`);
        else if (before === undefined && misspelt) said.push(`mend ${misspelt.split('.')[1]} as ${name} = ${tomlValue(value)}`);
        else if (before === undefined) said.push(`add ${name} = ${tomlValue(value)}`);
        else if (key === 'run') {
          const added = value.filter((r) => !before.includes(r));
          const gone = before.filter((r) => !value.includes(r));
          if (added.length) said.push(`read ${added.join(', ')} too`);
          if (gone.length) said.push(`stop reading ${gone.join(', ')}`);
          if (!added.length && !gone.length) said.push('read the same files, in another order');
        }
        else said.push(`write ${name} = ${tomlValue(value)}, not ${tomlValue(before)}`);
        if (comments[`${table}.${key}`] && value !== null) {
          said.push(`keep the comment on ${name}, "${comments[`${table}.${key}`]}": check it still says what you mean`);
        }
      }
    }
    for (const key of changes.drop || []) {
      if (![...mended.values()].includes(key)) said.push(`take ${key} away: it is not a setting QBuddy knows`);
    }
    if (!anyChange(changes)) return said;
    const g = changes.goal;
    said.push('build and read every program again under the goal; what was read before is said again from what was kept');
    if ('accuracy' in g || 'budget_resource_units' in g) {
      said.push('judge error mitigation and error checks against it again; new findings may get cards, up to your daily limit');
    }
    if ('device' in g && g.device) {
      said.push(`check each program against ${g.device}` + (live && live.hardware
        ? `, and fetch the figures IBM reports for it, at no cost` : ''));
    }
    if ('want' in g || 'deadline' in g) said.push('write new cards for it; cards written before stay as they are');
    return said;
  }

  // The devices to choose from: those the instance offers, with their queues, when hardware is on; else those the
  // goal and the code name. Each {name, label}.
  function deviceChoices(described, live, chosen) {
    const choices = [];
    const seen = new Set();
    const add = (name, label) => {
      if (!name || seen.has(name)) return;
      seen.add(name);
      choices.push({ name, label });
    };
    const devices = live && Array.isArray(live.devices) ? live.devices : null;
    if (devices) {
      for (const d of devices) {
        const parts = [d.name];
        if (typeof d.qubits === 'number') parts.push(`${d.qubits} qubits`);
        if (!d.online) parts.push('offline');
        else if (typeof d.queue_length === 'number') parts.push(`${plural(d.queue_length, 'job')} waiting`);
        if (live.leastBusy === d.name) parts.push('least busy');
        if (ranked(live) && live.ranking.best === d.name) parts.push('best for your programs');
        add(d.name, parts.join(' · '));
      }
    }
    const goal = ((described && described.written) || {}).goal || {};
    if (typeof goal.device === 'string') add(goal.device, `${goal.device} · ${devices ? 'not offered by your instance' : 'the goal’s'}`);
    for (const f of (described && described.files) || []) {
      if (f.device) add(f.device, `${f.device} · named in ${f.path}` + (devices ? ', not offered by your instance' : ''));
    }
    if (chosen && DEVICE.test(chosen)) add(chosen, chosen);
    if (!devices) for (const name of KNOWN) add(name, name);
    return choices;
  }

  // What the form says under the device when the one chosen runs no job now, as HTML, with the least busy one online
  // to use in its place; '' when it is online, or the instance's list is not known.
  function unavailableHtml(live, chosen) {
    const why = unavailable(live, chosen);
    if (!why) return '';
    const least = live.leastBusy && live.leastBusy !== chosen ? live.leastBusy : null;
    return `<span class="qb-warn">${escapeHtml(chosen)} ${why === 'offline' ? 'is offline now: IBM runs no job on it ' +
      'until it is back' : 'is not a device your IBM instance offers'}.</span>` + (least
      ? ` <button type="button" class="qb-pill" data-use="${escapeHtml(least)}">Use ${escapeHtml(least)}, the least ` +
        'busy online</button>' : '');
  }

  const ranked = (live) => Boolean(live && live.ranking && live.ranking.state === 'ranked');

  // A device's figure, as QBuddy's host says it (ranking.py): the share of runs with no error, or, below 1%, the
  // errors a run makes; for several programs, on average over them.
  function shareOf(log, programs) {
    if (typeof log !== 'number') return '';
    const chance = Math.exp(log);
    const mean = programs > 1 ? ', on average' : '';
    if (chance >= 0.995) return `${(chance * 100).toFixed(1)}% of runs with no error${mean}`;
    if (chance >= 0.01) return `${Math.round(chance * 100)}% of runs with no error${mean}`;
    return `about ${(-log).toFixed(1)} errors a run${mean}`;
  }

  // What the ranking of the devices for the goal's programs says, for the device CHOSEN, as HTML: '' with hardware
  // off, since the ranking needs the figures IBM reports.
  function rankingHtml(live, chosen) {
    const ranking = live && live.hardware ? live.ranking : null;
    if (!ranking) return '';
    if (ranking.state === 'asked') {
      const fetching = (ranking.fetching || []).length;
      return `<p class="qb-hint">Ranking the devices for your programs: ${fetching ? `QBuddy gets the figures IBM ` +
        `reports for ${plural(fetching, 'device')}, at no cost, then ` : ''}compiles each program for each device…</p>`;
    }
    if (ranking.state !== 'ranked') {
      return `<p class="qb-hint">Not ranked: ${escapeHtml(ranking.why || 'QBuddy could not rank the devices')}. ` +
        '<a href="#" data-act="rank">Rank again</a></p>';
    }
    const devices = ranking.devices || [];
    const many = (ranking.programs || []).filter((p) => !p.why).length;
    const best = ranking.best;
    const head = best
      ? `<strong>Best for your programs: ${escapeHtml(best)}</strong>` +
        ((ranking.close || []).length ? ` <span class="qb-hint">about the same: ${escapeHtml(ranking.close.join(', '))}</span>` : '') +
        (best !== chosen ? ` <button type="button" class="qb-pill" data-use="${escapeHtml(best)}">Use ${escapeHtml(best)}</button>` : '')
      : `<strong>No device runs every program of the goal’s</strong>`;
    const rows = devices.map((d) => {
      const notes = [];
      if (d.device === ranking.goal_device) notes.push('the goal’s');
      if (d.device === chosen && d.device !== ranking.goal_device) notes.push('chosen');
      if (d.device === live.leastBusy) notes.push('least busy');
      const figure = d.why ? `not ranked: ${d.why}`
        : (d.not_for || []).length ? `does not run ${d.not_for.map((n) => `${n.entry} (${n.why.replace(/^item \d+: /, '')})`).join('; ')}`
          : shareOf(d.log_chance, d.programs);
      const waiting = typeof d.queue_length === 'number' ? String(d.queue_length) : '';
      return `<tr${d.device === best ? ' class="qb-best"' : ''}><td>${escapeHtml(d.device)}` +
        `${notes.length ? ` <span class="qb-hint">${escapeHtml(notes.join(', '))}</span>` : ''}</td>` +
        `<td>${escapeHtml(figure)}</td><td>${escapeHtml(waiting)}</td></tr>`;
    }).join('');
    const built = (ranking.programs || []).filter((p) => p.as_built && typeof p.as_built.log_chance === 'number');
    const asBuilt = built.length && built.length === many
      ? ` As your code compiles ${many === 1 ? 'it' : 'them'} for ${escapeHtml(built[0].as_built.device)}: ` +
        `${escapeHtml(shareOf(built.reduce((s, p) => s + p.as_built.log_chance, 0) / built.length, built.length))}.`
      : '';
    const programs = new Set((ranking.programs || []).map((p) => p.digest));
    const now = (live.programs || []).map((p) => p.digest).filter(Boolean);
    const stale = now.length && (now.length !== programs.size || now.some((d) => !programs.has(d)))
      ? ' <span class="qb-warn">Your code has changed since.</span> <a href="#" data-act="rank">Rank again</a>' : '';
    return `<div class="qb-rank-head">${head}</div>
<table class="qb-rank-table"><thead><tr><th scope="col">Device</th><th scope="col">${many > 1 ? `Your ${many} programs` : 'Your program'}</th>` +
      `<th scope="col">Jobs waiting</th></tr></thead><tbody>${rows}</tbody></table>
<p class="qb-hint">Each program compiled by QBuddy the same way for each device, under the figures IBM reports now, ` +
      `and judged by the digital error model: a prediction, not a measurement.${asBuilt}${stale}</p>`;
  }

  // Which programs the code compiles for another device than DEVICE: [{device, files}]; QBuddy says each is for
  // another device, since a program compiled for one device does not run on another.
  function otherDevices(described, live, device, run) {
    const byDevice = new Map();
    const programs = live && Array.isArray(live.programs) && live.programs.length ? live.programs : null;
    const found = programs
      ? programs.map((p) => ({ device: p.device, file: p.entry }))
      : ((described && described.files) || []).filter((f) => run.includes(f.path)).map((f) => ({ device: f.device, file: f.path }));
    for (const { device: d, file } of found) {
      if (!d || d === device || !run.includes(file)) continue;
      if (!byDevice.has(d)) byDevice.set(d, new Set());
      byDevice.get(d).add(file);
    }
    return [...byDevice.entries()].map(([d, files]) => ({ device: d, files: [...files] }));
  }

  function fileNote(file) {
    if (!file) return 'not found in the folder';
    const parts = [file.kind];
    if (file.primitive) parts.push(`uses ${file.primitive === 'Estimator' ? 'an' : 'a'} ${file.primitive}`);
    else if (file.qiskit) parts.push('uses Qiskit');
    else parts.push('no Qiskit seen');
    if (file.device) parts.push(file.device);
    return parts.join(' · ');
  }

  // The form, every word escaped. MODE: 'goal', or 'setup' for a folder with no qbuddy.toml. BUTTONS: whether the
  // form has its own Save and Cancel (VS Code), or its dialog's (JupyterLab). PRESET: {device}, a device the form
  // opens with in place of the file's, for the developer to save or not.
  function formHtml(described, live, mode = 'goal', buttons = true, preset = null) {
    const setup = mode === 'setup';
    const values = setup ? setupValues(described, live) : initial(described);
    if (preset && typeof preset.device === 'string' && DEVICE.test(preset.device)) values.device = preset.device;
    const editable = setup || !described || described.editable !== false;
    const off = editable ? '' : ' disabled';
    const problems = ((described && described.problems) || []).map((p) => {
      const where = p.line ? `${escapeHtml(described.file || 'qbuddy.toml')}, line ${p.line}: ` : '';
      const fix = p.looks_like ? ` It looks like <code>${escapeHtml(p.looks_like.split('.')[1])}</code>: saving mends it.`
        : /is not a setting QBuddy knows/.test(p.says || '') ? ' Saving takes it away.' : '';
      return `<li>${where}${escapeHtml(p.says)}.${fix}</li>`;
    }).join('');
    const banner = problems ? `<div class="qb-banner" role="alert"><strong>The goal has a problem.</strong> Nothing is ` +
      `read until it is fixed.<ul>${problems}</ul></div>` : '';
    const blocked = editable ? '' : `<div class="qb-banner" role="alert">${escapeHtml(described.why_not)}</div>`;
    const choices = deviceChoices(described, live, values.device);
    const options = choices.map((c) => `<option value="${escapeHtml(c.name)}"${c.name === values.device ? ' selected' : ''}>` +
      `${escapeHtml(c.label)}</option>`).join('') +
      `<option value="${OTHER}"${choices.length ? '' : ' selected'}>Another device…</option>`;
    const deviceHint = deviceHintOf(live);
    const presets = PRESETS.map(([label, value]) => `<button type="button" class="qb-pill" data-preset="${value}"` +
      ` aria-pressed="false"${off}>${label} <span>${value}</span></button>`).join('');
    const wants = WANTS.map(([id, title, hint, setupTitle, setupHint]) => `<label class="qb-choice">` +
      `<input type="radio" name="qb-want" value="${id}"${values.want === id ? ' checked' : ''}${off}>` +
      `<strong>${escapeHtml(setup ? setupTitle : title)}</strong><span>${escapeHtml(setup ? setupHint : hint)}</span></label>`).join('');
    const files = ((described && described.files) || []).slice();
    const listed = new Set(files.map((f) => f.path));
    const rows = files.map((f) => [f.path, f]).concat(values.run.filter((r) => !listed.has(r)).map((r) => [r, null]))
      .map(([name, f]) => `<label class="qb-file"><input type="checkbox" data-run="${escapeHtml(name)}"` +
        `${values.run.includes(name) ? ' checked' : ''}${off}><span>${escapeHtml(name)}</span>` +
        `<span class="qb-note">${escapeHtml(fileNote(f))}</span></label>`).join('');
    const more = described && described.more_files ? '<span class="qb-hint">Only the first 200 files are offered.</span>' : '';
    const n = (i, text) => (setup ? `${i}. ${text}` : text);
    return `<form class="qb-goal" data-mode="${setup ? 'setup' : 'goal'}" novalidate>
${banner}${blocked}
<div class="qb-field"><span class="qb-label">${n(1, setup ? 'What are you here for?' : 'I want to')}</span>
<div class="qb-row qb-wants">${wants}</div></div>
<div class="qb-field"><label class="qb-label" for="qb-device">${n(2, setup ? 'Which quantum computer?' : 'Device')}</label>
<select id="qb-device" data-field="device"${off}>${options}</select>
<input id="qb-device-other" data-field="deviceOther" placeholder="ibm_…" aria-label="Another device, as IBM names it"
 value="${choices.length ? '' : escapeHtml(values.device)}"${choices.length ? ' hidden' : ''}${off}>
<span class="qb-hint" data-hint="device">${escapeHtml(deviceHint)}</span>
<span class="qb-warn" data-warn="device" hidden></span>
<div class="qb-offline" data-offline${unavailableHtml(live, values.device) ? '' : ' hidden'}>${unavailableHtml(live, values.device)}</div>
<div class="qb-rank" data-rank${rankingHtml(live, values.device) ? '' : ' hidden'}>${rankingHtml(live, values.device)}</div></div>
<div class="qb-field"><label class="qb-label" for="qb-accuracy">${n(3, setup ? 'How close is close enough?' : 'Accuracy')}</label>
<div class="qb-row">${presets}<input id="qb-accuracy" data-field="accuracy" inputmode="decimal" placeholder="none"
 value="${escapeHtml(values.accuracy)}" aria-describedby="qb-accuracy-hint"${off}></div>
<span class="qb-hint" id="qb-accuracy-hint" data-hint="accuracy"></span></div>
${setup ? '' : `<div class="qb-row qb-pair">
<div class="qb-field"><label class="qb-label" for="qb-budget">Budget per program</label>
<div class="qb-row"><input id="qb-budget" data-field="budget" type="number" min="0" step="1" placeholder="none"
 value="${escapeHtml(values.budget)}"${off}><span class="qb-hint">QPU minutes</span></div>
<span class="qb-hint" data-hint="budget"></span></div>
<div class="qb-field"><label class="qb-label" for="qb-deadline">Deadline <span class="qb-hint">optional</span></label>
<input id="qb-deadline" data-field="deadline" type="date" value="${escapeHtml(values.deadline)}"${off}>
<span class="qb-hint" data-hint="deadline"></span></div></div>`}
<fieldset class="qb-field"><legend class="qb-label">${n(4, setup ? 'Which files make your programs?' : 'Programs to read')}</legend>
${rows || '<span class="qb-hint">No .py or .ipynb file was found in the folder.</span>'}${more}
<span class="qb-hint" data-hint="run">QBuddy runs these in its sandbox, with IBM replaced, to find the programs they make.</span></fieldset>
<div class="qb-effects" hidden><strong>${setup ? 'Creates qbuddy.toml here, and starts QBuddy:' : 'Saving will'}</strong><ul></ul></div>
${setup ? '<p class="qb-hint">Budget, deadline and cards can wait: change any of it later from the goal button in the status bar.</p>' : ''}
${buttons ? `<div class="qb-actions"><button type="submit" data-act="save" disabled>${setup ? 'Create and start' : (problems ? 'Save and fix' : 'Save')}</button>
<button type="button" class="secondary" data-act="cancel">${setup ? 'Not now' : 'Cancel'}</button>
${described && described.exists ? '<a href="#" data-act="open">Open qbuddy.toml</a>' : ''}</div>` : ''}
</form>`;
  }

  function deviceHintOf(live) {
    return live && Array.isArray(live.devices)
      ? 'The devices your IBM instance offers, with the jobs waiting at each. A queue is jobs, not time: IBM gives no wait.'
      : 'QBuddy reads your programs against this device. With jobs on IBM’s hardware turned on, it shows which ' +
        'devices are online, how busy, and which is best for your programs.';
  }

  // The new file's settings, for the setup's preview: as QBuddy's host writes them.
  function previewLines(changes) {
    const lines = ['[goal]'];
    for (const [key, value] of Object.entries(changes.goal)) if (value !== null) lines.push(`${key} = ${tomlValue(value)}`);
    lines.push('', '[build]');
    if (changes.build.run) lines.push(`run = ${tomlValue(changes.build.run)}`);
    return lines;
  }

  // Makes the form in ROOT work: CONTEXT is {described, live, mode, post(message), onChange(state)}. POST gets
  // {do: 'saveGoal', changes, digest, mode}, {do: 'cancelGoal'}, {do: 'openGoalFile'} and {do: 'rankDevices'}.
  // Returns {state(), setLive(live)}.
  function wire(root, context) {
    const form = root.querySelector('form.qb-goal');
    if (!form) return null;
    const setup = context.mode === 'setup';
    let live = context.live || null;
    const before = setup ? { run: [], drop: [] } : initial(context.described);
    // The files chosen, in the order the file lists them, and those chosen now after them.
    const kept = (listed, checked) => listed.filter((r) => checked.includes(r)).concat(checked.filter((r) => !listed.includes(r)));
    const field = (name) => form.querySelector(`[data-field="${name}"]`);
    const values = () => {
      const select = field('device');
      const device = select.value === OTHER ? field('deviceOther').value.trim() : select.value;
      const want = form.querySelector('input[name="qb-want"]:checked');
      return {
        device, accuracy: field('accuracy').value, budget: field('budget') ? field('budget').value : '',
        deadline: field('deadline') ? field('deadline').value : '', want: want ? want.value : '',
        run: kept(before.run, [...form.querySelectorAll('input[data-run]')].filter((c) => c.checked).map((c) => c.dataset.run)),
        drop: before.drop,
      };
    };
    const state = () => {
      const now = values();
      const { wrong } = parsed(now);
      const changes = changesOf(setup ? null : context.described, now);
      const editable = setup || context.described.editable !== false;
      return { values: now, wrong, changes, ok: editable && !Object.keys(wrong).length && anyChange(changes) };
    };
    const show = (selector, text) => {
      const at = form.querySelector(selector);
      if (!at) return;
      at.textContent = text || '';
      at.hidden = !text;
    };
    const update = () => {
      const now = state();
      const select = field('device');
      field('deviceOther').hidden = select.value !== OTHER;
      for (const pill of form.querySelectorAll('[data-preset]')) {
        pill.setAttribute('aria-pressed', String(Number(pill.dataset.preset) === Number(now.values.accuracy) &&
          String(now.values.accuracy).trim() !== ''));
      }
      for (const choice of form.querySelectorAll('.qb-choice')) {
        choice.classList.toggle('qb-on', choice.querySelector('input').checked);
      }
      const accuracyHint = form.querySelector('[data-hint="accuracy"]');
      accuracyHint.textContent = now.wrong.accuracy || (setup && Number(now.values.accuracy) >= 0.1
        ? 'Rough is plenty for learning: QBuddy will not push costly error mitigation on you.'
        : 'The largest error you accept in a measured value. QBuddy picks error mitigation to reach it.');
      accuracyHint.classList.toggle('qb-wrong', Boolean(now.wrong.accuracy));
      field('accuracy').classList.toggle('qb-wrong', Boolean(now.wrong.accuracy));
      for (const name of ['budget', 'deadline']) {
        if (!field(name)) continue;
        show(`[data-hint="${name}"]`, now.wrong[name]);
        form.querySelector(`[data-hint="${name}"]`).classList.add('qb-wrong');
        field(name).classList.toggle('qb-wrong', Boolean(now.wrong[name]));
      }
      const runHint = form.querySelector('[data-hint="run"]');
      runHint.textContent = now.wrong.run || 'QBuddy runs these in its sandbox, with IBM replaced, to find the programs they make.';
      runHint.classList.toggle('qb-wrong', Boolean(now.wrong.run));
      const other = otherDevices(context.described, live, now.values.device, now.values.run);
      const warn = now.wrong.device ? now.wrong.device
        : other.length ? other.map((o) => `${o.files.slice(0, 2).join(', ')}${o.files.length > 2 ? ` and ${o.files.length - 2} more` : ''} ` +
          `compile${o.files.length === 1 ? 's' : ''} for ${o.device}`).join('; ') +
          `. With the goal on ${now.values.device}, QBuddy says each such program is for another device: change the code too.` : '';
      show('[data-warn="device"]', warn);
      const offline = form.querySelector('[data-offline]');
      const offlineNow = now.wrong.device ? '' : unavailableHtml(live, now.values.device);
      if (offline && offline.dataset.shown !== offlineNow) {
        offline.innerHTML = offlineNow;
        offline.dataset.shown = offlineNow;
        offline.hidden = !offlineNow;
      }
      const rank = form.querySelector('[data-rank]');
      const rankNow = rankingHtml(live, now.values.device);
      if (rank.dataset.shown !== rankNow) {
        rank.innerHTML = rankNow;
        rank.dataset.shown = rankNow;
        rank.hidden = !rankNow;
      }
      const effects = form.querySelector('.qb-effects');
      const lines = setup ? (Object.keys(now.wrong).length ? [] : previewLines(now.changes))
        : (Object.keys(now.wrong).length ? [] : effectsOf(context.described, now.changes, live));
      effects.hidden = !lines.length;
      effects.querySelector('ul').innerHTML = setup
        ? `<li><pre>${escapeHtml(lines.join('\n'))}</pre></li>`
        : lines.map((line) => `<li>${escapeHtml(line)}</li>`).join('');
      const save = form.querySelector('[data-act="save"]');
      if (save) save.disabled = !now.ok;
      if (context.onChange) context.onChange(now);
    };
    form.addEventListener('input', update);
    form.addEventListener('change', update);
    form.addEventListener('click', (event) => {
      const use = event.target.closest('[data-use]');
      if (use) {
        const select = field('device');
        if ([...select.options].some((o) => o.value === use.dataset.use)) select.value = use.dataset.use;
        update();
        return;
      }
      const preset = event.target.closest('[data-preset]');
      if (preset) {
        field('accuracy').value = preset.dataset.preset;
        update();
        return;
      }
      const act = event.target.closest('[data-act]');
      if (!act || act.dataset.act === 'save') return;
      event.preventDefault();
      if (act.dataset.act === 'cancel') context.post({ do: 'cancelGoal' });
      if (act.dataset.act === 'open') context.post({ do: 'openGoalFile' });
      if (act.dataset.act === 'rank') context.post({ do: 'rankDevices' });
    });
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const now = state();
      if (!now.ok) return;
      context.post({ do: 'saveGoal', changes: now.changes, digest: setup ? 'none' : context.described.digest || 'none',
        mode: setup ? 'setup' : 'goal' });
    });
    update();
    return {
      state,
      // New devices from the watch: the choices are made again, the device chosen kept.
      setLive(next) {
        live = next;
        const select = field('device');
        const chosen = select.value === OTHER ? field('deviceOther').value.trim() : select.value;
        const choices = deviceChoices(context.described, live, chosen);
        select.innerHTML = choices.map((c) => `<option value="${escapeHtml(c.name)}"${c.name === chosen ? ' selected' : ''}>` +
          `${escapeHtml(c.label)}</option>`).join('') + `<option value="${OTHER}">Another device…</option>`;
        if (!choices.some((c) => c.name === chosen)) select.value = OTHER;
        show('[data-hint="device"]', deviceHintOf(live));
        update();
      },
    };
  }

  return { PRESETS, WANTS, OTHER, KNOWN, escapeHtml, initial, setupValues, defaultDevice, unavailable, unavailableHtml,
    parsed, changesOf, anyChange, effectsOf, deviceChoices, otherDevices, fileNote, formHtml, previewLines, wire,
    shareOf, rankingHtml };
}

const api = goalForm();
// The same code, for VS Code's webview to run: it defines `goalForm` there.
api.script = () => `const goalForm = (${goalForm.toString()})();`;
module.exports = api;
