"""Write the n8n workflow JSON. Run once while preparing the assignment."""

from __future__ import annotations

import json
from pathlib import Path

REDACT = r"""
const item = $input.first().json;

function redact(text) {
  if (text === undefined || text === null) return '';
  let out = String(text);
  out = out.replace(/[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/gi, '[REDACTED_EMAIL]');
  out = out.replace(/\b(?:AKIA|ASIA)[A-Z0-9]{16}\b/g, '[REDACTED_TOKEN]');
  out = out.replace(/\b(?:sk|pk|rk|ghp|gho|xox[abp])[-_][A-Za-z0-9_-]{12,}/g, '[REDACTED_TOKEN]');
  out = out.replace(/\b(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{16,}\b/g, '[REDACTED_TOKEN]');
  out = out.replace(/\b[A-Za-z0-9_-]{24,}\b/g, '[REDACTED_TOKEN]');
  out = out.replace(/\+\d{1,3}(?:[\s.-]*\d){7,14}/g, '[REDACTED_PHONE]');
  out = out.replace(/\(\d{3}\)\s*\d{3}[-.\s]?\d{4}/g, '[REDACTED_PHONE]');
  out = out.replace(/\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b/g, '[REDACTED_PHONE]');
  out = out.replace(/\b0?[6-9]\d{4}[\s-]?\d{5}\b/g, '[REDACTED_PHONE]');
  out = out.replace(/\b\d(?:[ -]?\d){11,18}\b/g, '[REDACTED_NUMBER]');
  out = out.replace(/\b\d{8,}\b/g, '[REDACTED_NUMBER]');
  return out;
}

return [
  {
    json: {
      error_summary: redact(item.error_summary),
      specific_error: redact(item.specific_error),
      users_affected: item.users_affected,
      minutes_since_start: item.minutes_since_start,
    },
  },
];
""".strip()

ENRICH = r"""
const item = $input.first().json;
const users = Number(item.users_affected) || 0;
const minutes = Number(item.minutes_since_start) || 0;
const text = `${item.error_summary || ''} ${item.specific_error || ''}`.toLowerCase();
const paymentProblem = /checkout|payment|charged twice|double charg|card/.test(text);

let severity_hint = 'low';
if (users >= 100 || minutes >= 60 || paymentProblem) {
  severity_hint = 'high';
} else if (users >= 10 || minutes >= 15) {
  severity_hint = 'medium';
}

let urgency = 'new';
if (minutes >= 60) urgency = 'prolonged';
else if (minutes >= 15) urgency = 'ongoing';

return [{ json: { ...item, severity_hint, urgency } }];
""".strip()

PROMPT = r"""
const item = $input.first().json;
const agent_prompt = [
  'A front-desk agent needs a routing decision. Use only the redacted text below.',
  '',
  'What was reported:',
  item.error_summary || '(nothing entered)',
  '',
  'Exact error guests see:',
  item.specific_error || '(none)',
  '',
  `People affected (rough): ${item.users_affected}`,
  `Minutes since the first report: ${item.minutes_since_start}`,
  `Severity hint: ${item.severity_hint}`,
  `Urgency: ${item.urgency}`,
  '',
  'Decide which one team should handle this, and what the front desk should do first.',
  'You must call the Team Directory tool before you name a team, a contact, or a channel.',
  'Copy the team, on-call contact, and escalation channel from the tool result. Do not invent them.',
  'Name an additional team only when the directory shows a second team that clearly shares the problem. Otherwise write none.',
  'Match the first action to the severity hint and the urgency.',
  'High severity: tell them to contact on-call now, not to wait.',
  'Prolonged urgency: say this has already been going on and to escalate.',
  'Low severity: do not tell them to declare a major incident.',
  '',
  'Reply in labeled lines, not JSON:',
  'Team: ...',
  'Additional team: ...',
  'On-call contact: ...',
  'Escalation channel: ...',
  'First action: ...',
  'Why: ...',
].join('\n');

return [{ json: { ...item, agent_prompt } }];
""".strip()

