// QBuddy's telemetry server: a Cloudflare Worker that takes the anonymous events QBuddy sends, checks every one
// against the allow-list QBuddy keeps them by, refuses an upload with anything else in it, and stores each upload it
// takes in a D1 database. It stores no IP address and no time of day: an upload is kept with the day it came.
// How to deploy it: README.md, beside this file. Why it is so: docs/decisions/0020-telemetry-sent-to-a-cloudflare-worker.md.
//
// POST /v1/events, with {"v": 1, "events": [...]}, each event as `qbuddy telemetry show` prints it. It answers:
//   204  taken (or taken already: an upload sent again is stored once)
//   400  not an upload; 413 too large; 422 something in it is not allowed: QBuddy deletes these, and never sends
//        them again
//   429  too many uploads today from one installation; 503 could not be stored: QBuddy sends these again later

// ALLOWED begins: written by `python3 -I server/telemetry/allowed.py` from host/qbuddy/telemetry.py; do not edit.
const ALLOWED = {
  "v": 1,
  "envelope": {
    "v": "schema_version",
    "install": "install",
    "run": "run",
    "day": "day"
  },
  "events": {
    "watch_started": {
      "since_start_ms": "ms",
      "files": "count"
    },
    "analysed": {
      "since_noticed_ms": "ms"
    },
    "reading": {
      "analyser": "word",
      "version": "count",
      "took_ms": "ms",
      "failed": "flag",
      "cached": "flag",
      "findings": "findings"
    },
    "card": {
      "standing": "word",
      "kind": "word",
      "analyser": "word",
      "took_s": "seconds",
      "cost_usd": "usd",
      "cost_from": {
        "one_of": [
          "harness",
          "list_price",
          "reserve"
        ]
      },
      "again": "flag"
    },
    "card_limit": {
      "in_flight": "count"
    },
    "proposal": {
      "standing": "word",
      "evidence": "evidence",
      "again": "flag"
    },
    "answer": {
      "answer": {
        "one_of": [
          "yes",
          "no",
          "dismiss",
          "undo"
        ]
      },
      "taken": "flag"
    },
    "job": {
      "standing": "word",
      "status": "status",
      "usage_s": "seconds",
      "usage_final": "flag",
      "estimate_s": "seconds",
      "ceiling_s": "seconds",
      "took_s": "seconds",
      "settling": "flag",
      "predicted_filed": {
        "one_of": [
          "at_offer",
          "after_results"
        ]
      },
      "compared": "compared"
    },
    "watch_failed": {},
    "watch_stopped": {},
    "started": {
      "qbuddy": "version",
      "python": "version",
      "os": "word",
      "machine": "word",
      "editor": {
        "one_of": [
          "vscode",
          "jupyterlab",
          "terminal"
        ]
      }
    }
  },
  "patterns": {
    "word": "^[a-z][a-z0-9_]{0,39}$",
    "status": "^[A-Z][A-Z_]{0,19}$",
    "version": "^[0-9]{1,4}(\\.[0-9]{1,4}){1,3}([.+-]?[a-z0-9]{1,12}){0,3}$",
    "day": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
    "install": "^[0-9a-f]{32}$",
    "run": "^[0-9a-f]{16}$"
  },
  "lists": {
    "methods": [
      "exact",
      "digital"
    ],
    "types": [
      "up to 2 qubits",
      "3 to 10 qubits",
      "11 to 20 qubits"
    ]
  }
};
// ALLOWED ends.

const MOST_BYTES = 262144;
const MOST_EVENTS = 1000;
const MOST_UPLOADS_A_DAY = 48;      // from one installation: a watch sends once an hour
const MOST_IN_A_LIST = 100;
const PATTERNS = Object.fromEntries(Object.entries(ALLOWED.patterns || {}).map(([kind, source]) => [kind, new RegExp(source)]));

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname !== '/v1/events') return answer(404, 'not found');
    if (request.method !== 'POST') return answer(405, 'only POST', { Allow: 'POST' });
    if (Number(request.headers.get('content-length') || 0) > MOST_BYTES) return answer(413, 'too large');
    const text = await request.text();
    if (new TextEncoder().encode(text).length > MOST_BYTES) return answer(413, 'too large');
    let upload;
    try {
      upload = JSON.parse(text);
    } catch (error) {
      return answer(400, 'not JSON');
    }
    if (!isObject(upload) || !Array.isArray(upload.events)) return answer(400, 'not an upload: {"v": 1, "events": [...]}');
    const wrong = check(upload);
    if (wrong) return answer(422, wrong);
    const events = JSON.stringify(upload.events);
    const install = upload.events[0].install;
    const day = new Date().toISOString().slice(0, 10);
    try {
      const seen = await env.DB.prepare('SELECT COUNT(*) AS uploads FROM uploads WHERE install = ?1 AND day = ?2')
        .bind(install, day).first();
      if (seen && seen.uploads >= MOST_UPLOADS_A_DAY) return answer(429, 'too many uploads today from this installation');
      await env.DB.prepare('INSERT OR IGNORE INTO uploads (digest, day, v, install, events, body) VALUES (?1, ?2, ?3, ?4, ?5, ?6)')
        .bind(await sha256(events), day, upload.v, install, upload.events.length, events).run();
    } catch (error) {
      return answer(503, 'not stored; send it again later');
    }
    return new Response(null, { status: 204 });
  },
};

