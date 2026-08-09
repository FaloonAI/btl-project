import json
from datetime import timedelta

from app.cache import cache_is_fresh
from app.llm import build_chat_analysis_payload, build_profile_analysis_payload
from app.metrics import calculate_metrics, compact_metrics_for_llm, seconds_excluding_night, source_hash
from app.preprocess import anonymize_metrics, anonymize_text
from datetime import datetime, timezone

from app.annotations import annotations_source_hash, validate_annotation_range
from app.profile import calculate_profile, profile_source_hash
from app.telegram_parser import ParsedMessage, normalize_text, only_new_messages, parse_export, periods_overlap, reactions_total


def test_normalize_text_array() -> None:
    assert normalize_text(["hi ", {"type": "bold", "text": "there"}]) == "hi there"


def test_parse_media_only_message_keeps_media_type() -> None:
    payload = {"name": "Media chat", "messages": [{"id": 1, "type": "message", "date_unixtime": "1700000000", "from": "A", "text": "", "media_type": "photo"}]}
    chat = parse_export(payload)
    assert chat.messages[0].text == ""
    assert chat.messages[0].media_type == "photo"


def test_reactions_total_sums_telegram_counts() -> None:
    reactions = [{"type": "emoji", "count": 3, "emoji": "👍"}, {"type": "emoji", "count": 2, "emoji": "❤️"}]
    assert reactions_total(reactions) == 5


def test_parse_reactions_uses_total_count() -> None:
    payload = {"messages": [{"id": 1, "type": "message", "date_unixtime": "1700000000", "from": "A", "text": "hi", "reactions": [{"type": "emoji", "count": 3, "emoji": "👍"}]}]}
    chat = parse_export(payload)
    assert chat.messages[0].has_reaction is True
    assert chat.messages[0].reactions_count == 3


def test_parse_ignores_service_messages() -> None:
    payload = {"messages": [
        {"id": 1, "type": "service", "date_unixtime": "1700000000", "actor": "A", "action": "phone_call"},
        {"id": 2, "type": "message", "date_unixtime": "1700000001", "from": "A", "text": "hi"},
    ]}
    chat = parse_export(payload)
    assert len(chat.messages) == 1
    assert chat.messages[0].telegram_id == 2


def test_parse_forwarded_and_edited_messages_without_extra_participant() -> None:
    payload = {"messages": [
        {"id": 1, "type": "message", "date_unixtime": "1700000000", "from": "A", "forwarded_from": "External", "text": "forwarded"},
        {"id": 2, "type": "message", "date_unixtime": "1700000001", "from": "B", "edited": "2023-11-14T22:14:00", "text": "edited"},
    ]}
    chat = parse_export(payload)
    assert chat.participants == ["A", "B"]
    assert [message.text for message in chat.messages] == ["forwarded", "edited"]


def test_parse_rejects_group_chat() -> None:
    payload = {"messages": [
        {"id": 1, "type": "message", "date_unixtime": "1700000000", "from": "A", "text": "1"},
        {"id": 2, "type": "message", "date_unixtime": "1700000001", "from": "B", "text": "2"},
        {"id": 3, "type": "message", "date_unixtime": "1700000002", "from": "C", "text": "3"},
    ]}
    try:
        parse_export(payload)
    except ValueError as exc:
        assert "личные диалоги" in str(exc)
    else:
        raise AssertionError("group chat was accepted")


def test_anonymize_direct_identifiers() -> None:
    text = anonymize_text("write me +7 999 123-45-67 at user@example.com or https://t.me/name")
    assert "+7" not in text
    assert "user@example.com" not in text
    assert "t.me" not in text


def test_metrics_basic_summary() -> None:
    rows = [
        {"telegram_id": 1, "sender": "A", "timestamp": "2024-01-01T10:00:00+00:00", "text": "hello", "media_type": None, "has_reaction": 0},
        {"telegram_id": 2, "sender": "B", "timestamp": "2024-01-01T10:05:00+00:00", "text": "hi", "media_type": None, "has_reaction": 1},
        {"telegram_id": 3, "sender": "A", "timestamp": "2024-01-02T12:00:00+00:00", "text": "again", "media_type": "photo", "has_reaction": 0},
    ]
    metrics = calculate_metrics(rows)
    assert metrics["messages_total"] == 3
    assert metrics["balance"]["A"]["messages"] == 2
    assert metrics["pauses"]["count"] == 1
    assert metrics["periods"]["first_third"]["messages"] == 1
    assert metrics["activity"]["by_week"]
    assert metrics["balance"]["A"]["length_distribution"]["0-10"] == 2
    assert metrics["balance"]["A"]["media_share"] == 0.5
    assert metrics["balance"]["B"]["reaction_share"] == 1.0
    assert metrics["media_by_sender"]["A"] == 1
    assert "delta" in metrics["periods"]