VALIDATE = r"""
const prior = $('Derive severity and urgency').first().json;
const agent = $input.first().json;
const text = String(agent.output || agent.text || agent.response || '').replace(/\*\*/g, '');

function line(label) {
  const match = text.match(new RegExp('^' + label + ':\\s*(.*)$', 'im'));
  return match ? match[1].trim() : '';
}

let team = line('Team');
let additional = line('Additional team');
let contact = line('On-call contact');
let channel = line('Escalation channel');
let first = line('First action');
const why = line('Why');
const notes = [];

if (!team) {
  notes.push('The reply did not name a team from the directory. Do not guess one; run the workflow again.');
}
if (additional && /^none\.?$/i.test(additional)) additional = '';

// Contacts must come from the rows the sheet tool actually returned, not from the model's text.
const rows = [];
(function collect(value) {
  if (typeof value === 'string') {
    try { collect(JSON.parse(value)); } catch (e) { /* not JSON */ }
  } else if (value && typeof value === 'object') {
    if (value.team && value.on_call_contact) rows.push(value);
    else Object.values(value).forEach(collect);
  }
})((agent.intermediateSteps || []).map((step) => step.observation));
const row = rows.find((r) => String(r.team).trim().toLowerCase() === team.toLowerCase());
if (row) {
  team = row.team;
  contact = row.on_call_contact;
  channel = row.escalation_channel;
} else {
  notes.push('The team could not be confirmed in the Team Directory. Run the workflow again.');
  team = contact = channel = additional = first = '';
}
if (additional && !rows.some((r) => String(r.team).toLowerCase() === additional.toLowerCase())) additional = '';

if (row && prior.severity_hint === 'high') {
  const immediate = /contact|call|page|message|escalate|on-call|on call|channel/i.test(first);
  const withoutDoNotWait = first.replace(/\b(?:do not|don't)\s+wait\b/gi, 'act now');
  const waiting = /\b(wait|monitor|later|no rush)\b/i.test(withoutDoNotWait);
  if (!immediate || waiting) {
    const who = contact || 'the on-call contact above';
    const where = channel || 'the escalation channel above';
    first = `Contact the on-call now using ${who} and ${where}. Do not wait.`;
    notes.push('Adjusted the first action so a high-severity incident is handled immediately.');
  }
}

if (row && prior.urgency === 'prolonged') {
  const tone = `${first} ${why}`;
  if (!/already|going on|prolong|escalat/i.test(tone)) {
    const who = contact || 'the on-call contact above';
    const where = channel || 'the escalation channel above';
    first = `This has already been going on, so escalate now: contact ${who} via ${where}. Do not wait.`;
    notes.push('Adjusted the first action so a prolonged incident is escalated.');
  }
}

if (prior.severity_hint === 'low' && /major incident|all hands|sev-?1|page everyone/i.test(first)) {
  first = 'Tell the customer you have logged it and pass the details to the team during normal support hours. Do not declare a major incident.';
  notes.push('Adjusted the first action so a low-severity incident is not treated as a major incident.');
}

return [
  {
    json: {
      error_summary: prior.error_summary,
      severity_hint: prior.severity_hint,
      urgency: prior.urgency,
      team,
      additional_team: additional,
      on_call_contact: contact,
      escalation_channel: channel,
      first_action: first,
      why,
      validation_notes: notes.join(' '),
    },
  },
];
""".strip()

