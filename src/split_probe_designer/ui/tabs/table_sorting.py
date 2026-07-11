from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


SORT_TEXT = "text"
SORT_NUMBER = "number"
SORT_DATETIME = "datetime"


def table_sort_key(value: Any, kind: str = SORT_TEXT) -> tuple[int, Any]:
    if value is None:
        return (1, "")
    text = str(value).strip()
    if not text:
        return (1, "")

    if kind == SORT_NUMBER:
        try:
            return (0, float(text))
        except ValueError:
            return (1, text.casefold())

    if kind == SORT_DATETIME:
        normalized = text
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(normalized)
            if parsed.tzinfo is not None:
                parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
            return (0, parsed.timestamp())
        except ValueError:
            return (1, text.casefold())

    return (0, text.casefold())


def compare_table_sort_keys(left: Any, right: Any) -> int:
    left_key = left if isinstance(left, tuple) and len(left) == 2 else table_sort_key(left)
    right_key = right if isinstance(right, tuple) and len(right) == 2 else table_sort_key(right)
    if left_key < right_key:
        return -1
    if left_key > right_key:
        return 1
    return 0
