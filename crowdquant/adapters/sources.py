"""Concrete offline adapters and the disabled authorized live adapter."""
from dataclasses import replace
from pathlib import Path
from random import Random
import hashlib
import json
from .base import MarketDataAdapter, Provenance, require_permission
from ..market import load_csv
from ..orderbook import BookSnapshot, from_quote
from ..synthetic import generate


class SyntheticAdapter(MarketDataAdapter):
    """Fictional snapshots from the deterministic V0 generator.

    empty_book_rate converts a deterministic fraction of snapshots into
    'empty' books so that downstream code is exercised on missing states.
    """
    name = 'synthetic'
    evidence_class = 'synthetic'

    def __init__(self, n_events=36, seed=42, empty_book_rate=0.0):
        if not 0 <= empty_book_rate < 1:
            raise ValueError('empty_book_rate must be in [0, 1)')
        self.n_events, self.seed, self.empty_book_rate = n_events, seed, empty_book_rate
        self.quotes = generate(n_events, seed)

    def snapshots(self):
        rng = Random(self.seed + 1)
        for q in self.quotes:
            s = from_quote(q)
            if self.empty_book_rate and rng.random() < self.empty_book_rate:
                s = replace(s, state='empty', bids=(), asks=())
            yield s

    def provenance(self):
        return Provenance(self.name, self.evidence_class,
                          f'Fictional generator, seed={self.seed}, events={self.n_events}, '
                          f'empty_book_rate={self.empty_book_rate}. Not evidence.')


class ManualObservationAdapter(MarketDataAdapter):
    """Snapshots derived from the researcher's field journal (quote observations only).

    Recollections and observations without registry ids are excluded from the
    panel but stay in the journal. Evidence class: manual_observation.
    """
    name = 'manual_observation'
    evidence_class = 'manual_observation'

    def __init__(self, journal_path: Path):
        from ..fieldobs import FieldJournal
        self.path = Path(journal_path)
        self.journal = FieldJournal(self.path)

    def snapshots(self):
        for obs in self.journal.read():
            s = obs.to_snapshot()
            if s is not None:
                yield s

    def provenance(self):
        digest = hashlib.sha256(self.path.read_bytes()).hexdigest() if self.path.exists() else None
        return Provenance(self.name, self.evidence_class, 'Researcher field journal; unverified observations',
                          input_sha256=digest)


class HistoricalImportAdapter(MarketDataAdapter):
    """Normalized snapshots from a local file.

    Accepts JSONL of BookSnapshot records or a V0 quote CSV. The evidence class
    must be own_transaction_record (researcher's own records, no grant needed)
    or authorized_import (requires an active historical_import DataPermission).
    """
    name = 'historical_import'

    def __init__(self, path: Path, evidence_class, permission=None, provider=None):
        if evidence_class not in ('authorized_import', 'own_transaction_record'):
            raise ValueError('Historical import accepts authorized_import or own_transaction_record only')
        if evidence_class == 'authorized_import':
            require_permission(permission, 'historical_import', provider)
        self.path, self.evidence_class, self.permission = Path(path), evidence_class, permission

    def snapshots(self):
        if self.path.suffix == '.csv':
            for q in load_csv(self.path):
                if q.source != 'authorized_import':
                    raise ValueError('V0 CSV import requires source=authorized_import')
                yield replace(from_quote(q), evidence_class=self.evidence_class)
            return
        with self.path.open(encoding='utf-8') as f:
            for n, line in enumerate(f, 1):
                if line.strip():
                    s = BookSnapshot.from_json(json.loads(line))
                    if s.evidence_class != self.evidence_class:
                        raise ValueError(f'Line {n}: evidence class {s.evidence_class} != {self.evidence_class}')
                    yield s.validate()

    def provenance(self):
        return Provenance(self.name, self.evidence_class, f'Local import {self.path.name}',
                          getattr(self.permission, 'permission_id', None),
                          hashlib.sha256(self.path.read_bytes()).hexdigest())


class AuthorizedLiveAdapter(MarketDataAdapter):
    """Placeholder for a future permissioned live connector.

    It validates a live_read permission and then refuses to run: no connector
    exists, and any implementation requires a recorded permission, legal
    review, rate limits and a separate pull request review (ADR-0003, AGENTS.md).
    It never performs network access.
    """
    name = 'authorized_live'
    evidence_class = 'authorized_live'

    def __init__(self, permission=None, provider='crowdvolt'):
        self.permission = require_permission(permission, 'live_read', provider)

    def snapshots(self):
        raise NotImplementedError('No live connector is implemented or approved. See ADR-0003 and ADR-0004.')

    def provenance(self):
        return Provenance(self.name, self.evidence_class, 'Disabled live adapter', self.permission.permission_id)
