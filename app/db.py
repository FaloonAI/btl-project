from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from app.config import get_config


def connect() -> sqlite3.Connection:
    db_path = Path(get_config().database_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS chats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                imported_at TEXT NOT NULL,
                date_from TEXT NOT NULL,
                date_to TEXT NOT NULL,
                messages_count INTEGER NOT NULL,
                participants TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL,
                chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                sender TEXT NOT NULL,
                sender_id TEXT,
                timestamp TEXT NOT NULL,
                text TEXT NOT NULL,
                llm_text TEXT NOT NULL,
                reply_to_id INTEGER,
                media_type TEXT,
                has_reaction INTEGER NOT NULL,
                reactions_count INTEGER NOT NULL,
                UNIQUE(chat_id, telegram_id)
            );
            CREATE TABLE IF NOT EXISTS analysis_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                generated_at TEXT NOT NULL,
                metrics_json TEXT NOT NULL,
                llm_summary_text TEXT,
                llm_provider_used TEXT
            );
            CREATE TABLE IF NOT EXISTS annotations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                date_from TEXT NOT NULL,
                date_to TEXT NOT NULL,
                label TEXT NOT NULL,
                comment TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS analysis_cache (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                cache_key TEXT NOT NULL,
                computed_at TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                source_hash TEXT NOT NULL,
                UNIQUE(chat_id, cache_key)
            );
            CREATE TABLE IF NOT EXISTS user_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_messages_chat_timestamp ON messages(chat_id, timestamp);
            CREATE INDEX IF NOT EXISTS idx_messages_sender_timestamp ON messages(sender, timestamp);
            CREATE INDEX IF NOT EXISTS idx_messages_chat_telegram ON messages(chat_id, telegram_id);
            CREATE INDEX IF NOT EXISTS idx_cache_chat_key ON analysis_cache(chat_id, cache_key);
            CREATE INDEX IF NOT EXISTS idx_annotations_chat_dates ON annotations(chat_id, date_from, date_to);
            """
        )


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def loads(value: str) -> Any:
    return json.loads(value)


def get_setting(key: str) -> str | None:
    with connect() as conn:
        row = conn.execute("SELECT value FROM user_settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_setting(key: str, value: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO user_settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
