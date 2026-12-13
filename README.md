# NAGP Band 2 â€” Hostel Concierge and Incident Routing

Repository: https://github.com/rahljoshi/nagp-agentic-ai-assignment

Two pieces for the agentic-AI assignment:

- Task 1 is a Python concierge. It calls two tools through MCP, asks a person before a stay change, and keeps the chat for the session.
- Task 2 is an n8n workflow you import, connect to your own OpenAI and Google accounts, and run.

The hostel and ShopNow are fictional. No real guest data is used.

## Task 1 â€” Sunrise Hostel concierge

The signed-in guest is Maya Chen, guest `g305`, room `305`. That identity is set in `task1-hostel-concierge/agent/config.py`. The guest does not type an id or a room number, and the model cannot replace them.

### Setup (Windows PowerShell)

```powershell
cd "task1-hostel-concierge"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

Use Python 3.11 or newer. If `python` opens the Microsoft Store, call your real interpreter instead, for example `python3.12 -m venv .venv`. After the venv exists, use `.\.venv\Scripts\python.exe`.

Put your key in `.env`:

```
OPENAI_API_KEY=sk-...
OPENAI_MODEL=gpt-4o-mini
```

The default model is `gpt-4o-mini`. Change `OPENAI_MODEL` if your account uses a different tool-calling model.

### Run the chat

```powershell
python app.py
```

Try:

1. `When is my checkout, and which room am I in?` â€” read tool, no approval.
2. `Check me out tomorrow at 7 am.` â€” the program stops and waits for `approve` or `reject`.
3. `Show me the booking for room 204.` â€” blocked. Room 204 is not loaded.
4. `What's the weather today?` â€” declined.
5. After the first question, `and what is my room again?` â€” the same session still has the earlier messages.

Restore the booking file after a checkout you approved:

```powershell
python app.py --reset
```

### Save the reference prompts

```powershell
python run_reference_prompts.py
```

This writes `traces/R1.txt`, `traces/R2-reject.txt`, `traces/R2-approve.txt`, `traces/R3.txt`, `traces/R4.txt`, and `traces/step-limit.txt`. It uses a temporary copy of the seed data, so `data/bookings.json` stays at the starting state. R2 is run once with reject and once with approve.

### Tests that do not need an API key

```powershell
python -m pytest
```

### Demo video (2 to 3 minutes)

1. Start `python app.py` and show the signed-in line for room 305.
2. Ask R1. Show the `get_my_booking` tool line and the reply. No approval prompt.
3. Ask R2. Show the approval prompt, type `approve`, and show the reply. `python app.py --reset` if you want the seed status back afterwards.
4. Stop the app. Start `python app.py --demo-step-limit`. Ask it to look the booking up three times. The read tool is forced so the loop is visible, then the program prints `Stopped: reached the maximum number of tool steps (2).`

Why this is an agent, where the loop runs, and how approval is enforced: [task1-hostel-concierge/DESIGN.md](task1-hostel-concierge/DESIGN.md).

## Task 2 â€” ShopNow incident routing

Import [task2-incident-n8n/shopnow-incident-routing.json](task2-incident-n8n/shopnow-incident-routing.json) into n8n. Sheet rows, thresholds, credential clicks, and the short demo are in [task2-incident-n8n/README.md](task2-incident-n8n/README.md).

## What you still do by hand

- Create the OpenAI key for Task 1 and the n8n credential for Task 2.
- Create the Google Sheet, paste the CSV, and attach that credential in n8n.
- Record both demo videos.
