-- QBuddy's telemetry, in D1: one row for each upload a QBuddy installation sends, about once an hour.
-- Load it once:  npx wrangler d1 execute qbuddy-telemetry --remote --file=schema.sql  (or paste it in D1's console)

CREATE TABLE IF NOT EXISTS uploads (
  id INTEGER PRIMARY KEY,
  digest TEXT NOT NULL UNIQUE,   -- SHA-256 of the events: an upload sent again is stored once
  day TEXT NOT NULL,             -- the day it came, UTC: no time of day, as the events have none
  v INTEGER NOT NULL,            -- the version of the events' allow-list
  install TEXT NOT NULL,         -- the installation's id, made at random on its machine
  events INTEGER NOT NULL,       -- how many events
  body TEXT NOT NULL             -- the events, as JSON, as QBuddy sent them and the Worker checked them
);

CREATE INDEX IF NOT EXISTS uploads_by_install ON uploads (install, day);

-- Every event, one row each, to be counted with SQL:
--   SELECT json_extract(event, '$.event') AS kind, COUNT(*) FROM events GROUP BY kind;
CREATE VIEW IF NOT EXISTS events AS
  SELECT uploads.id AS upload, uploads.day AS received, json_each.value AS event
  FROM uploads, json_each(uploads.body);
