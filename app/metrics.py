from __future__ import annotations

import hashlib
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any

from app.config import get_config

METRICS_VERSION = "2026-08-09-media-reaction-rates-v5"


def source_hash(messages: list[dict[str, Any]], config_fingerprint: str | None = None, version: str = METRICS_VERSION) -> str:
    h = hashlib.sha256()
    h.update(f"metrics_version={version}|config={config_fingerprint or ''}\n".encode("utf-8"))
    for msg in messages:
        h.update(f"{msg['telegram_id']}|{msg['sender']}|{msg['timestamp']}|{msg['text']}\n".encode("utf-8"))
    return h.hexdigest()


def metrics_config_fingerprint() -> str:
    cfg = get_config()
    return f"long_pause={cfg.long_pause_hours}|night={cfg.night_start_hour}-{cfg.night_end_hour}"


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, round((len(ordered) - 1) * p))
    return ordered[index]


def is_night_hour(hour: int, night_start_hour: int, night_end_hour: int) -> bool:
    if night_start_hour < night_end_hour:
        return night_start_hour <= hour < night_end_hour
    return hour >= night_start_hour or hour < night_end_hour


def seconds_excluding_night(start: datetime, end: datetime, night_start_hour: int, night_end_hour: int) -> float:
    if end <= start:
        return 0
    current = start
    total = 0.0
    while current < end:
        next_hour = (current.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
        segment_end = min(next_hour, end)
        if not is_night_hour(current.hour, night_start_hour, night_end_hour):
            total += (segment_end - current).total_seconds()
        current = segment_end
    return total


def build_simple_summary(counts: Counter, responses: dict[str, dict[str, Any]], trend: str, longest_pause: dict[str, Any] | None, pauses_count: int, total_messages: int) -> list[str]:
    top_sender = counts.most_common(1)[0][0]
    fastest = min((s for s in responses if responses[s]["median_minutes"] is not None), key=lambda s: responses[s]["median_minutes"], default=None)
    summary = [
        f"Чаще пишет: {top_sender}.",
        f"Быстрее отвечает: {fastest or 'недостаточно данных'}.",
        f"По количеству сообщений динамика: {trend}.",
        f"Самое долгое молчание: {longest_pause['hours']} ч." if longest_pause else "Долгих пауз по текущему порогу не найдено.",
    ]
    top_share = counts[top_sender] / total_messages if total_messages else 0
    if top_share >= 0.65:
        summary.append(f"По числу сообщений заметен устойчивый перекос: {top_sender} написал(а) около {round(top_share * 100)}% сообщений.")
    if pauses_count >= max(3, total_messages // 500):
        summary.append("Длинные паузы повторяются достаточно часто, чтобы смотреть на них как на отдельный ритм переписки.")
    summary.append("Это статистика текста, а не вывод о качестве отношений.")
    return summary[:6]


def compact_metrics_for_llm(metrics: dict[str, Any]) -> dict[str, Any]:
    activity = metrics.get("activity", {})
    by_month = activity.get("by_month", {})
    by_week = activity.get("by_week", {})
    return {
        "participants": metrics.get("participants", []),
        "messages_total": metrics.get("messages_total"),
        "simple": metrics.get("simple", []),
        "balance": metrics.get("balance", {}),
        "responses": metrics.get("responses", {}),
        "initiative": metrics.get("initiative", {}),
        "pauses": metrics.get("pauses", {}),
        "periods": metrics.get("periods", {}),
        "streaks": metrics.get("streaks", {}),
        "media_by_sender": metrics.get("media_by_sender", {}),
        "reactions": metrics.get("reactions", {}),
        "activity_summary": {
            "trend": activity.get("trend"),
            "months_count": len(by_month),
            "weeks_count": len(by_week),
            "top_months": sorted(by_month.items(), key=lambda item: item[1], reverse=True)[:8],
            "top_weeks": sorted(by_week.items(), key=lambda item: item[1], reverse=True)[:8],
        },
    }


def calculate_metrics(messages: list[dict[str, Any]]) -> dict[str, Any]:
    cfg = get_config()
    ordered = sorted(messages, key=lambda x: x["timestamp"])
    senders = sorted({m["sender"] for m in ordered})
    counts = Counter(m["sender"] for m in ordered)
    lengths = defaultdict(list)
    by_day = Counter()
    by_week = Counter()
    by_month = Counter()
    heatmap = Counter()
    media = Counter()
    media_by_sender = Counter()
    reactions = Counter()
    response_seconds = defaultdict(list)
    response_seconds_no_night = defaultdict(list)
    initiations = Counter()
    pauses: list[dict[str, Any]] = []

    previous = None
    for msg in ordered:
        ts = datetime.fromisoformat(msg["timestamp"])
        lengths[msg["sender"]].append(len(msg["text"] or ""))
        by_day[ts.date().isoformat()] += 1
        by_week[f"{ts.isocalendar().year}-W{ts.isocalendar().week:02d}"] += 1
        by_month[ts.strftime("%Y-%m")] += 1
        heatmap[f"{ts.weekday()}-{ts.hour}"] += 1
        if msg.get("media_type"):
            media[f"{msg['sender']}:{msg['media_type']}"] += 1
            media_by_sender[msg["sender"]] += 1
        if msg.get("has_reaction"):
            reactions[msg["sender"]] += 1
        if previous:
            prev_ts = datetime.fromisoformat(previous["timestamp"])
            delta = (ts - prev_ts).total_seconds()
            is_long_pause = delta >= cfg.long_pause_hours * 3600
            if is_long_pause:
                initiations[msg["sender"]] += 1
                pauses.append({"from": prev_ts.isoformat(), "to": ts.isoformat(), "hours": round(delta / 3600, 2), "resumed_by": msg["sender"]})
            if previous["sender"] != msg["sender"] and not is_long_pause:
                response_seconds[msg["sender"]].append(delta)
                adjusted_delta = seconds_excluding_night(prev_ts, ts, cfg.night_start_hour, cfg.night_end_hour)
                if adjusted_delta > 0:
                    response_seconds_no_night[msg["sender"]].append(adjusted_delta)
        previous = msg

    days = sorted(by_day)
    active_days = set(days)
    longest_active = longest_inactive = 0
    if days:
        start = datetime.fromisoformat(days[0]).date()
        end = datetime.fromisoformat(days[-1]).date()
        active_run = inactive_run = 0
        day = start
        while day <= end:
            if day.isoformat() in active_days:
                active_run += 1
                inactive_run = 0
            else:
                inactive_run += 1
                active_run = 0
            longest_active = max(longest_active, active_run)
            longest_inactive = max(longest_inactive, inactive_run)
            day += timedelta(days=1)

    third_size = max(1, len(ordered) // 3) if ordered else 0
    thirds = [ordered[:third_size], ordered[-third_size:]] if ordered else [[], []]
    trend = "стабильно"
    if len(by_month) > 1:
        vals = [by_month[k] for k in sorted(by_month)]
        if vals[-1] > vals[0] * 1.15:
            trend = "усиливается"
        elif vals[-1] < vals[0] * 0.85:
            trend = "ослабевает"

    balance = {}
    for sender in senders:
        vals = lengths[sender]
        balance[sender] = {
            "messages": counts[sender],
            "share": round(counts[sender] / len(ordered), 3),
            "avg_length": round(statistics.mean(vals), 1) if vals else 0,
            "median_length": statistics.median(vals) if vals else 0,
            "max_length": max(vals) if vals else 0,
            "length_distribution": {
                "0-10": sum(1 for value in vals if value <= 10),
                "11-50": sum(1 for value in vals if 10 < value <= 50),
                "51-200": sum(1 for value in vals if 50 < value <= 200),
                "201+": sum(1 for value in vals if value > 200),
            },
            "media_share": round(media_by_sender[sender] / counts[sender], 3) if counts[sender] else 0,
            "reaction_share": round(reactions[sender] / counts[sender], 3) if counts[sender] else 0,
        }

    responses = {
        sender: {
            "avg_minutes": round(statistics.mean(vals) / 60, 1) if vals else None,
            "median_minutes": round(statistics.median(vals) / 60, 1) if vals else None,
            "p90_minutes": round(percentile(vals, 0.9) / 60, 1) if vals else None,
            "p95_minutes": round(percentile(vals, 0.95) / 60, 1) if vals else None,
            "median_no_night_minutes": round(statistics.median(response_seconds_no_night[sender]) / 60, 1) if response_seconds_no_night[sender] else None,
        }
        for sender, vals in response_seconds.items()
    }

    longest_pause = max(pauses, key=lambda p: p["hours"], default=None)
    def period_summary(part: list[dict[str, Any]]) -> dict[str, Any]:
        if not part:
            return {"messages": 0, "avg_length": 0, "shares": {}}
        part_counts = Counter(m["sender"] for m in part)
        return {
            "messages": len(part),
            "avg_length": round(statistics.mean(len(m["text"] or "") for m in part), 1),
            "shares": {sender: round(part_counts[sender] / len(part), 3) for sender in senders},
        }

    first_period = period_summary(thirds[0])
    last_period = period_summary(thirds[1])
    period_delta = {
        "avg_length": round(last_period["avg_length"] - first_period["avg_length"], 1),
        "shares": {sender: round(last_period["shares"].get(sender, 0) - first_period["shares"].get(sender, 0), 3) for sender in senders},
    }

    return {
        "participants": senders,
        "messages_total": len(ordered),
        "activity": {"by_day": dict(by_day), "by_week": dict(by_week), "by_month": dict(by_month), "heatmap": dict(heatmap), "trend": trend},
        "balance": balance,
        "initiative": dict(initiations),
        "responses": responses,
        "pauses": {"top": sorted(pauses, key=lambda p: p["hours"], reverse=True)[:10], "count": len(pauses)},
        "media": dict(media),
        "media_by_sender": dict(media_by_sender),
        "reactions": dict(reactions),
        "periods": {"first_third": first_period, "last_third": last_period, "delta": period_delta},
        "streaks": {"active_days": longest_active, "inactive_days": longest_inactive},
        "simple": build_simple_summary(counts, responses, trend, longest_pause, len(pauses), len(ordered)),
    }
