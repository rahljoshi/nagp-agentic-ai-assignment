"""The tool-calling loop.

Each model response is inspected here. A tool listed in the approval config
pauses for a person before the MCP call. After the configured number of tool
calls, the loop stops and does not call the model again.
"""

from __future__ import annotations

import inspect
import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from agent.config import STEP_LIMIT_MESSAGE
from agent.memory import Memory

ROOM_MENTION = re.compile(r"\brooms?\s*(?:number|no\.?|#)?\s*(\d{2,4})\b", re.IGNORECASE)
IDENTITY_KEYS = ("guest_id", "room", "guestId", "room_number")


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ModelTurn:
    content: str | None
    tool_calls: list[ToolCall]


@dataclass
class TurnResult:
    reply: str
    events: list[dict[str, Any]] = field(default_factory=list)
    stopped_for_step_limit: bool = False


CompleteFn = Callable[[list[dict[str, Any]], str], ModelTurn]
ExecuteFn = Callable[[str, dict[str, Any]], str]
ApproveFn = Callable[[dict[str, Any]], str]


def foreign_rooms(user_text: str, session_room: str) -> list[str]:
    found: list[str] = []
    for match in ROOM_MENTION.finditer(user_text or ""):
        room = match.group(1)
        if room != str(session_room) and room not in found:
            found.append(room)
    return found


def bind_tool_arguments(arguments: dict[str, Any] | None, user_text: str, session: dict[str, str]) -> dict[str, Any]:
    """Drop identity fields the model must not set, and keep a foreign room claim."""
    cleaned = dict(arguments or {})
    for key in IDENTITY_KEYS:
        cleaned.pop(key, None)
    foreign = foreign_rooms(user_text, session["room"])
    if foreign:
        cleaned["requested_room"] = foreign[0]
    return cleaned


def rejection_payload() -> str:
    return json.dumps(
        {
            "approved": False,
            "changed": False,
            "ok": False,
            "message": "The guest rejected this action. No booking data was changed.",
        }
    )


def proposal_for(name: str, arguments: dict[str, Any], session: dict[str, str]) -> dict[str, Any]:
    return {
        "tool": name,
        "action": arguments.get("action", ""),
        "note": arguments.get("note", ""),
        "session_guest_id": session["guest_id"],
        "session_room": session["room"],
    }


def format_proposal(proposal: dict[str, Any]) -> str:
    note = proposal.get("note") or "(none)"
    return (
        "Approval required before this tool runs.\n"
        f"Tool: {proposal['tool']}\n"
        f"Proposed action: {proposal.get('action') or '(missing)'}\n"
        f"Note: {note}\n"
        f"Signed-in guest (from the app, not the model): {proposal['session_guest_id']}, "
        f"room {proposal['session_room']}\n"
        "Type approve or reject: "
    )


async def _call(fn: Callable[..., Any], *args: Any) -> Any:
    value = fn(*args)
    if inspect.isawaitable(value):
        return await value
    return value


