from __future__ import annotations

import re

from app.telegram_parser import ParsedChat, ParsedMessage

PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d[\d\s().-]{7,}\d)(?!\d)")
URL_RE = re.compile(r"https?://\S+|t\.me/\S+|@\w+")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def anonymize_text(text: str) -> str:
    text = PHONE_RE.sub("[телефон скрыт]", text)
    text = EMAIL_RE.sub("[email скрыт]", text)
    return URL_RE.sub("[ссылка скрыта]", text)


def anonymized_senders(chat: ParsedChat) -> dict[str, str]:
    return {name: f"Пользователь {chr(65 + index)}" for index, name in enumerate(chat.participants)}


def lightweight_line(message: ParsedMessage, aliases: dict[str, str]) -> str:
    when = message.timestamp.strftime("%Y-%m-%d %H:%M")
    text = anonymize_text(message.text).replace("\n", " ").strip()
    if message.media_type and not text:
        text = f"[{message.media_type}]"
    return f"{when} | {aliases.get(message.sender, 'Пользователь')} | {text[:600]}"


def prepare_for_llm(chat: ParsedChat, limit: int) -> list[str]:
    aliases = anonymized_senders(chat)
    return [lightweight_line(message, aliases) for message in chat.messages[-limit:]]


def anonymize_metrics(value, aliases: dict[str, str]):
    if isinstance(value, dict):
        return {anonymize_metrics(key, aliases): anonymize_metrics(item, aliases) for key, item in value.items()}
    if isinstance(value, list):
        return [anonymize_metrics(item, aliases) for item in value]
    if isinstance(value, str):
        result = value
        for original, alias in aliases.items():
            result = result.replace(original, alias)
        return anonymize_text(result)
    return value
