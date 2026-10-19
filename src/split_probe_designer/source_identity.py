"""Identity and qualification for the source bytes actually imported."""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import subprocess
import sys
try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 remains supported.
    import tomli as tomllib
from pathlib import Path

from split_probe_designer.qualified_registry import RegistryError, load_registry


PACKAGE_NAME = "split-probe-designer"
PACKAGE_IMPORT_NAME = "split_probe_designer"
SOURCE_IDENTITY_SCHEMA = "SPD_SOURCE_IDENTITY_V3"
PACKAGE_DIGEST_SCHEMA = "SPD_PACKAGE_SOURCE_DIGEST_V3"
EXECUTION_CONTRACT_SCHEMA = "SPD_EXECUTION_CONTRACT_V2"
EVIDENCE_SCHEMA = "F6_FINAL_BYTES_V1"
LEGACY_GIT_IDENTITY_SCHEMA = "LEGACY_GIT_SOURCE_IDENTITY_V1"
INSTALLED_PACKAGE = "INSTALLED_PACKAGE"
GIT_CHECKOUT = "GIT_CHECKOUT"

# Qualification metadata is deliberately outside the source digest. See the
# freeze sequence in qualified_registry.py; this avoids a digest self-cycle.
SOURCE_DIGEST_EXCLUDED_FILES = frozenset({
    "qualified_registry.py",
    "qualified_source_registry.json",
})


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
    """Hash the stable imported-code file set using package-relative names."""
    root = (package_root or Path(__file__).resolve().parent).resolve()
    rows: list[list[str]] = []
    for path in sorted(root.rglob("*")):
        relative = str(path.relative_to(root))
        if (path.is_file() and not path.is_symlink()
                and path.suffix in {".py", ".sql", ".json"}
                and "__pycache__" not in path.parts
                and relative not in SOURCE_DIGEST_EXCLUDED_FILES):
            rows.append([relative, _file_digest(path)])
    return {
        "schema": PACKAGE_DIGEST_SCHEMA,
        "sha256": _json_digest(rows),
        "file_count": len(rows),
        "files": rows,
        "excluded_qualification_files": sorted(SOURCE_DIGEST_EXCLUDED_FILES),
        "capture_status": "CAPTURED" if rows else "UNAVAILABLE",
    }


def _metadata_payload(distribution: importlib.metadata.Distribution) -> dict[str, object]:
    metadata = distribution.metadata
    metadata_text = distribution.read_text("METADATA")
    if metadata_text is None:
        raise ValueError("Owning distribution METADATA is unavailable")
    result = {
        "name": str(metadata.get("Name") or ""),
        "version": str(metadata.get("Version") or ""),
        "requires_python": str(metadata.get("Requires-Python") or ""),
        "requires_dist": sorted(str(value) for value in (metadata.get_all("Requires-Dist") or [])),
        "metadata_sha256": hashlib.sha256(metadata_text.encode("utf-8")).hexdigest(),
        "capture_status": "CAPTURED",
    }
    result["sha256"] = _json_digest(result)
    result["distribution_root"] = str(Path(distribution.locate_file("")).resolve())
    return result


def _owning_distribution_metadata(package_root: Path) -> dict[str, object]:
    owners: list[importlib.metadata.Distribution] = []
    for distribution in importlib.metadata.distributions():
        name = str(distribution.metadata.get("Name") or "").lower().replace("_", "-")
        if name != PACKAGE_NAME:
            continue
        try:
            root = Path(distribution.locate_file("")).resolve()
            expected = root.joinpath(PACKAGE_IMPORT_NAME).resolve()
        except (OSError, TypeError, ValueError):
            continue
        if expected == package_root:
            owners.append(distribution)
    if len(owners) != 1:
        return {
            "name": PACKAGE_NAME,
            "version": "",
            "requires_python": "",
            "requires_dist": [],
            "capture_status": "UNAVAILABLE",
            "capture_error": f"Expected one owning distribution for imported package; found {len(owners)}",
        }
    try:
        return _metadata_payload(owners[0])
    except (OSError, TypeError, ValueError) as exc:
        return {
            "name": PACKAGE_NAME,
            "version": "",
            "requires_python": "",
            "requires_dist": [],
            "capture_status": "UNAVAILABLE",
            "capture_error": str(exc),
        }


