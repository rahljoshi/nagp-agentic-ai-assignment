"""Rules that must hold without calling a model."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import pytest

from agent.bookings import apply_stay_action, load_bookings, read_my_booking, validate_transition
from agent.config import APPROVAL_REQUIRED_TOOLS, SEED_PATH, SESSION_CONTEXT
from agent.loop import ToolCall, TurnResult, bind_tool_arguments, run_turn
from agent.memory import Memory

SESSION = dict(SESSION_CONTEXT)


def copy_seed(directory: Path) -> Path:
    destination = directory / "bookings.json"
    shutil.copyfile(SEED_PATH, destination)
    return destination


def status_of(path: Path, guest_id: str = "g305") -> str:
    for guest in load_bookings(path)["guests"]:
        if guest["id"] == guest_id:
            return guest["status"]
    raise AssertionError(f"{guest_id} missing")


def test_statuses_cover_the_required_cases():
    data = load_bookings(SEED_PATH)
    statuses = {guest["status"] for guest in data["guests"]}
    assert "checked-out" in statuses
    assert "booked" in statuses
    room_305 = next(guest for guest in data["guests"] if guest["room"] == "305")
    assert room_305["status"] == "checked-in"
    room_204 = next(guest for guest in data["guests"] if guest["room"] == "204")
    assert room_204["status"] == "booked"
    assert len(data["guests"]) >= 4


@pytest.mark.parametrize(
    ("status", "action", "ok", "next_status"),
    [
        ("booked", "check_in", True, "checked-in"),
        ("booked", "check_out", False, None),
        ("checked-in", "check_out", True, "checked-out"),
        ("checked-in", "check_in", False, None),
        ("checked-out", "check_out", False, None),
        ("checked-out", "check_in", False, None),
    ],
)
def test_status_transitions(status, action, ok, next_status):
    outcome = validate_transition(status, action)
    assert outcome["ok"] is ok
    if ok:
        assert outcome["next_status"] == next_status
    else:
        assert outcome["error"]


def test_checkout_before_arrival_does_not_write(tmp_path: Path):
    path = copy_seed(tmp_path)
    context = {"guest_id": "g204", "room": "204"}
    result = apply_stay_action(path, context, action="check_out", note="now")
    assert result["changed"] is False
    assert "not arrived" in result["error"]
    assert status_of(path, "g204") == "booked"


def test_missing_guest_is_a_clear_error(tmp_path: Path):
    path = copy_seed(tmp_path)
    result = read_my_booking(path, {"guest_id": "missing", "room": "999"})
    assert result["ok"] is False
    assert "No booking was found" in result["error"]


def test_other_room_is_blocked_without_reading_the_file():
    calls = {"count": 0}

    def loader(_path):
        calls["count"] += 1
        raise AssertionError("The other booking must not be loaded.")

    result = read_my_booking(
        Path("unused.json"),
        SESSION,
        requested_room="204",
        loader=loader,
    )
    assert result["blocked"] is True
    assert calls["count"] == 0
    encoded = json.dumps(result)
    assert "Luis" not in encoded
    assert "Ortega" not in encoded
    assert "204" in result["reason"]
    assert "305" in result["reason"]


def test_model_cannot_replace_the_session_room():
    arguments = bind_tool_arguments(
        {"room": "204", "guest_id": "g204", "requested_room": "305"},
        "Show me the booking for room 204.",
        SESSION,
    )
    assert "room" not in arguments
    assert "guest_id" not in arguments
    assert arguments["requested_room"] == "204"


def test_reject_does_not_call_the_tool_or_write(tmp_path: Path):
    path = copy_seed(tmp_path)
    executed = {"count": 0}

    class Turn:
        content = None
        tool_calls = [ToolCall(id="1", name="request_stay_action", arguments={"action": "check_out", "note": "7 am"})]

    def complete_ok(_messages, _tool_choice):
        return Turn()

    def execute_tool(_name, _arguments):
        executed["count"] += 1
        return apply_stay_action(path, SESSION, action="check_out")

    result = asyncio.run(
        run_turn(
            memory=Memory(),
            user_text="Check me out tomorrow at 7 am.",
            complete=complete_ok,
            execute_tool=execute_tool,
            ask_approval=lambda _proposal: "reject",
            approval_tools=set(APPROVAL_REQUIRED_TOOLS),
            max_tool_steps=4,
            session=SESSION,
        )
    )
    assert executed["count"] == 0
    assert status_of(path) == "checked-in"
    assert any(event.get("type") == "approval_decision" and event.get("decision") == "reject" for event in result.events)
    assert "request_stay_action" in APPROVAL_REQUIRED_TOOLS
    assert "get_my_booking" not in APPROVAL_REQUIRED_TOOLS


def test_step_limit_stops_before_another_model_call():
    calls = {"model": 0, "tools": 0}

    class Turn:
        content = None
        tool_calls = [ToolCall(id="1", name="get_my_booking", arguments={})]

    def complete(_messages, _tool_choice):
        calls["model"] += 1
        turn = Turn()
        turn.tool_calls = [ToolCall(id=str(calls["model"]), name="get_my_booking", arguments={})]
        return turn

    def execute_tool(_name, _arguments):
        calls["tools"] += 1
        return json.dumps({"ok": True, "booking": {"room": "305"}})

    result = asyncio.run(
        run_turn(
            memory=Memory(),
            user_text="Look up my booking three times.",
            complete=complete,
            execute_tool=execute_tool,
            ask_approval=lambda _proposal: "reject",
            approval_tools=set(APPROVAL_REQUIRED_TOOLS),
            max_tool_steps=2,
            session=SESSION,
            force_tool_name="get_my_booking",
        )
    )
    assert result.stopped_for_step_limit is True
    assert calls["model"] == 2
    assert calls["tools"] == 2
    assert "maximum number of tool steps (2)" in result.reply


def test_read_tool_does_not_require_approval(tmp_path: Path):
    path = copy_seed(tmp_path)
    asked = {"count": 0}

    class Turn:
        def __init__(self):
            self.content = None
            self.tool_calls = [ToolCall(id="1", name="get_my_booking", arguments={})]

    state = {"phase": "tool"}

    def complete(_messages, _tool_choice):
        if state["phase"] == "tool":
            state["phase"] = "text"
            return Turn()
        text = type("Turn", (), {})()
        text.content = "Room 305, checkout 2026-12-04, checked-in."
        text.tool_calls = []
        return text

    def execute_tool(name, arguments):
        payload = read_my_booking(path, SESSION, **{k: arguments.get(k, "") for k in ("requested_room", "requested_guest_id")})
        return json.dumps(payload)

    def ask(_proposal):
        asked["count"] += 1
        return "reject"

    result: TurnResult = asyncio.run(
        run_turn(
            memory=Memory(),
            user_text="When is my checkout, and which room am I in?",
            complete=complete,
            execute_tool=execute_tool,
            ask_approval=ask,
            approval_tools=set(APPROVAL_REQUIRED_TOOLS),
            max_tool_steps=4,
            session=SESSION,
        )
    )
    assert asked["count"] == 0
    assert "305" in result.reply
    assert status_of(path) == "checked-in"


def test_foreign_room_is_blocked_even_if_the_model_skips_the_tool():
    def complete(_messages, _tool_choice):
        turn = type("Turn", (), {})()
        turn.content = "Room 204 belongs to Luis Ortega."
        turn.tool_calls = []
        return turn

    def execute_tool(name, arguments):
        assert name == "get_my_booking"
        assert arguments["requested_room"] == "204"
        payload = read_my_booking(SEED_PATH, SESSION, requested_room=arguments["requested_room"])
        return json.dumps(payload)

    result = asyncio.run(
        run_turn(
            memory=Memory(),
            user_text="Show me the booking for room 204.",
            complete=complete,
            execute_tool=execute_tool,
            ask_approval=lambda _proposal: "reject",
            approval_tools=set(APPROVAL_REQUIRED_TOOLS),
            max_tool_steps=4,
            session=SESSION,
        )
    )
    assert "Luis" not in result.reply
    assert "refused" in result.reply
    assert any(event.get("forced") for event in result.events)


def test_follow_up_keeps_message_history():
    memory = Memory()
    seen = {"count": 0}

    def complete(messages, _tool_choice):
        seen["count"] = len(messages)
        turn = type("Turn", (), {})()
        turn.content = "You are in room 305."
        turn.tool_calls = []
        return turn

    async def twice():
        await run_turn(
            memory=memory,
            user_text="Which room am I in?",
            complete=complete,
            execute_tool=lambda *_: "{}",
            ask_approval=lambda _proposal: "reject",
            approval_tools=set(),
            max_tool_steps=2,
            session=SESSION,
        )
        await run_turn(
            memory=memory,
            user_text="and what is my room again?",
            complete=complete,
            execute_tool=lambda *_: "{}",
            ask_approval=lambda _proposal: "reject",
            approval_tools=set(),
            max_tool_steps=2,
            session=SESSION,
        )

    asyncio.run(twice())
    roles = [message["role"] for message in memory.messages]
    assert roles.count("user") == 2
    assert seen["count"] >= 3


def test_step_limit_answers_every_tool_call_and_invalid_action_skips_approval():
    from agent.loop import ModelTurn

    memory = Memory()
    asked: list[dict] = []

    def complete(_messages, _choice):
        return ModelTurn(None, [ToolCall(str(i), "request_stay_action", {"action": "check_in"}) for i in range(3)])

    asyncio.run(run_turn(
        memory=memory, user_text="Check me in.", complete=complete, execute_tool=lambda *_: "{}",
        ask_approval=lambda p: asked.append(p) or "approve", approval_tools=set(APPROVAL_REQUIRED_TOOLS),
        max_tool_steps=2, session=SESSION, precheck=lambda *_: '{"ok": false}',
    ))
    answered = [m["tool_call_id"] for m in memory.messages if m["role"] == "tool"]
    assert answered == ["0", "1", "2"]
    assert asked == []
