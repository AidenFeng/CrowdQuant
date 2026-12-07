"""Append-only local snapshot store (hash-chained JSON Lines).

Each line holds one snapshot, its content hash and the chain fields from
crowdquant.chain. Records are never rewritten: an exact duplicate is skipped,
a conflicting duplicate (same event, tier, observation instant and source,
different content) is rejected. One evidence class per store, checked on
append and on read. A batch is validated in full before anything is written
or indexed (PR-19 validation, C-10). The store lives under data/, which Git
ignores.
"""
from pathlib import Path
import hashlib
from .chain import append_chained, read_chained
from .evidence import parse_ts
from .orderbook import BookSnapshot


class SnapshotStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._index = {}
        self.evidence_class = None
        if self.path.exists():
            for s in self.read():
                self._index[self._identity(s)] = s.content_hash
                self.evidence_class = s.evidence_class

    @staticmethod
    def _identity(s):
        return (s.event_id, s.tier_id, parse_ts(s.observed_at).timestamp(), s.source)

    def append(self, snapshots):
        """Append new snapshots; return (written, skipped_duplicates). All-or-nothing per call."""
        staged, new, skipped, cls = {}, [], 0, self.evidence_class
        for s in snapshots:
            s.validate()
            if cls not in (None, s.evidence_class):
                raise ValueError(f'Store holds {cls}; refusing {s.evidence_class}')
            cls = s.evidence_class
            ident, h = self._identity(s), s.content_hash
            known = staged.get(ident, self._index.get(ident))
            if known is not None:
                if known != h:
                    raise ValueError(f'Conflicting duplicate for {ident}; raw records are immutable')
                skipped += 1
                continue
            staged[ident] = h
            new.append({'sha256': h, 'snapshot': s.to_json()})
        if new:
            append_chained(self.path, new)
        self._index.update(staged)
        self.evidence_class = cls
        return len(new), skipped

    def read(self):
        out, classes = [], set()
        rows, _ = read_chained(self.path)
        for n, row in rows:
            s = BookSnapshot.from_json(row['snapshot'])
            if s.content_hash != row['sha256']:
                raise ValueError(f'Line {n}: content hash mismatch (store was modified)')
            classes.add(s.evidence_class)
            if len(classes) > 1:
                raise ValueError(f'Line {n}: store mixes evidence classes {sorted(classes)}')
            out.append(s.validate())
        return out

    def dataset_hash(self):
        return hashlib.sha256(self.path.read_bytes()).hexdigest() if self.path.exists() else None

    def manifest(self):
        rows = self.read() if self.path.exists() else []
        states = {}
        for s in rows:
            states[s.state] = states.get(s.state, 0) + 1
        return {'path': str(self.path), 'sha256': self.dataset_hash(), 'evidence_class': self.evidence_class,
                'snapshots': len(rows), 'events': len({s.event_id for s in rows}), 'states': states}