def _git(args: list[str], root: Path) -> tuple[str, str]:
    try:
        completed = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return "", str(exc)
    if completed.returncode:
        return "", (completed.stderr or completed.stdout or f"git rc={completed.returncode}").strip()
    return (completed.stdout or "").strip(), ""


def _checkout_identity(package_root: Path) -> dict[str, object]:
    for candidate in package_root.parents:
        expected = candidate / "src" / PACKAGE_IMPORT_NAME
        if (candidate / "pyproject.toml").is_file() and expected.resolve() == package_root:
            top, error = _git(["rev-parse", "--show-toplevel"], candidate)
            if error or not top or Path(top).resolve() != candidate.resolve():
                break
            commit, commit_error = _git(["rev-parse", "HEAD"], candidate)
            tree, tree_error = _git(["rev-parse", "HEAD^{tree}"], candidate)
            status, status_error = _git(["status", "--porcelain=v1"], candidate)
            errors = [value for value in (commit_error, tree_error, status_error) if value]
            return {
                "identity_scheme": GIT_CHECKOUT,
                "installation_mode": GIT_CHECKOUT,
                "checkout_root": str(candidate.resolve()),
                "git_commit": commit,
                "git_tree": tree,
                "git_dirty_state": "UNKNOWN" if status_error else ("DIRTY" if status else "CLEAN"),
                "git_capture_errors": errors,
            }
    return {
        "identity_scheme": INSTALLED_PACKAGE,
        "installation_mode": INSTALLED_PACKAGE,
        "checkout_root": "",
        "git_commit": "",
        "git_tree": "",
        "git_dirty_state": "NOT_APPLICABLE",
        "git_capture_errors": [],
    }


def _checkout_project_version(checkout_root: Path) -> str:
    try:
        payload = tomllib.loads(checkout_root.joinpath("pyproject.toml").read_text())
        return str(payload["project"]["version"])
    except (OSError, KeyError, TypeError, tomllib.TOMLDecodeError):
        return ""


def runtime_source_identity() -> dict[str, object]:
    package_root = Path(__file__).resolve().parent
    location = _checkout_identity(package_root)
    if location["identity_scheme"] == GIT_CHECKOUT:
        metadata: dict[str, object] = {
            "name": PACKAGE_NAME,
            "version": "",
            "capture_status": "NOT_APPLICABLE_GIT_CHECKOUT",
        }
        package_version = _checkout_project_version(Path(str(location["checkout_root"])))
    else:
        metadata = _owning_distribution_metadata(package_root)
        package_version = str(metadata.get("version") or "")
    digest = package_source_digest(package_root)
    result = {
        "schema": SOURCE_IDENTITY_SCHEMA,
        "package_root": str(package_root),
        "python_executable": os.path.abspath(sys.executable),
        "package_version": package_version,
        "package_digest": digest,
        "package_metadata": metadata,
        **location,
    }
    installed_metadata_ok = location["identity_scheme"] != INSTALLED_PACKAGE or metadata.get("capture_status") == "CAPTURED"
    result["source_identity_status"] = (
        "CAPTURED" if digest.get("capture_status") == "CAPTURED" and installed_metadata_ok else "UNAVAILABLE"
    )
    if not installed_metadata_ok:
        result["capture_error"] = metadata.get("capture_error", "Owning distribution metadata unavailable")
    return result


def _recorded_digest(recorded: dict[str, object]) -> dict[str, object] | None:
    digest = recorded.get("package_digest") or recorded.get("executed_source_digest")
    return digest if isinstance(digest, dict) else None


def _validate_recorded_digest(digest: dict[str, object]) -> bool:
    files = digest.get("files")
    return (
        digest.get("capture_status") == "CAPTURED"
        and isinstance(files, list)
        and digest.get("file_count") == len(files)
        and digest.get("sha256") == _json_digest(files)
    )


