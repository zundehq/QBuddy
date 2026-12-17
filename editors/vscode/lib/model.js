'use strict';
// What the editor shows, from the events `qbuddy watch` prints: one finding that matters, with its card and the
// check of the card's edit if there are any, for each program the project's code makes now; and the project's jobs on
// IBM's hardware, from the watch's events and from `qbuddy jobs`. No VS Code here.

const CORRECTNESS = new Set(['another_device', 'wider_than_device', 'not_compiled_for_device', 'nothing_measured']);
// A job at IBM, or on its way: not yet done with.
const IN_FLIGHT = new Set(['submitting', 'submitted', 'unsettled']);
// A job that is done with, or never went.
const DONE = new Set(['completed', 'failed', 'cancelled', 'not_submitted', 'declined', 'void']);
// A job that ended without results.
const ENDED_WITHOUT = new Set(['failed', 'cancelled', 'not_submitted']);
// What a job's events carry that a later event leaves out, and keeps.
const JOB_FIELDS = ['job', 'entry', 'where', 'program', 'identity', 'device', 'standing', 'status', 'estimate_s',
  'ceiling_s', 'usage_s', 'predicted', 'predicted_figures', 'measured', 'compared', 'compared_sent', 'why',
  'offered_at', 'device_online', 'queue_length', 'window'];

// "bell.py:14", or "run.ipynb, cell 3, line 2": lines and cells as QBuddy counts them, from 1 and from 0.
function parseWhere(where) {
  if (typeof where !== 'string') return null;
  let match = /^(.*), cell (\d+), line (\d+)$/.exec(where);
  if (match) return { file: match[1], cell: Number(match[2]), line: Number(match[3]) };
  match = /^(.*):(\d+)$/.exec(where);
  if (match) return { file: match[1], cell: null, line: Number(match[2]) };
  return null;
}

class Model {
  constructor() {
    this.builds = new Map();     // entry -> the digests of the programs its newest build made
    this.programs = new Map();   // digest -> {entry, where, device}
    this.findings = new Map();   // digest -> Map(analyser -> [finding that matters])
    this.cards = new Map();      // card -> what its events said, merged
    this.proposals = new Map();  // card -> what its proposal's events said, merged
    this.cardsOn = null;         // the watch's `cards` event: the daily limit and today's spend
    this.cardsOff = null;        // why cards could not be asked for in this watch, which reads on without them
    this.hardwareOff = null;     // why jobs could not be offered in this watch, which reads on without them
    this.limit = null;           // the last `card_limit` event
    this.spentHere = 0;          // what the cards ended in this watch cost, in US dollars
    this.counted = new Set();    // the cards whose cost is in spentHere
    this.goal = null;
    this.goalFound = null;       // whether the project has a qbuddy.toml, as the watch last read it
    this.goalProblems = [];      // why the goal is not taken, as the watch said it: nothing is read until it is fixed
    this.devices = null;         // the devices the IBM instance offers, as the watch last listed them
    this.leastBusy = null;       // the online one with the fewest jobs waiting, as the watch named it
    this.ranking = null;         // the devices ranked for the goal's programs: asked, ranked or failed
    this.state = 'starting';     // starting, watching, stopped or failed
    this.why = null;
    this.hardware = null;        // the watch's `hardware` event: hardware is on, and the 28 days
    this.jobs = new Map();       // job -> what its events in this watch said, merged
    this.history = new Map();    // job -> its row as `qbuddy jobs` printed it
    this.accuracy = null;        // what `qbuddy accuracy` printed for the project
    this.window = null;          // the 28 days, as the watch said them last
    this.hardwareAt = null;      // when hardware was said to be on, in milliseconds
    this.figuresNow = new Map(); // device -> the watch's last `figures` event of now for it
  }

