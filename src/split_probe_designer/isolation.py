from __future__ import annotations

import os
from pathlib import Path


ISOLATION_ACTIVE_ENV = "SPLIT_PROBE_DESIGNER_ISOLATION"
ISOLATION_ROOT_ENV = "SPLIT_PROBE_DESIGNER_DATA_ROOT"
REAL_HOME_ENV = "SPLIT_PROBE_DESIGNER_REAL_HOME"


def _contains_control_characters(value: str) -> bool:
    return any(ord(character) < 32 or ord(character) == 127 for character in value)


def validate_isolation_root(
    raw_root: str | os.PathLike[str],
    *,
    real_home: str | os.PathLike[str] | None = None,
    require_writable: bool = True,
) -> Path:
    """Validate an existing isolation root without following an alias into it."""
    value = os.fspath(raw_root)
    if not value or _contains_control_characters(value):
        raise ValueError("Isolation root is empty or contains control characters")

    candidate = Path(value)
    if not candidate.is_absolute():
        raise ValueError("Isolation root must be absolute")
    if ".." in candidate.parts:
        raise ValueError("Isolation root must not contain parent traversal")

    lexical = Path(os.path.abspath(os.path.normpath(value)))
    if lexical != candidate:
        raise ValueError("Isolation root must be lexically normalized")
    if not lexical.exists() or not lexical.is_dir():
        raise ValueError("Isolation root must be an existing directory")

    resolved = lexical.resolve(strict=True)
    system_aliases = {
        Path("/tmp"): Path("/private/tmp"),
        Path("/var"): Path("/private/var"),
    }
    alias_match = next(
        (
            (alias, target)
            for alias, target in system_aliases.items()
            if lexical == alias or alias in lexical.parents
        ),
        None,
    )
    if alias_match is not None:
        alias, target = alias_match
        expected = target.joinpath(*lexical.relative_to(alias).parts)
        if resolved != expected:
            raise ValueError("Isolation root system alias resolved unexpectedly")
        lexical = resolved

    current = Path(lexical.anchor)
    for part in lexical.parts[1:]:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"Isolation root contains a symlink component: {current}")
    if resolved != lexical:
        raise ValueError("Isolation root resolves outside its lexical path")

    login_home = Path(real_home or os.environ.get(REAL_HOME_ENV) or Path.home())
    login_home = login_home.expanduser().resolve(strict=False)
    protected_user_roots = (
        login_home,
        login_home / ".split-probe-designer",
        login_home / "Library" / "Logs" / "SplitProbeDesigner",
    )
    if any(lexical == protected or protected in lexical.parents for protected in protected_user_roots):
        raise ValueError("Isolation root must not reuse an existing user-data location")

    if require_writable and not os.access(lexical, os.W_OK | os.X_OK):
        raise ValueError("Isolation root is not writable and searchable")
    return lexical


def active_isolation_root(*, require_writable: bool = True) -> Path | None:
    active = os.environ.get(ISOLATION_ACTIVE_ENV)
    raw_root = os.environ.get(ISOLATION_ROOT_ENV)
    if active in (None, "") and raw_root in (None, ""):
        return None
    if active != "1" or not raw_root:
        raise RuntimeError("Incomplete or conflicting isolation declaration")
    try:
        return validate_isolation_root(raw_root, require_writable=require_writable)
    except ValueError as exc:
        raise RuntimeError(f"Invalid isolation root: {exc}") from exc


def require_path_within_isolation(path: str | os.PathLike[str]) -> Path:
    resolved = Path(path).expanduser().resolve(strict=False)
    root = active_isolation_root()
    if root is None:
        return resolved
    if resolved != root and root not in resolved.parents:
        raise RuntimeError(f"Writable application path escapes isolation root: {resolved}")
    return resolved
