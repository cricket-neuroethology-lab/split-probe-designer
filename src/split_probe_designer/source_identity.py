"""Version-aware identity for the source bytes actually imported at runtime."""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import subprocess
import sys
from pathlib import Path


PACKAGE_NAME = "split-probe-designer"
SOURCE_IDENTITY_SCHEMA = "SPD_SOURCE_IDENTITY_V2"
PACKAGE_DIGEST_SCHEMA = "SPD_PACKAGE_SOURCE_DIGEST_V2"

# These are the two independently qualified pre-FIX4 checkout executions.  The
# checksum below makes accidental/runtime mutation of this table fail closed.
QUALIFIED_HISTORICAL_SOURCES = [
    {
        "contract_schema": "SPD_EXECUTION_CONTRACT_V2",
        "digest_schema": "SPD_EXECUTED_SOURCE_DIGEST_V1",
        "git_commit": "ba82f428ad728be942f0319ece33b7b0a88b4d25",
        "git_tree": "804f7432521a8f6b8d5cbce618363bdca6a6b717",
        "sha256": "190ed1cc654d6c03df3353426de4a067c350a7f44f3fd99c6501b6bb0500784a",
    },
    {
        "contract_schema": "SPD_EXECUTION_CONTRACT_V2",
        "digest_schema": "SPD_EXECUTED_SOURCE_DIGEST_V1",
        "git_commit": "82fd7525b3d1b4c90b029a8736d6cfab0966067a",
        "git_tree": "98a50bb1dc1bd83424c3b373832447369da49a41",
        "sha256": "72c46bf0952eb8a19c131284ccd5c66cb0c772e398726a022ea11eb1c10bc073",
    },
]
QUALIFIED_REGISTRY_SHA256 = "826c6d96353caa4f6a98e6139112ee284bbedf8c4dda31acf758a6c4b23da6c9"


def _json_digest(value: object) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def package_source_digest(package_root: Path | None = None) -> dict[str, object]:
    """Hash executable/package scientific resources with package-relative names."""
    root = (package_root or Path(__file__).resolve().parent).resolve()
    rows: list[list[str]] = []
    for path in sorted(root.rglob("*")):
        if (path.is_file() and not path.is_symlink()
                and path.suffix in {".py", ".sql", ".json"}
                and "__pycache__" not in path.parts):
            rows.append([str(path.relative_to(root)), _file_digest(path)])
    return {
        "schema": PACKAGE_DIGEST_SCHEMA,
        "sha256": _json_digest(rows),
        "file_count": len(rows),
        "files": rows,
        "capture_status": "CAPTURED" if rows else "UNAVAILABLE",
    }


def _distribution_metadata() -> dict[str, object]:
    try:
        distribution = importlib.metadata.distribution(PACKAGE_NAME)
    except importlib.metadata.PackageNotFoundError:
        return {
            "name": PACKAGE_NAME,
            "version": "UNINSTALLED_CHECKOUT",
            "requires_python": "",
            "requires_dist": [],
            "capture_status": "CHECKOUT_NOT_INSTALLED",
        }
    metadata = distribution.metadata
    result = {
        "name": str(metadata.get("Name") or ""),
        "version": str(metadata.get("Version") or ""),
        "requires_python": str(metadata.get("Requires-Python") or ""),
        "requires_dist": sorted(str(value) for value in (metadata.get_all("Requires-Dist") or [])),
        "capture_status": "CAPTURED",
    }
    result["sha256"] = _json_digest(result)
    try:
        result["distribution_root"] = str(Path(distribution.locate_file("")).resolve())
    except (OSError, TypeError, ValueError):
        result["distribution_root"] = ""
    return result


def _git(args: list[str], root: Path) -> tuple[str, str]:
    try:
        completed = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, check=False
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return "", str(exc)
    if completed.returncode:
        return "", (completed.stderr or completed.stdout or f"git rc={completed.returncode}").strip()
    return (completed.stdout or "").strip(), ""


def _checkout_identity(package_root: Path) -> dict[str, object]:
    for candidate in package_root.parents:
        if (candidate / "pyproject.toml").is_file() and (candidate / "src" / "split_probe_designer").resolve() == package_root:
            top, error = _git(["rev-parse", "--show-toplevel"], candidate)
            if error or not top or Path(top).resolve() != candidate.resolve():
                break
            commit, commit_error = _git(["rev-parse", "HEAD"], candidate)
            tree, tree_error = _git(["rev-parse", "HEAD^{tree}"], candidate)
            status, status_error = _git(["status", "--porcelain=v1"], candidate)
            errors = [value for value in (commit_error, tree_error, status_error) if value]
            return {
                "installation_mode": "GIT_CHECKOUT",
                "git_commit": commit,
                "git_tree": tree,
                "git_dirty_state": "UNKNOWN" if status_error else ("DIRTY" if status else "CLEAN"),
                "git_capture_errors": errors,
            }
    return {
        "installation_mode": "INSTALLED_PACKAGE",
        "git_commit": "",
        "git_tree": "",
        "git_dirty_state": "NOT_APPLICABLE",
        "git_capture_errors": [],
    }


def runtime_source_identity() -> dict[str, object]:
    package_root = Path(__file__).resolve().parent
    result = {
        "schema": SOURCE_IDENTITY_SCHEMA,
        "package_root": str(package_root),
        "python_executable": os.path.abspath(sys.executable),
        "package_digest": package_source_digest(package_root),
        "package_metadata": _distribution_metadata(),
        **_checkout_identity(package_root),
    }
    metadata = result["package_metadata"]
    distribution_root = str(metadata.get("distribution_root") or "") if isinstance(metadata, dict) else ""
    if result["installation_mode"] == "INSTALLED_PACKAGE" and distribution_root:
        try:
            if not package_root.is_relative_to(Path(distribution_root)):
                result["source_identity_status"] = "UNAVAILABLE"
                result["capture_error"] = "Source-tree shadow import does not belong to installed distribution"
                return result
        except (OSError, ValueError):
            result["source_identity_status"] = "UNAVAILABLE"
            result["capture_error"] = "Installed distribution path could not be validated"
            return result
    digest = result["package_digest"]
    result["source_identity_status"] = (
        "CAPTURED" if isinstance(digest, dict) and digest.get("capture_status") == "CAPTURED" else "UNAVAILABLE"
    )
    return result


def qualified_historical_match(recorded: dict[str, object], contract_schema: str) -> bool:
    if _json_digest(QUALIFIED_HISTORICAL_SOURCES) != QUALIFIED_REGISTRY_SHA256:
        raise ValueError("QUALIFIED_SOURCE_REGISTRY_INTEGRITY_FAILURE")
    digest = recorded.get("executed_source_digest")
    if not isinstance(digest, dict):
        return False
    files = digest.get("files")
    if (recorded.get("git_dirty_state") != "CLEAN" or not isinstance(files, list)
            or _json_digest(files) != digest.get("sha256")
            or digest.get("file_count") != len(files)):
        return False
    key = {
        "contract_schema": contract_schema,
        "digest_schema": digest.get("schema"),
        "git_commit": recorded.get("git_commit"),
        "git_tree": recorded.get("git_tree"),
        "sha256": digest.get("sha256"),
    }
    return key in QUALIFIED_HISTORICAL_SOURCES
