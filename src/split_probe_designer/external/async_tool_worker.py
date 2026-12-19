"""QThread worker for bounded external-tool discovery and validation."""
from __future__ import annotations

import json
from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot

from split_probe_designer.external.process_utils import (
    CancellationToken,
    OperationCancelled,
    cancellation_scope,
)
from split_probe_designer.external.tool_resolver import (
    detect_rna_tools,
    detect_tools_conda_env,
    detect_tools_explicit_paths,
    test_rna_tools,
    test_tools_conda_env,
    test_tools_explicit_paths,
)


def _serialize_results(results: dict) -> dict:
    return {str(name): result.to_dict() for name, result in results.items()}


def _serialize_rna_results(results: dict[str, dict]) -> dict[str, dict]:
    return {
        str(logical_name): _serialize_results(logical_results)
        for logical_name, logical_results in results.items()
    }


def _environment_prefix(results: dict, mode: str) -> str:
    if mode != "conda_env":
        return ""
    for result in results.values():
        path = str(getattr(result, "resolved_path", "") or "").strip()
        candidate = Path(path)
        if candidate.is_absolute() and candidate.parent.name in {"bin", "Scripts"}:
            return str(candidate.parent.parent)
    return ""


class ExternalToolWorker(QObject):
    completed = pyqtSignal(object)
    cancelled = pyqtSignal(object)
    failed = pyqtSignal(object)
    finished = pyqtSignal()
    progress = pyqtSignal(str)

    def __init__(
        self,
        *,
        request_id: str,
        session_id: str,
        operation_type: str,
        fingerprint: str,
        started_at: str,
        snapshot_json: str,
    ) -> None:
        super().__init__()
        self.request_id = request_id
        self.session_id = session_id
        self.operation_type = operation_type
        self.fingerprint = fingerprint
        self.started_at = started_at
        self.snapshot_json = snapshot_json
        self.token = CancellationToken()

    def request_cancel(self) -> None:
        self.token.cancel()

    def _metadata(self) -> dict[str, str]:
        return {
            "request_id": self.request_id,
            "session_id": self.session_id,
            "operation_type": self.operation_type,
            "configuration_fingerprint": self.fingerprint,
            "started_at": self.started_at,
        }

    @pyqtSlot()
    def run(self) -> None:
        generic_error = ""
        rna_error = ""
        try:
            if self.operation_type not in {"detect", "validate"}:
                raise ValueError(f"Unsupported operation type: {self.operation_type}")
            snapshot = json.loads(self.snapshot_json)
            environment = dict(snapshot["environment"])
            tool_forms = dict(snapshot["tool_forms"])
            rna_forms = dict(snapshot["rna_forms"])
            mode = str(environment.get("resolution_mode") or "")
            conda_message = ""
            with cancellation_scope(self.token):
                self.progress.emit("Resolving external tools…")
                try:
                    if self.operation_type == "detect":
                        if mode == "conda_env":
                            generic, conda_message = detect_tools_conda_env(environment)
                        else:
                            generic = detect_tools_explicit_paths(tool_forms)
                    elif self.operation_type == "validate":
                        if mode == "conda_env":
                            generic = test_tools_conda_env(environment)
                        else:
                            generic = test_tools_explicit_paths(environment, tool_forms)
                except OperationCancelled:
                    raise
                except Exception as exc:  # noqa: BLE001
                    generic = {}
                    generic_error = f"External tool operation failed: {type(exc).__name__}: {exc}"

                self.token.check()
                self.progress.emit("Checking independent RNAstructure configuration…")
                try:
                    if self.operation_type == "detect":
                        rna = detect_rna_tools(rna_forms)
                    else:
                        rna = test_rna_tools(environment, rna_forms)
                except OperationCancelled:
                    raise
                except Exception as exc:  # noqa: BLE001
                    rna = {}
                    rna_error = f"RNAstructure operation failed: {type(exc).__name__}: {exc}"
                self.token.check()

            result = self._metadata()
            result.update(
                {
                    "generic_results": _serialize_results(generic),
                    "rna_results": _serialize_rna_results(rna),
                    "generic_error": generic_error,
                    "rna_error": rna_error,
                    "conda_message": conda_message,
                    "environment_prefix": _environment_prefix(generic, mode),
                }
            )
            self.completed.emit(result)
        except OperationCancelled as exc:
            result = self._metadata()
            result["message"] = str(exc)
            self.cancelled.emit(result)
        except Exception as exc:  # noqa: BLE001
            result = self._metadata()
            result["message"] = f"{type(exc).__name__}: {exc}"
            self.failed.emit(result)
        finally:
            self.finished.emit()

