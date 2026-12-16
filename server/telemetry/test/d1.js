// A stand-in for a D1 database, on SQLite in Node itself (node:sqlite): what the Worker uses of D1's API, prepare,
// bind, first and run, with the same SQL. D1 is SQLite, so schema.sql is loaded as it is.
import { readFileSync } from 'node:fs';
import { DatabaseSync } from 'node:sqlite';

const SCHEMA = new URL('../schema.sql', import.meta.url);

export function d1(path = ':memory:') {
  const db = new DatabaseSync(path);
  db.exec(readFileSync(SCHEMA, 'utf8'));
  let failing = false;
  return {
    db,
    fail(yes = true) { failing = yes; },   // as D1 does when it cannot be reached, or the day's limit is spent
    prepare(sql) {
      let values = [];
      const statement = {
        bind(...given) { values = given; return statement; },
        async first() {
          if (failing) throw new Error('D1_ERROR: stood in');
          return db.prepare(sql).get(...values) ?? null;
        },
        async run() {
          if (failing) throw new Error('D1_ERROR: stood in');
          const ran = db.prepare(sql).run(...values);
          return { success: true, meta: { changes: Number(ran.changes) } };
        },
      };
      return statement;
    },
  };
}
