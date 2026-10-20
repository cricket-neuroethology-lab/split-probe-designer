"""Fail-closed production adapter contracts; no operational authority exists.

Validated configuration represents an intended request, never permission.
Until a supported whole-bundle freeze and mutation-free strict/science bridge
are independently proved, these entry points do not read any original path.
The TEST core remains separately named in portable_snapshot.
"""
from dataclasses import dataclass
import os
from pathlib import Path
import re
from typing import Protocol, ContextManager, Mapping


@dataclass(frozen=True)
class ExternalCatalogInputs:
    location: str
    sha256: str
    snapshot_id: str
    expected_sequence: str
    expected_run: str
    authority_id: str
    policy_id: str
    authorization_id: str
    revocation_epoch: str
    freshness_policy: str

    def validate(self, snapshot_root: str) -> None:
        """Pure value validation; never stat/read/resolve/enroll a catalog."""
        for name, value in vars(self).items():
            if type(value) is not str or not value or len(value) > 4096:
                raise ValueError("OWNER_CONFIGURATION_FIELD:" + name)
        if not os.path.isabs(self.location):
            raise ValueError("EXTERNAL_CATALOG_ABSOLUTE_PATH_REQUIRED")
        location, root = os.path.abspath(self.location), os.path.abspath(snapshot_root)
        if os.path.commonpath((location, root)) == root:
            raise ValueError("CATALOG_INSIDE_SNAPSHOT_REFUSED")
        if re.fullmatch(r"[0-9a-f]{64}", self.sha256) is None:
            raise ValueError("EXTERNAL_CATALOG_PIN_REQUIRED")
        if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", self.snapshot_id) is None:
            raise ValueError("EXPECTED_SNAPSHOT_UUID_REQUIRED")
        if any(re.fullmatch(r"0|[1-9][0-9]{0,19}", x) is None for x in (self.expected_sequence, self.revocation_epoch)):
            raise ValueError("EXTERNAL_SEQUENCE_OR_REVOCATION_REQUIRED")
        if self.freshness_policy != "HISTORICAL_AUTHENTICITY_ONLY_OFFLINE_LATEST_UNKNOWN":
            raise ValueError("LATESTNESS_POLICY_NOT_IMPLEMENTED")


@dataclass(frozen=True)
class OwnerCaptureInputs:
    operator_id: str
    host_id: str
    original_scope: str
    capture_authorization_record: str
    freeze_protocol_id: str
    catalog: ExternalCatalogInputs

    def validate(self, snapshot_root: str) -> None:
        for name in ("operator_id", "host_id", "original_scope", "capture_authorization_record", "freeze_protocol_id"):
            value = getattr(self, name)
            if type(value) is not str or not value or len(value) > 4096:
                raise ValueError("OWNER_CONFIGURATION_FIELD:" + name)
        if type(self.catalog) is not ExternalCatalogInputs:
            raise ValueError("EXPLICIT_EXTERNAL_CATALOG_REQUIRED")
        self.catalog.validate(snapshot_root)


class ProductionAdapterContract(Protocol):
    """Required independently reviewed integrations, not a boolean proof."""
    def held_whole_bundle_freeze(self, inputs: OwnerCaptureInputs) -> ContextManager:
        ...

    def mutation_free_strict_observation(self, frozen_images: Mapping[str, bytes]) -> dict:
        ...

    def scientific_receipt_history_binding(self, frozen_images: Mapping[str, bytes]) -> dict:
        ...


def _blocked(snapshot_root: str | Path, owner_inputs: OwnerCaptureInputs | None) -> dict:
    missing = ["OWNER_APPROVED_CAPTURE_AUTHORITY_AND_SCOPE", "SUPPORTED_WHOLE_BUNDLE_WRITER_CONTROL",
               "MUTATION_FREE_STRICT_RN02_BRIDGE", "REAL_SCIENTIFIC_RECEIPT_HISTORY_ADAPTER",
               "INDEPENDENT_CATALOG_ADMISSION_AND_FRESHNESS_POLICY"]
    if owner_inputs is not None:
        if type(owner_inputs) is not OwnerCaptureInputs:
            return dict(verdict="INVALID", reason="OWNER_CONFIGURATION_TYPE", original_path_io=False)
        try:
            owner_inputs.validate(os.fspath(snapshot_root))
        except (ValueError, TypeError) as exc:
            return dict(verdict="INVALID", reason=str(exc), original_path_io=False)
    return dict(verdict="BLOCKED_OWNER_CONFIGURATION", reason="PRODUCTION_ADAPTER_PROOFS_NOT_IMPLEMENTED",
                required=missing, configuration_values_validated=owner_inputs is not None,
                original_path_io=False, production_authenticated=False, catalog_admitted=False)


def prepare_production_capture(snapshot_root: str | Path, *, owner_inputs: OwnerCaptureInputs | None = None) -> dict:
    """Skeleton only: validates values then refuses before original I/O."""
    return _blocked(snapshot_root, owner_inputs)


def verify_production_snapshot(snapshot_root: str | Path, *, owner_inputs: OwnerCaptureInputs | None = None) -> dict:
    """No TEST promotion, archive-provided authority, or enrollment path."""
    return _blocked(snapshot_root, owner_inputs)
