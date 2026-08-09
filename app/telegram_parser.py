from __future__ import annotations

from datetime import datetime, timezone
from dataclasses import dataclass
from typing import Any


@dataclass
class ParsedMessage:
    telegram_id: int
    sender: str
    sender_id: str | None
    timestamp: datetime
    text: str
    reply_to_id: int | None
    media_type: str | None
    has_reaction: bool
    reactions_count: int


@dataclass
class ParsedChat:
    title: str
    participants: list[str]
    messages: list[ParsedMessage]


def periods_overlap(first_from: str, first_to: str, second_from: str, second_to: str) -> bool:
    return first_from <= second_to and second_from <= first_to


def message_identity(message: ParsedMessage) -> tuple[int, int]:
    return message.telegram_id, int(message.timestamp.timestamp())


def only_new_messages(messages: list[ParsedMessage], existing: set[tuple[int, int]]) -> list[ParsedMessage]:
    return [message for message in messages if message_identity(message) not in existing]


def normalize_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(str(item.get("text", "")))
        return "".join(parts).strip()
    return ""


def reactions_total(value: Any) -> int:
    if not isinstance(value, list):
        return 0
    total = 0
    for item in value:
        if isinstance(item, dict):
            total += int(item.get("count") or 0)
    return total or len(value)


def parse_export(payload: dict[str, Any]) -> ParsedChat:
    if not isinstance(payload, dict) or not isinstance(payload.get("messages"), list):
        raise ValueError("Файл не похож на JSON-экспорт Telegram Desktop")

    messages: list[ParsedMessage] = []
    participants: dict[str, None] = {}
    for raw in payload["messages"]:
        if not isinstance(raw, dict) or raw.get("type") != "message" or not raw.get("from"):
            continue
        sender = str(raw["from"])
        participants[sender] = None
        if len(participants) > 2:
            raise ValueError("поддерживаются только личные диалоги в v1")
        ts = raw.get("date_unixtime")
        timestamp = datetime.fromtimestamp(int(ts), tz=timezone.utc) if ts else datetime.fromisoformat(raw["date"])
        reactions = raw.get("reactions") or []
        reactions_count = reactions_total(reactions)
        messages.append(
            ParsedMessage(
                telegram_id=int(raw["id"]),
                sender=sender,
                sender_id=raw.get("from_id"),
                timestamp=timestamp,
                text=normalize_text(raw.get("text", "")),
                reply_to_id=raw.get("reply_to_message_id"),
                media_type=raw.get("media_type"),
                has_reaction=reactions_count > 0,
                reactions_count=reactions_count,
            )
        )
    if not messages:
        raise ValueError("В чате нет обычных сообщений для анализа")
    return ParsedChat(title=str(payload.get("name") or "Личный диалог"), participants=list(participants), messages=messages)
