"""Immutable contracts; no GUI, database or scientific runtime dependencies."""
from dataclasses import dataclass


LEGACY_PLACEMENT_ALGORITHM = "PPLD_PLACEMENT_V1"
INPUT_ORDER_PLACEMENT_ALGORITHM = "PPLD_PLACEMENT_INPUT_ORDER_V2"


class ContractError(ValueError):
    """Input or plan does not meet the explicit contract."""


@dataclass(frozen=True)
class SourceRecord:
    ordinal: int
    original_header: str
    sequence: str
    target: str
    candidate: str
    side: str
    fields: tuple[tuple[str, str], ...]

    @property
    def original_name(self):
        return self.original_header[1:]


@dataclass(frozen=True)
class ProbePair:
    candidate: str
    target: str
    p1: SourceRecord
    p2: SourceRecord


@dataclass(frozen=True)
class TargetRun:
    target: str
    pairs: tuple[ProbePair, ...]


@dataclass(frozen=True)
class SourceInstance:
    instance_id: str
    path: str
    sha256: str
    physical_key: tuple[int, int]
    disk_signature: tuple[int, int, int]
    raw_bytes: bytes
    sidecar_bytes: bytes | None
    header_contract: str | None
    records: tuple[SourceRecord, ...]
    pairs: tuple[ProbePair, ...]
    runs: tuple[TargetRun, ...]


@dataclass(frozen=True)
class NamingPolicy:
    preserve_original: bool = True
    include_target: bool = True
    include_rank: bool = True
    include_candidate_id: bool = True
    include_tile: bool = True
    include_penalty: bool = True
    include_adapter: bool = True
    use_normalized_target_name: bool = False
    normalized_target_name: str = ""
    prefix: str = ""


@dataclass(frozen=True)
class PlacementPolicy:
    orientation: str = "Horizontal"
    allocation: str = "Target-separated"
    spanning: str = "Allow"


@dataclass(frozen=True)
class SourceOptions:
    source_id: str
    spanning: str | None = None
    naming: NamingPolicy | None = None


@dataclass(frozen=True)
class WellAssignment:
    source_id: str
    record_ordinal: int
    candidate: str
    target: str
    side: str
    plate: str
    well: str
    original_name: str
    output_name: str
    sequence: str


@dataclass(frozen=True)
class LayoutPlan:
    sources: tuple[SourceInstance, ...]
    policy: PlacementPolicy
    naming: NamingPolicy
    overrides: tuple[SourceOptions, ...]
    assignments: tuple[WellAssignment, ...]
    algorithm_version: str = INPUT_ORDER_PLACEMENT_ALGORITHM


@dataclass(frozen=True)
class ExportPlan:
    layout: LayoutPlan
    formats: tuple[str, ...] = ("csv", "tsv", "xlsx")
