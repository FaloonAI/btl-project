from __future__ import annotations

import json
from html import escape
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.annotations import annotations_source_hash, validate_annotation_range
from app.cache import cache_is_fresh
from app.config import get_config, get_env, update_config_values, update_env_values
from app.db import connect, dumps, get_setting, init_db, loads, set_setting
from app.llm import build_chat_analysis_payload, profile_prompt_hash, prompt_hash, request_chat_analysis, request_profile_analysis, safe_error_message
from app.metrics import calculate_metrics, compact_metrics_for_llm, metrics_config_fingerprint, source_hash
from app.preprocess import anonymize_metrics, anonymized_senders, prepare_for_llm
from app.profile import calculate_profile, profile_source_hash
from app.telegram_parser import ParsedChat, parse_export, periods_overlap

def startup() -> None:
    init_db()


@asynccontextmanager
async def lifespan(app: FastAPI):
    startup()
    yield


app = FastAPI(title="BTL Project", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="frontend"), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse("frontend/index.html")


@app.get("/api/health")
def health() -> dict:
    with connect() as conn:
        conn.execute("SELECT 1").fetchone()
    return {"ok": True, "database": "ok"}


def message_rows(chat_id: int) -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM messages WHERE chat_id = ? ORDER BY timestamp", (chat_id,)).fetchall()
    return [dict(row) for row in rows]


