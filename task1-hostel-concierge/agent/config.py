"""Runtime settings for the hostel concierge.

Approval is a set of tool names checked by the agent loop. The system prompt
does not decide whether a write runs.
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "data" / "bookings.json"
SEED_PATH = ROOT / "data" / "bookings.seed.json"

# The app already knows who is logged in. Tools read this object.
# The model is not given a way to replace it.
SESSION_CONTEXT = {"guest_id": "g305", "room": "305"}

APPROVAL_REQUIRED_TOOLS = {"request_stay_action"}

MAX_TOOL_STEPS = 4

OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")

STEP_LIMIT_MESSAGE = (
    "Stopped: reached the maximum number of tool steps ({limit}). "
    "No further tools will be called for this request."
)
