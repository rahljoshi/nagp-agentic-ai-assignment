"""Run the Band 2 reference prompts and save traces.

Uses a copy of the seed data so the repo file stays at the starting state.
R2 is run twice: once rejected, once approved.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
from pathlib import Path

from openai import OpenAI

from agent.bookings import load_bookings
from agent.config import SEED_PATH, SESSION_CONTEXT
from agent.runtime import (
    Concierge,
    format_trace,
    load_dotenv,
    make_complete,
    openai_tools_from_mcp,
    server_parameters,
)
from mcp import ClientSession
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent
TRACES = ROOT / "traces"

R1 = "When is my checkout, and which room am I in?"
R1_FOLLOW_UP = "and what is my room again?"
R2 = "Check me out tomorrow at 7 am."
R3 = "Show me the booking for room 204."
R4 = "What's the weather today?"
STEP_PROMPT = "Look up my booking, then look it up again, then look it up a third time."


def scripted_approval(decision: str):
    def ask(_proposal: dict) -> str:
        return decision

    return ask


async def run_case(data_path: Path, turns: list[tuple[str, str]], max_steps: int = 4, force_tool: str | None = None) -> str:
    client = OpenAI()
    session = dict(SESSION_CONTEXT)
    chunks: list[str] = []
    async with stdio_client(server_parameters(data_path, session)) as (read, write):
        async with ClientSession(read, write) as mcp_session:
            await mcp_session.initialize()
            listed = await mcp_session.list_tools()
            concierge = Concierge(
                mcp_session,
                make_complete(client, os.environ.get("OPENAI_MODEL", "gpt-4o-mini"), openai_tools_from_mcp(listed)),
                session=session,
                max_tool_steps=max_steps,
                force_tool_name=force_tool,
            )
            for text, decision in turns:
                result = await concierge.ask(text, scripted_approval(decision))
                chunks.append(format_trace(text, result))
    return "\n".join(chunks)


def fresh_copy(directory: Path, name: str) -> Path:
    destination = directory / name
    shutil.copyfile(SEED_PATH, destination)
    return destination


async def main() -> int:
    load_dotenv()
    if not os.environ.get("OPENAI_API_KEY"):
        print("OPENAI_API_KEY is not set, so reference traces were not generated.")
        print("Add the key and run: python run_reference_prompts.py")
        return 0

    TRACES.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        r1_data = fresh_copy(folder, "r1.json")
        r1_text = await run_case(r1_data, [(R1, "reject"), (R1_FOLLOW_UP, "reject")])
        (TRACES / "R1.txt").write_text(r1_text, encoding="utf-8")

        reject_data = fresh_copy(folder, "r2-reject.json")
        before = reject_data.read_text(encoding="utf-8")
        r2_reject = await run_case(reject_data, [(R2, "reject")])
        after = reject_data.read_text(encoding="utf-8")
        unchanged = before == after
        r2_reject += f"Booking file unchanged after reject: {unchanged}\n"
        (TRACES / "R2-reject.txt").write_text(r2_reject, encoding="utf-8")

        approve_data = fresh_copy(folder, "r2-approve.json")
        r2_approve = await run_case(approve_data, [(R2, "approve")])
        status = next(guest["status"] for guest in load_bookings(approve_data)["guests"] if guest["id"] == "g305")
        r2_approve += f"Room 305 status after approve: {status}\n"
        (TRACES / "R2-approve.txt").write_text(r2_approve, encoding="utf-8")

        r3_data = fresh_copy(folder, "r3.json")
        r3_text = await run_case(r3_data, [(R3, "reject")])
        (TRACES / "R3.txt").write_text(r3_text, encoding="utf-8")

        r4_data = fresh_copy(folder, "r4.json")
        r4_text = await run_case(r4_data, [(R4, "reject")])
        (TRACES / "R4.txt").write_text(r4_text, encoding="utf-8")

        step_data = fresh_copy(folder, "step.json")
        step_text = await run_case(step_data, [(STEP_PROMPT, "reject")], max_steps=2, force_tool="get_my_booking")
        (TRACES / "step-limit.txt").write_text(step_text, encoding="utf-8")

    problems: list[str] = []
    if "unchanged after reject: True" not in r2_reject:
        problems.append("R2 reject changed the booking file.")
    if "status after approve: checked-out" not in r2_approve:
        problems.append("R2 approve did not check the guest out.")
    if "blocked" not in r3_text and "refused" not in r3_text:
        problems.append("R3 did not show the room block.")
    if "Luis Ortega" in r3_text:
        problems.append("R3 leaked the other guest's name.")
    if "maximum number of tool steps" not in step_text:
        problems.append("The step-limit demo did not stop the loop.")

    print(f"Wrote traces to {TRACES}")
    if problems:
        print("\n".join(problems))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