FORMAT = r"""
const item = $input.first().json;

function title(value) {
  const text = String(value || '');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

const lines = [
  'ShopNow incident note',
  '',
  `Severity: ${title(item.severity_hint)}`,
  `Urgency: ${title(item.urgency)}`,
  '',
  `What was reported: ${item.error_summary}`,
  '',
  `Team to contact: ${item.team || 'Not found in the team directory. Please run this again.'}`,
];
if (item.additional_team) lines.push(`Also tell: ${item.additional_team}`);
lines.push(`On-call contact: ${item.on_call_contact || 'Not confirmed'}`);
lines.push(`Escalation channel: ${item.escalation_channel || 'Not confirmed'}`);
lines.push('');
lines.push(`Do this first: ${item.first_action || 'Do not guess a team. Run this again, or ask your shift lead.'}`);
if (item.why) lines.push(`Why this team: ${item.why}`);
if (item.validation_notes) {
  lines.push('');
  lines.push(`Check: ${item.validation_notes}`);
}

return [{ json: { summary: lines.join('\n') } }];
""".strip()

SYSTEM = """You are the ShopNow incident routing agent. You help a non-technical front-desk agent decide which team should handle a production incident and what that person should do first.

You have one tool, the Team Directory sheet. It is the only source of team names, on-call contacts, and escalation channels. Call it before you recommend a team. If you do not call it, you do not know who to contact.

Give one clear recommendation, not a menu of options. Pick the team whose typical symptoms match the report. Mention a second team only when the symptoms clearly overlap two rows.

Write short sentences for a front-desk agent. Do not reply with JSON."""

SAMPLE_SUMMARY = (
    "Customers say checkout fails at the payment step. One person wrote from "
    "amira.khan@example.com and left +1 415 555 0142. They also pasted "
    "demo-access-key-7Hq2LmZp9XcV4RtB8wNa."
)
SAMPLE_ERROR = "Card was declined and then charged twice. Reference 4242424242424242"

STICKY = """## Before you run this
1. Paste team-directory.csv into a Google Sheet tab named Team Directory.
2. Open the Team Directory tool. Attach Google Sheets, set the spreadsheet id, and choose that tab. Use Read / Get row(s), and return all rows.
3. Open the OpenAI Chat Model node and attach your OpenAI credential.
4. Edit the four values on Front desk input, then execute the workflow.
5. Read the summary on Front desk note. It should be plain text, and the email, phone, and token from the sample should already be masked.
"""


def node(name, type_name, type_version, x, y, parameters, node_id):
    return {
        "parameters": parameters,
        "id": node_id,
        "name": name,
        "type": type_name,
        "typeVersion": type_version,
        "position": [x, y],
    }


