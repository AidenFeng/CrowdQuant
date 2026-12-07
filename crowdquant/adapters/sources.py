"""Concrete offline adapters and the disabled authorized live adapter."""
from dataclasses import replace
from pathlib import Path
from random import Random
import hashlib
import json
from .base import MarketDataAdapter, PermissionError_, Provenance, require_permission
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

    authorized_import: JSONL of BookSnapshot records or a V0 quote CSV, under an
    active historical_import DataPermission for the named provider. The grant is
    rechecked when the file is read.

    own_transaction_record: JSONL only, and only with an ``attestation`` that
    points to the researcher's own receipts (for example a local folder or a
    field-journal entry id). Market books captured by others are not receipts.

    Records whose source marks them as synthetic or field-journal data are
    refused in both classes, so other evidence cannot be relabeled as empirical
    (PR-19 validation, C-3).
    """
    name = 'historical_import'
    _FORBIDDEN_SOURCES = ('synthetic', 'field_journal', 'manual')

    def __init__(self, path: Path, evidence_class, permission=None, provider=None, attestation=None):
        if evidence_class not in ('authorized_import', 'own_transaction_record'):
            raise ValueError('Historical import accepts authorized_import or own_transaction_record only')
        self.path, self.evidence_class, self.permission = Path(path), evidence_class, permission
        self.provider, self.attestation = provider, attestation
        if evidence_class == 'authorized_import':
            require_permission(permission, 'historical_import', provider)
        else:
            if not isinstance(attestation, str) or not attestation.strip():
                raise PermissionError_('own_transaction_record import needs an attestation pointing to your '
                                       'own receipts')
            if self.path.suffix == '.csv':
                raise ValueError('own_transaction_record import accepts JSONL records only')

    def _check_source(self, source, where):
        if source.split(':', 1)[0].strip().lower().startswith(self._FORBIDDEN_SOURCES):
            raise ValueError(f'{where}: source {source!r} is not {self.evidence_class} data; relabeling refused')

    def snapshots(self):
        if self.evidence_class == 'authorized_import':
            require_permission(self.permission, 'historical_import', self.provider)
        if self.path.suffix == '.csv':
            for n, q in enumerate(load_csv(self.path), 2):
                if q.source != 'authorized_import':
                    raise ValueError('V0 CSV import requires source=authorized_import')
                s = from_quote(q)
                self._check_source(s.source, f'Row {n}')
                yield s
            return
        with self.path.open(encoding='utf-8') as f:
            for n, line in enumerate(f, 1):
                if line.strip():
                    s = BookSnapshot.from_json(json.loads(line))
                    if s.evidence_class != self.evidence_class:
                        raise ValueError(f'Line {n}: evidence class {s.evidence_class} != {self.evidence_class}')
                    self._check_source(s.source, f'Line {n}')
                    yield s.validate()

    def provenance(self):
        description = f'Local import {self.path.name}'
        if self.attestation:
            description += f'; attested own records: {self.attestation}'
        return Provenance(self.name, self.evidence_class, description,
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
        self.provider = provider
        self.permission = require_permission(permission, 'live_read', provider)

    def snapshots(self):
        require_permission(self.permission, 'live_read', self.provider)
        raise NotImplementedError('No live connector is implemented or approved. See ADR-0003 and ADR-0004.')

    def provenance(self):
        return Provenance(self.name, self.evidence_class, 'Disabled live adapter', self.permission.permission_id)