def verify_qualified_source(recorded: dict[str, object], contract_schema: str, evidence_schema: str) -> dict[str, object]:
    digest = _recorded_digest(recorded)
    if digest is None or not digest.get("sha256"):
        return {"status": "SOURCE_IDENTITY_UNAVAILABLE", "field_claims": {}}
    if not _validate_recorded_digest(digest):
        return {"status": "SOURCE_MISMATCH", "reason": "Recorded source digest is internally inconsistent", "field_claims": {}}
    snapshot = load_registry()
    source_schema = str(recorded.get("schema") or LEGACY_GIT_IDENTITY_SCHEMA)
    identity_scheme = str(recorded.get("identity_scheme") or recorded.get("installation_mode") or (
        GIT_CHECKOUT if recorded.get("git_commit") else INSTALLED_PACKAGE
    ))
    package_metadata = recorded.get("package_metadata")
    package_version = str(recorded.get("package_version") or (
        package_metadata.get("version") if isinstance(package_metadata, dict) else ""
    ) or "")
    digest_candidates = [
        entry for entry in snapshot.payload["entries"]
        if entry.get("source_digest_schema") == digest.get("schema")
        and entry.get("source_digest_sha256") == digest.get("sha256")
    ]
    if not digest_candidates:
        return {
            "status": "SOURCE_UNKNOWN",
            "reason": "Source digest is absent from the qualified registry",
            "registry_sha256": snapshot.sha256,
            "registry_generation": snapshot.payload["generation"],
            "field_claims": {},
        }
    matches = []
    for entry in digest_candidates:
        if (entry.get("execution_contract_schema") != contract_schema
                or entry.get("evidence_schema") != evidence_schema
                or entry.get("source_identity_schema") != source_schema
                or entry.get("identity_scheme") != identity_scheme):
            continue
        if entry.get("git_commit") is not None and entry.get("git_commit") != recorded.get("git_commit"):
            continue
        if entry.get("git_tree") is not None and entry.get("git_tree") != recorded.get("git_tree"):
            continue
        if entry.get("require_dirty_state") is not None and entry.get("require_dirty_state") != recorded.get("git_dirty_state"):
            continue
        if entry.get("package_version") and entry.get("package_version") != package_version:
            continue
        metadata_sha = package_metadata.get("sha256") if isinstance(package_metadata, dict) else None
        if entry.get("package_metadata_sha256") is not None and entry.get("package_metadata_sha256") != metadata_sha:
            continue
        matches.append(entry)
    if len(matches) != 1:
        return {
            "status": "SOURCE_MISMATCH",
            "reason": "Recorded source claims do not match the qualified registry entry",
            "registry_sha256": snapshot.sha256,
            "registry_generation": snapshot.payload["generation"],
            "field_claims": {},
        }
    entry = matches[0]
    installed = identity_scheme == INSTALLED_PACKAGE
    git_qualified = entry.get("git_commit") is not None and entry.get("git_tree") is not None
    field_claims = {
        "source_identity_scheme": "VERIFIED",
        "package_digest": "VERIFIED",
        "git_commit": "UNAVAILABLE" if installed else ("VERIFIED" if git_qualified else "INFORMATIONAL"),
        "git_tree": "UNAVAILABLE" if installed else ("VERIFIED" if git_qualified else "INFORMATIONAL"),
        "git_dirty_state": "UNAVAILABLE" if installed else ("VERIFIED" if entry.get("require_dirty_state") else "INFORMATIONAL"),
        "python_executable": "INFORMATIONAL" if recorded.get("python_executable") else "UNAVAILABLE",
        "package_version": "VERIFIED" if entry.get("package_version") else ("INFORMATIONAL" if package_version else "UNAVAILABLE"),
        "package_metadata": "VERIFIED" if entry.get("package_metadata_sha256") else ("UNAVAILABLE" if not installed else "INFORMATIONAL"),
    }
    if installed and (recorded.get("git_commit") or recorded.get("git_tree")):
        return {"status": "SOURCE_MISMATCH", "reason": "Installed package carries fabricated Git claims", "field_claims": field_claims}
    return {
        "status": "SOURCE_VERIFIED",
        "release_id": entry["release_id"],
        "assurance": entry["assurance"],
        "verification_contract": entry["verification_contract"],
        "registry_sha256": snapshot.sha256,
        "registry_generation": snapshot.payload["generation"],
        "field_claims": field_claims,
    }


def require_current_source_qualified() -> dict[str, object]:
    identity = runtime_source_identity()
    verification = verify_qualified_source(identity, EXECUTION_CONTRACT_SCHEMA, EVIDENCE_SCHEMA)
    if verification.get("status") != "SOURCE_VERIFIED":
        status = str(verification.get("status") or "SOURCE_IDENTITY_UNAVAILABLE")
        reason = str(verification.get("reason") or "Current source claims are not qualified")
        raise RegistryError(f"CURRENT_SOURCE_NOT_QUALIFIED:{status}:{reason}")
    identity["source_admission"] = verification
    return identity