workflow = {
    "name": "ShopNow Incident Routing",
    "nodes": [
        node(
            "Setup",
            "n8n-nodes-base.stickyNote",
            1,
            240,
            40,
            {"content": STICKY, "height": 280, "width": 420, "color": 4},
            "a1b2c3d4-0001-4000-8000-000000000001",
        ),
        node(
            "Manual Trigger",
            "n8n-nodes-base.manualTrigger",
            1,
            240,
            400,
            {},
            "a1b2c3d4-0002-4000-8000-000000000002",
        ),
        node(
            "Front desk input",
            "n8n-nodes-base.set",
            3.4,
            500,
            400,
            {
                "assignments": {
                    "assignments": [
                        {
                            "id": "error-summary",
                            "name": "error_summary",
                            "value": SAMPLE_SUMMARY,
                            "type": "string",
                        },
                        {
                            "id": "specific-error",
                            "name": "specific_error",
                            "value": SAMPLE_ERROR,
                            "type": "string",
                        },
                        {
                            "id": "users-affected",
                            "name": "users_affected",
                            "value": 180,
                            "type": "number",
                        },
                        {
                            "id": "minutes-since-start",
                            "name": "minutes_since_start",
                            "value": 75,
                            "type": "number",
                        },
                    ]
                },
                "options": {},
            },
            "a1b2c3d4-0003-4000-8000-000000000003",
        ),
        node(
            "Redact sensitive text",
            "n8n-nodes-base.code",
            2,
            760,
            400,
            {"jsCode": REDACT},
            "a1b2c3d4-0004-4000-8000-000000000004",
        ),
        node(
            "Derive severity and urgency",
            "n8n-nodes-base.code",
            2,
            1020,
            400,
            {"jsCode": ENRICH},
            "a1b2c3d4-0005-4000-8000-000000000005",
        ),
        node(
            "Build agent prompt",
            "n8n-nodes-base.code",
            2,
            1280,
            400,
            {"jsCode": PROMPT},
            "a1b2c3d4-0006-4000-8000-000000000006",
        ),
        node(
            "Incident Routing Agent",
            "@n8n/n8n-nodes-langchain.agent",
            1.7,
            1560,
            400,
            {
                "promptType": "define",
                "text": "={{ $json.agent_prompt }}",
                "options": {"systemMessage": SYSTEM, "returnIntermediateSteps": True},
            },
            "a1b2c3d4-0007-4000-8000-000000000007",
        ),
        node(
            "OpenAI Chat Model",
            "@n8n/n8n-nodes-langchain.lmChatOpenAi",
            1.2,
            1480,
            640,
            {
                "model": {"__rl": True, "mode": "list", "value": "gpt-4o-mini"},
                "options": {},
            },
            "a1b2c3d4-0008-4000-8000-000000000008",
        ),
        node(
            "Team Directory",
            "n8n-nodes-base.googleSheetsTool",
            4.5,
            1720,
            640,
            {
                "descriptionType": "manual",
                "toolDescription": (
                    "Look up the ShopNow team that owns a problem. Returns every row from the "
                    "Team Directory sheet: team, owns, typical_symptoms_reported, on_call_contact, "
                    "and escalation_channel. Call this before naming a team, an email, or a channel. "
                    "Use only values that appear in the rows. Do not invent a contact."
                ),
                "resource": "sheet",
                "operation": "read",
                "documentId": {
                    "__rl": True,
                    "mode": "id",
                    "value": "REPLACE_WITH_YOUR_SPREADSHEET_ID",
                },
                "sheetName": {
                    "__rl": True,
                    "mode": "name",
                    "value": "Team Directory",
                },
                "options": {},
            },
            "a1b2c3d4-0009-4000-8000-000000000009",
        ),
        node(
            "Validate decision",
            "n8n-nodes-base.code",
            2,
            1860,
            400,
            {"jsCode": VALIDATE},
            "a1b2c3d4-0010-4000-8000-000000000010",
        ),
        node(
            "Front desk note",
            "n8n-nodes-base.code",
            2,
            2120,
            400,
            {"jsCode": FORMAT},
            "a1b2c3d4-0011-4000-8000-000000000011",
        ),
    ],
    "connections": {
        "Manual Trigger": {"main": [[{"node": "Front desk input", "type": "main", "index": 0}]]},
        "Front desk input": {"main": [[{"node": "Redact sensitive text", "type": "main", "index": 0}]]},
        "Redact sensitive text": {
            "main": [[{"node": "Derive severity and urgency", "type": "main", "index": 0}]]
        },
        "Derive severity and urgency": {
            "main": [[{"node": "Build agent prompt", "type": "main", "index": 0}]]
        },
        "Build agent prompt": {
            "main": [[{"node": "Incident Routing Agent", "type": "main", "index": 0}]]
        },
        "OpenAI Chat Model": {
            "ai_languageModel": [[{"node": "Incident Routing Agent", "type": "ai_languageModel", "index": 0}]]
        },
        "Team Directory": {
            "ai_tool": [[{"node": "Incident Routing Agent", "type": "ai_tool", "index": 0}]]
        },
        "Incident Routing Agent": {
            "main": [[{"node": "Validate decision", "type": "main", "index": 0}]]
        },
        "Validate decision": {"main": [[{"node": "Front desk note", "type": "main", "index": 0}]]},
    },
    "pinData": {},
    "settings": {"executionOrder": "v1"},
    "staticData": None,
    "meta": {"templateCredsSetupCompleted": True},
}

destination = Path(__file__).with_name("shopnow-incident-routing.json")
destination.write_text(json.dumps(workflow, indent=2) + "\n", encoding="utf-8")
print(destination)
