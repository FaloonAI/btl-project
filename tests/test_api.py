from __future__ import annotations

import io
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.config import AppConfig, EnvSettings


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "test.sqlite"
    import app.config as config_module

    def test_config() -> AppConfig:
        return AppConfig(
            database_path=str(db_path),
            long_pause_hours=12,
            night_start_hour=23,
            night_end_hour=7,
            cache_ttl_seconds=604800,
            llm_context_message_limit=100,
            llm_max_tokens=100,
            allowed_llm_models=["gpt-4o-mini"],
        )

    monkeypatch.setattr(config_module, "get_config", test_config)

    import app.db as db_module
    import app.main as main_module
    import app.metrics as metrics_module

    monkeypatch.setattr(db_module, "get_config", test_config)
    monkeypatch.setattr(main_module, "get_config", test_config)
    monkeypatch.setattr(metrics_module, "get_config", test_config)

    with TestClient(main_module.app) as test_client:
        test_client.db_path = db_path
        yield test_client


def upload(client: TestClient, payload: dict, query: str = ""):
    return client.post(f"/api/chats/import{query}", files={"file": ("result.json", io.BytesIO(json.dumps(payload).encode("utf-8")), "application/json")})


def chat_payload(*messages: dict) -> dict:
    return {"name": "Test chat", "messages": list(messages)}


def msg(message_id: int, ts: int, sender: str, text: str) -> dict:
    return {"id": message_id, "type": "message", "date_unixtime": str(ts), "from": sender, "from_id": sender.lower(), "text": text}


def media_msg(message_id: int, ts: int, sender: str, media_type: str) -> dict:
    return {"id": message_id, "type": "message", "date_unixtime": str(ts), "from": sender, "from_id": sender.lower(), "text": "", "media_type": media_type}


def test_import_analysis_and_delete_chat(client: TestClient) -> None:
    response = upload(client, chat_payload(msg(1, 1704103200, "A", "hello"), msg(2, 1704103500, "B", "hi")))
    assert response.status_code == 200
    chat_id = response.json()["chat_id"]

    analysis = client.get(f"/api/chats/{chat_id}/analysis")
    assert analysis.status_code == 200
    assert analysis.json()["metrics"]["messages_total"] == 2

    annotation = client.post(f"/api/chats/{chat_id}/annotations", json={"date_from": "2024-01-01", "date_to": "2024-01-01", "label": "note", "comment": "context"})
    assert annotation.status_code == 200

    delete = client.delete(f"/api/chats/{chat_id}")
    assert delete.status_code == 200
    assert client.get("/api/chats").json() == []
    assert client.get(f"/api/chats/{chat_id}/annotations").json() == []


def test_health_endpoint(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"ok": True, "database": "ok"}


def test_import_media_only_message(client: TestClient) -> None:
    chat_id = upload(client, chat_payload(media_msg(1, 1704103200, "A", "photo"), msg(2, 1704103500, "B", "hi"))).json()["chat_id"]
    analysis = client.get(f"/api/chats/{chat_id}/analysis").json()
    assert analysis["metrics"]["messages_total"] == 2
    assert analysis["metrics"]["media"]["A:photo"] == 1
    assert analysis["metrics"]["media_by_sender"]["A"] == 1
    preview = client.get(f"/api/chats/{chat_id}/llm/payload?include_text=true").json()["payload"]
    assert "[photo]" in preview


def test_missing_chat_endpoints_return_404(client: TestClient) -> None:
    for path in ["/api/chats/999/analysis", "/api/chats/999/llm/payload", "/api/chats/999/export.md", "/api/chats/999/export.html"]:
        response = client.get(path)
        assert response.status_code == 404
        assert response.json()["detail"] == "Чат не найден"


