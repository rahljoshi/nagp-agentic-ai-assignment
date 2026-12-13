# Task 2 — ShopNow incident routing (n8n)

The front desk types what customers reported. The workflow tells them which team to contact and what to do first, in a short note.

Flow: Manual Trigger → Front desk input → redact → severity and urgency → AI agent with the Team Directory sheet → validation → plain-text note.

The sample input already contains an email, a phone number, a long token, and a card number. Those are masked before the agent node. The agent never sees the original strings.

## 1. Google Sheet

1. Create a sheet, for example `ShopNow Support Data`.
2. Rename the first tab to `Team Directory`.
3. Paste [team-directory.csv](team-directory.csv) so row 1 is the headers `team`, `owns`, `typical_symptoms_reported`, `on_call_contact`, `escalation_channel`.
4. Copy the spreadsheet id from the URL: `https://docs.google.com/spreadsheets/d/<THIS_PART>/edit`.

The Payments and Catalog rows match the brief. Orders and Platform are extra fictional rows so the agent has a real choice. Every name, address, and channel is fictional.

## 2. Import

In n8n: Workflows → Add workflow → menu → Import from File → `shopnow-incident-routing.json`.

Then:

1. Open **OpenAI Chat Model**. Attach your OpenAI credential. Leave the model as `gpt-4o-mini`, or pick another model that can call tools.
2. Open **Team Directory**.
   - Attach your Google Sheets credential.
   - Set the document to your spreadsheet id (replace `REPLACE_WITH_YOUR_SPREADSHEET_ID`).
   - Set the sheet to `Team Directory`.
   - Operation: Read, or Get row(s). Turn on Return All if you see that option, so all four teams come back.
3. Open **Front desk input** and edit the four values in plain language before each run. The imported sample is a payment outage: 180 people, 75 minutes, with secrets in the text so you can see redaction.

Execute the workflow. Open **Front desk note** and read `summary`. It is a few lines of text, not raw JSON.

## Thresholds

Severity is derived in **Derive severity and urgency**, before the agent:

- **High** if about 100 or more people are affected, or the report has been open 60 minutes or more, or the text is about checkout, payment, a card, or a double charge. A wrong charge is treated as high even when the count is still small, because the front desk should not wait on a payments failure.
- **Medium** otherwise, if about 10 or more people are affected, or it has been open 15 minutes or more.
- **Low** otherwise.

Urgency uses only the minutes:

- **New** under 15 minutes.
- **Ongoing** from 15 to 59 minutes.
- **Prolonged** at 60 minutes or more.

The sample (180 people, 75 minutes, checkout and a double charge) is high and prolonged, so the first action must say to contact on-call now and to escalate. The validation node rewrites only that first-action line if the agent's wording is too soft, or if a low-severity case is told to declare a major incident. It does not invent a team or an email. Those still have to come from the sheet.

## Other cases you can paste into Front desk input

Catalog, medium, ongoing:

- error_summary: `Search is returning no products, and a few items show the wrong price.`
- specific_error: `(none)`
- users_affected: `12`
- minutes_since_start: `20`

Low and new:

- error_summary: `One customer says a product photo looks a bit blurry.`
- specific_error: `(none)`
- users_affected: `1`
- minutes_since_start: `4`

## Demo video

1. Show the four input fields, including the email, phone, and token.
2. Open **Redact sensitive text** and show `[REDACTED_EMAIL]`, `[REDACTED_PHONE]`, `[REDACTED_TOKEN]`, and `[REDACTED_NUMBER]`.
3. Show the agent step calling the Team Directory tool, and the row it used.
4. Show the **Front desk note** summary: severity, team, on-call contact, channel, and "Do this first". Point out that the contact matches the sheet.

You can check the redaction, the thresholds, and the validation wording without n8n:

```powershell
node check_nodes.js
```

## If import asks you to fix a node

n8n sometimes bumps node versions on import. If the Team Directory tool opens with an empty document, set the spreadsheet id and the `Team Directory` tab again. If the agent node has no model, reconnect **OpenAI Chat Model** to it (the language-model connector). The credentials are not in the JSON file.
