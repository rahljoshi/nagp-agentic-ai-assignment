"""MCP server with two tools: a read, and a stay change.

Guest id and room come from the process environment, which the app sets from
the logged-in session. They are not tool arguments the model can choose.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

logging.basicConfig(level=logging.WARNING, stream=sys.stderr)

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp.server.fastmcp import FastMCP

from agent.bookings import apply_stay_action, read_my_booking
from agent.config import DATA_PATH

mcp = FastMCP("sunrise-hostel")


def session_context() -> dict[str, str]:
    guest_id = os.environ.get("HOSTEL_GUEST_ID", "").strip()
    room = os.environ.get("HOSTEL_ROOM", "").strip()
    if not guest_id or not room:
        raise RuntimeError("HOSTEL_GUEST_ID and HOSTEL_ROOM must be set by the app.")
    return {"guest_id": guest_id, "room": room}


def data_path() -> Path:
    raw = os.environ.get("HOSTEL_DATA_PATH", "").strip()
    return Path(raw) if raw else DATA_PATH


def dump(payload: dict) -> str:
    return json.dumps(payload)


@mcp.tool(structured_output=False)
def get_my_booking(requested_room: str = "", requested_guest_id: str = "") -> str:
    """Read the signed-in guest's room, dates, and status.

    Do not pass the session guest id or room. Those come from the app.
    Pass requested_room or requested_guest_id only when the guest typed a
    different room or id. The server blocks a mismatch and does not load that
    booking. Leave both empty to read the signed-in guest.
    """
    try:
        payload = read_my_booking(
            data_path(),
            session_context(),
            requested_room=requested_room,
            requested_guest_id=requested_guest_id,
        )
    except Exception as exc:  # noqa: BLE001 — the guest should see a clear error, not a traceback
        payload = {
            "ok": False,
            "blocked": False,
            "changed": False,
            "error": f"The booking file could not be read. {exc}",
        }
    return dump(payload)


@mcp.tool(structured_output=False)
def request_stay_action(
    action: str,
    note: str = "",
    requested_room: str = "",
    requested_guest_id: str = "",
) -> str:
    """Check the signed-in guest in or out.

    action is check_in or check_out. note is an optional detail such as
    "tomorrow at 7 am". The signed-in guest and room come from the app, not
    from you. Pass requested_room or requested_guest_id only if the guest
    typed a different one; a mismatch is refused and nothing is written.
    The host approves this tool before it runs. Invalid status changes are
    refused and the file is left unchanged.
    """
    try:
        payload = apply_stay_action(
            data_path(),
            session_context(),
            action=action,
            note=note,
            requested_room=requested_room,
            requested_guest_id=requested_guest_id,
        )
    except Exception as exc:  # noqa: BLE001
        payload = {
            "ok": False,
            "blocked": False,
            "changed": False,
            "error": f"The stay change could not be completed. {exc}",
        }
    return dump(payload)


if __name__ == "__main__":
    mcp.run(transport="stdio")
