'use strict';
// How an item is shown: the hover's short card, and the panel's whole card; and how a job is: the question that
// sends it, its state, and what it measured beside what was predicted. QBuddy's own words (the headline, the check)
// and the model's (the card's fields) are both escaped: the only links are the ones made here. What a job's question
// says is QBuddy's own figures, never a card's text.

const NAMES = { correctness: 'Correctness', size: 'Size', idle: 'Idle time', light_cone: 'Light cone', cost: 'Cost' };
const FIELDS = [
  ['saw', 'What QBuddy saw'], ['change', 'The change'], ['effect', 'What it should do'],
  ['evidence', 'Evidence'], ['cost', 'What the change costs to run'], ['risk', 'What could go wrong'],
];

// Who is paid for a card, said wherever money is shown: the provider of the model that writes it, as the watch names
// it, on the developer's own key; or no one, for a model served on the developer's own machine (the watch's
// ON_THIS_MACHINE, decision 0023). QBuddy itself charges nothing. Running a program on IBM's hardware is apart: it
// uses the developer's IBM plan.
const ON_THIS_MACHINE = 'no one: the model runs on this machine';

function whoIsPaid(provider) {
  const name = typeof provider === 'string' && provider.trim() ? provider.trim() : 'your model provider';
  if (name === ON_THIS_MACHINE) {
    return 'Cards are written by a model served on this machine: no one is paid for them. QBuddy itself charges nothing.';
  }
  return `Cards are billed by ${name} to your own API key, for the model that writes them. QBuddy itself charges nothing.`;
}

// Today's spend on cards, and the limit: the status bar's line and the panel's.
function moneyLine(spend) {
  if (!spend) return '';
  return `Today's cards: $${spend.spent.toFixed(2)}` + (spend.limit ? ` of $${spend.limit.toFixed(2)}` : '');
}

