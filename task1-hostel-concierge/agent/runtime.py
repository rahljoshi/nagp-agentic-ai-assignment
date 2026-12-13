"""Connect the agent loop to OpenAI and the hostel MCP server."""

from __future__ import annotations

import json
import os
import sys
from datetime import date
from pathlib import Path
from typing import Any, Callable

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from openai import OpenAI

from agent.bookings import validate_transition
from agent.config import APPROVAL_REQUIRED_TOOLS, OPENAI_MODEL, ROOT, SESSION_CONTEXT
from agent.loop import ModelTurn, ToolCall, TurnResult, format_proposal, run_turn
from agent.memory import Memory
from agent.prompts import SYSTEM_PROMPT

SERVER_PATH = ROOT / "mcp_server" / "server.py"
ApprovalFn = Callable[[dict[str, Any]], str]


def load_dotenv(path: Path | None = None) -> None:
    env_path = path or (ROOT / ".env")
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def openai_tools_from_mcp(listed: Any) -> list[dict[str, Any]]:
    converted = []
    for tool in listed.tools:
        schema = dict(tool.inputSchema or {"type": "object", "properties": {}})
        schema.setdefault("type", "object")
        schema.setdefault("properties", {})
        converted.append(
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description or "",
                    "parameters": schema,
                },
            }
        )
    return converted


def tool_result_text(result: Any) -> str:
    parts: list[str] = []
    for block in getattr(result, "content", []) or []:
        text = getattr(block, "text", None)
        if text:
            parts.append(text)
    if parts:
        return "\n".join(parts)
    if getattr(result, "isError", False):
        return json.dumps({"ok": False, "changed": False, "error": "The tool returned an error."})
    return json.dumps({"ok": False, "changed": False, "error": "The tool returned no text."})


def make_complete(client: OpenAI, model: str, tools: list[dict[str, Any]]):
    def complete(messages: list[dict[str, Any]], tool_choice: str) -> ModelTurn:
        choice: Any
        if tool_choice == "auto":
            choice = "auto"
        else:
            choice = {"type": "function", "function": {"name": tool_choice}}
        response = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=tools,
            tool_choice=choice,
            temperature=0,
        )
        message = response.choices[0].message
        calls: list[ToolCall] = []
        for tool_call in message.tool_calls or []:
            raw = tool_call.function.arguments or "{}"
            try:
                arguments = json.loads(raw)
            except json.JSONDecodeError:
                arguments = {}
            if not isinstance(arguments, dict):
                arguments = {}
            calls.append(ToolCall(id=tool_call.id, name=tool_call.function.name, arguments=arguments))
        return ModelTurn(content=message.content, tool_calls=calls)

    return complete


def server_parameters(data_path: Path, session: dict[str, str]) -> StdioServerParameters:
    env = {key: str(value) for key, value in os.environ.items()}
    env["HOSTEL_GUEST_ID"] = session["guest_id"]
    env["HOSTEL_ROOM"] = session["room"]
    env["HOSTEL_DATA_PATH"] = str(data_path)
    env["PYTHONIOENCODING"] = "utf-8"
    return StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_PATH)],
        cwd=str(ROOT),
        env=env,
    )


class Concierge:
    """One signed-in session: MCP client, model, and message history."""

    def __init__(
        self,
        mcp_session: ClientSession,
        complete,
        session: dict[str, str] | None = None,
        max_tool_steps: int = 4,
        force_tool_name: str | None = None,
    ) -> None:
        self.mcp_session = mcp_session
        self.complete = complete
        self.session = dict(session or SESSION_CONTEXT)
        self.max_tool_steps = max_tool_steps
        self.force_tool_name = force_tool_name
        self.memory = Memory()
        self.memory.add({"role": "system", "content": f"{SYSTEM_PROMPT}\nToday is {date.today().isoformat()}."})

    async def execute_tool(self, name: str, arguments: dict[str, Any]) -> str:
        result = await self.mcp_session.call_tool(name, arguments=arguments)
        return tool_result_text(result)

    async def precheck(self, name: str, arguments: dict[str, Any]) -> str | None:
        """Refuse an action that does not fit the booking before asking for approval."""
        if name != "request_stay_action":
            return None
        claim = {k: v for k, v in arguments.items() if k in ("requested_room", "requested_guest_id")}
        raw = await self.execute_tool("get_my_booking", claim)
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return raw
        if not payload.get("ok"):
            return raw
        outcome = validate_transition(payload["booking"]["status"], arguments.get("action", ""))
        if outcome["ok"]:
            return None
        return json.dumps({"ok": False, "changed": False, "error": outcome["error"]})

    async def ask(
        self,
        user_text: str,
        ask_approval: ApprovalFn,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> TurnResult:
        return await run_turn(
            memory=self.memory,
            user_text=user_text,
            complete=self.complete,
            execute_tool=self.execute_tool,
            ask_approval=ask_approval,
            approval_tools=set(APPROVAL_REQUIRED_TOOLS),
            max_tool_steps=self.max_tool_steps,
            session=self.session,
            force_tool_name=self.force_tool_name,
            on_event=on_event,
            precheck=self.precheck,
        )


def print_event(event: dict[str, Any]) -> None:
    kind = event.get("type")
    if kind == "tool":
        forced = " (access check)" if event.get("forced") else ""
        print(f"\n[tool{forced}] {event['name']} {json.dumps(event['arguments'])}")
        print(f"[tool result] {event['result']}")
    elif kind == "approval_decision":
        print(f"[approval] {event['decision']}")
    elif kind == "step_limit":
        print(f"\n[loop] {event['message']}")
    elif kind == "model" and event.get("tool_calls"):
        names = ", ".join(call["name"] for call in event["tool_calls"])
        print(f"\n[loop] model requested: {names}")


def console_approval(proposal: dict[str, Any]) -> str:
    while True:
        answer = input("\n" + format_proposal(proposal)).strip().lower()
        if answer in {"approve", "approved", "yes", "y", "reject", "rejected", "no", "n"}:
            return answer
        print("Please type approve or reject.")


def format_trace(guest_text: str, result: TurnResult) -> str:
    lines = [f"Guest: {guest_text}", ""]
    for event in result.events:
        kind = event.get("type")
        if kind == "model":
            calls = event.get("tool_calls") or []
            if calls:
                rendered = ", ".join(
                    f"{call['name']} {json.dumps(call['arguments'])}" for call in calls
                )
                lines.append(f"[model requested] {rendered}")
            elif event.get("content"):
                lines.append(f"[model] {event['content']}")
        elif kind == "approval_requested":
            proposal = event["proposal"]
            lines.append(
                "[approval requested] "
                f"{proposal['tool']} action={proposal.get('action') or '(missing)'} "
                f"note={proposal.get('note') or '(none)'} "
                f"session={proposal['session_guest_id']} room={proposal['session_room']}"
            )
        elif kind == "approval_decision":
            lines.append(f"[approval] {event['decision']}")
        elif kind == "tool":
            executed = "executed" if event.get("executed") else "not executed"
            forced = " forced" if event.get("forced") else ""
            lines.append(f"[tool {executed}{forced}] {event['name']} {json.dumps(event['arguments'])}")
            lines.append(f"[tool result] {event['result']}")
        elif kind == "step_limit":
            lines.append(f"[step limit] {event['message']}")
        lines.append("")
    lines.append(f"Agent: {result.reply}")
    lines.append("")
    return "\n".join(lines)