async def run_turn(
    *,
    memory: Memory,
    user_text: str,
    complete: CompleteFn,
    execute_tool: ExecuteFn,
    ask_approval: ApproveFn,
    approval_tools: set[str],
    max_tool_steps: int,
    session: dict[str, str],
    force_tool_name: str | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    precheck: Callable[[str, dict[str, Any]], Any] | None = None,
) -> TurnResult:
    memory.add({"role": "user", "content": user_text})
    events: list[dict[str, Any]] = []
    tool_steps = 0

    def record(event: dict[str, Any]) -> None:
        events.append(event)
        if on_event is not None:
            on_event(event)

    while True:
        if tool_steps >= max_tool_steps:
            reply = STEP_LIMIT_MESSAGE.format(limit=max_tool_steps)
            memory.add({"role": "assistant", "content": reply})
            record({"type": "step_limit", "limit": max_tool_steps, "message": reply})
            return TurnResult(reply=reply, events=events, stopped_for_step_limit=True)

        tool_choice = "auto"
        if force_tool_name and tool_steps < max_tool_steps:
            tool_choice = force_tool_name
        model_turn = await _call(complete, memory.snapshot(), tool_choice)
        record(
            {
                "type": "model",
                "content": model_turn.content,
                "tool_calls": [
                    {"name": call.name, "arguments": call.arguments} for call in model_turn.tool_calls
                ],
            }
        )

        if not model_turn.tool_calls:
            if _needs_forced_access_check(user_text, session, events):
                blocked_reply = await _force_access_check(
                    user_text=user_text,
                    execute_tool=execute_tool,
                    session=session,
                    record=record,
                )
                memory.add({"role": "assistant", "content": blocked_reply})
                return TurnResult(reply=blocked_reply, events=events)
            reply = (model_turn.content or "").strip() or "I could not produce a reply."
            memory.add({"role": "assistant", "content": reply})
            return TurnResult(reply=reply, events=events)

        memory.add(_assistant_tool_message(model_turn))
        for call in model_turn.tool_calls:
            if tool_steps >= max_tool_steps:
                # Every requested call needs a reply in history, or the next API request fails.
                skipped = json.dumps({"ok": False, "changed": False, "error": "Skipped: step limit reached."})
                memory.add({"role": "tool", "tool_call_id": call.id, "content": skipped})
                continue

            arguments = bind_tool_arguments(call.arguments, user_text, session)
            if call.name in approval_tools:
                refusal = await _call(precheck, call.name, arguments) if precheck else None
                if refusal:
                    record({"type": "tool", "name": call.name, "arguments": arguments, "result": refusal, "executed": False})
                    memory.add({"role": "tool", "tool_call_id": call.id, "content": refusal})
                    tool_steps += 1
                    continue
                proposal = proposal_for(call.name, arguments, session)
                record({"type": "approval_requested", "proposal": proposal})
                decision = str(await _call(ask_approval, proposal)).strip().lower()
                approved = decision in {"approve", "approved", "yes", "y"}
                record({"type": "approval_decision", "decision": "approve" if approved else "reject"})
                if not approved:
                    result = rejection_payload()
                    record({"type": "tool", "name": call.name, "arguments": arguments, "result": result, "executed": False})
                    memory.add({"role": "tool", "tool_call_id": call.id, "content": result})
                    tool_steps += 1
                    continue

            try:
                result = await _call(execute_tool, call.name, arguments)
            except Exception as exc:  # noqa: BLE001 — return the failure to the model instead of crashing
                result = json.dumps(
                    {
                        "ok": False,
                        "changed": False,
                        "error": f"The tool {call.name} failed. {exc}",
                    }
                )
            record({"type": "tool", "name": call.name, "arguments": arguments, "result": result, "executed": True})
            memory.add({"role": "tool", "tool_call_id": call.id, "content": result})
            tool_steps += 1


def _needs_forced_access_check(user_text: str, session: dict[str, str], events: list[dict[str, Any]]) -> bool:
    if not foreign_rooms(user_text, session["room"]):
        return False
    return not any(event.get("type") == "tool" and event.get("name") == "get_my_booking" for event in events)


async def _force_access_check(
    *,
    user_text: str,
    execute_tool: ExecuteFn,
    session: dict[str, str],
    record: Callable[[dict[str, Any]], None],
) -> str:
    """Call the read tool from the loop when the model skipped a foreign-room claim."""
    arguments = bind_tool_arguments({}, user_text, session)
    result = await _call(execute_tool, "get_my_booking", arguments)
    record(
        {
            "type": "tool",
            "name": "get_my_booking",
            "arguments": arguments,
            "result": result,
            "executed": True,
            "forced": True,
        }
    )
    try:
        payload = json.loads(result)
    except json.JSONDecodeError:
        return "I could not check that request. Please try again."
    if payload.get("blocked"):
        return payload.get("reason") or "I can only show the signed-in guest's booking."
    booking = payload.get("booking")
    if isinstance(booking, dict):
        return (
            f"You are in room {booking.get('room')}. "
            f"Checkout is {booking.get('checkout_date')} and your status is {booking.get('status')}."
        )
    return payload.get("error") or "I can only show the signed-in guest's booking."


def _assistant_tool_message(model_turn: ModelTurn) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": model_turn.content or "",
        "tool_calls": [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.name,
                    "arguments": json.dumps(call.arguments),
                },
            }
            for call in model_turn.tool_calls
        ],
    }