def test_response_metrics_ignore_long_pauses() -> None:
    rows = [
        {"telegram_id": 1, "sender": "A", "timestamp": "2024-01-01T10:00:00+00:00", "text": "hello", "media_type": None, "has_reaction": 0},
        {"telegram_id": 2, "sender": "B", "timestamp": "2024-01-01T10:05:00+00:00", "text": "hi", "media_type": None, "has_reaction": 0},
        {"telegram_id": 3, "sender": "A", "timestamp": "2024-01-03T10:00:00+00:00", "text": "after pause", "media_type": None, "has_reaction": 0},
    ]
    metrics = calculate_metrics(rows)
    assert metrics["pauses"]["count"] == 1
    assert metrics["responses"]["B"]["median_minutes"] == 5
    assert "A" not in metrics["responses"]


def test_seconds_excluding_night_counts_only_daytime_segments() -> None:
    start = datetime.fromisoformat("2024-01-01T22:30:00+00:00")
    end = datetime.fromisoformat("2024-01-02T07:30:00+00:00")
    assert seconds_excluding_night(start, end, 23, 7) == 3600


def test_response_no_night_uses_interval_not_only_reply_hour() -> None:
    rows = [
        {"telegram_id": 1, "sender": "A", "timestamp": "2024-01-01T22:30:00+00:00", "text": "hello", "media_type": None, "has_reaction": 0},
        {"telegram_id": 2, "sender": "B", "timestamp": "2024-01-02T07:30:00+00:00", "text": "hi", "media_type": None, "has_reaction": 0},
    ]
    metrics = calculate_metrics(rows)
    assert metrics["responses"]["B"]["median_minutes"] == 540
    assert metrics["responses"]["B"]["median_no_night_minutes"] == 60


def test_simple_summary_includes_neutral_threshold_phrase_for_imbalance() -> None:
    rows = [
        {"telegram_id": 1, "sender": "A", "timestamp": "2024-01-01T10:00:00+00:00", "text": "one", "media_type": None, "has_reaction": 0},
        {"telegram_id": 2, "sender": "A", "timestamp": "2024-01-01T10:01:00+00:00", "text": "two", "media_type": None, "has_reaction": 0},
        {"telegram_id": 3, "sender": "A", "timestamp": "2024-01-01T10:02:00+00:00", "text": "three", "media_type": None, "has_reaction": 0},
        {"telegram_id": 4, "sender": "B", "timestamp": "2024-01-01T10:03:00+00:00", "text": "four", "media_type": None, "has_reaction": 0},
    ]
    metrics = calculate_metrics(rows)
    assert any("перекос" in item for item in metrics["simple"])


def test_source_hash_changes_when_messages_change() -> None:
    rows = [{"telegram_id": 1, "sender": "A", "timestamp": "2024-01-01T10:00:00+00:00", "text": "hello"}]
    changed = [{**rows[0], "text": "hello again"}]
    assert source_hash(rows) != source_hash(changed)


def test_source_hash_changes_when_version_or_config_changes() -> None:
    rows = [{"telegram_id": 1, "sender": "A", "timestamp": "2024-01-01T10:00:00+00:00", "text": "hello"}]
    assert source_hash(rows, "long_pause=12", "v1") != source_hash(rows, "long_pause=24", "v1")
    assert source_hash(rows, "long_pause=12", "v1") != source_hash(rows, "long_pause=12", "v2")


def test_anonymize_metrics_replaces_participant_names() -> None:
    metrics = {
        "participants": ["Faloon", "Вадим"],
        "balance": {"Faloon": {"messages": 10}, "Вадим": {"messages": 5}},
        "simple": ["Чаще пишет: Faloon.", "Быстрее отвечает: Вадим."],
    }
    result = anonymize_metrics(metrics, {"Faloon": "Пользователь A", "Вадим": "Пользователь B"})
    rendered = str(result)
    assert "Faloon" not in rendered
    assert "Вадим" not in rendered
    assert "Пользователь A" in rendered
    assert "Пользователь B" in rendered


def test_periods_overlap_for_duplicate_detection() -> None:
    assert periods_overlap("2024-01-01", "2024-01-10", "2024-01-05", "2024-01-20")
    assert not periods_overlap("2024-01-01", "2024-01-10", "2024-01-11", "2024-01-20")


def test_only_new_messages_uses_id_and_timestamp() -> None:
    first = ParsedMessage(1, "A", None, datetime.fromtimestamp(100, timezone.utc), "old", None, None, False, 0)
    second = ParsedMessage(2, "A", None, datetime.fromtimestamp(200, timezone.utc), "new", None, None, False, 0)
    assert only_new_messages([first, second], {(1, 100)}) == [second]


def test_validate_annotation_range_rejects_reversed_dates() -> None:
    validate_annotation_range("2024-01-01", "2024-01-01")
    try:
        validate_annotation_range("2024-01-02", "2024-01-01")
    except ValueError as exc:
        assert "начала" in str(exc)
    else:
        raise AssertionError("reversed annotation range was accepted")