// Why the upload is not taken, in a few words; null if every event in it is allowed, and of one installation.
export function check(upload) {
  if (Object.keys(upload).some((key) => key !== 'v' && key !== 'events')) return 'an upload has v and events, and nothing else';
  if (upload.v !== ALLOWED.v) return 'not a version of the events this server takes';
  if (upload.events.length === 0 || upload.events.length > MOST_EVENTS) return `from 1 to ${MOST_EVENTS} events`;
  const install = isObject(upload.events[0]) ? upload.events[0].install : undefined;
  for (const [index, event] of upload.events.entries()) {
    const wrong = checkEvent(event);
    if (wrong) return `event ${index}: ${wrong}`;
    if (event.install !== install) return `event ${index}: of another installation`;
  }
  return null;
}

function checkEvent(event) {
  if (!isObject(event)) return 'not an object';
  const fields = Object.prototype.hasOwnProperty.call(ALLOWED.events, event.event) ? ALLOWED.events[event.event] : null;
  if (!fields) return 'not an event that is kept';
  for (const field of Object.keys(ALLOWED.envelope)) {
    if (!(field in event)) return `${field} is missing`;
  }
  for (const [field, value] of Object.entries(event)) {
    if (field === 'event') continue;
    const kind = own(ALLOWED.envelope, field) || own(fields, field);
    if (!kind) return `${PATTERNS.word.test(field) ? field : 'a field'} is not kept`;
    if (!fits(kind, value)) return `${field} is not of its kind`;
  }
  return null;
}

function fits(kind, value) {
  if (isObject(kind)) return kind.one_of.includes(value);
  switch (kind) {
    case 'schema_version': return value === ALLOWED.v;
    case 'count': return Number.isSafeInteger(value) && value >= 0;
    case 'ms': return Number.isSafeInteger(value);
    case 'number': case 'seconds': case 'usd': return typeof value === 'number' && Number.isFinite(value);
    case 'flag': return typeof value === 'boolean';
    case 'findings':
      return isObject(value) && only(value, ['found', 'matter', 'kinds']) && fits('count', value.found)
        && fits('count', value.matter) && Array.isArray(value.kinds) && value.kinds.length <= MOST_IN_A_LIST
        && value.kinds.every((k) => fits('word', k));
    case 'evidence':
      return isObject(value) && only(value, ['equivalent', 'strength']) && orNull('flag', value.equivalent)
        && orNull('word', value.strength);
    case 'compared':
      return Array.isArray(value) && value.length <= MOST_IN_A_LIST && value.every((item) => isObject(item)
        && only(item, ['method', 'type', 'technique', 'right'])
        && (item.method == null || ALLOWED.lists.methods.includes(item.method))
        && (item.type == null || ALLOWED.lists.types.includes(item.type))
        && orNull('word', item.technique) && orNull('flag', item.right));
    default:
      return Object.prototype.hasOwnProperty.call(PATTERNS, kind) && typeof value === 'string' && PATTERNS[kind].test(value);
  }
}

function orNull(kind, value) {
  return value === null || value === undefined || fits(kind, value);
}

function only(object, keys) {
  return Object.keys(object).every((key) => keys.includes(key));
}

function own(object, key) {
  return Object.prototype.hasOwnProperty.call(object, key) ? object[key] : null;
}

function isObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

async function sha256(text) {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, '0')).join('');
}

function answer(status, words, headers = {}) {
  return new Response(`${words}\n`, { status, headers: { 'Content-Type': 'text/plain; charset=utf-8', ...headers } });
}
