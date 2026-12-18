'use strict';
// When QBuddy asks how it has gone: in VS Code for a review, in JupyterLab for a word on GitHub (decision 0028). It
// is decided from what the editor keeps for QBuddy and from the day, nothing else, and nothing of it is sent anywhere.
//
// A day counts once QBuddy has shown findings in the developer's own code on it; the tour never counts. QBuddy asks
// on the third such day, so never on the day it was installed. "Not now", or the notice closed, asks once more two
// weeks later, on a day with findings; that second time is the last. A review written, a word written, or "Don't ask
// again" ends it at once.

const AFTER_DAYS = 3;     // the days with findings in the developer's own code before QBuddy asks
const AGAIN_DAYS = 14;    // after the first time, how long before the second and last
const TIMES = 2;          // the most times QBuddy asks, ever
const TOUR = 'qbuddy-tour';

// The day it is, as the developer's own calendar has it: YYYY-MM-DD.
function day(now = new Date()) {
  const two = (n) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;
}

// The day DAYS after TODAY.
function later(today, days) {
  const [year, month, date] = today.split('-').map(Number);
  return day(new Date(year, month - 1, date + days));
}

// Whether FOLDER is QBuddy's tour: ~/qbuddy-tour, as VS Code names it, or qbuddy-tour in the folder JupyterLab serves.
function isTour(folder) {
  return String(folder || '').split(/[\\/]/).filter(Boolean).pop() === TOUR;
}

// What is kept: the days counted (at most AFTER_DAYS), how many times QBuddy has asked, the day from which it may ask
// again, and whether it asks no more. Anything else kept under its name is read as nothing kept.
function read(kept) {
  const k = kept && typeof kept === 'object' ? kept : {};
  return {
    days: Array.isArray(k.days) ? k.days.filter((d) => typeof d === 'string').slice(0, AFTER_DAYS) : [],
    asked: Number.isInteger(k.asked) && k.asked > 0 ? k.asked : 0,
    next: typeof k.next === 'string' ? k.next : null,
    done: k.done === true,
  };
}

// TODAY, a day QBuddy has shown findings in the developer's own code: what to keep, with the day counted; or null if
// nothing changes (counted already, enough counted, or done).
function counted(kept, today) {
  const k = read(kept);
  if (k.done || k.days.includes(today) || k.days.length >= AFTER_DAYS) return null;
  return { ...k, days: [...k.days, today] };
}

// Whether QBuddy asks today.
function due(kept, today) {
  const k = read(kept);
  return !k.done && k.days.length >= AFTER_DAYS && k.asked < TIMES && (k.next === null || today >= k.next);
}

// What to keep as QBuddy asks, before any answer: a notice never answered, or closed, is "Not now".
function asking(kept, today) {
  const k = read(kept);
  const asked = k.asked + 1;
  return { ...k, asked, next: later(today, AGAIN_DAYS), done: asked >= TIMES };
}

// What to keep after the answer: 'review' (a review or a word written) or 'never' ends it; anything else is "Not now".
function answered(kept, answer) {
  const k = read(kept);
  return answer === 'review' || answer === 'never' ? { ...k, done: true } : k;
}

module.exports = { AFTER_DAYS, AGAIN_DAYS, day, later, isTour, counted, due, asking, answered };
