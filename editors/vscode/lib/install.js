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

module.exports = { MACHINE, readiness, machineCommand, lines };
