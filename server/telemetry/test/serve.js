// The Worker, served over HTTP on 127.0.0.1, with its D1 database stood in for by SQLite in a file: for QBuddy's own
// tests to send telemetry to (tests/host/test_telemetry.py). It prints the port it listens on, and serves until it
// is stopped.
//
//   node --no-warnings server/telemetry/test/serve.js DATABASE_FILE
import { createServer } from 'node:http';
import worker from '../worker.js';
import { d1 } from './d1.js';

const env = { DB: d1(process.argv[2] || ':memory:') };
const server = createServer(async (incoming, outgoing) => {
  const chunks = [];
  for await (const chunk of incoming) chunks.push(chunk);
  const body = Buffer.concat(chunks);
  const request = new Request(`http://127.0.0.1${incoming.url}`, {
    method: incoming.method,
    headers: incoming.headers,
    body: ['GET', 'HEAD'].includes(incoming.method) ? undefined : body,
  });
  const reply = await worker.fetch(request, env);
  outgoing.writeHead(reply.status, Object.fromEntries(reply.headers));
  outgoing.end(Buffer.from(await reply.arrayBuffer()));
});
server.listen(0, '127.0.0.1', () => {
  process.stdout.write(`${server.address().port}\n`);
});
process.on('SIGTERM', () => server.close(() => process.exit(0)));
