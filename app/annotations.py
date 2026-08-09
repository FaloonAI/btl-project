from __future__ import annotations

import hashlib
from datetime import date
from typing import Any


def validate_annotation_range(date_from: str, date_to: str) -> None:
    start = date.fromisoformat(date_from)
    end = date.fromisoformat(date_to)
    if start > end:
        raise ValueError("Дата начала аннотации не может быть позже даты конца")


def annotations_source_hash(annotations: list[dict[str, Any]]) -> str:
    h = hashlib.sha256()
    for item in annotations:
        h.update(f"{item.get('date_from')}|{item.get('date_to')}|{item.get('label')}|{item.get('comment')}\n".encode("utf-8"))
    return h.hexdigest()