def test_clear_all_data(client: TestClient) -> None:
    chat_id = upload(client, chat_payload(msg(1, 1704103200, "A", "hello"), msg(2, 1704103500, "B", "hi"))).json()["chat_id"]
    assert client.post("/api/settings/self", json={"self_identifier": "A"}).status_code == 200
    assert client.post(f"/api/chats/{chat_id}/annotations", json={"date_from": "2024-01-01", "date_to": "2024-01-01", "label": "note", "comment": "context"}).status_code == 200

    response = client.delete("/api/data")
    assert response.status_code == 200
    assert client.get("/api/chats").json() == []
    assert client.get("/api/settings").json() == {"self_identifier": None}
    assert client.get("/api/profile").json()["ready"] is False


def test_export_markdown_report(client: TestClient) -> None:
    chat_id = upload(client, chat_payload(msg(1, 1704103200, "A", "hello"), msg(2, 1704103500, "B", "hi"))).json()["chat_id"]
    assert client.post(f"/api/chats/{chat_id}/annotations", json={"date_from": "2024-01-01", "date_to": "2024-01-01", "label": "note", "comment": "context"}).status_code == 200

    response = client.get(f"/api/chats/{chat_id}/export.md")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    assert "attachment" in response.headers["content-disposition"]
    body = response.text
    assert "# Отчёт BTL Project: Test chat" in body
    assert "- Сообщений: 2" in body
    assert "## Короткая сводка" in body
    assert "## Активность" in body
    assert "### Дни" in body
    assert "### Heatmap: самые активные слоты" in body
    assert "## Медиа" in body
    assert "### Медиа по участникам" in body
    assert "## Реакции" in body
    assert "## LLM-сводка из локального кэша" in body
    assert "## Цифровой портрет" in body
    assert "note" in body
    assert "Новый LLM-запрос при экспорте не выполняется" in body


def test_export_html_report(client: TestClient) -> None:
    chat_id = upload(client, chat_payload(msg(1, 1704103200, "A", "hello"), msg(2, 1704103500, "B", "hi"))).json()["chat_id"]
    response = client.get(f"/api/chats/{chat_id}/export.html")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "attachment" in response.headers["content-disposition"]
    assert "<!doctype html>" in response.text
    assert "Отчёт BTL Project: Test chat" in response.text
    assert "Новый LLM-запрос при экспорте не выполняется" in response.text


def test_export_html_escapes_user_content(client: TestClient) -> None:
    payload = {"name": "<script>alert(1)</script>", "messages": [msg(1, 1704103200, "A", "hello"), msg(2, 1704103500, "B", "hi")]}
    chat_id = upload(client, payload).json()["chat_id"]
    assert client.post(f"/api/chats/{chat_id}/annotations", json={"date_from": "2024-01-01", "date_to": "2024-01-01", "label": "<img src=x onerror=alert(1)>", "comment": "safe"}).status_code == 200

    response = client.get(f"/api/chats/{chat_id}/export.html")
    assert response.status_code == 200
    assert "<script>alert(1)</script>" not in response.text
    assert "<img src=x onerror=alert(1)>" not in response.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in response.text
    assert "&lt;img src=x onerror=alert(1)&gt;" in response.text


def test_cache_status_and_clear(client: TestClient) -> None:
    chat_id = upload(client, chat_payload(msg(1, 1704103200, "A", "hello"), msg(2, 1704103500, "B", "hi"))).json()["chat_id"]
    assert client.get(f"/api/chats/{chat_id}/analysis").status_code == 200

    status = client.get("/api/cache")
    assert status.status_code == 200
    assert status.json()["entries"] >= 1
    assert status.json()["ttl_seconds"] == 604800

    cleared = client.delete("/api/cache")
    assert cleared.status_code == 200
    assert cleared.json()["deleted"] >= 1
    assert client.get("/api/cache").json()["entries"] == 0
    assert len(client.get("/api/chats").json()) == 1


