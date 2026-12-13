"""The MCP server exposes the two hostel tools and reads the session context."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import stdio_client

from agent.config import SEED_PATH, SESSION_CONTEXT
from agent.runtime import server_parameters


def test_server_exposes_two_tools_and_blocks_room_204(tmp_path: Path):
    data_path = tmp_path / "bookings.json"
    shutil.copyfile(SEED_PATH, data_path)

    async def check():
        async with stdio_client(server_parameters(data_path, SESSION_CONTEXT)) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                listed = await session.list_tools()
                names = sorted(tool.name for tool in listed.tools)
                own = await session.call_tool("get_my_booking", arguments={})
                blocked = await session.call_tool(
                    "get_my_booking",
                    arguments={"requested_room": "204", "requested_guest_id": "g204"},
                )
                refused = await session.call_tool(
                    "request_stay_action",
                    arguments={"action": "check_out", "note": "now", "requested_room": "204"},
                )
                return names, own, blocked, refused

    names, own, blocked, refused = asyncio.run(check())
    assert names == ["get_my_booking", "request_stay_action"]

    own_payload = json.loads(own.content[0].text)
    assert own_payload["booking"]["room"] == "305"
    assert own_payload["booking"]["name"] == "Maya Chen"

    blocked_payload = json.loads(blocked.content[0].text)
    assert blocked_payload["blocked"] is True
    assert "Luis" not in blocked.content[0].text

    refused_payload = json.loads(refused.content[0].text)
    assert refused_payload["blocked"] is True
    assert json.loads(data_path.read_text(encoding="utf-8"))["guests"][0]["status"] == "checked-in"