def cached_or_calculate(chat_id: int) -> dict:
    cfg = get_config()
    with connect() as conn:
        if not conn.execute("SELECT id FROM chats WHERE id = ?", (chat_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Чат не найден")
    rows = message_rows(chat_id)
    h = source_hash(rows, metrics_config_fingerprint())
    with connect() as conn:
        cached = conn.execute("SELECT payload_json, source_hash, computed_at FROM analysis_cache WHERE chat_id = ? AND cache_key = 'metrics'", (chat_id,)).fetchone()
        if cached and cached["source_hash"] == h and cache_is_fresh(cached["computed_at"], cfg.cache_ttl_seconds):
            return loads(cached["payload_json"])
        metrics = calculate_metrics(rows)
        conn.execute(
            "INSERT INTO analysis_cache(chat_id, cache_key, computed_at, payload_json, source_hash) VALUES(?,?,?,?,?) "
            "ON CONFLICT(chat_id, cache_key) DO UPDATE SET computed_at=excluded.computed_at, payload_json=excluded.payload_json, source_hash=excluded.source_hash",
            (chat_id, "metrics", datetime.now(timezone.utc).isoformat(), dumps(metrics), h),
        )
        conn.execute(
            "INSERT INTO analysis_results(chat_id, generated_at, metrics_json) VALUES(?,?,?)",
            (chat_id, datetime.now(timezone.utc).isoformat(), dumps(metrics)),
        )
        return metrics


def build_llm_input(chat_id: int, include_annotations: bool) -> dict:
    rows = message_rows(chat_id)
    if not rows:
        raise HTTPException(status_code=404, detail="Чат не найден")
    metrics = cached_or_calculate(chat_id)
    participants = []
    with connect() as conn:
        chat = conn.execute("SELECT participants FROM chats WHERE id = ?", (chat_id,)).fetchone()
        if chat:
            participants = loads(chat["participants"])
    aliases = anonymized_senders(ParsedChat(title="", participants=participants, messages=[]))
    llm_metrics = anonymize_metrics(compact_metrics_for_llm(metrics), aliases)
    context_limit = get_config().llm_context_message_limit
    lines = [row["llm_text"] for row in rows[-context_limit:]]
    llm_annotations: list[dict] = []
    annotations_hash = ""
    if include_annotations:
        with connect() as conn:
            annotation_rows = conn.execute("SELECT date_from, date_to, label, comment FROM annotations WHERE chat_id = ? ORDER BY date_from, id", (chat_id,)).fetchall()
        raw_annotations = [dict(row) for row in annotation_rows]
        annotations_hash = annotations_source_hash(raw_annotations)
        llm_annotations = anonymize_metrics(raw_annotations, aliases)
    return {
        "rows": rows,
        "metrics": llm_metrics,
        "lines": lines,
        "annotations": llm_annotations,
        "annotations_hash": annotations_hash,
        "context_truncated": len(rows) > context_limit,
        "context_messages_used": len(lines),
        "messages_total": len(rows),
    }


def mask_llm_lines(lines: list[str]) -> list[str]:
    masked = []
    for line in lines:
        parts = line.split(" | ", 2)
        if len(parts) == 3:
            masked.append(f"{parts[0]} | {parts[1]} | [текст скрыт в preview]")
        else:
            masked.append("[текст скрыт в preview]")
    return masked


def markdown_value(value) -> str:
    if value is None:
        return "н/д"
    return str(value).replace("\n", " ").strip()


def top_markdown_items(items: dict, suffix: str = "", limit: int = 8) -> str:
    rows = sorted((items or {}).items(), key=lambda item: item[1], reverse=True)[:limit]
    return "\n".join(f"- {markdown_value(key)}: {markdown_value(value)}{suffix}" for key, value in rows) or "- Нет данных."


def top_heatmap_slots(heatmap: dict, limit: int = 8) -> str:
    weekday_names = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    rows = sorted((heatmap or {}).items(), key=lambda item: item[1], reverse=True)[:limit]
    result = []
    for key, value in rows:
        day, hour = key.split("-", 1)
        result.append(f"- {weekday_names[int(day)]} {hour}:00: {value} сообщений")
    return "\n".join(result) or "- Нет данных."


def build_markdown_report(chat: dict, metrics: dict, annotations: list[dict], llm_summary: str | None = None, profile: dict | None = None) -> str:
    simple = "\n".join(f"- {markdown_value(item)}" for item in metrics.get("simple", [])) or "- Нет данных."
    participants = ", ".join(loads(chat["participants"]))
    balance = "\n".join(
        f"- {markdown_value(name)}: {item.get('messages', 0)} сообщений, доля {round((item.get('share') or 0) * 100)}%, средняя длина {item.get('avg_length', 0)} симв."
        for name, item in (metrics.get("balance") or {}).items()
    ) or "- Нет данных."
    responses = "\n".join(
        f"- {markdown_value(name)}: медиана {item.get('median_minutes', 'н/д')} мин, медиана без ночи {item.get('median_no_night_minutes', 'н/д')} мин"
        for name, item in (metrics.get("responses") or {}).items()
    ) or "- Нет данных."
    pauses = "\n".join(
        f"- {pause.get('from', '')[:10]} -> {pause.get('to', '')[:10]}: {pause.get('hours')} ч, возобновил(а) {markdown_value(pause.get('resumed_by'))}"
        for pause in (metrics.get("pauses") or {}).get("top", [])[:5]
    ) or "- Долгих пауз по текущему порогу не найдено."
    notes = "\n".join(
        f"- {item['date_from']} -> {item['date_to']}: {markdown_value(item['label'])}. {markdown_value(item.get('comment') or '')}".rstrip()
        for item in annotations
    ) or "- Аннотаций нет."
    months = top_markdown_items((metrics.get("activity") or {}).get("by_month"), " сообщений")
    weeks = top_markdown_items((metrics.get("activity") or {}).get("by_week"), " сообщений")
    days = top_markdown_items((metrics.get("activity") or {}).get("by_day"), " сообщений")
    heatmap = top_heatmap_slots((metrics.get("activity") or {}).get("heatmap"))
    media = top_markdown_items(metrics.get("media"))
    media_by_sender = top_markdown_items(metrics.get("media_by_sender"))
    reactions = top_markdown_items(metrics.get("reactions"))
    periods = metrics.get("periods") or {}
    period_lines = [
        f"- Средняя длина в первой трети: {markdown_value((periods.get('first_third') or {}).get('avg_length'))} симв.",
        f"- Средняя длина в последней трети: {markdown_value((periods.get('last_third') or {}).get('avg_length'))} симв.",
        f"- Изменение средней длины: {markdown_value((periods.get('delta') or {}).get('avg_length'))} симв.",
    ]
    llm_block = llm_summary or "LLM-сводка ещё не запускалась или отсутствует в локальном кэше. Новый LLM-запрос при экспорте не выполняется."
    profile_block = "Цифровой портрет не включён: пользователь не выбран в настройке “Кто здесь вы”."
    if profile:
        words = ", ".join(word for word, _ in profile.get("frequent_words", [])[:10]) or "нет данных"
        profile_block = "\n".join(
            [
                f"- Сообщений пользователя: {profile.get('messages_total')}",
                f"- Чатов: {profile.get('chats_count')}",
                f"- Средняя длина: {profile.get('avg_length')} симв.",
                f"- Типичный ответ: {markdown_value(profile.get('typical_response_minutes'))} мин",
                f"- Доля инициации: {markdown_value(profile.get('initiation_share'))}",
                f"- Частые слова: {words}",
            ]
        )
    return f"""# Отчёт BTL Project: {markdown_value(chat['title'])}

Сгенерировано локально: {datetime.now(timezone.utc).isoformat()}

## Чат

- Период: {chat['date_from'][:10]} -> {chat['date_to'][:10]}
- Сообщений: {chat['messages_count']}
- Участники: {participants}

## Короткая сводка

{simple}

## Участие

{balance}

## Скорость ответов

{responses}

## Активность

### Месяцы

{months}

### Недели

{weeks}

### Дни

{days}

### Heatmap: самые активные слоты

{heatmap}

## Долгие паузы

{pauses}

## Первая и последняя треть

{chr(10).join(period_lines)}

## Медиа

{media}

### Медиа по участникам

{media_by_sender}

## Реакции

{reactions}

## Аннотации

{notes}

## LLM-сводка из локального кэша

{llm_block}

## Цифровой портрет

{profile_block}

## Приватность

Отчёт сформирован локально из SQLite. Новый LLM-запрос при экспорте не выполняется.
"""


def build_html_report(markdown_report: str, title: str) -> str:
    return f"""<!doctype html>
<html lang="ru">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>{escape(title)}</title>
    <style>
      body {{ margin: 0; background: #f7f3ea; color: #211b16; font-family: Georgia, 'Times New Roman', serif; }}
      main {{ max-width: 900px; margin: 0 auto; padding: 48px 24px; }}
      pre {{ white-space: pre-wrap; line-height: 1.55; font-size: 16px; background: #fffaf0; border: 1px solid #ddcfb7; border-radius: 18px; padding: 28px; }}
      @media print {{ body {{ background: white; }} main {{ padding: 0; }} pre {{ border: 0; padding: 0; }} }}
    </style>
  </head>
  <body>
    <main><pre>{escape(markdown_report)}</pre></main>
  </body>
</html>"""


def find_similar_chat(chat: ParsedChat) -> dict | None:
    ordered = sorted(chat.messages, key=lambda m: m.timestamp)
    participants = set(chat.participants)
    date_from = ordered[0].timestamp.isoformat()
    date_to = ordered[-1].timestamp.isoformat()
    with connect() as conn:
        rows = conn.execute("SELECT * FROM chats").fetchall()
    for row in rows:
        existing_participants = set(loads(row["participants"]))
        overlaps = periods_overlap(row["date_from"], row["date_to"], date_from, date_to)
        if existing_participants == participants and overlaps:
            return dict(row)
    return None


def save_chat(chat: ParsedChat) -> int:
    ordered = sorted(chat.messages, key=lambda m: m.timestamp)
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        chat_id = conn.execute(
            "INSERT INTO chats(title, imported_at, date_from, date_to, messages_count, participants) VALUES(?,?,?,?,?,?)",
            (chat.title, now, ordered[0].timestamp.isoformat(), ordered[-1].timestamp.isoformat(), len(ordered), dumps(chat.participants)),
        ).lastrowid
        for msg in ordered:
            llm_text = prepare_for_llm(ParsedChat(title=chat.title, participants=chat.participants, messages=[msg]), 1)[0]
            conn.execute(
                "INSERT INTO messages(telegram_id, chat_id, sender, sender_id, timestamp, text, llm_text, reply_to_id, media_type, has_reaction, reactions_count) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (msg.telegram_id, chat_id, msg.sender, msg.sender_id, msg.timestamp.isoformat(), msg.text, llm_text, msg.reply_to_id, msg.media_type, int(msg.has_reaction), msg.reactions_count),
            )
        conn.execute("DELETE FROM analysis_cache WHERE cache_key LIKE 'profile:%'")
    return int(chat_id)


def insert_messages(conn, chat_id: int, chat: ParsedChat) -> int:
    inserted = 0
    for msg in sorted(chat.messages, key=lambda m: m.timestamp):
        llm_text = prepare_for_llm(ParsedChat(title=chat.title, participants=chat.participants, messages=[msg]), 1)[0]
        cursor = conn.execute(
            "INSERT OR IGNORE INTO messages(telegram_id, chat_id, sender, sender_id, timestamp, text, llm_text, reply_to_id, media_type, has_reaction, reactions_count) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (msg.telegram_id, chat_id, msg.sender, msg.sender_id, msg.timestamp.isoformat(), msg.text, llm_text, msg.reply_to_id, msg.media_type, int(msg.has_reaction), msg.reactions_count),
        )
        inserted += cursor.rowcount
    return inserted


def merge_chat(existing_chat_id: int, chat: ParsedChat) -> dict:
    with connect() as conn:
        inserted = insert_messages(conn, existing_chat_id, chat)
        bounds = conn.execute("SELECT MIN(timestamp) AS date_from, MAX(timestamp) AS date_to, COUNT(*) AS count FROM messages WHERE chat_id = ?", (existing_chat_id,)).fetchone()
        conn.execute(
            "UPDATE chats SET date_from = ?, date_to = ?, messages_count = ? WHERE id = ?",
            (bounds["date_from"], bounds["date_to"], bounds["count"], existing_chat_id),
        )
        conn.execute("DELETE FROM analysis_cache WHERE chat_id = ?", (existing_chat_id,))
        conn.execute("DELETE FROM analysis_cache WHERE cache_key LIKE 'profile:%'")
        conn.execute("DELETE FROM analysis_results WHERE chat_id = ?", (existing_chat_id,))
    return {"chat_id": existing_chat_id, "inserted": inserted, "messages_count": bounds["count"], "metrics": cached_or_calculate(existing_chat_id)}


@app.post("/api/chats/import")
async def import_chat(file: UploadFile = File(...), duplicate_action: str | None = None) -> dict:
    try:
        payload = json.loads((await file.read()).decode("utf-8"))
        chat = parse_export(payload)
        similar = find_similar_chat(chat)
        if similar and duplicate_action == "merge":
            merged = merge_chat(similar["id"], chat)
            return {
                **merged,
                "merged": True,
                "participants": chat.participants,
                "self_identifier": get_setting("self_identifier"),
                "warning": f"Чат объединён. Добавлено новых сообщений: {merged['inserted']}. Всего сообщений: {merged['messages_count']}.",
            }
        if similar and duplicate_action != "separate":
            return {
                "duplicate": True,
                "message": "Похожий чат с теми же участниками и пересекающимся периодом уже загружен. Выберите: объединить без дублей или сохранить отдельной версией.",
                "existing_chat": {"id": similar["id"], "title": similar["title"], "date_from": similar["date_from"], "date_to": similar["date_to"]},
            }
        chat_id = save_chat(chat)
        return {
            "chat_id": chat_id,
            "participants": chat.participants,
            "self_identifier": get_setting("self_identifier"),
            "metrics": cached_or_calculate(chat_id),
            "warning": "Данные остаются локально. При LLM-запросе отправляется только анонимизированная облегчённая версия.",
        }
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="Битый JSON или неверная кодировка файла") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/chats")
def list_chats() -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM chats ORDER BY imported_at DESC").fetchall()
    return [{**dict(row), "participants": loads(row["participants"])} for row in rows]


@app.get("/api/settings")
def get_settings() -> dict:
    return {"self_identifier": get_setting("self_identifier")}


@app.get("/api/llm/settings")
def get_llm_settings() -> dict:
    env = get_env()
    cfg = get_config()
    return {
        "provider": env.llm_provider,
        "base_url": env.llm_base_url,
        "model": env.llm_model,
        "api_key_configured": bool(env.llm_api_key),
        "model_allowed": env.llm_model in cfg.allowed_llm_models,
        "allowed_models": cfg.allowed_llm_models,
        "context_message_limit": cfg.llm_context_message_limit,
        "max_tokens": cfg.llm_max_tokens,
    }


@app.get("/api/cache")
def cache_status() -> dict:
    with connect() as conn:
        row = conn.execute("SELECT COUNT(*) AS entries, MAX(computed_at) AS latest_computed_at FROM analysis_cache").fetchone()
    return {"entries": row["entries"], "latest_computed_at": row["latest_computed_at"], "ttl_seconds": get_config().cache_ttl_seconds}


@app.delete("/api/cache")
def clear_cache() -> dict:
    with connect() as conn:
        deleted = conn.execute("DELETE FROM analysis_cache").rowcount
    return {"ok": True, "deleted": deleted}


@app.put("/api/cache/settings")
async def update_cache_settings(payload: dict) -> dict:
    ttl = int(payload.get("cache_ttl_seconds") or 0)
    if ttl < 0:
        raise HTTPException(status_code=400, detail="cache_ttl_seconds не может быть отрицательным")
    cfg = update_config_values({"cache_ttl_seconds": ttl})
    return {"cache_ttl_seconds": cfg.cache_ttl_seconds}


@app.put("/api/llm/settings")
async def update_llm_settings(payload: dict) -> dict:
    provider = str(payload.get("provider") or "").strip()
    base_url = str(payload.get("base_url") or "").strip()
    model = str(payload.get("model") or "").strip()
    api_key = str(payload.get("api_key") or "").strip()
    if provider not in {"openai", "gemini"}:
        raise HTTPException(status_code=400, detail="provider должен быть openai или gemini")
    if not base_url.startswith("https://"):
        raise HTTPException(status_code=400, detail="base_url должен начинаться с https://")
    if model not in get_config().allowed_llm_models:
        raise HTTPException(status_code=400, detail="Модель не входит в allowed_llm_models")
    values = {"LLM_PROVIDER": provider, "LLM_BASE_URL": base_url, "LLM_MODEL": model}
    if api_key:
        values["LLM_API_KEY"] = api_key
    env = update_env_values(values)
    with connect() as conn:
        conn.execute("DELETE FROM analysis_cache WHERE cache_key = 'llm' OR cache_key LIKE 'profile_llm:%'")
    return {"provider": env.llm_provider, "base_url": env.llm_base_url, "model": env.llm_model, "api_key_configured": bool(env.llm_api_key)}


@app.post("/api/settings/self")
async def update_self_identifier(payload: dict) -> dict:
    value = str(payload.get("self_identifier") or "").strip()
    if not value:
        raise HTTPException(status_code=400, detail="self_identifier не может быть пустым")
    set_setting("self_identifier", value)
    return {"self_identifier": value}


@app.get("/api/chats/{chat_id}/analysis")
def analysis(chat_id: int) -> dict:
    with connect() as conn:
        chat = conn.execute("SELECT participants FROM chats WHERE id = ?", (chat_id,)).fetchone()
    return {"metrics": cached_or_calculate(chat_id), "participants": loads(chat["participants"]) if chat else [], "self_identifier": get_setting("self_identifier")}


@app.get("/api/chats/{chat_id}/export.md")
def export_markdown(chat_id: int) -> PlainTextResponse:
    with connect() as conn:
        chat = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
        if not chat:
            raise HTTPException(status_code=404, detail="Чат не найден")
        annotations = conn.execute("SELECT date_from, date_to, label, comment FROM annotations WHERE chat_id = ? ORDER BY date_from, id", (chat_id,)).fetchall()
        llm_row = conn.execute("SELECT llm_summary_text FROM analysis_results WHERE chat_id = ? AND llm_summary_text IS NOT NULL ORDER BY generated_at DESC LIMIT 1", (chat_id,)).fetchone()
    profile_response = digital_profile()
    report = build_markdown_report(dict(chat), cached_or_calculate(chat_id), [dict(row) for row in annotations], llm_row["llm_summary_text"] if llm_row else None, profile_response.get("profile") if profile_response.get("ready") else None)
    filename = f"btl-report-{chat_id}.md"
    return PlainTextResponse(report, media_type="text/markdown; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.get("/api/chats/{chat_id}/export.html")
def export_html(chat_id: int) -> HTMLResponse:
    with connect() as conn:
        chat = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
        if not chat:
            raise HTTPException(status_code=404, detail="Чат не найден")
        annotations = conn.execute("SELECT date_from, date_to, label, comment FROM annotations WHERE chat_id = ? ORDER BY date_from, id", (chat_id,)).fetchall()
        llm_row = conn.execute("SELECT llm_summary_text FROM analysis_results WHERE chat_id = ? AND llm_summary_text IS NOT NULL ORDER BY generated_at DESC LIMIT 1", (chat_id,)).fetchone()
    profile_response = digital_profile()
    report = build_markdown_report(dict(chat), cached_or_calculate(chat_id), [dict(row) for row in annotations], llm_row["llm_summary_text"] if llm_row else None, profile_response.get("profile") if profile_response.get("ready") else None)
    html = build_html_report(report, f"BTL Project: {chat['title']}")
    filename = f"btl-report-{chat_id}.html"
    return HTMLResponse(html, headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.post("/api/chats/{chat_id}/llm")
async def llm(chat_id: int, refresh: bool = False, include_annotations: bool = False) -> dict:
    llm_input = build_llm_input(chat_id, include_annotations)
    rows = llm_input["rows"]
    env = get_env()
    env_model_hash = f"compact_metrics_v1|{env.llm_provider}|{env.llm_base_url}|{env.llm_model}|{get_config().llm_context_message_limit}|annotations={include_annotations}:{llm_input['annotations_hash']}|{prompt_hash()}"
    h = source_hash(rows, metrics_config_fingerprint()) + f"|llm:{env_model_hash}"
    with connect() as conn:
        cached = conn.execute("SELECT payload_json, source_hash, computed_at FROM analysis_cache WHERE chat_id = ? AND cache_key = 'llm'", (chat_id,)).fetchone()
        if cached and cached["source_hash"] == h and cache_is_fresh(cached["computed_at"], get_config().cache_ttl_seconds) and not refresh:
            payload = loads(cached["payload_json"])
            return {**payload, "cached": True}
    try:
        text, provider = await request_chat_analysis(llm_input["metrics"], llm_input["lines"], llm_input["annotations"])
    except Exception as exc:
        raise HTTPException(status_code=400, detail=safe_error_message(exc)) from exc
    with connect() as conn:
        payload = {"summary": text, "provider": provider, "context_truncated": llm_input["context_truncated"], "context_messages_used": llm_input["context_messages_used"], "messages_total": llm_input["messages_total"]}
        conn.execute(
            "INSERT INTO analysis_cache(chat_id, cache_key, computed_at, payload_json, source_hash) VALUES(?,?,?,?,?) "
            "ON CONFLICT(chat_id, cache_key) DO UPDATE SET computed_at=excluded.computed_at, payload_json=excluded.payload_json, source_hash=excluded.source_hash",
            (chat_id, "llm", datetime.now(timezone.utc).isoformat(), dumps(payload), h),
        )
        conn.execute(
            "UPDATE analysis_results SET llm_summary_text = ?, llm_provider_used = ? WHERE id = (SELECT id FROM analysis_results WHERE chat_id = ? ORDER BY generated_at DESC LIMIT 1)",
            (text, provider, chat_id),
        )
    return {**payload, "cached": False}


@app.get("/api/chats/{chat_id}/llm/payload")
def llm_payload_preview(chat_id: int, include_annotations: bool = False, include_text: bool = False) -> dict:
    llm_input = build_llm_input(chat_id, include_annotations)
    lines = llm_input["lines"] if include_text else mask_llm_lines(llm_input["lines"])
    return {
        "payload": build_chat_analysis_payload(llm_input["metrics"], lines, llm_input["annotations"]),
        "text_included": include_text,
        "context_truncated": llm_input["context_truncated"],
        "context_messages_used": llm_input["context_messages_used"],
        "messages_total": llm_input["messages_total"],
    }


@app.delete("/api/chats/{chat_id}")
def delete_chat(chat_id: int) -> dict:
    with connect() as conn:
        conn.execute("DELETE FROM chats WHERE id = ?", (chat_id,))
        conn.execute("DELETE FROM analysis_cache WHERE cache_key LIKE 'profile:%'")
    return {"ok": True}


@app.delete("/api/data")
def clear_all_data() -> dict:
    with connect() as conn:
        conn.execute("DELETE FROM chats")
        conn.execute("DELETE FROM user_settings")
        conn.execute("DELETE FROM analysis_cache")
        conn.execute("DELETE FROM analysis_results")
        conn.execute("DELETE FROM annotations")
    return {"ok": True}


@app.get("/api/chats/{chat_id}/annotations")
def list_annotations(chat_id: int) -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM annotations WHERE chat_id = ? ORDER BY date_from, id", (chat_id,)).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/chats/{chat_id}/annotations")
async def create_annotation(chat_id: int, payload: dict) -> dict:
    label = str(payload.get("label") or "").strip()
    comment = str(payload.get("comment") or "").strip()
    date_from = str(payload.get("date_from") or "").strip()
    date_to = str(payload.get("date_to") or "").strip()
    if not label:
        raise HTTPException(status_code=400, detail="Метка аннотации не может быть пустой")
    try:
        validate_annotation_range(date_from, date_to)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    with connect() as conn:
        chat = conn.execute("SELECT id FROM chats WHERE id = ?", (chat_id,)).fetchone()
        if not chat:
            raise HTTPException(status_code=404, detail="Чат не найден")
        annotation_id = conn.execute(
            "INSERT INTO annotations(chat_id, date_from, date_to, label, comment) VALUES(?,?,?,?,?)",
            (chat_id, date_from, date_to, label, comment),
        ).lastrowid
        conn.execute("DELETE FROM analysis_cache WHERE chat_id = ? AND cache_key = 'llm'", (chat_id,))
        row = conn.execute("SELECT * FROM annotations WHERE id = ?", (annotation_id,)).fetchone()
    return dict(row)


@app.delete("/api/chats/{chat_id}/annotations/{annotation_id}")
def delete_annotation(chat_id: int, annotation_id: int) -> dict:
    with connect() as conn:
        conn.execute("DELETE FROM annotations WHERE chat_id = ? AND id = ?", (chat_id, annotation_id))
        conn.execute("DELETE FROM analysis_cache WHERE chat_id = ? AND cache_key = 'llm'", (chat_id,))
    return {"ok": True}


@app.put("/api/chats/{chat_id}/annotations/{annotation_id}")
async def update_annotation(chat_id: int, annotation_id: int, payload: dict) -> dict:
    label = str(payload.get("label") or "").strip()
    comment = str(payload.get("comment") or "").strip()
    date_from = str(payload.get("date_from") or "").strip()
    date_to = str(payload.get("date_to") or "").strip()
    if not label:
        raise HTTPException(status_code=400, detail="Метка аннотации не может быть пустой")
    try:
        validate_annotation_range(date_from, date_to)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    with connect() as conn:
        cursor = conn.execute(
            "UPDATE annotations SET date_from = ?, date_to = ?, label = ?, comment = ? WHERE chat_id = ? AND id = ?",
            (date_from, date_to, label, comment, chat_id, annotation_id),
        )
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Аннотация не найдена")
        conn.execute("DELETE FROM analysis_cache WHERE chat_id = ? AND cache_key = 'llm'", (chat_id,))
        row = conn.execute("SELECT * FROM annotations WHERE chat_id = ? AND id = ?", (chat_id, annotation_id)).fetchone()
    return dict(row)


@app.get("/api/profile")
def digital_profile() -> dict:
    self_identifier = get_setting("self_identifier")
    if not self_identifier:
        return {"ready": False, "message": "Сначала выберите, какой участник является вами."}
    with connect() as conn:
        rows = conn.execute("SELECT * FROM messages WHERE sender = ? ORDER BY timestamp", (self_identifier,)).fetchall()
        chats_count = conn.execute("SELECT COUNT(DISTINCT chat_id) AS count FROM messages WHERE sender = ?", (self_identifier,)).fetchone()["count"]
        all_rows = conn.execute(
            "SELECT * FROM messages WHERE chat_id IN (SELECT DISTINCT chat_id FROM messages WHERE sender = ?) ORDER BY chat_id, timestamp",
            (self_identifier,),
        ).fetchall()
        owner = conn.execute("SELECT MIN(id) AS id FROM chats").fetchone()["id"]
        messages = [dict(row) for row in rows]
        all_messages = [dict(row) for row in all_rows]
        h = profile_source_hash(messages, chats_count, self_identifier, all_messages)
        cache_key = f"profile:{self_identifier}"
        cached = conn.execute("SELECT payload_json, source_hash, computed_at FROM analysis_cache WHERE cache_key = ?", (cache_key,)).fetchone()
        if cached and cached["source_hash"] == h and cache_is_fresh(cached["computed_at"], get_config().cache_ttl_seconds):
            return {"ready": True, "self_identifier": self_identifier, "profile": loads(cached["payload_json"]), "cached": True}
        profile = calculate_profile(messages, chats_count, self_identifier, all_messages, get_config().long_pause_hours)
        if owner is not None:
            conn.execute("DELETE FROM analysis_cache WHERE cache_key = ?", (cache_key,))
            conn.execute(
                "INSERT INTO analysis_cache(chat_id, cache_key, computed_at, payload_json, source_hash) VALUES(?,?,?,?,?)",
                (owner, cache_key, datetime.now(timezone.utc).isoformat(), dumps(profile), h),
            )
    return {"ready": True, "self_identifier": self_identifier, "profile": profile, "cached": False}


@app.post("/api/profile/llm")
async def digital_profile_llm(refresh: bool = False) -> dict:
    profile_response = digital_profile()
    if not profile_response.get("ready"):
        raise HTTPException(status_code=400, detail=profile_response.get("message", "Портрет не готов"))
    self_identifier = profile_response["self_identifier"]
    profile = profile_response["profile"]
    env = get_env()
    cache_key = f"profile_llm:{self_identifier}"
    source = dumps(profile) + f"|{env.llm_provider}|{env.llm_base_url}|{env.llm_model}|{profile_prompt_hash()}"
    source_hash_value = source_hash([{"telegram_id": 0, "sender": self_identifier, "timestamp": datetime.now(timezone.utc).date().isoformat(), "text": source}], "profile_llm")
    with connect() as conn:
        cached = conn.execute("SELECT payload_json, source_hash, computed_at FROM analysis_cache WHERE cache_key = ?", (cache_key,)).fetchone()
        if cached and cached["source_hash"] == source_hash_value and cache_is_fresh(cached["computed_at"], get_config().cache_ttl_seconds) and not refresh:
            return {**loads(cached["payload_json"]), "cached": True}
    safe_profile = anonymize_metrics(profile, {self_identifier: "Пользователь"})
    try:
        summary, provider = await request_profile_analysis(safe_profile)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=safe_error_message(exc)) from exc
    payload = {"summary": summary, "provider": provider}
    with connect() as conn:
        owner = conn.execute("SELECT MIN(id) AS id FROM chats").fetchone()["id"]
        if owner is not None:
            conn.execute("DELETE FROM analysis_cache WHERE cache_key = ?", (cache_key,))
            conn.execute(
                "INSERT INTO analysis_cache(chat_id, cache_key, computed_at, payload_json, source_hash) VALUES(?,?,?,?,?)",
                (owner, cache_key, datetime.now(timezone.utc).isoformat(), dumps(payload), source_hash_value),
            )
    return {**payload, "cached": False}
