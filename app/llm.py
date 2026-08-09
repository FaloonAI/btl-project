from __future__ import annotations

import json
import hashlib
from pathlib import Path

import httpx

from app.config import get_config, get_env


def build_chat_analysis_payload(metrics: dict, lines: list[str], annotations: list[dict] | None = None) -> str:
    payload = {"metrics": metrics, "messages": lines}
    if annotations:
        payload["annotations"] = annotations
    return json.dumps(payload, ensure_ascii=False, indent=2)


def prompt_hash() -> str:
    system = Path("app/prompts/chat_analysis_system.md").read_text(encoding="utf-8")
    return hashlib.sha256(system.encode("utf-8")).hexdigest()


def profile_prompt_hash() -> str:
    system = Path("app/prompts/profile_analysis_system.md").read_text(encoding="utf-8")
    return hashlib.sha256(system.encode("utf-8")).hexdigest()


def build_profile_analysis_payload(profile: dict) -> str:
    return json.dumps({"profile": profile}, ensure_ascii=False, indent=2)


def provider_error(exc: httpx.HTTPStatusError, provider: str) -> RuntimeError:
    status = exc.response.status_code
    if provider == "gemini" and status == 404:
        return RuntimeError("Gemini не нашёл указанную модель. Проверьте точное имя модели в Google AI Studio или попробуйте gemini-2.5-flash.")
    return RuntimeError(f"LLM provider вернул HTTP {status}. Проверьте API-ключ, модель, лимиты и billing провайдера.")


def safe_error_message(exc: Exception) -> str:
    message = str(exc)
    api_key = get_env().llm_api_key
    if api_key:
        message = message.replace(api_key, "[redacted]")
    return message


async def request_chat_analysis(metrics: dict, lines: list[str], annotations: list[dict] | None = None) -> tuple[str, str]:
    env = get_env()
    cfg = get_config()
    if not env.llm_api_key:
        raise RuntimeError("LLM_API_KEY не задан в .env")
    if env.llm_model not in cfg.allowed_llm_models:
        raise RuntimeError("Модель не входит в список разрешённых в config.json")
    system = Path("app/prompts/chat_analysis_system.md").read_text(encoding="utf-8")
    user = build_chat_analysis_payload(metrics, lines, annotations)
    if env.llm_provider == "gemini":
        payload = {
            "system_instruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"maxOutputTokens": cfg.llm_max_tokens},
        }
        url = env.llm_base_url.rstrip("/") + f"/models/{env.llm_model}:generateContent"
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(url, params={"key": env.llm_api_key}, json=payload)
            try:
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                raise provider_error(exc, "gemini") from exc
        data = response.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        return text, f"gemini / {env.llm_model}"

    payload = {
        "model": env.llm_model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "max_tokens": cfg.llm_max_tokens,
    }
    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.post(
            env.llm_base_url.rstrip("/") + "/chat/completions",
            headers={"Authorization": f"Bearer {env.llm_api_key}"},
            json=payload,
        )
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise provider_error(exc, env.llm_provider) from exc
    data = response.json()
    return data["choices"][0]["message"]["content"], f"{env.llm_base_url} / {env.llm_model}"


async def request_profile_analysis(profile: dict) -> tuple[str, str]:
    env = get_env()
    cfg = get_config()
    if not env.llm_api_key:
        raise RuntimeError("LLM_API_KEY не задан в .env")
    if env.llm_model not in cfg.allowed_llm_models:
        raise RuntimeError("Модель не входит в список разрешённых в config.json")
    system = Path("app/prompts/profile_analysis_system.md").read_text(encoding="utf-8")
    user = build_profile_analysis_payload(profile)
    if env.llm_provider == "gemini":
        payload = {"system_instruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": user}]}], "generationConfig": {"maxOutputTokens": cfg.llm_max_tokens}}
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(env.llm_base_url.rstrip("/") + f"/models/{env.llm_model}:generateContent", params={"key": env.llm_api_key}, json=payload)
            try:
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                raise provider_error(exc, "gemini") from exc
        data = response.json()
        return data["candidates"][0]["content"]["parts"][0]["text"], f"gemini / {env.llm_model}"
    payload = {"model": env.llm_model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}], "max_tokens": cfg.llm_max_tokens}
    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.post(env.llm_base_url.rstrip("/") + "/chat/completions", headers={"Authorization": f"Bearer {env.llm_api_key}"}, json=payload)
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise provider_error(exc, env.llm_provider) from exc
    data = response.json()
    return data["choices"][0]["message"]["content"], f"{env.llm_base_url} / {env.llm_model}"
