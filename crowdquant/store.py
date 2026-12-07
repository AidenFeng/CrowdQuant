"""Append-only local snapshot store (JSON Lines).

Each line holds one snapshot and its content hash. Records are never
rewritten: an exact duplicate is skipped, a conflicting duplicate (same
event, tier, observation time and source, different content) is rejected.
One evidence class per store. The store lives under data/, which Git ignores.
"""
from pathlib import Path
import hashlib
import json
from .orderbook import BookSnapshot


class SnapshotStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._index = {}
        self.evidence_class = None
        if self.path.exists():
            for s in self.read():
                self._remember(s)

    @staticmethod
    def _identity(s):
        return (s.event_id, s.tier_id, s.observed_at, s.source)

    def _remember(self, s):
        if self.evidence_class is None:
            self.evidence_class = s.evidence_class
        self._index[self._identity(s)] = s.content_hash

    def append(self, snapshots):
        """Append new snapshots; return (written, skipped_duplicates)."""
        new, skipped = [], 0
        for s in snapshots:
            s.validate()
            if self.evidence_class not in (None, s.evidence_class):
                raise ValueError(f'Store holds {self.evidence_class}; refusing {s.evidence_class}')
            ident, h = self._identity(s), s.content_hash
            if ident in self._index:
                if self._index[ident] != h:
                    raise ValueError(f'Conflicting duplicate for {ident}; raw records are immutable')
                skipped += 1
                continue
            self._remember(s)
            new.append(json.dumps({'sha256': h, 'snapshot': s.to_json()}, sort_keys=True))
        if new:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open('a', encoding='utf-8') as f:
                f.write('\n'.join(new) + '\n')
        return len(new), skipped

    def read(self):
        out = []
        with self.path.open(encoding='utf-8') as f:
            for n, line in enumerate(f, 1):
                if not line.strip():
                    continue
                row = json.loads(line)
                s = BookSnapshot.from_json(row['snapshot'])
                if s.content_hash != row['sha256']:
                    raise ValueError(f'Line {n}: content hash mismatch (store was modified)')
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
