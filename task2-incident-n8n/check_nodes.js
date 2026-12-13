const fs = require("fs");
const workflow = JSON.parse(fs.readFileSync("shopnow-incident-routing.json", "utf8"));

function code(name) {
  const node = workflow.nodes.find((item) => item.name === name);
  if (!node) throw new Error("missing " + name);
  return node.parameters.jsCode;
}

function run(name, item, lookup) {
  const $input = { first: () => ({ json: item }) };
  const $ = (nodeName) => ({ first: () => ({ json: lookup[nodeName] }) });
  const fn = new Function("$input", "$", code(name));
  return fn($input, $);
}

const raw = {
  error_summary:
    "Customers say checkout fails at the payment step. One person wrote from amira.khan@example.com and left +1 415 555 0142. They also pasted demo-access-key-7Hq2LmZp9XcV4RtB8wNa.",
  specific_error: "Card was declined and then charged twice. Reference 4242424242424242",
  users_affected: 180,
  minutes_since_start: 75,
};

const redacted = run("Redact sensitive text", raw)[0].json;
const joined = `${redacted.error_summary} ${redacted.specific_error}`;
for (const secret of ["amira.khan@example.com", "+1 415 555 0142", "demo-access-key-7Hq2LmZp9XcV4RtB8wNa", "4242424242424242"]) {
  if (joined.includes(secret)) throw new Error("secret leaked: " + secret);
}
if (!joined.includes("[REDACTED_EMAIL]")) throw new Error("email not masked");
if (!joined.includes("[REDACTED_PHONE]")) throw new Error("phone not masked");
if (!joined.includes("[REDACTED_TOKEN]")) throw new Error("token not masked");
if (!joined.includes("[REDACTED_NUMBER]")) throw new Error("card not masked");

const enriched = run("Derive severity and urgency", redacted)[0].json;
if (enriched.severity_hint !== "high" || enriched.urgency !== "prolonged") {
  throw new Error("expected high/prolonged, got " + enriched.severity_hint + "/" + enriched.urgency);
}

const low = run("Derive severity and urgency", {
  error_summary: "One customer says a product photo looks a bit blurry.",
  specific_error: "",
  users_affected: 1,
  minutes_since_start: 4,
})[0].json;
if (low.severity_hint !== "low" || low.urgency !== "new") {
  throw new Error("expected low/new, got " + low.severity_hint + "/" + low.urgency);
}

const medium = run("Derive severity and urgency", {
  error_summary: "Search is returning no products.",
  specific_error: "",
  users_affected: 12,
  minutes_since_start: 20,
})[0].json;
if (medium.severity_hint !== "medium" || medium.urgency !== "ongoing") {
  throw new Error("expected medium/ongoing, got " + medium.severity_hint + "/" + medium.urgency);
}

const soft = [
  "Team: Payments backend",
  "Additional team: none",
  "On-call contact: payments-oncall@shopnow.example",
  "Escalation channel: #payments-oncall",
  "First action: Wait and monitor for a while.",
  "Why: Checkout is failing.",
].join("\n");
const validated = run(
  "Validate decision",
  { output: soft.replace("payments-oncall@shopnow.example", "made-up@evil.example"), intermediateSteps: [{ observation: JSON.stringify([{ json: {
    team: "Payments backend", on_call_contact: "payments-oncall@shopnow.example", escalation_channel: "#payments-oncall" } }]) }] },
  { "Derive severity and urgency": enriched }
)[0].json;
if (!/do not wait/i.test(validated.first_action)) throw new Error("high severity was not corrected");
if (!/already been going on/i.test(validated.first_action)) throw new Error("prolonged urgency was not corrected");
if (validated.team !== "Payments backend") throw new Error("team was rewritten");
if (!validated.on_call_contact.includes("payments-oncall@")) throw new Error("contact lost");

const note = run("Front desk note", validated)[0].json.summary;
if (note.trim().startsWith("{") || note.includes('"team"')) throw new Error("summary looks like JSON");
for (const line of ["Severity: High", "Urgency: Prolonged", "Team to contact: Payments backend", "Do this first:"]) {
  if (!note.includes(line)) throw new Error("missing line: " + line);
}
if (note.includes("amira.khan@")) throw new Error("email reached the final note");

const names = workflow.nodes.map((item) => item.name);
for (const required of [
  "Manual Trigger",
  "Front desk input",
  "Redact sensitive text",
  "Derive severity and urgency",
  "Incident Routing Agent",
  "Team Directory",
  "Validate decision",
  "Front desk note",
]) {
  if (!names.includes(required)) throw new Error("missing node " + required);
}
const chain = [
  ["Manual Trigger", "Front desk input"],
  ["Front desk input", "Redact sensitive text"],
  ["Redact sensitive text", "Derive severity and urgency"],
  ["Derive severity and urgency", "Build agent prompt"],
  ["Build agent prompt", "Incident Routing Agent"],
  ["Incident Routing Agent", "Validate decision"],
  ["Validate decision", "Front desk note"],
];
for (const [from, to] of chain) {
  const next = workflow.connections[from].main[0][0].node;
  if (next !== to) throw new Error(from + " does not connect to " + to);
}
if (workflow.connections["Team Directory"].ai_tool[0][0].node !== "Incident Routing Agent") {
  throw new Error("sheet tool is not attached to the agent");
}

for (const secret of ["4242 4242 4242 4242", "4111-1111-1111-1111", "9876543210", "98765 43210", "(415) 555-0142", "AKIAIOSFODNN7EXAMPLE", "sk-proj-abc123DEF456ghi"]) {
  const out = run("Redact sensitive text", { error_summary: secret })[0].json.error_summary;
  if (!out.startsWith("[REDACTED")) throw new Error("secret leaked: " + secret + " -> " + out);
}
const ungrounded = run("Validate decision", { output: soft }, { "Derive severity and urgency": enriched })[0].json;
if (ungrounded.on_call_contact) throw new Error("unverified contact was shown");

console.log("workflow checks passed");
console.log(note);
