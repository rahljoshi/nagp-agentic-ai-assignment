"""Command-line concierge for the signed-in guest in room 305."""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import sys
from pathlib import Path

from openai import OpenAI

from agent.config import DATA_PATH, MAX_TOOL_STEPS, SEED_PATH, SESSION_CONTEXT
from agent.runtime import (
    Concierge,
    console_approval,
    load_dotenv,
    make_complete,
    openai_tools_from_mcp,
    print_event,
    server_parameters,
)
from mcp.client.stdio import stdio_client


def reset_bookings(data_path: Path) -> None:
    data_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SEED_PATH, data_path)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sunrise Hostel concierge for the signed-in guest.")
    parser.add_argument("--max-steps", type=int, default=MAX_TOOL_STEPS, help="Maximum tool calls per message.")
    parser.add_argument(
        "--demo-step-limit",
        action="store_true",
        help="Force the read tool until --max-steps is hit, so the stop message is visible.",
    )
    parser.add_argument("--reset", action="store_true", help="Restore bookings.json from the seed file and exit.")
    parser.add_argument("--data-path", type=Path, default=DATA_PATH, help="Working booking file.")
    return parser.parse_args()


async def chat(args: argparse.Namespace) -> int:
    load_dotenv()
    if not os.environ.get("OPENAI_API_KEY"):
        print("Set OPENAI_API_KEY in the environment or in task1-hostel-concierge/.env.")
        return 1
    if args.max_steps < 1:
        print("--max-steps must be at least 1.")
        return 1

    data_path = args.data_path
    if not data_path.exists():
        reset_bookings(data_path)

    max_steps = 2 if args.demo_step_limit and args.max_steps == MAX_TOOL_STEPS else args.max_steps
    force_tool = "get_my_booking" if args.demo_step_limit else None
    client = OpenAI()
    session = dict(SESSION_CONTEXT)

    print("Sunrise Hostel concierge")
    print(f"Signed in as guest {session['guest_id']}, room {session['room']}.")
    print("The model cannot change that identity.")
    print(f"Max tool steps per message: {max_steps}.")
    if force_tool:
        print("Demo mode: get_my_booking is forced until the step limit stops the loop.")
    print("Type a message. Enter exit to quit.\n")

    async with stdio_client(server_parameters(data_path, session)) as (read, write):
        from mcp import ClientSession

        async with ClientSession(read, write) as mcp_session:
            await mcp_session.initialize()
            listed = await mcp_session.list_tools()
            names = [tool.name for tool in listed.tools]
            if names != ["get_my_booking", "request_stay_action"] and set(names) != {
                "get_my_booking",
                "request_stay_action",
            }:
                print(f"Expected exactly two MCP tools, found: {names}")
                return 1
            concierge = Concierge(
                mcp_session,
                make_complete(client, os.environ.get("OPENAI_MODEL", "gpt-4o-mini"), openai_tools_from_mcp(listed)),
                session=session,
                max_tool_steps=max_steps,
                force_tool_name=force_tool,
            )
            while True:
                try:
                    user_text = input("Guest: ").strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    return 0
                if not user_text:
                    continue
                if user_text.lower() in {"exit", "quit"}:
                    return 0
                before = concierge.memory.snapshot()
                try:
                    result = await concierge.ask(user_text, console_approval, on_event=print_event)
                except Exception as exc:  # noqa: BLE001 - keep the chat alive on API or tool errors
                    concierge.memory.messages = before
                    print(f"\nAgent: Sorry, that request failed ({type(exc).__name__}). "
                          "Check your booking before retrying.\n")
                    continue
                print(f"\nAgent: {result.reply}\n")


def main() -> None:
    args = parse_args()
    if args.reset:
        reset_bookings(args.data_path)
        print(f"Restored {args.data_path} from the seed file.")
        return
    try:
        code = asyncio.run(chat(args))
    except KeyboardInterrupt:
        print()
        code = 0
    sys.exit(code)


if __name__ == "__main__":
    main()