function escapeMarkdown(text) {
  return String(text == null ? '' : text).replace(/[\\`*_{}[\]()#+\-.!|<>~&:]/g, '\\$&').replace(/\s*\r?\n\s*/g, ' ');
}

function escapeHtml(text) {
  const named = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  return String(text == null ? '' : text).replace(/[&<>"']/g, (c) => named[c]);
}

function analyserName(analyser) {
  return NAMES[analyser] || String(analyser || 'Finding');
}

function headline(item) {
  return (item.card && item.card.headline) || item.finding.headline || item.finding.says || item.kind || 'A finding';
}

// finding: nothing asked yet; writing: the model is writing the card; written; failed.
function stage(item) {
  if (!item.card) return 'finding';
  if (item.card.standing === 'asked') return 'writing';
  if (item.card.standing === 'written') return 'written';
  return 'failed';
}

function canApply(item) {
  return Boolean(item.proposal && ['proposed', 'undone'].includes(item.proposal.standing) && !item.proposal.answered);
}

function shorten(text, most) {
  return text.length <= most ? text : text.slice(0, most - 1) + '…';
}

// The card's edit in one line: the words that differ, widened to whole words; or how many lines it changes.
function editLine(cardText) {
  if (!cardText || typeof cardText.old !== 'string' || typeof cardText.new !== 'string') return null;
  const before = cardText.old.replace(/\s+$/, '');
  const after = cardText.new.replace(/\s+$/, '');
  const linesBefore = before.split('\n').length;
  const linesAfter = after.split('\n').length;
  if (linesBefore > 1 || linesAfter > 1) {
    if (after === '') return `removes ${linesBefore} lines`;
    if (before === '') return `adds ${linesAfter} lines`;
    return `replaces ${linesBefore} line${linesBefore === 1 ? '' : 's'} with ${linesAfter}`;
  }
  let start = 0;
  while (start < before.length && start < after.length && before[start] === after[start]) start += 1;
  let endBefore = before.length;
  let endAfter = after.length;
  while (endBefore > start && endAfter > start && before[endBefore - 1] === after[endAfter - 1]) {
    endBefore -= 1;
    endAfter -= 1;
  }
  const word = /[\w.=]/;
  while (start > 0 && word.test(before[start - 1])) start -= 1;
  while (endBefore < before.length && word.test(before[endBefore])) {
    endBefore += 1;
    endAfter += 1;
  }
  const from = shorten(before.slice(start, endBefore).trim(), 60);
  const to = shorten(after.slice(start, endAfter).trim(), 60);
  if (!from && !to) return null;
  if (!from) return `adds ${to}`;
  if (!to) return `removes ${from}`;
  return `${from} → ${to}`;
}

// The edit that a yes writes, in one line, from QBuddy's own diff of it: the card's text is only the model's
// word. Before the edit is checked, there is no diff, and nothing is said.
function diffLine(diff) {
  if (typeof diff !== 'string') return null;
  const removed = [];
  const added = [];
  for (const line of diff.split('\n')) {
    if (line.startsWith('---') || line.startsWith('+++')) continue;
    if (line.startsWith('-')) removed.push(line.slice(1));
    else if (line.startsWith('+')) added.push(line.slice(1));
  }
  if (!removed.length && !added.length) return null;
  return editLine({ old: removed.join('\n'), new: added.join('\n') });
}

// QBuddy's own check of the edit, in one line.
function checkLine(proposal) {
  if (!proposal) return null;
  if (proposal.answered === 'yes' && ['proposed', 'undone'].includes(proposal.standing)) return 'Writing the edit…';
  if (proposal.answered === 'undo' && proposal.standing === 'applied') return 'Putting the file back as it was…';
  switch (proposal.standing) {
    case 'checking': return 'Checking the edit in the sandbox…';
    case 'not_proposed': return `QBuddy did not propose this edit: ${proposal.why || 'it could not be checked'}`;
    case 'applying': return 'Writing the edit…';
    case 'applied': return 'QBuddy wrote this edit';
    case 'undoing': return 'Putting the file back as it was…';
    case 'undone': return 'Undone: the file is as it was before the edit. Apply writes the edit again';
    case 'refused': return `Not written: ${proposal.why || ''}`;
    case 'declined': return 'You said no to this edit';
    case 'void': return 'The code has moved on; this edit no longer applies';
    case 'proposed': {
      const evidence = Array.isArray(proposal.evidence) ? proposal.evidence : [];
      const parts = [];
      const same = evidence.find((e) => e && e.analyser === 'equivalence');
      if (same && same.equivalent === true && same.strength === 'proven') parts.push('✓ Proven the same');
      else if (same && same.equivalent === false) parts.push('✗ Not the same program');
      else parts.push('Not shown to be the same');
      const noise = evidence.find((e) => e && e.analyser === 'noise');
      const read = noise && /fidelity to the ideal outcomes ([0-9.]+) before, ([0-9.]+) after/.exec(noise.says || '');
      if (read) parts.push(`fidelity ${read[1]} → ${read[2]} (simulated)`);
      return parts.join(' · ');
    }
    default:
      return null;
  }
}

// The hover's markdown. LINKS holds the command links for this item: {apply, more, dismiss}. With WITHHEADLINE
// false the headline is left out, for an editor that shows it already as the underline's message.
function hover(item, links, limitReached, withHeadline = true) {
  const title = `**QBuddy · ${escapeMarkdown(analyserName(item.analyser))}**`;
  const lines = [withHeadline ? `${title} — ${escapeMarkdown(headline(item))}` : title];
  const now = stage(item);
  if (now === 'finding' && limitReached) lines.push('_The daily limit on cards is reached: no card is being written._');
  if (now === 'writing') lines.push('_QBuddy is writing a card…_');
  if (now === 'failed') lines.push('_The card could not be written._');
  if (now === 'written') {
    const text = item.card.card_text || {};
    if (text.short) lines.push(escapeMarkdown(text.short));
    const edit = item.proposal ? diffLine(item.proposal.diff) : null;
    if (edit) lines.push('`' + edit.replace(/`/g, "'") + '`');
    const check = checkLine(item.proposal);
    if (check) lines.push(escapeMarkdown(check));
  }
  const actions = [];
  if (canApply(item)) actions.push(`[Apply](${links.apply})`);
  if (now === 'written') actions.push(`[Show more](${links.more})`);
  if (item.card && now !== 'writing') actions.push(`[Dismiss](${links.dismiss})`);
  if (actions.length) lines.push(actions.join(' · '));
  return lines.join('\n\n');
}

function placeName(where) {
  if (!where) return '';
  return where.cell === null ? `${where.file}:${where.line}` : `${where.file}, cell ${where.cell}, line ${where.line}`;
}

// ------------------------------------------------------------------ jobs

function seconds(value) {
  if (typeof value !== 'number' || !isFinite(value)) return '?';
  return value >= 10 || Number.isInteger(value) ? String(Math.round(value * 10) / 10) : value.toFixed(1);
}

function fidelity(value) {
  return typeof value === 'number' && isFinite(value) ? value.toFixed(3) : '?';
}

// "2026-12-14T17:17:35Z" as "14 Dec 2026, 17:17 UTC".
function when(iso) {
  const date = new Date(String(iso || ''));
  if (isNaN(date.getTime())) return String(iso || 'an unknown time');
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const two = (n) => String(n).padStart(2, '0');
  return `${date.getUTCDate()} ${months[date.getUTCMonth()]} ${date.getUTCFullYear()}, ` +
    `${two(date.getUTCHours())}:${two(date.getUTCMinutes())} UTC`;
}

// Which figures a prediction was made under, in words.
function figuresPhrase(figures, device) {
  const source = figures && (figures.source || figures);
  if (source === 'reported') {
    return `the figures IBM reported for ${device || 'the device'}` +
      (figures.last_update_date ? `, last updated ${when(figures.last_update_date)}` : '');
  }
  if (source === 'snapshot') {
    return 'the figures of the fake device in qiskit-ibm-runtime' +
      (figures.last_update_date ? `, from ${when(figures.last_update_date).split(',')[0]}` : '');
  }
  return null;
}

// What QBuddy predicted for a job's program: each item's fidelity, or why it was not predicted.
function predictedLine(predicted) {
  if (!Array.isArray(predicted) || !predicted.length) return null;
  const said = predicted.slice(0, 3).map((item) => (typeof item.fidelity === 'number'
    ? `${predicted.length > 1 ? `item ${item.item}: ` : ''}fidelity ${fidelity(item.fidelity)}` +
      (item.method ? ` (${item.method === 'exact' ? 'computed exactly' : `${item.method} error model`})` : '')
    : `${predicted.length > 1 ? `item ${item.item}: ` : ''}not predicted`));
  return said.join('; ') + (predicted.length > 3 ? `; and ${predicted.length - 3} more` : '');
}

// The question that sends a job, as a modal dialog asks it: {message, detail}. Only QBuddy's own figures.
function offerMessage(job, window) {
  const device = job.device || 'the device';
  const lines = [];
  lines.push(`QPU time: about ${seconds(job.estimate_s)} s, from your own IBM plan. IBM stops the job at ` +
    `${seconds(job.ceiling_s)} s, the ceiling, if it runs that long.`);
  const predicted = predictedLine(job.predicted);
  const under = figuresPhrase(job.predicted_figures, device);
  lines.push(predicted ? `Predicted: ${predicted}${under ? `, under ${under}` : ''}.`
    : 'QBuddy has no prediction for this program.');
  if (predicted && job.predicted_figures && job.predicted_figures.source === 'snapshot') {
    lines.push(`QBuddy did not have the figures IBM reports for ${device} now. The fake device's are older, and ` +
      'predictions under them have been too good: the error measured about twice the predicted.');
  }
  if (typeof job.device_online === 'boolean' || typeof job.queue_length === 'number') {
    lines.push(`${device}: ${job.device_online === false ? 'offline' : 'online'}` +
      (typeof job.queue_length === 'number' ? `, ${job.queue_length} job${job.queue_length === 1 ? '' : 's'} waiting` : '') + '.');
  }
  const w = job.window || window;
  if (w && typeof w.ceiling_s === 'number') {
    lines.push(`Of the ${seconds(w.ceiling_s)} s of QPU time you allow QBuddy in 28 days: ${seconds(w.used_s)} s used, ` +
      `${seconds(w.reserved_s)} s held for jobs whose final QPU time IBM has not given, ${seconds(w.left_s)} s left.`);
  }
  lines.push('QBuddy itself charges nothing.');
  return { message: `Send ${job.entry || 'this program'} to IBM's ${device}?`, detail: lines.join('\n\n') };
}

// A job's state in a few words.
function jobState(job) {
  const why = job.why ? `: ${job.why}` : '';
  switch (job.standing) {
    case 'offered': return 'offered, waiting for your answer';
    case 'submitting': return 'being sent to IBM';
    case 'submitted': {
      const status = String(job.status || '').toLowerCase();
      if (status === 'queued') return 'queued at IBM';
      if (status === 'running') return 'running at IBM';
      return status ? `at IBM, ${status}` : 'sent to IBM';
    }
    case 'unsettled': return 'sent; QBuddy is asking IBM whether it has it';
    case 'completed': return Array.isArray(job.compared) || job.measured ? 'completed' : 'completed; reading the results';
    case 'failed': return `failed at IBM${why}`;
    case 'cancelled': return `cancelled at IBM${why}`;
    case 'not_submitted': return `not sent${why}`;
    case 'declined': return 'you said no';
    case 'void': return 'the code moved on; never sent';
    default: return String(job.standing || 'unknown');
  }
}

// What a job measured beside what was predicted, in one line; null before it is measured.
function resultLine(job) {
  const rows = Array.isArray(job.compared) ? job.compared : [];
  if (rows.length) {
    const row = rows[0];
    const ratio = typeof row.error_ratio === 'number' ? `error ${row.error_ratio.toFixed(2)}× the predicted` : null;
    return [`measured ${fidelity(row.measured)}`, `predicted ${fidelity(row.predicted)}`, ratio,
      row.right ? 'right' : 'not right'].filter(Boolean).join(' · ') +
      (rows.length > 1 ? ` (item ${row.item}; ${rows.length} items)` : '');
  }
  const measured = job.measured;
  if (measured && measured.failed) return `results not read: ${measured.failed}`;
  if (measured && Array.isArray(measured.items) && measured.items.length) {
    return `measured ${fidelity(measured.items[0].fidelity)}; no prediction to compare it with`;
  }
  return null;
}

// What a notice says when a job is measured.
function measuredNotice(job) {
  const rows = Array.isArray(job.compared) ? job.compared : [];
  const used = typeof job.usage_s === 'number' ? ` It used ${seconds(job.usage_s)} s of QPU time.` : '';
  const head = `QBuddy: ${job.entry || 'the job'} on ${job.device || 'IBM'}`;
  // A reason that ends its own sentence, as a library's error may, is not given a second full stop.
  if (!rows.length) return `${head}: ${(resultLine(job) || 'measured').replace(/[.\s]+$/, '')}.${used}`;
  const row = rows[0];
  const ratio = typeof row.error_ratio === 'number' ? `${row.error_ratio.toFixed(2)}×` : 'an unknown multiple of';
  return `${head} measured ${fidelity(row.measured)}, against ${fidelity(row.predicted)} predicted` +
    (rows.length > 1 ? ` for item ${row.item} of ${rows.length}` : '') + `: the error was ${ratio} the predicted, ` +
    (rows.every((r) => r.right) ? 'within' : 'outside') + ` QBuddy's factor of two.${used}`;
}

// The lenses at a program, each {title, act}: what can be done there (act 'answer' or 'run'), or the job's state;
// and its last result (act 'show'). OFF: why jobs cannot be offered in this watch, though hardware was asked for.
function lenses(job, device, hardware, gettingFigures = false, off = null) {
  const found = [];
  const on = device || 'IBM';
  if (job && job.standing === 'offered') {
    found.push({ title: `$(question) Offered on ${on}: about ${seconds(job.estimate_s)} s · answer…`, act: 'answer' });
  } else if (job && ['submitting', 'submitted', 'unsettled'].includes(job.standing)) {
    found.push({ title: `$(sync~spin) ${jobState(job)}`, act: 'show' });
  } else if (hardware && gettingFigures) {
    found.push({ title: `$(sync~spin) Getting the figures IBM reports for ${on}, to predict under them…`, act: 'show' });
  } else if (hardware) {
    found.push({ title: `$(play) Run on ${on}…`, act: 'run' });
  } else if (off) {
    found.push({ title: `$(info) Jobs are off: ${off}`, act: 'show' });
  }
  const line = job && job.standing === 'completed' && resultLine(job);
  if (line) found.push({ title: `$(graph) Last on ${on}: ${line}`, act: 'show' });
  return found;
}

// The project's prediction accuracy, in words: as filed with each job, and under the figures of when it was sent.
function accuracyLine(accuracy) {
  if (!accuracy || !accuracy.all || !accuracy.all.predictions) return null;
  const part = (stat) => `${stat.right} of ${stat.predictions}` + (Array.isArray(stat.interval)
    ? ` (95% interval ${Math.round(stat.interval[0] * 100)}% to ${Math.round(stat.interval[1] * 100)}%)` : '');
  let line = `Predictions right: ${part(accuracy.all)} as filed with each job`;
  if (accuracy.sent && accuracy.sent.all && accuracy.sent.all.predictions) {
    line += `; ${part(accuracy.sent.all)} under the figures IBM reported when each job was sent`;
  }
  return line + '. Right is the measured error within a factor of two of the predicted.';
}

// The panel's jobs: those sent or still to answer, newest first. An offer declined, or void, never ran: it is left
// out.
function jobsHtml(jobs, accuracy, hardware, off = null) {
  const said = accuracyLine(accuracy);
  const rows = jobs.filter((job) => !['declined', 'void'].includes(job.standing)).slice(0, 30).map((job) => {
    const name = escapeHtml(job.job);
    const result = resultLine(job);
    const under = figuresPhrase(job.predicted_figures || (job.compared && job.compared[0] && job.compared[0].figures),
      job.device);
    const buttons = job.standing === 'offered'
      ? `<div class="actions"><button data-do="send" data-job="${name}">Send to IBM…</button>` +
        `<button data-do="decline" data-job="${name}" class="secondary">Don't send</button></div>` : '';
    return `<li class="job ${escapeHtml(job.standing || '')}"><span class="name">${escapeHtml(job.entry || 'A program')}</span>
on ${escapeHtml(job.device || 'IBM')} · ${escapeHtml(jobState(job))}
<span class="place">estimate ${escapeHtml(seconds(job.estimate_s))} s · ceiling ${escapeHtml(seconds(job.ceiling_s))} s` +
      (typeof job.usage_s === 'number' ? ` · used ${escapeHtml(seconds(job.usage_s))} s` : '') + `</span>
${result ? `<span class="result">${escapeHtml(result)}</span>` : ''}
${under ? `<span class="place">predicted under ${escapeHtml(under)}</span>` : ''}${buttons}</li>`;
  }).join('\n');
  const empty = hardware ? 'No jobs yet. Use "Run on …" above a program to be offered one.'
    : off ? `QBuddy: Hardware is on, but jobs are off until this is done: ${off}. The programs are read all the same.`
      : 'No jobs yet. Jobs are offered with QBuddy: Hardware on.';
  return `<h2 id="jobs">Jobs on IBM's hardware</h2>
${said ? `<p class="accuracy">${escapeHtml(said)}</p>` : ''}
${rows ? `<ul class="jobs">${rows}</ul>` : `<p class="quiet">${escapeHtml(empty)}</p>`}
<p class="quiet">Each job uses QPU time from your own IBM plan, and is sent only after your yes. QBuddy itself charges nothing.</p>`;
}

// The panel's content, with no page around it: every item, the whole of the one chosen, the project's jobs and the
// day's spend. Everything in it is escaped, and each button says what it does in data-do. VS Code's panel shows it in
// a page of its own (panelHtml), and JupyterLab's side panel as it is.
function panelBody(items, chosen, spend, jobs = null) {
  const rows = items.map((item) => {
    const now = stage(item);
    const mark = now === 'written' ? (canApply(item) ? 'edit' : 'card') : now;
    return `<li class="${item.severity}${item.id === chosen ? ' chosen' : ''}" data-do="choose" data-item="${escapeHtml(item.id)}">
<span class="name">${escapeHtml(analyserName(item.analyser))}</span> ${escapeHtml(headline(item))}
<span class="place">${escapeHtml(placeName(item.where))} · ${escapeHtml(mark)}</span></li>`;
  }).join('\n');
  const item = items.find((i) => i.id === chosen) || items.find((i) => i.card && i.card.standing === 'written');
  let whole = items.length ? '<p class="quiet">Choose a finding above to see all of it.</p>'
    : '<p class="quiet">Nothing to show yet. Findings appear here as the code is read.</p>';
  if (item) {
    const text = (item.card && item.card.card_text) || {};
    const fields = FIELDS.filter(([key]) => text[key]).map(([key, label]) =>
      `<h3>${escapeHtml(label)}</h3><p>${escapeHtml(text[key])}</p>`).join('\n');
    const proposal = item.proposal || {};
    const evidence = (Array.isArray(proposal.evidence) ? proposal.evidence : [])
      .filter((e) => e && e.says).map((e) => `<li>${escapeHtml(e.says)}</li>`).join('');
    const card = item.card ? escapeHtml(item.card.card) : '';
    whole = `<h2>${escapeHtml(analyserName(item.analyser))} · ${escapeHtml(headline(item))}</h2>
<p class="place">${escapeHtml(placeName(item.where))}</p>
${text.short ? `<p class="short">${escapeHtml(text.short)}</p>` : ''}
${checkLine(item.proposal) ? `<p class="check">${escapeHtml(checkLine(item.proposal))}</p>` : ''}
<div class="actions">
${canApply(item) ? `<button data-do="apply" data-card="${card}">Apply the edit</button>` : ''}
<button data-do="reveal" data-item="${escapeHtml(item.id)}">Go to the code</button>
${item.card && stage(item) !== 'writing' ? `<button data-do="dismiss" data-card="${card}" class="secondary">Dismiss</button>` : ''}
</div>
${proposal.diff ? `<h3>The edit</h3><pre>${escapeHtml(proposal.diff)}</pre>` : ''}
${evidence ? `<h3>QBuddy's check</h3><ul>${evidence}</ul>` : ''}
${fields || `<p>${escapeHtml(item.finding.says || '')}</p>`}`;
  }
  const spent = spend && spend.off ? `Cards are off until this is done: ${spend.off}.`
    : spend ? `${moneyLine(spend)}. ${whoIsPaid(spend.provider)}` : '';
  return `<ul class="items">${rows}</ul>
<section>${whole}</section>
${jobs ? `<section>${jobsHtml(jobs.list || [], jobs.accuracy, jobs.hardware, jobs.off)}</section>` : ''}
<footer>${escapeHtml(spent)}</footer>`;
}

// ------------------------------------------------------------------ the panel's tabs (VS Code)

const TABS = [['findings', 'Findings'], ['goal', 'Goal'], ['cards', 'Cards & hardware']];

function tabsHtml(tab) {
  return `<nav class="tabs" role="tablist">${TABS.map(([id, label]) => `<button type="button" role="tab" ` +
    `aria-selected="${id === tab}" data-do="tab" data-tab="${id}">${escapeHtml(label)}</button>`).join('')}</nav>`;
}

// Why the goal of a project is not taken, above its findings: nothing is read until it is fixed.
function goalProblemHtml(problems) {
  if (!problems || !problems.length) return '';
  return `<div class="qb-banner" role="alert"><strong>The goal has a problem.</strong> Nothing is read until it is ` +
    `fixed.<ul>${problems.map((p) => `<li>${escapeHtml(p)}</li>`).join('')}</ul>` +
    '<button type="button" data-do="tab" data-tab="goal">Edit the goal</button></div>';
}

function seconds0(value) {
  return typeof value === 'number' && isFinite(value) ? String(Math.round(value)) : '?';
}

// The two providers the tab offers by name, each with the model `qbuddy model PROVIDER` chooses. Any other, such as a
// model served on this machine, is chosen in a terminal with `qbuddy model`, and shown here as it was chosen.
const PROVIDERS = [['anthropic', 'Anthropic'], ['openai', 'OpenAI']];

// The Cards & hardware tab. INFO: {spend, model: what `qbuddy model` printed, or null; hardware: {on, ceiling_s,
// used_s, reserved_s, key_kept, instance_set}, as `qbuddy hardware` printed them, the instance itself left out;
// needs: {cards: [what doctor says is missing], jobs: […]}, or null while it is not known}. Keys are never typed
// here: a button opens a terminal where QBuddy asks for each, and does not show it.
function cardsTabHtml(info) {
  const spend = info.spend;
  // The limit as it is set (INFO.limit: dollars, or null for none), which a watch takes as it starts; from a QBuddy
  // that does not say, the limit the running watch has.
  const limit = typeof info.limit === 'number' ? info.limit : info.limit === null ? 0 : spend && spend.limit ? spend.limit : 0;
  // Why the watch asks for no card though one is set up to be: said here, where the limit is.
  const cardsLine = spend && spend.off ? `Cards are off until this is done: ${spend.off}.`
    : spend ? `${moneyLine(spend)}.` : 'Cards are off: no card is asked for by itself.';
  const limits = [[0, 'Off'], [1, '$1'], [2, '$2'], [5, '$5']];
  const custom = limit && !limits.some(([v]) => v === limit);
  const pills = limits.map(([value, label]) => `<button type="button" class="qb-pill" data-do="limit" ` +
    `data-value="${value}" aria-pressed="${value === limit}">${label}</button>`).join('') +
    `<button type="button" class="qb-pill" data-do="limit" data-value="other" aria-pressed="${Boolean(custom)}">` +
    `${custom ? `$${limit.toFixed(2)}` : 'Other…'}</button>`;
  const model = info.model;
  const provider = (model && model.provider_name) || (spend && spend.provider) || null;
  const local = Boolean(model && model.provider_name === ON_THIS_MACHINE);
  const kept = model && (model.key_kept || local);
  const suggested = (model && model.suggested) || {};
  // The provider's own model is the one pressed; another model of the same provider is said beside the two.
  const offered = PROVIDERS.filter(([id]) => typeof suggested[id] === 'string');
  const chooser = offered.map(([id, name]) => `<button type="button" class="qb-pill" data-do="provider" ` +
    `data-value="${id}" aria-pressed="${Boolean(model && model.provider === id && model.model === suggested[id])}">` +
    `${escapeHtml(name)} <span>${escapeHtml(suggested[id])}</span></button>`).join('');
  const other = model && !offered.some(([id]) => model.provider === id && model.model === suggested[id])
    ? `<span>${escapeHtml(`${model.model} · ${provider}`)}</span>` : '';
  const who = local ? '' : (PROVIDERS.find(([id]) => model && model.provider === id) || [null, provider || 'the provider'])[1];
  const keyLine = !model ? '' : local ? 'Served on this machine: no key is needed.'
    : kept ? `A key is kept for ${who}.` : `No key is kept for ${who} yet.`;
  const needs = info.needs || null;
  const still = (list) => (list && list.length ? `<span class="quiet qb-warn-text">Still needed: ` +
    `${escapeHtml(list.join('; '))}.</span>` : '');
  const cardsButton = !model || local ? '' : `<button type="button" class="${kept ? 'secondary' : ''}" data-do="setup" ` +
    `data-value="cards">${kept ? `Change ${escapeHtml(who)}’s key…` : `Keep ${escapeHtml(who)}’s key…`}</button>`;
  const hw = info.hardware || {};
  const ceiling = typeof hw.ceiling_s === 'number' && hw.ceiling_s > 0 ? hw.ceiling_s : null;
  const ready = Boolean(ceiling && hw.key_kept !== false && hw.instance_set !== false);
  const used = (hw.used_s || 0) + (hw.reserved_s || 0);
  const share = ceiling ? Math.min(100, Math.round(100 * used / ceiling)) : 0;
  const meter = ceiling ? `<div class="qb-meter-line"><span>QPU time in any 28 days</span><span>${seconds0(hw.used_s)} s ` +
    `used${hw.reserved_s ? `, ${seconds0(hw.reserved_s)} s held` : ''} of ${seconds0(ceiling)} s · ` +
    `${seconds0(Math.max(0, ceiling - used))} s left</span></div><progress class="qb-meter" max="${ceiling}" ` +
    `value="${Math.min(used, ceiling)}" aria-label="QPU time used, ${share}% of the ceiling"></progress>` +
    '<p class="quiet">Each job is sent only after your yes, and never past this ceiling. It uses QPU time from your own ' +
    'IBM plan; QBuddy itself charges nothing.</p>' : '';
  const missing = [hw.key_kept === false ? 'your IBM Quantum key' : null,
    hw.instance_set === false ? 'your instance’s CRN' : null, ceiling ? null : 'a ceiling of QPU time'].filter(Boolean);
  const setUp = ready ? '' : `<p class="quiet">Jobs stay off until QBuddy has ` +
    `${escapeHtml(missing.length > 1 ? `${missing.slice(0, -1).join(', ')} and ${missing[missing.length - 1]}`
      : missing[0] || 'your IBM Quantum key, your instance’s CRN and a ceiling of QPU time')}. It asks for each in a ` +
    'terminal; the free Open Plan is enough.</p>';
  const jobsButton = ready ? '<span class="quiet">To change them, in a terminal: <code>qbuddy key ibm</code> · ' +
    '<code>qbuddy hardware --instance CRN --ceiling SECONDS</code></span>'
    : '<button type="button" data-do="setup" data-value="jobs">Set up IBM’s hardware…</button>';
  const buildButton = needs && needs.build ? '<button type="button" data-do="setup" data-value="zunde">Build what ' +
    'cards and jobs run in…</button>' : '';
  return `<section class="qb-tab"><h2>Cards</h2>
<p class="quiet">${escapeHtml(whoIsPaid(provider))}</p>
<div class="qb-field"><span class="qb-label">Daily limit</span><div class="qb-row">${pills}</div>
<span class="quiet${spend && spend.off ? ' qb-warn-text' : ''}">${escapeHtml(cardsLine)}</span></div>
<div class="qb-field"><span class="qb-label">Written by</span>
${model ? `<div class="qb-row">${chooser}</div>${other}` : '<span class="quiet">Reading…</span>'}
${keyLine ? `<span class="quiet ${kept ? 'qb-ok' : 'qb-warn-text'}">${escapeHtml(keyLine)}</span>` : ''}
${needs ? still(needs.cards) : ''}
<div class="qb-row">${cardsButton}${buildButton}</div>
<span class="quiet">You pay the provider you choose, on your own key. Another model, or one served on this machine: <code>qbuddy model</code> in a terminal.</span></div>
<hr>
<div class="qb-row qb-between"><h2>Jobs on IBM's hardware</h2><button type="button" class="qb-switch" role="switch"
 aria-checked="${Boolean(hw.on)}" aria-label="Jobs on IBM's hardware" data-do="hardware"${ready ? '' : ' disabled'}><span></span></button></div>
${meter}${setUp}
${needs && ready ? still(needs.jobs) : ''}
<div class="qb-row">${jobsButton}</div>
<div class="qb-keys">Keys are typed in a terminal QBuddy opens, where they are not shown, and kept in zunde's vault: never here.</div>
</section>`;
}

// The panel: every item, and the whole of the one chosen; and the project's jobs. With PARTS, {tab, goal, cards,
// problems}, it has three tabs: findings, the goal form (PARTS.goal: {html, data, heading}) and Cards & hardware.
function panelHtml(items, chosen, spend, nonce, cspSource, jobs = null, focus = null, parts = null) {
  return `<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${cspSource} 'nonce-${nonce}'; script-src 'nonce-${nonce}';">
<style nonce="${nonce}">
body { font-family: var(--vscode-font-family); color: var(--vscode-foreground); padding: 0 12px; }
ul.items { list-style: none; padding: 0; margin: 0 0 16px; }
ul.items li { padding: 6px 8px; border-left: 3px solid var(--vscode-editorInfo-foreground); cursor: pointer; margin: 2px 0; }
ul.items li.error { border-left-color: var(--vscode-editorError-foreground); }
ul.items li.chosen, ul.items li:hover { background: var(--vscode-list-hoverBackground); }
.name { font-weight: 600; } .place, .quiet { color: var(--vscode-descriptionForeground); font-size: 0.9em; display: block; }
.short { font-size: 1.05em; } .check { font-weight: 600; }
pre { background: var(--vscode-textCodeBlock-background); padding: 8px; overflow-x: auto; }
button { background: var(--vscode-button-background); color: var(--vscode-button-foreground); border: none; padding: 4px 10px; margin-right: 6px; cursor: pointer; }
button.secondary { background: var(--vscode-button-secondaryBackground); color: var(--vscode-button-secondaryForeground); }
footer { color: var(--vscode-descriptionForeground); font-size: 0.9em; margin: 16px 0; }
ul.jobs { list-style: none; padding: 0; } ul.jobs li { padding: 6px 8px; margin: 2px 0; border-left: 3px solid var(--vscode-editorInfo-foreground); }
ul.jobs li.offered { border-left-color: var(--vscode-editorWarning-foreground); }
.result { display: block; font-weight: 600; } .accuracy { font-weight: 600; }
${parts ? TAB_STYLE : ''}
</style></head><body>
${parts ? tabsHtml(parts.tab) : ''}
${!parts || parts.tab === 'findings' ? (parts ? goalProblemHtml(parts.problems) : '') + panelBody(items, chosen, spend, jobs) : ''}
${parts && parts.tab === 'goal' ? parts.goal.html : ''}
${parts && parts.tab === 'cards' ? cardsTabHtml(parts.cards) : ''}
${parts && parts.tab === 'goal' && parts.goal.data ? `<script type="application/json" id="qb-goal-data">` +
  `${JSON.stringify(parts.goal.data).replace(/</g, '\\u003c')}</script>` : ''}
<script nonce="${nonce}">
const vscode = acquireVsCodeApi();
document.addEventListener('click', (e) => {
  const target = e.target.closest('[data-do]');
  if (target && !target.disabled) vscode.postMessage(Object.assign({}, target.dataset));
});
document.addEventListener('change', (e) => {
  const target = e.target.closest('select[data-choose]');
  if (target) vscode.postMessage({ do: target.dataset.choose, value: target.value });
});
${focus === 'jobs' ? "const jobs = document.getElementById('jobs'); if (jobs) jobs.scrollIntoView();" : ''}
${parts && parts.tab === 'goal' && parts.goal.data ? `${goalform.script()}
const data = JSON.parse(document.getElementById('qb-goal-data').textContent);
const form = goalForm.wire(document, { described: data.described, live: data.live, mode: data.mode,
  post: (m) => vscode.postMessage(m),
  onChange: (s) => vscode.postMessage({ do: 'goalDirty', dirty: goalForm.anyChange(s.changes) }) });
window.addEventListener('message', (e) => { if (form && e.data && e.data.type === 'live') form.setLive(e.data.live); });` : ''}
</script></body></html>`;
}

// The goal form and the tabs, in VS Code's colours.
const TAB_STYLE = `
nav.tabs { display: flex; gap: 4px; border-bottom: 1px solid var(--vscode-panel-border, #444); margin: 8px 0 14px; }
nav.tabs button { background: none; color: var(--vscode-descriptionForeground); border: none; border-bottom: 2px solid transparent;
  padding: 8px 10px 9px; margin: 0; }
nav.tabs button[aria-selected="true"] { color: var(--vscode-foreground); border-bottom-color: var(--vscode-focusBorder); }
.qb-banner { border: 1px solid var(--vscode-inputValidation-errorBorder, #be1100); background: var(--vscode-inputValidation-errorBackground, rgba(190,17,0,0.15));
  padding: 10px 12px; border-radius: 4px; margin: 0 0 14px; line-height: 1.45; }
.qb-banner ul { margin: 6px 0; padding-left: 18px; } .qb-banner button { margin-top: 4px; }
form.qb-goal, .qb-tab { display: flex; flex-direction: column; gap: 16px; max-width: 640px; line-height: 1.4; }
.qb-field { display: flex; flex-direction: column; gap: 6px; border: none; padding: 0; margin: 0; }
.qb-label { font-weight: 600; padding: 0; }
.qb-row { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; } .qb-between { justify-content: space-between; }
.qb-pair > .qb-field { flex: 1 1 180px; }
.qb-hint, .quiet { color: var(--vscode-descriptionForeground); font-size: 0.92em; }
.qb-wrong, .qb-hint.qb-wrong { color: var(--vscode-errorForeground); border-color: var(--vscode-inputValidation-errorBorder) !important; }
.qb-warn, .qb-warn-text { color: var(--vscode-editorWarning-foreground); font-size: 0.92em; } .qb-ok { color: var(--vscode-testing-iconPassed, #73c991); }
select, input[type="text"], input:not([type]), input[type="number"], input[type="date"] { background: var(--vscode-input-background);
  color: var(--vscode-input-foreground); border: 1px solid var(--vscode-input-border, #555); border-radius: 3px; padding: 4px 6px; font: inherit; }
select { max-width: 100%; } #qb-accuracy { width: 70px; } #qb-budget { width: 70px; }
.qb-pill { border-radius: 14px; border: 1px solid var(--vscode-input-border, #555); background: none; color: var(--vscode-foreground); padding: 4px 12px; margin: 0; }
.qb-pill[aria-pressed="true"] { background: var(--vscode-button-background); color: var(--vscode-button-foreground); border-color: var(--vscode-focusBorder); }
.qb-pill span { opacity: 0.75; }
.qb-choice { flex: 1 1 200px; display: flex; flex-direction: column; gap: 3px; padding: 10px 12px; border-radius: 5px; cursor: pointer;
  border: 1px solid var(--vscode-input-border, #555); background: var(--vscode-input-background); }
.qb-choice.qb-on { border-color: var(--vscode-focusBorder); } .qb-choice input { position: absolute; opacity: 0; }
.qb-choice span { color: var(--vscode-descriptionForeground); font-size: 0.92em; }
.qb-choice:focus-within { outline: 1px solid var(--vscode-focusBorder); }
.qb-file { display: flex; gap: 8px; align-items: center; min-height: 24px; } .qb-note { color: var(--vscode-descriptionForeground); font-size: 0.9em; }
.qb-effects { border: 1px solid var(--vscode-focusBorder); border-radius: 5px; padding: 10px 12px; }
.qb-effects ul { margin: 6px 0 0; padding-left: 18px; } .qb-effects pre { margin: 4px 0 0; }
.qb-offline { margin-top: 6px; } .qb-offline[hidden] { display: none; }
.qb-rank { margin-top: 8px; border: 1px solid var(--vscode-panel-border); border-radius: 5px; padding: 8px 10px; }
.qb-rank-head { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.qb-rank-table { width: 100%; border-collapse: collapse; margin: 6px 0; }
.qb-rank-table th { text-align: left; font-weight: 600; color: var(--vscode-descriptionForeground); padding: 2px 6px;
  border-bottom: 1px solid var(--vscode-panel-border); }
.qb-rank-table td { padding: 3px 6px; } .qb-rank-table tr.qb-best td { font-weight: 600; }
.qb-rank-table th:last-child, .qb-rank-table td:last-child { text-align: right; white-space: nowrap; }
.qb-actions { display: flex; gap: 8px; align-items: center; } .qb-actions a { margin-left: auto; color: var(--vscode-textLink-foreground); }
button:disabled { opacity: 0.5; cursor: default; }
.qb-switch { width: 40px; height: 22px; border-radius: 11px; padding: 0; position: relative; background: var(--vscode-input-border, #555); }
.qb-switch span { position: absolute; top: 3px; left: 3px; width: 16px; height: 16px; border-radius: 8px; background: var(--vscode-foreground); }
.qb-switch[aria-checked="true"] { background: var(--vscode-button-background); } .qb-switch[aria-checked="true"] span { left: 21px; }
.qb-meter-line { display: flex; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
progress.qb-meter { width: 100%; height: 6px; border: none; border-radius: 3px; background: var(--vscode-input-background); accent-color: var(--vscode-button-background); }
progress.qb-meter::-webkit-progress-bar { background: var(--vscode-input-background); border-radius: 3px; }
progress.qb-meter::-webkit-progress-value { background: var(--vscode-button-background); border-radius: 3px; }
.qb-tab h2 { margin: 0; } form.qb-goal[data-mode="setup"] .qb-effects ul { list-style: none; padding-left: 0; }
.qb-keys { padding: 10px 12px; border-radius: 5px; background: var(--vscode-textCodeBlock-background); font-size: 0.92em; }
hr { border: none; border-top: 1px solid var(--vscode-panel-border, #444); width: 100%; }
.qb-goal-head h2 { margin: 0; } .qb-goal-head p { margin: 4px 0 0; }
`;

const goalform = require('./goalform');

module.exports = {
  NAMES, escapeMarkdown, escapeHtml, analyserName, headline, stage, canApply, editLine, diffLine, checkLine, hover,
  placeName,
  panelHtml, panelBody, whoIsPaid, moneyLine,
  when, figuresPhrase, predictedLine, offerMessage, jobState, resultLine, measuredNotice, lenses, accuracyLine,
  jobsHtml, tabsHtml, goalProblemHtml, cardsTabHtml,
};