  // Takes one event; says whether what is shown may have changed.
  take(event) {
    if (!event || typeof event !== 'object') return false;
    switch (event.event) {
      case 'build':
        if (typeof event.entry === 'string' && Array.isArray(event.programs)) {
          this.builds.set(event.entry, event.programs.filter((d) => typeof d === 'string'));
          return true;
        }
        return false;
      case 'program':
        if (typeof event.digest !== 'string') return false;
        this.programs.set(event.digest, { entry: event.entry, where: event.where, device: event.device,
          identity: event.identity });
        return true;
      case 'reading': {
        if (typeof event.digest !== 'string' || typeof event.analyser !== 'string') return false;
        const found = (Array.isArray(event.findings) ? event.findings : [])
          .filter((f) => f && typeof f === 'object' && f.matters && typeof f.id === 'string');
        if (!this.findings.has(event.digest)) this.findings.set(event.digest, new Map());
        this.findings.get(event.digest).set(event.analyser, found);
        return true;
      }
      case 'card':
        if (typeof event.card !== 'string') return false;
        this.cards.set(event.card, Object.assign({}, this.cards.get(event.card), event));
        if (!event.again && typeof event.cost_usd === 'number' && !this.counted.has(event.card) &&
            (event.standing === 'written' || event.standing === 'failed')) {
          this.counted.add(event.card);
          this.spentHere += event.cost_usd;
        }
        return true;
      case 'proposal': {
        if (typeof event.card !== 'string') return false;
        const before = this.proposals.get(event.card) || {};
        // An answer is to the standing it was given to: once the standing changes, or the session that was to act
        // on it has ended (its event says `undo`, true or false), it is answered no longer.
        const ended = (event.standing && event.standing !== before.standing) || typeof event.undo === 'boolean';
        const answered = ended ? undefined : before.answered;
        this.proposals.set(event.card, Object.assign({}, before, event, { answered }));
        return true;
      }
      case 'job':
        if (typeof event.job !== 'string') return false;
        this.jobs.set(event.job, Object.assign({}, this.jobs.get(event.job), pick(event)));
        if (event.window) this.window = event.window;
        return true;
      case 'figures':
        if (event.jobs || typeof event.device !== 'string') return false;
        this.figuresNow.set(event.device, event);
        return true;
      case 'hardware':
        // Hardware asked for and not ready (no IBM key, say): the watch reads on without it, and says why.
        this.hardware = typeof event.off === 'string' ? null : event;
        this.hardwareOff = typeof event.off === 'string' ? event.off : null;
        this.hardwareAt = Date.now();
        if (event.window) this.window = event.window;
        return true;
      case 'answer':
        if (event.taken && typeof event.job === 'string') {
          const job = Object.assign({}, this.jobs.get(event.job));
          if (event.answer === 'no') job.standing = 'declined';
          else if (event.answer === 'yes') job.standing = 'submitting';
          this.jobs.set(event.job, job);
          return true;
        }
        if (!event.taken || typeof event.card !== 'string') return false;
        if (event.answer === 'dismiss') {
          this.cards.set(event.card, Object.assign({}, this.cards.get(event.card), { dismissed: true }));
        } else if (event.answer === 'yes' || event.answer === 'no' || event.answer === 'undo') {
          this.proposals.set(event.card, Object.assign({}, this.proposals.get(event.card), { answered: event.answer }));
        }
        return true;
      case 'cards':
        this.cardsOn = event;
        this.cardsOff = typeof event.off === 'string' ? event.off : null;
        return true;
      case 'card_limit':
        this.limit = event;
        return true;
      case 'goal':
        this.goal = event.goal || null;
        this.goalFound = typeof event.found === 'boolean' ? event.found : null;
        this.goalProblems = Array.isArray(event.problems) ? event.problems.filter((p) => typeof p === 'string') : [];
        return true;
      case 'ranking':
        this.ranking = event.state === 'ranked'
          ? { state: 'ranked', best: event.best || null, close: event.close || [], goal_device: event.goal_device || null,
            devices: Array.isArray(event.devices) ? event.devices : [], programs: Array.isArray(event.programs) ? event.programs : [],
            says: event.says || '' }
          : event.state === 'asked' ? { state: 'asked', devices: event.devices || [], fetching: event.fetching || [] }
            : { state: 'failed', why: event.why || '' };
        break;
      case 'devices':
        if (!Array.isArray(event.devices)) return false;
        this.devices = event.devices.filter((d) => d && typeof d.name === 'string');
        this.leastBusy = typeof event.least_busy === 'string' ? event.least_busy : null;
        return true;
      case 'watching':
        this.state = 'watching';
        return true;
      case 'failed':
        this.state = 'failed';
        this.why = event.why || null;
        return true;
      case 'stopped':
        this.state = 'stopped';
        return true;
      default:
        return false;
    }
  }

  // The edits QBuddy wrote that are still as it wrote them, and so can be undone: {card, file, diff, headline},
  // newest first as the watch said them. An undo asked for and not yet done is left out.
  writtenEdits() {
    const found = [];
    for (const [card, proposal] of this.proposals) {
      if (proposal.standing !== 'applied' || proposal.answered === 'undo' || typeof proposal.file !== 'string') continue;
      const kept = this.cards.get(card) || {};
      found.push({ card, file: proposal.file, diff: proposal.diff || null,
        headline: proposal.headline || kept.headline || null });
    }
    return found.reverse();
  }

  // The newest card about a finding that is not void; undefined if there is none.
  cardFor(findingId) {
    let found;
    for (const card of this.cards.values()) {
      if (card.finding === findingId && card.standing !== 'void') found = card;
    }
    return found;
  }

