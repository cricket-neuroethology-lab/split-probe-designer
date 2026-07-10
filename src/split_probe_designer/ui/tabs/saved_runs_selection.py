from __future__ import annotations

from collections.abc import Iterable


def _unique_nonempty(values: Iterable[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = str(value or "").strip()
        if not normalized or normalized in seen:
            continue
        result.append(normalized)
        seen.add(normalized)
    return result


def resolve_append_target_run_ids(
    checked_run_ids: Iterable[str],
    *,
    current_run_id: str = "",
) -> list[str]:
    """Return the run ids targeted by Append Targets.

    current_run_id is accepted only to make the contract explicit: Append
    Targets ignores the highlighted/current row and uses checked rows only.
    """
    _ = current_run_id
    return _unique_nonempty(checked_run_ids)


def resolve_set_run_id(current_run_id: str) -> str:
    return str(current_run_id or "").strip()