def test_update_annotation(client: TestClient) -> None:
    chat_id = upload(client, chat_payload(msg(1, 1704103200, "A", "hello"), msg(2, 1704103500, "B", "hi"))).json()["chat_id"]
    created = client.post(f"/api/chats/{chat_id}/annotations", json={"date_from": "2024-01-01", "date_to": "2024-01-01", "label": "note", "comment": "context"}).json()

    updated = client.put(
        f"/api/chats/{chat_id}/annotations/{created['id']}",
        json={"date_from": "2024-01-02", "date_to": "2024-01-03", "label": "updated", "comment": "new context"},
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["date_from"] == "2024-01-02"
    assert body["date_to"] == "2024-01-03"
    assert body["label"] == "updated"
    assert body["comment"] == "new context"


def test_llm_settings_do_not_expose_api_key(client: TestClient) -> None:
    response = client.get("/api/llm/settings")
    assert response.status_code == 200
    body = response.json()
    assert "api_key" not in body
    assert "allowed_models" in body
    assert isinstance(body["api_key_configured"], bool)


def test_update_llm_settings(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.main as main_module

    def fake_update_env(values: dict[str, str]) -> EnvSettings:
        return EnvSettings(llm_api_key=values.get("LLM_API_KEY"), llm_provider=values["LLM_PROVIDER"], llm_base_url=values["LLM_BASE_URL"], llm_model=values["LLM_MODEL"])

    monkeypatch.setattr(main_module, "update_env_values", fake_update_env)
    response = client.put("/api/llm/settings", json={"provider": "gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta", "model": "gpt-4o-mini", "api_key": "secret"})
    assert response.status_code == 200
    body = response.json()
    assert body == {"provider": "gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta", "model": "gpt-4o-mini", "api_key_configured": True}
    assert "secret" not in response.text


def test_update_cache_settings(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.main as main_module

    def fake_update_config(values: dict) -> AppConfig:
        return AppConfig(
            database_path=str(client.db_path),
            long_pause_hours=12,
            night_start_hour=23,
            night_end_hour=7,
            cache_ttl_seconds=values["cache_ttl_seconds"],
            llm_context_message_limit=100,
            llm_max_tokens=100,
            allowed_llm_models=["gpt-4o-mini"],
        )

    monkeypatch.setattr(main_module, "update_config_values", fake_update_config)
    response = client.put("/api/cache/settings", json={"cache_ttl_seconds": 3600})
    assert response.status_code == 200
    assert response.json() == {"cache_ttl_seconds": 3600}


def test_llm_payload_preview_is_anonymized(client: TestClient) -> None:
    chat_id = upload(client, chat_payload(msg(1, 1704103200, "Alice", "hello"), msg(2, 1704103500, "Bob", "hi"))).json()["chat_id"]
    response = client.get(f"/api/chats/{chat_id}/llm/payload")
    assert response.status_code == 200
    payload = response.json()["payload"]
    assert "Alice" not in payload
    assert "Bob" not in payload
    assert "Пользователь A" in payload
    assert "Пользователь B" in payload


def test_llm_payload_preview_masks_message_text_by_default(client: TestClient) -> None:
    chat_id = upload(client, chat_payload(msg(1, 1704103200, "Alice", "private secret text"), msg(2, 1704103500, "Bob", "another private text"))).json()["chat_id"]
    response = client.get(f"/api/chats/{chat_id}/llm/payload")
    assert response.status_code == 200
    body = response.json()
    assert body["text_included"] is False
    assert "private secret text" not in body["payload"]
    assert "another private text" not in body["payload"]
    assert "[текст скрыт в preview]" in body["payload"]


def test_llm_payload_preview_can_include_message_text(client: TestClient) -> None:
    chat_id = upload(client, chat_payload(msg(1, 1704103200, "Alice", "private secret text"), msg(2, 1704103500, "Bob", "another private text"))).json()["chat_id"]
    response = client.get(f"/api/chats/{chat_id}/llm/payload?include_text=true")
    assert response.status_code == 200
    body = response.json()
    assert body["text_included"] is True
    assert "private secret text" in body["payload"]
    assert "another private text" in body["payload"]


def test_llm_error_redacts_api_key(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.llm as llm_module
    import app.main as main_module

    secret = "sk-test-secret"

    def test_env() -> EnvSettings:
        return EnvSettings(llm_api_key=secret, llm_provider="openai", llm_base_url="https://example.test/v1", llm_model="gpt-4o-mini")

    async def failing_request(*args, **kwargs):
        raise RuntimeError(f"provider rejected key {secret}")

    monkeypatch.setattr(llm_module, "get_env", test_env)
    monkeypatch.setattr(main_module, "get_env", test_env)
    monkeypatch.setattr(main_module, "request_chat_analysis", failing_request)

    chat_id = upload(client, chat_payload(msg(1, 1704103200, "Alice", "hello"), msg(2, 1704103500, "Bob", "hi"))).json()["chat_id"]
    response = client.post(f"/api/chats/{chat_id}/llm")
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert secret not in detail
    assert "[redacted]" in detail


def test_duplicate_import_requires_explicit_action(client: TestClient) -> None:
    payload = chat_payload(msg(1, 1704103200, "A", "hello"), msg(2, 1704103500, "B", "hi"))
    assert upload(client, payload).status_code == 200

    duplicate = upload(client, payload)
    assert duplicate.status_code == 200
    body = duplicate.json()
    assert body["duplicate"] is True
    assert len(client.get("/api/chats").json()) == 1


def test_merge_import_adds_only_new_messages(client: TestClient) -> None:
    initial = chat_payload(msg(1, 1704103200, "A", "hello"), msg(2, 1704103500, "B", "hi"))
    imported = upload(client, initial)
    chat_id = imported.json()["chat_id"]

    updated = chat_payload(msg(1, 1704103200, "A", "hello"), msg(2, 1704103500, "B", "hi"), msg(3, 1704103800, "A", "new"))
    merged = upload(client, updated, "?duplicate_action=merge")
    assert merged.status_code == 200
    assert merged.json()["inserted"] == 1
    assert merged.json()["chat_id"] == chat_id
    assert client.get(f"/api/chats/{chat_id}/analysis").json()["metrics"]["messages_total"] == 3
    assert client.get("/api/chats").json()[0]["messages_count"] == 3


def test_merge_import_with_no_new_messages_reports_zero(client: TestClient) -> None:
    payload = chat_payload(msg(1, 1704103200, "A", "hello"), msg(2, 1704103500, "B", "hi"))
    chat_id = upload(client, payload).json()["chat_id"]
    merged = upload(client, payload, "?duplicate_action=merge")
    assert merged.status_code == 200
    assert merged.json()["chat_id"] == chat_id
    assert merged.json()["inserted"] == 0
    assert merged.json()["messages_count"] == 2
    assert client.get(f"/api/chats/{chat_id}/analysis").json()["metrics"]["messages_total"] == 2


def test_merge_invalidates_metrics_cache(client: TestClient) -> None:
    initial = chat_payload(msg(1, 1704103200, "A", "hello"), msg(2, 1704103500, "B", "hi"))
    chat_id = upload(client, initial).json()["chat_id"]
    assert client.get(f"/api/chats/{chat_id}/analysis").json()["metrics"]["messages_total"] == 2

    with sqlite3.connect(client.db_path) as conn:
        before = conn.execute("SELECT source_hash FROM analysis_cache WHERE chat_id = ? AND cache_key = 'metrics'", (chat_id,)).fetchone()[0]

    updated = chat_payload(msg(1, 1704103200, "A", "hello"), msg(2, 1704103500, "B", "hi"), msg(3, 1704103800, "A", "new"))
    assert upload(client, updated, "?duplicate_action=merge").json()["inserted"] == 1
    assert client.get(f"/api/chats/{chat_id}/analysis").json()["metrics"]["messages_total"] == 3

    with sqlite3.connect(client.db_path) as conn:
        after = conn.execute("SELECT source_hash FROM analysis_cache WHERE chat_id = ? AND cache_key = 'metrics'", (chat_id,)).fetchone()[0]
    assert before != after
