from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from crowdquant.adapters import (AuthorizedLiveAdapter, DataPermission, HistoricalImportAdapter,
                                 PermissionError_, SyntheticAdapter)
from crowdquant.store import SnapshotStore

PERMISSION = DataPermission('P1', 'crowdvolt', 'historical_import', 'Example Grantor', '2026-01-01T00:00:00Z',
                            'local:permissions/P1.pdf', 'Researcher')


class AdapterTests(unittest.TestCase):
    def test_synthetic_interchangeable(self):
        a = SyntheticAdapter(6)
        snaps = a.collect()
        self.assertEqual(len(snaps), 6 * 48)
        self.assertTrue(all(s.evidence_class == 'synthetic' for s in snaps))
        self.assertEqual([s.time for s in snaps], sorted(s.time for s in snaps))
        self.assertIn('Not evidence', a.provenance().description)

    def test_synthetic_missing_states(self):
        snaps = SyntheticAdapter(6, empty_book_rate=0.2).collect()
        empty = sum(s.state == 'empty' for s in snaps)
        self.assertGreater(empty, 0)
        self.assertLess(empty, len(snaps))

    def test_historical_import_requires_permission(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / 'snaps.jsonl'
            s = replace(SyntheticAdapter(6).collect()[0], evidence_class='authorized_import', source='import')
            p.write_text(json.dumps(s.to_json()) + '\n', encoding='utf-8')
            with self.assertRaises(PermissionError_):
                HistoricalImportAdapter(p, 'authorized_import')
            with self.assertRaises(PermissionError_):
                HistoricalImportAdapter(p, 'authorized_import', PERMISSION, provider='other')
            expired = replace(PERMISSION, expires_at='2026-02-01T00:00:00Z')
            with self.assertRaises(PermissionError_):
                HistoricalImportAdapter(p, 'authorized_import', expired)
            with self.assertRaises(ValueError):
                HistoricalImportAdapter(p, 'synthetic')
            adapter = HistoricalImportAdapter(p, 'authorized_import', PERMISSION, provider='crowdvolt')
            self.assertEqual(len(adapter.collect()), 1)
            self.assertEqual(adapter.provenance().permission_id, 'P1')
            with self.assertRaises(PermissionError_):   # own records need an attestation
                HistoricalImportAdapter(p, 'own_transaction_record')
            with self.assertRaises(ValueError):   # class mismatch inside file
                HistoricalImportAdapter(p, 'own_transaction_record', attestation='receipts/2026').collect()

    def test_live_adapter_never_runs(self):
        with self.assertRaises(PermissionError_):
            AuthorizedLiveAdapter()
        with self.assertRaises(PermissionError_):   # historical grant is not a live grant
            AuthorizedLiveAdapter(PERMISSION)
        live = AuthorizedLiveAdapter(replace(PERMISSION, scope='live_read'))
        with self.assertRaises(NotImplementedError):
            live.collect()


class AdversarialEvidenceTests(unittest.TestCase):
    """PR-19 validation C-3 and C-9: other evidence must not be relabeled as empirical."""

    def write(self, tmp, snapshot, name='snaps.jsonl'):
        p = Path(tmp) / name
        p.write_text(json.dumps(snapshot.to_json()) + '\n', encoding='utf-8')
        return p

    def test_relabeled_sources_refused(self):
        base = SyntheticAdapter(6).collect()[0]
        with TemporaryDirectory() as tmp:
            cases = [(replace(base, evidence_class='authorized_import'), 'authorized_import'),       # synthetic
                     (replace(base, evidence_class='own_transaction_record', source='field_journal:FO-1'),
                      'own_transaction_record')]
            for snap, cls in cases:
                p = self.write(tmp, snap)
                adapter = HistoricalImportAdapter(p, cls, PERMISSION, provider='crowdvolt', attestation='receipts')
                with self.subTest(source=snap.source), self.assertRaises(ValueError):
                    adapter.collect()

    def test_csv_cannot_become_own_records(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / 'quotes.csv'
            p.write_text('x\n')
            with self.assertRaises(ValueError):
                HistoricalImportAdapter(p, 'own_transaction_record', attestation='receipts')

    def test_permission_loopholes_closed(self):
        with TemporaryDirectory() as tmp:
            p = self.write(tmp, replace(SyntheticAdapter(6).collect()[0], evidence_class='authorized_import',
                                        source='import'))
            for bad, provider in ((PERMISSION, None), (replace(PERMISSION, reviewed_by=' '), 'crowdvolt'),
                                  (replace(PERMISSION, reviewed_by='Example Grantor'), 'crowdvolt'),
                                  (replace(PERMISSION, permitted_uses=('marketing',)), 'crowdvolt')):
                with self.assertRaises(PermissionError_):
                    HistoricalImportAdapter(p, 'authorized_import', bad, provider=provider)
            with self.assertRaises(PermissionError_):
                AuthorizedLiveAdapter(replace(PERMISSION, scope='live_read'), provider=None)

    def test_permission_rechecked_when_reading(self):
        from unittest import mock
        with TemporaryDirectory() as tmp:
            p = self.write(tmp, replace(SyntheticAdapter(6).collect()[0], evidence_class='authorized_import',
                                        source='import'))
            grant = replace(PERMISSION, expires_at='2027-06-01T00:00:00Z')
            adapter = HistoricalImportAdapter(p, 'authorized_import', grant, provider='crowdvolt')
            from crowdquant.evidence import parse_ts
            with mock.patch('crowdquant.adapters.base.utc_now', return_value=parse_ts('2027-07-01T00:00:00Z')):
                with self.assertRaises(PermissionError_):
                    adapter.collect()


class StoreTests(unittest.TestCase):
    def test_append_only(self):
        snaps = SyntheticAdapter(6).collect()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'store.jsonl'
            store = SnapshotStore(path)
            self.assertEqual(store.append(snaps[:10]), (10, 0))
            self.assertEqual(store.append(snaps[:12]), (2, 10))
            again = SnapshotStore(path)
            self.assertEqual(len(again.read()), 12)
            with self.assertRaises(ValueError):    # conflicting duplicate
                again.append([replace(snaps[0], raw_ref='changed')])
            with self.assertRaises(ValueError):    # mixing evidence classes
                again.append([replace(snaps[20], evidence_class='manual_observation')])
            m = again.manifest()
            self.assertEqual((m['snapshots'], m['evidence_class']), (12, 'synthetic'))
            text = path.read_text().replace('"price": ', '"price": 1', 1)
            path.write_text(text)
            with self.assertRaises(ValueError):
                SnapshotStore(path)

    def test_failed_batch_leaves_no_trace(self):
        """PR-19 validation C-10."""
        snaps = SyntheticAdapter(6).collect()
        bad = replace(snaps[1], asks=())                       # two_sided without asks: invalid
        with TemporaryDirectory() as tmp:
            store = SnapshotStore(Path(tmp) / 's.jsonl')
            with self.assertRaises(ValueError):
                store.append([snaps[0], bad])
            with self.assertRaises(ValueError):
                store.append([replace(snaps[2], evidence_class='manual_observation'), snaps[3]])
            self.assertIsNone(store.evidence_class)
            self.assertEqual(store.append([snaps[0]]), (1, 0))  # retry writes the valid record

    def test_mixed_or_rehashed_store_rejected_on_read(self):
        """PR-19 validation C-11: a hand-appended line or a rehashed edit is detected."""
        snaps = SyntheticAdapter(6).collect()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 's.jsonl'
            SnapshotStore(path).append(snaps[:3])
            original = path.read_text()
            other = replace(snaps[4], evidence_class='authorized_import', source='import')
            with path.open('a') as f:
                f.write(json.dumps({'sha256': other.content_hash, 'snapshot': other.to_json()}) + '\n')
            with self.assertRaises(ValueError):
                SnapshotStore(path)
            lines = original.splitlines(keepends=True)
            path.write_text(lines[1] + lines[0] + lines[2])
            with self.assertRaises(ValueError):
                SnapshotStore(path)


if __name__ == '__main__':
    unittest.main()
