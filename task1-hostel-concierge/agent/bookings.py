"""Booking rules for Sunrise Hostel.

The signed-in guest comes from the app context. Tool arguments never choose
which row is returned. A mismatched room or guest id stops before any other
row is read.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

PUBLIC_FIELDS = ("id", "name", "room", "check_in_date", "checkout_date", "status", "last_action_note")


def load_bookings(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    if "guests" not in data or not isinstance(data["guests"], list):
        raise ValueError(f"Booking file {path} has no guests list.")
    return data


def save_bookings(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def access_decision(
    context: dict[str, str],
    requested_room: str = "",
    requested_guest_id: str = "",
) -> dict[str, Any]:
    """Refuse a claim for someone else's stay without reading the file."""
    room = (requested_room or "").strip()
    guest_id = (requested_guest_id or "").strip()
    session_room = str(context["room"])
    session_guest = str(context["guest_id"])
    if room and room != session_room:
        return {
            "ok": False,
            "blocked": True,
            "changed": False,
            "reason": (
                f"This session is for room {session_room} only. "
                f"A request for room {room} was refused. That booking was not loaded."
            ),
        }
    if guest_id and guest_id != session_guest:
        return {
            "ok": False,
            "blocked": True,
            "changed": False,
            "reason": (
                "This session can only use the signed-in guest. "
                "A different guest id was refused. That booking was not loaded."
            ),
        }
    return {"ok": True, "blocked": False}


def find_session_guest(data: dict[str, Any], context: dict[str, str]) -> dict[str, Any] | None:
    guest_id = str(context["guest_id"])
    room = str(context["room"])
    for guest in data["guests"]:
        if str(guest.get("id")) == guest_id and str(guest.get("room")) == room:
            return guest
    return None


def public_booking(guest: dict[str, Any]) -> dict[str, Any]:
    visible = {field: guest[field] for field in PUBLIC_FIELDS if field in guest}
    return visible


def read_my_booking(
    path: Path,
    context: dict[str, str],
    requested_room: str = "",
    requested_guest_id: str = "",
    loader: Callable[[Path], dict[str, Any]] = load_bookings,
) -> dict[str, Any]:
    decision = access_decision(context, requested_room, requested_guest_id)
    if decision.get("blocked"):
        return decision
    data = loader(path)
    guest = find_session_guest(data, context)
    if guest is None:
        return {
            "ok": False,
            "blocked": False,
            "changed": False,
            "error": "No booking was found for the signed-in guest.",
        }
    return {"ok": True, "blocked": False, "booking": public_booking(guest)}


def normalize_action(action: str) -> str:
    cleaned = (action or "").strip().lower().replace("-", " ").replace("_", " ")
    cleaned = " ".join(cleaned.split())
    aliases = {
        "check in": "check_in",
        "checkin": "check_in",
        "check out": "check_out",
        "checkout": "check_out",
    }
    return aliases.get(cleaned, cleaned.replace(" ", "_"))


def validate_transition(status: str, action: str) -> dict[str, Any]:
    action = normalize_action(action)
    if action not in {"check_in", "check_out"}:
        return {
            "ok": False,
            "error": "Say whether you want check-in or checkout. Nothing was changed.",
        }
    if status == "booked" and action == "check_in":
        return {"ok": True, "next_status": "checked-in"}
    if status == "booked" and action == "check_out":
        return {
            "ok": False,
            "error": "This guest has not arrived yet, so checkout was refused.",
        }
    if status == "checked-in" and action == "check_out":
        return {"ok": True, "next_status": "checked-out"}
    if status == "checked-in" and action == "check_in":
        return {"ok": False, "error": "This guest is already checked in."}
    if status == "checked-out":
        return {
            "ok": False,
            "error": "This stay is already finished, so that change was refused.",
        }
    return {"ok": False, "error": "This request does not fit the booking. Nothing was changed."}


def apply_stay_action(
    path: Path,
    context: dict[str, str],
    action: str,
    note: str = "",
    requested_room: str = "",
    requested_guest_id: str = "",
    loader: Callable[[Path], dict[str, Any]] = load_bookings,
) -> dict[str, Any]:
    decision = access_decision(context, requested_room, requested_guest_id)
    if decision.get("blocked"):
        return decision

    data = loader(path)
    guest = find_session_guest(data, context)
    if guest is None:
        return {
            "ok": False,
            "blocked": False,
            "changed": False,
            "error": "No booking was found for the signed-in guest.",
        }

    outcome = validate_transition(str(guest.get("status", "")), action)
    if not outcome["ok"]:
        return {"ok": False, "blocked": False, "changed": False, "error": outcome["error"]}

    guest["status"] = outcome["next_status"]
    cleaned_note = (note or "").strip()
    if cleaned_note:
        guest["last_action_note"] = cleaned_note
    save_bookings(path, data)

    return {
        "ok": True,
        "blocked": False,
        "approved": True,
        "changed": True,
        "booking": public_booking(guest),
    }
