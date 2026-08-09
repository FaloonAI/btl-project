from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path


@dataclass(frozen=True)
class AppConfig:
    database_path: str
    long_pause_hours: int
    night_start_hour: int
    night_end_hour: int
    cache_ttl_seconds: int
    llm_context_message_limit: int
    llm_max_tokens: int
    allowed_llm_models: list[str]


@dataclass(frozen=True)
class EnvSettings:
    llm_api_key: str | None
    llm_provider: str
    llm_base_url: str
    llm_model: str


@lru_cache
def get_config() -> AppConfig:
    path = Path("config.json")
    return AppConfig(**json.loads(path.read_text(encoding="utf-8")))


@lru_cache
def get_env() -> EnvSettings:
    env_path = Path(".env")
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.lstrip().startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip())
    return EnvSettings(
        llm_api_key=os.getenv("LLM_API_KEY") or None,
        llm_provider=os.getenv("LLM_PROVIDER", "openai"),
        llm_base_url=os.getenv("LLM_BASE_URL", "https://api.openai.com/v1"),
        llm_model=os.getenv("LLM_MODEL", "gpt-4o-mini"),
    )


def update_config_values(values: dict) -> AppConfig:
    path = Path("config.json")
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload.update(values)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    get_config.cache_clear()
    return get_config()


def update_env_values(values: dict[str, str]) -> EnvSettings:
    env_path = Path(".env")
    existing: dict[str, str] = {}
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.lstrip().startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                existing[key.strip()] = value.strip()
    existing.update(values)
    lines = [f"{key}={existing[key]}" for key in ["LLM_API_KEY", "LLM_PROVIDER", "LLM_BASE_URL", "LLM_MODEL"] if key in existing]
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    for key, value in values.items():
        os.environ[key] = value
    get_env.cache_clear()
    return get_env()
