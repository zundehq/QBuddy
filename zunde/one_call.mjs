// The command of a session that makes one tool call, with no model: writing
// an edit, submitting a job, or looking one up, after the developer's yes.
// QBuddy, as the operator, answers a call's request for approval at the
// operator door once it has checked that the arguments are exactly the ones
// the developer said yes to.
//
//   node --input-type=module - TOOL ARGUMENTS    (this program on standard input; ARGUMENTS as JSON)
//
// A call held while it waits for that answer is made again, at most six
// times. Prints one JSON line for each call: what the gateway told it.
const [tool, given] = process.argv.slice(2);
const args = JSON.parse(given);
const GATEWAY = process.env.PLATFORM_GATEWAY_URL;
const TOKEN = process.env.PLATFORM_SESSION_TOKEN;

async function call() {
  const reply = await fetch(GATEWAY, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      accept: "application/json",
      authorization: `Bearer ${TOKEN}`,
      "mcp-protocol-version": "2025-11-25",
    },
    body: JSON.stringify({
      jsonrpc: "2.0",
      id: 1,
      method: "tools/call",
      params: { name: tool, arguments: args },
    }),
    // Longer than zunde's gateway is started to wait for an outside system.
    signal: AbortSignal.timeout(180_000),
  });
  const json = await reply.json();
  return JSON.parse(json.result.content[0].text);
}

for (let attempt = 1; attempt <= 6; attempt += 1) {
  let told;
  try {
    told = await call();
  } catch (error) {
    told = { outcome: "unreachable", reason: String(error?.message ?? error).slice(0, 300) };
  }
  console.log(JSON.stringify({ attempt, ...told }));
  if (told.outcome === "held" && told.reason === "still_waiting_for_approval") continue;
  process.exit(told.outcome === "done" ? 0 : 1);
}
process.exit(1);
