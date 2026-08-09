from __future__ import annotations

import re
import hashlib
import statistics
from collections import Counter
from datetime import datetime
from typing import Any

WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё]{3,}")
EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF]")
STOP_WORDS = {
    "это", "как", "что", "или", "для", "тебя", "меня", "если", "там", "тут", "вот", "она", "они", "его", "еще", "ещё",
    "the", "and", "you", "that", "this", "with", "for", "are", "was", "have",
}


def calculate_profile(messages: list[dict[str, Any]], chats_count: int, self_identifier: str | None = None, all_messages: list[dict[str, Any]] | None = None, long_pause_hours: int = 12) -> dict[str, Any]:
    lengths = [len(message.get("text") or "") for message in messages]
    by_hour = Counter()
    by_weekday = Counter()
    media = Counter()
    words = Counter()
    emoji_count = 0

    for message in messages:
        ts = datetime.fromisoformat(message["timestamp"])
        text = message.get("text") or ""
        by_hour[ts.hour] += 1
        by_weekday[ts.weekday()] += 1
        if message.get("media_type"):
            media[message["media_type"]] += 1
        emoji_count += len(EMOJI_RE.findall(text))
        for word in WORD_RE.findall(text.lower()):
            if word not in STOP_WORDS:
                words[word] += 1

    total = len(messages)
    response_seconds: list[float] = []
    initiations = 0
    possible_initiations = 0
    if self_identifier and all_messages:
        previous_by_chat: dict[int, dict[str, Any]] = {}
        for message in sorted(all_messages, key=lambda item: (item["chat_id"], item["timestamp"])):
            previous = previous_by_chat.get(message["chat_id"])
            if previous:
                ts = datetime.fromisoformat(message["timestamp"])
                prev_ts = datetime.fromisoformat(previous["timestamp"])
                delta = (ts - prev_ts).total_seconds()
                if delta >= long_pause_hours * 3600:
                    possible_initiations += 1
                    if message["sender"] == self_identifier:
                        initiations += 1
                elif previous["sender"] != message["sender"] and message["sender"] == self_identifier:
                    response_seconds.append(delta)
            previous_by_chat[message["chat_id"]] = message

    return {
        "messages_total": total,
        "chats_count": chats_count,
        "small_sample": chats_count <= 1,
        "avg_length": round(statistics.mean(lengths), 1) if lengths else 0,
        "median_length": statistics.median(lengths) if lengths else 0,
        "top_hours": by_hour.most_common(5),
        "top_weekdays": by_weekday.most_common(7),
        "media": dict(media),
        "emoji_per_100_messages": round(emoji_count / total * 100, 1) if total else 0,
        "frequent_words": words.most_common(20),
        "typical_response_minutes": round(statistics.median(response_seconds) / 60, 1) if response_seconds else None,
        "initiation_share": round(initiations / possible_initiations, 3) if possible_initiations else None,
        "initiations": {"self": initiations, "total_after_long_pause": possible_initiations},
        "notes": [
            "Выборка пока небольшая: портрет построен по одному чату." if chats_count <= 1 else f"Портрет построен по {chats_count} чатам.",
            "Это описательная статистика ваших сообщений, без оценки качества общения.",
        ],
    }


def profile_source_hash(messages: list[dict[str, Any]], chats_count: int, self_identifier: str, all_messages: list[dict[str, Any]] | None = None) -> str:
    h = hashlib.sha256()
    h.update(f"self={self_identifier}|chats={chats_count}\n".encode("utf-8"))
    for message in messages:
        h.update(f"{message['chat_id']}|{message['telegram_id']}|{message['timestamp']}|{message.get('text') or ''}\n".encode("utf-8"))
    for message in all_messages or []:
        h.update(f"all|{message['chat_id']}|{message['telegram_id']}|{message['sender']}|{message['timestamp']}\n".encode("utf-8"))
    return h.hexdigest()
