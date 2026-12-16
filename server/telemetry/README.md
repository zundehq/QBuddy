# QBuddy's telemetry server

A Cloudflare Worker, [`worker.js`](worker.js), and a D1 database, [`schema.sql`](schema.sql), on Cloudflare's free
plan. It takes the anonymous events QBuddy keeps,
checks every one against the same allow-list QBuddy keeps them by, refuses an upload with anything else in it, and
stores each upload it takes as one row. It stores no IP address and no time of day.

It is deployed at `https://qbuddy-telemetry.vault-collector.workers.dev`, since 14 December 2026: QBuddy's `ADDRESS`, in
`host/qbuddy/telemetry.py`. QBuddy's tests send nowhere: each sets `QBUDDY_TELEMETRY_ADDRESS=none`. What developers are
told it holds: [`TELEMETRY.md`](../../TELEMETRY.md).

## Deploying it, once

It needs a Cloudflare account; the free plan is enough. Either way below ends with the Worker's address, such as
`https://qbuddy-telemetry.SUBDOMAIN.workers.dev`. QBuddy sends to that address with `/v1/events` after it.

**The address goes into QBuddy's public code.** A `workers.dev` address carries your account's subdomain: choose a
neutral one (**Workers & Pages**, then your subdomain), or route the Worker to a domain of your own.

### In Cloudflare's dashboard, with no tools

The dashboard's names, as they were in December 2026:

1. **Storage & databases → D1 → Create database**, named `qbuddy-telemetry`.
2. In the database's **Console**, paste all of `schema.sql`, and run it.
3. **Workers & Pages → Create → Worker**, starting from Hello World, named `qbuddy-telemetry`; deploy it. Then
   **Edit code**: put all of `worker.js` in place of what is there, and deploy again.
4. In the Worker's **Settings → Bindings**, add a **D1 database** binding: variable name `DB`, database
   `qbuddy-telemetry`.
5. In its **Settings → Observability**, turn **Workers Logs** off: the Worker keeps nothing of a request but the events
   it takes, and the logs would.

### With wrangler

Cloudflare's command, an npm download, used here only to deploy:

    cd server/telemetry
    npx wrangler login
    npx wrangler d1 create qbuddy-telemetry          # prints its database_id; if it offers to add it to your
                                                     # configuration, say no: wrangler.toml below has it
    cp wrangler.example.toml wrangler.toml           # git leaves wrangler.toml out
    nano wrangler.toml                               # put the database_id in place of
                                                     # "the id that wrangler d1 create printed"
    npx wrangler d1 execute qbuddy-telemetry --remote --file=schema.sql
    npx wrangler deploy                              # prints the Worker's address

`npx wrangler d1 list` shows the database_id again: the `uuid` beside `qbuddy-telemetry`, such as
`0f1e2d3c-4b5a-6978-8091-a2b3c4d5e6f7`. Until it is in `wrangler.toml`, `d1 execute` fails with "Invalid uuid",
and changes nothing.

## Trying it, before it is QBuddy's

    QBUDDY_TELEMETRY_ADDRESS=https://qbuddy-telemetry.SUBDOMAIN.workers.dev/v1/events bin/qbuddy telemetry send

It prints how many events were sent, and why not, if not: these are your own, from `qbuddy telemetry show`. In D1's
console, `SELECT day, install, events FROM uploads;` shows the upload. Then the address goes in `ADDRESS`.

## Reading it

The view `events` has each event as a row of its own. In D1's console, or with
`npx wrangler d1 execute qbuddy-telemetry --remote --command "..."`:

    -- events of each kind, each day
    SELECT received, json_extract(event, '$.event') AS kind, COUNT(*) FROM events GROUP BY 1, 2;
    -- installations, each day
    SELECT day, COUNT(DISTINCT install) FROM uploads GROUP BY day;
    -- cards written, and what they cost
    SELECT COUNT(*), SUM(json_extract(event, '$.cost_usd')) FROM events
      WHERE json_extract(event, '$.event') = 'card' AND json_extract(event, '$.standing') = 'written';
    -- predictions beside measurements: how many were right
    SELECT json_extract(item.value, '$.right') AS right, COUNT(*)
      FROM events, json_each(json_extract(event, '$.compared')) AS item
      WHERE json_extract(event, '$.event') = 'job' GROUP BY right;

The free plan reads 5 million rows a day; a query over `events` reads every event.

## After a change to what telemetry keeps

    python3 -I server/telemetry/allowed.py

writes the Worker's copy of the allow-list from `host/qbuddy/telemetry.py`. Deploy the Worker again **before** a QBuddy that sends the new fields is out: the Worker refuses
what it does not know, and QBuddy deletes what is refused.

## Tests

    cd server/telemetry && npm test

Node 22, with no dependencies: D1 is stood in for by SQLite, in Node itself (`test/d1.js`).
