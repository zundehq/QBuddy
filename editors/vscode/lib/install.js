'use strict';
// Getting QBuddy going on this machine, from what `qbuddy doctor --json` says: what is ready, the one command that
// installs what the machine lacks, and what to show of each check. Nothing here calls VS Code, so it is tested alone.

// The checks of the machine itself: what one command, with sudo, can install or start.
const MACHINE = ['python', 'podman', 'openshell', 'gateway', 'landlock'];

function checksOf(said) {
  return said && Array.isArray(said.checks) ? said.checks : [];
}

// Each part of getting started, ready or not: the machine, the sandbox's image, and the three things QBuddy does.
function readiness(said) {
  const checks = checksOf(said);
  const ok = (name) => checks.some((c) => c.name === name && c.ok);
  const machine = checks.length > 0 && checks.filter((c) => MACHINE.includes(c.name)).every((c) => c.ok) &&
    ok('podman') && ok('openshell') && ok('gateway');
  const ready = (said && said.ready) || {};
  return { machine, image: ok('image'), readings: Boolean(ready.readings), cards: Boolean(ready.cards),
    jobs: Boolean(ready.jobs) };
}

// The command to type into a terminal for what the machine lacks: {text} or, when no command can give it, {why}.
function machineCommand(said) {
  const checks = checksOf(said);
  if (!checks.length) return { why: 'QBuddy could not check this machine: see QBuddy\'s output.' };
  const failed = checks.filter((c) => MACHINE.includes(c.name) && !c.ok);
  const landlock = failed.find((c) => c.name === 'landlock');
  if (landlock) return { why: `${landlock.said}. QBuddy's sandbox needs it: ${landlock.fix}.` };
  if (!failed.length) return { why: 'Podman and OpenShell are installed, and OpenShell\'s gateway answers.' };
  return { text: failed.map((c) => c.fix).filter(Boolean).join(' && ') };
}

// What cards and jobs still need, beyond their keys and settings, which the Cards & hardware tab says itself:
// {cards: [what each failed check says], jobs: […], build: whether what cards and jobs run in is all that is left to
// build, ready: {cards, jobs}}.
const SAID_IN_THE_TAB = ['model-key', 'ibm-key', 'instance'];

function needs(said) {
  const failed = checksOf(said).filter((c) => !c.ok && !SAID_IN_THE_TAB.includes(c.name));
  const of = (groups) => failed.filter((c) => groups.includes(c.group)).map((c) => (c.fix ? `${c.said} (${c.fix})` : c.said));
  const ready = (said && said.ready) || {};
  return { cards: of(['readings', 'zunde', 'cards']), jobs: of(['readings', 'zunde', 'jobs']),
    build: failed.length > 0 && failed.every((c) => c.name === 'zunde-built'),
    ready: { cards: Boolean(ready.cards), jobs: Boolean(ready.jobs) },
    daily_usd: dailyLimit(said), in_use: inUse(said) };
}

// The daily limit on cards as doctor says it is set: dollars; null for none (no card is asked for by itself);
// undefined when doctor does not say (a QBuddy from before it did).
function dailyLimit(said) {
  if (!said || !('daily_usd' in said)) return undefined;
  return typeof said.daily_usd === 'number' && said.daily_usd > 0 ? said.daily_usd : null;
}

// What a watch takes, as it starts, of what doctor says is set up, as one text to compare: a watch running since
// before it changed does not use what is set now, and is started again. Each part counts only once it is ready: a
// key kept before the rest of its part, or a limit set before the key, changes nothing a watch could use. In it
// are the daily limit and when a key of each part was last kept, so that a new limit or another key is taken up
// too, and IBM's key kept changes nothing for cards.
function inUse(said) {
  const ready = (said && said.ready) || {};
  const kept = (said && said.keys_kept_at) || {};
  const at = (part) => (typeof kept[part] === 'number' ? kept[part] : null);
  return JSON.stringify([ready.cards ? [dailyLimit(said) || null, at('cards')] : null, ready.jobs ? [at('jobs')] : null]);
}

// What doctor said, a line for each check, as `qbuddy doctor` prints it.
function lines(said) {
  const titles = { readings: 'Readings', zunde: 'Cards and jobs', cards: 'Cards', jobs: 'Jobs on IBM\'s hardware' };
  const out = [];
  let group = null;
  for (const check of checksOf(said)) {
    if (check.group !== group) {
      group = check.group;
      out.push('', titles[group] || group);
    }
    out.push(`  ${check.ok ? '✓' : '✗'} ${check.said}`);
    if (check.fix) out.push(`      ${check.fix}`);
  }
  return out;
}

module.exports = { MACHINE, readiness, machineCommand, needs, dailyLimit, inUse, lines };
