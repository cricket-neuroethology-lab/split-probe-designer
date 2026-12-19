"""Atomic import transactions and GUI-independent session recomputation."""
from pathlib import Path
from .models import ContractError, PlacementPolicy, NamingPolicy, SourceOptions
from .fasta import load_source, assert_fresh
from .placement import build_plan


class DuplicateImport(ContractError):
    def __init__(self, source_id, path):
        self.source_id = source_id
        super().__init__('Already imported physical file: ' + path)


class Session:
    def __init__(self):
        self.sources = []
        self.policy = PlacementPolicy()
        self.naming = NamingPolicy()
        self.overrides = {}
        self.plan = build_plan(())
        self.error = ''
        self.parent_layout_id = None
        self._stored_source_ids = set()

    def load_layout(self, layout, parent_layout_id):
        """Create an unsaved working copy from an admitted immutable snapshot."""
        self.sources = list(layout.sources)
        self.policy = layout.policy
        self.naming = layout.naming
        self.overrides = {item.source_id: item for item in layout.overrides}
        self.parent_layout_id = parent_layout_id
        self._stored_source_ids = {source.instance_id for source in layout.sources}
        self.recompute()
        return self.plan

    def import_paths(self, paths):
        pending = list(self.sources)
        warnings = []
        for path in paths:
            canonical = Path(path).expanduser().resolve(strict=True)
            stat = canonical.stat()
            for existing in pending:
                if str(canonical) == existing.path or (stat.st_dev, stat.st_ino) == existing.physical_key:
                    raise DuplicateImport(existing.instance_id, str(canonical))
            source = load_source(canonical)
            if any(s.sha256 == source.sha256 for s in pending):
                warnings.append('Same content at a different path: ' + str(canonical))
            pending.append(source)
        # Parsing transaction is atomic. A valid source can still expose a naming
        # or capacity conflict: retain the row with explicit unassigned status.
        self.sources = pending
        self.recompute()
        return warnings

    def reorder(self, source_ids):
        if len(source_ids) != len(self.sources) or set(source_ids) != {s.instance_id for s in self.sources}:
            raise ContractError('Reorder must contain each source exactly once')
        by_id = {s.instance_id: s for s in self.sources}
        self.sources = [by_id[i] for i in source_ids]
        self.recompute()

    def remove(self, source_ids):
        self.sources = [s for s in self.sources if s.instance_id not in source_ids]
        for key in source_ids:
            self.overrides.pop(key, None)
            self._stored_source_ids.discard(key)
        self.recompute()

    def recompute(self):
        self.plan = None
        try:
            for source in self.sources:
                if source.instance_id not in self._stored_source_ids:
                    assert_fresh(source)
            self.plan = build_plan(self.sources, self.policy, self.naming, tuple(self.overrides.values()))
            self.error = ''
        except (ContractError, OSError) as exc:
            self.error = str(exc)
        return self.plan

    def set_source_options(self, source_id, *, spanning=None, naming=None):
        if source_id not in {s.instance_id for s in self.sources}:
            raise ContractError('Select a source first')
        self.overrides[source_id] = SourceOptions(source_id, spanning, naming)
        self.recompute()