def test_annotations_source_hash_changes_when_content_changes() -> None:
    annotations = [{"date_from": "2024-01-01", "date_to": "2024-01-02", "label": "meet", "comment": "one"}]
    changed = [{**annotations[0], "comment": "two"}]
    assert annotations_source_hash(annotations) != annotations_source_hash(changed)


def test_calculate_profile_basic_metrics() -> None:
    rows = [
        {"timestamp": "2024-01-01T10:00:00+00:00", "text": "Привет привет 🙂", "media_type": None},
        {"timestamp": "2024-01-02T10:30:00+00:00", "text": "Работа встреча", "media_type": "photo"},
    ]
    profile = calculate_profile(rows, chats_count=1)
    assert profile["messages_total"] == 2
    assert profile["small_sample"] is True
    assert profile["media"]["photo"] == 1
    assert profile["frequent_words"][0][0] == "привет"


def test_calculate_profile_response_and_initiation_metrics() -> None:
    self_rows = [
        {"chat_id": 1, "timestamp": "2024-01-01T10:05:00+00:00", "sender": "A", "text": "reply", "media_type": None},
        {"chat_id": 1, "timestamp": "2024-01-02T12:00:00+00:00", "sender": "A", "text": "after pause", "media_type": None},
    ]
    all_rows = [
        {"chat_id": 1, "telegram_id": 1, "timestamp": "2024-01-01T10:00:00+00:00", "sender": "B", "text": "hello", "media_type": None},
        {"chat_id": 1, "telegram_id": 2, "timestamp": "2024-01-01T10:05:00+00:00", "sender": "A", "text": "reply", "media_type": None},
        {"chat_id": 1, "telegram_id": 3, "timestamp": "2024-01-02T12:00:00+00:00", "sender": "A", "text": "after pause", "media_type": None},
    ]
    profile = calculate_profile(self_rows, chats_count=1, self_identifier="A", all_messages=all_rows, long_pause_hours=12)
    assert profile["typical_response_minutes"] == 5
    assert profile["initiation_share"] == 1.0


def test_profile_source_hash_changes_when_messages_change() -> None:
    rows = [{"chat_id": 1, "telegram_id": 1, "timestamp": "2024-01-01T10:00:00+00:00", "text": "hello"}]
    changed = [{**rows[0], "text": "hello again"}]
    assert profile_source_hash(rows, 1, "A") != profile_source_hash(changed, 1, "A")


def test_profile_source_hash_changes_when_other_participant_messages_change() -> None:
    rows = [{"chat_id": 1, "telegram_id": 1, "timestamp": "2024-01-01T10:00:00+00:00", "text": "hello"}]
    all_rows = [{"chat_id": 1, "telegram_id": 2, "sender": "B", "timestamp": "2024-01-01T10:05:00+00:00"}]
    changed = [{**all_rows[0], "timestamp": "2024-01-01T10:10:00+00:00"}]
    assert profile_source_hash(rows, 1, "A", all_rows) != profile_source_hash(rows, 1, "A", changed)


def test_llm_payload_is_structured_json() -> None:
    payload = json.loads(build_chat_analysis_payload({"messages_total": 1}, ["line"]))
    assert payload == {"metrics": {"messages_total": 1}, "messages": ["line"]}


def test_llm_payload_can_include_annotations() -> None:
    payload = json.loads(build_chat_analysis_payload({"messages_total": 1}, ["line"], [{"label": "meeting"}]))
    assert payload["annotations"] == [{"label": "meeting"}]


def test_profile_llm_payload_is_structured_json() -> None:
    payload = json.loads(build_profile_analysis_payload({"messages_total": 10}))
    assert payload == {"profile": {"messages_total": 10}}


def test_compact_metrics_for_llm_omits_heavy_time_series() -> None:
    metrics = {
        "participants": ["A", "B"],
        "messages_total": 2,
        "activity": {"trend": "стабильно", "by_day": {"2024-01-01": 1}, "heatmap": {"0-10": 1}, "by_month": {"2024-01": 2}, "by_week": {"2024-W01": 2}},
        "balance": {},
    }
    compact = compact_metrics_for_llm(metrics)
    rendered = json.dumps(compact, ensure_ascii=False)
    assert "by_day" not in rendered
    assert "heatmap" not in rendered
    assert compact["activity_summary"]["top_months"] == [("2024-01", 2)]


def test_cache_is_fresh_respects_ttl() -> None:
    now = datetime(2024, 1, 1, 12, tzinfo=timezone.utc)
    assert cache_is_fresh((now - timedelta(seconds=5)).isoformat(), 10, now)
    assert not cache_is_fresh((now - timedelta(seconds=15)).isoformat(), 10, now)
    assert not cache_is_fresh(now.isoformat(), 0, now)
