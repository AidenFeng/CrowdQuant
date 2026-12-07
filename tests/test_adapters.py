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
            with self.assertRaises(ValueError):   # class mismatch inside file
                HistoricalImportAdapter(p, 'own_transaction_record').collect()

    def test_live_adapter_never_runs(self):
        with self.assertRaises(PermissionError_):
            AuthorizedLiveAdapter()
        with self.assertRaises(PermissionError_):   # historical grant is not a live grant
            AuthorizedLiveAdapter(PERMISSION)
        live = AuthorizedLiveAdapter(replace(PERMISSION, scope='live_read'))
        with self.assertRaises(NotImplementedError):
            live.collect()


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


if __name__ == '__main__':
    unittest.main()
