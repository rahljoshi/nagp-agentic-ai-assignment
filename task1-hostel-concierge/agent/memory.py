"""Short-term memory: the message list for one concierge session."""

from __future__ import annotations

from typing import Any


class Memory:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    def add(self, message: dict[str, Any]) -> None:
        self.messages.append(message)

    def snapshot(self) -> list[dict[str, Any]]:
        return list(self.messages)
