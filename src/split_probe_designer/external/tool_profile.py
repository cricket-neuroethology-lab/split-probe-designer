"""Stable serialization and identity for external-tool profiles."""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any


PROFILE_SCHEMA_VERSION = 2


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def resolution_snapshot(
    environment: dict[str, Any],
    tool_forms: dict[str, dict[str, Any]],
    rna_forms: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Return only fields that affect tool resolution and execution identity."""
    return {
        "resolution_mode": _clean_text(environment.get("resolution_mode")),
        "conda_executable_path": _clean_text(environment.get("conda_executable_path")),
        "conda_env_name": _clean_text(environment.get("conda_env_name")),
        "env_python_path": _clean_text(environment.get("env_python_path")),
        "tools": {
            str(name): {
                "executable_path": _clean_text(form.get("executable_path")),
                "resolution_mode": _clean_text(form.get("resolution_mode")),
                "is_enabled": 1 if int(form.get("is_enabled", 1) or 0) else 0,
            }
            for name, form in sorted(dict(tool_forms or {}).items())
        },
        "rna_tools": {
            str(name): {
                "install_mode": _clean_text(form.get("install_mode")),
                "conda_env_name": _clean_text(form.get("conda_env_name")),
                "executable_paths": {
                    str(executable): _clean_text(path)
                    for executable, path in sorted(
                        dict(form.get("executable_paths") or {}).items()
                    )
                },
            }
            for name, form in sorted(dict(rna_forms or {}).items())
        },
    }


def configuration_fingerprint(
    environment: dict[str, Any],
    tool_forms: dict[str, dict[str, Any]],
    rna_forms: dict[str, dict[str, Any]],
) -> str:
    canonical = json.dumps(
        resolution_snapshot(environment, tool_forms, rna_forms),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def build_profile(
    *,
    config_name: str,
    environment: dict[str, Any],
    tool_forms: dict[str, dict[str, Any]],
    rna_forms: dict[str, dict[str, Any]],
    resolved_tools: dict[str, dict[str, Any]] | None = None,
    resolved_rna_tools: dict[str, dict[str, dict[str, Any]]] | None = None,
    validation: dict[str, Any] | None = None,
    environment_prefix: str = "",
) -> dict[str, Any]:
    fingerprint = configuration_fingerprint(environment, tool_forms, rna_forms)
    return {
        "schema_version": PROFILE_SCHEMA_VERSION,
        "config_name": _clean_text(config_name) or "default",
        "configuration_fingerprint": fingerprint,
        "configuration": resolution_snapshot(environment, tool_forms, rna_forms),
        "environment_prefix": _clean_text(environment_prefix),
        "resolved_tools": deepcopy(dict(resolved_tools or {})),
        "resolved_rna_tools": deepcopy(dict(resolved_rna_tools or {})),
        "validation": deepcopy(dict(validation or {})),
    }


def validate_profile(profile: dict[str, Any]) -> dict[str, Any]:
    payload = deepcopy(dict(profile or {}))
    if int(payload.get("schema_version") or 0) != PROFILE_SCHEMA_VERSION:
        raise ValueError("Unsupported external-tool profile schema version.")
    configuration = dict(payload.get("configuration") or {})
    environment = {
        key: configuration.get(key, "")
        for key in (
            "resolution_mode",
            "conda_executable_path",
            "conda_env_name",
            "env_python_path",
        )
    }
    expected = configuration_fingerprint(
        environment,
        dict(configuration.get("tools") or {}),
        dict(configuration.get("rna_tools") or {}),
    )
    if _clean_text(payload.get("configuration_fingerprint")) != expected:
        raise ValueError("External-tool profile fingerprint does not match its configuration.")
    return payload


def profile_json(profile: dict[str, Any]) -> str:
    return json.dumps(validate_profile(profile), ensure_ascii=False, sort_keys=True, indent=2)