  // What is shown: each finding that matters of each program the code makes now, unless its card was dismissed
  // or its edit applied.
  items() {
    const shown = [];
    const seen = new Set();
    for (const [entry, digests] of this.builds) {
      for (const digest of digests) {
        const program = this.programs.get(digest) || {};
        const byAnalyser = this.findings.get(digest);
        if (!byAnalyser) continue;
        for (const [analyser, findings] of byAnalyser) {
          for (const finding of findings) {
            if (seen.has(finding.id)) continue;
            seen.add(finding.id);
            const card = this.cardFor(finding.id);
            if (card && card.dismissed) continue;
            const proposal = card ? this.proposals.get(card.card) : undefined;
            if (proposal && proposal.standing === 'applied') continue;
            shown.push({
              id: finding.id, entry, digest, analyser, kind: finding.kind, finding, card, proposal,
              where: parseWhere((card && card.where) || program.where),
              severity: CORRECTNESS.has(finding.kind) ? 'error' : 'information',
            });
          }
        }
      }
    }
    return shown;
  }

  // Today's spend on cards and the daily limit, as far as this watch knows; null with cards off.
  spend() {
    if (!this.cardsOn) return null;
    const before = typeof this.cardsOn.spent_today_usd === 'number' ? this.cardsOn.spent_today_usd : 0;
    return { spent: before + this.spentHere, limit: typeof this.cardsOn.daily_usd === 'number' ? this.cardsOn.daily_usd : null,
      provider: typeof this.cardsOn.provider === 'string' ? this.cardsOn.provider : null,
      ...(this.cardsOff ? { off: this.cardsOff } : {}) };
  }

  // The programs the project's code makes now, each where it is made: {digest, entry, where, device, identity}.
  currentPrograms() {
    const found = [];
    for (const [entry, digests] of this.builds) {
      for (const digest of digests) {
        const program = this.programs.get(digest) || {};
        found.push({ digest, entry, where: parseWhere(program.where), device: program.device || null,
          identity: program.identity || null });
      }
    }
    return found;
  }

  // Whether the watch is still getting the figures IBM reports for DEVICE now, the goal's: an offer waits for them,
  // at most WAIT milliseconds from hardware being on (the watch's own limit, FIGURES_AWAITED_S).
  gettingFigures(device, now = Date.now(), wait = 120000) {
    if (!this.hardware || !device || !this.goal || this.goal.device !== device) return false;
    if (this.figuresNow.has(device)) return false;
    return this.hardwareAt !== null && now - this.hardwareAt < wait;
  }

  // What `qbuddy jobs PROJECT` and `qbuddy accuracy PROJECT` printed: each job's row, and the accuracy.
  setHistory(rows, accuracy) {
    this.history = new Map();
    for (const row of rows || []) {
      if (row && typeof row === 'object' && typeof row.job === 'string' && !row.event) this.history.set(row.job, row);
    }
    if (accuracy !== undefined) this.accuracy = accuracy && typeof accuracy === 'object' ? accuracy : null;
  }

  // Each job known, newest first: its row from the record, with what this watch's events said since over it.
  jobList() {
    const all = new Map();
    for (const [name, row] of this.history) all.set(name, jobOf(row));
    for (const [name, live] of this.jobs) all.set(name, Object.assign({}, all.get(name), live));
    return [...all.values()].sort((a, b) => (b.offered_at || Infinity) - (a.offered_at || Infinity));
  }

  // The job to show at a program: one offered and not answered, else one at IBM, else the newest measured; each
  // of this program, by its identity if it is known, else its digest.
  jobAt(program) {
    const mine = this.jobList().filter((j) => (program.identity && j.identity ? j.identity === program.identity
      : j.program === program.digest));
    return mine.find((j) => j.standing === 'offered') || mine.find((j) => IN_FLIGHT.has(j.standing)) ||
      mine.find((j) => Array.isArray(j.compared) && j.compared.length) || null;
  }

  // What the goal form is told by this watch: the devices with their queues when hardware is on, and the device
  // each program is compiled for.
  live() {
    return { hardware: Boolean(this.hardware), devices: this.hardware ? this.devices : null, leastBusy: this.leastBusy,
      ranking: this.hardware ? this.ranking : null,
      programs: this.currentPrograms().filter((p) => p.device).map((p) => ({ entry: p.entry, device: p.device, digest: p.digest })) };
  }

  // Cards written and still shown.
  writtenCount() {
    return this.items().filter((item) => item.card && item.card.standing === 'written').length;
  }
}

// A job's fields, from one of its events: only those the editor uses, and only those the event says.
function pick(event) {
  const kept = {};
  for (const key of JOB_FIELDS) if (event[key] !== undefined) kept[key] = event[key];
  if (event.standing === 'offered' && kept.offered_at === undefined) kept.offered_at = Date.now() / 1000;
  return kept;
}

// A job's row as `qbuddy jobs` prints it, in the fields a job's events use.
function jobOf(row) {
  const kept = pick(row);
  const predicted = row.predicted;
  if (predicted && typeof predicted === 'object') {
    kept.predicted = Array.isArray(predicted.items) ? predicted.items : null;
    kept.predicted_figures = predicted.figures ? { source: predicted.figures } : null;
  }
  return kept;
}

module.exports = { Model, parseWhere, CORRECTNESS, IN_FLIGHT, ENDED_WITHOUT, DONE };
