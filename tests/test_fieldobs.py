from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import io
import json
import unittest
from contextlib import redirect_stdout
from crowdquant.adapters import ManualObservationAdapter
from crowdquant.fieldobs import FieldJournal, FieldObservation, main

QUOTE = FieldObservation('FO-20261212-001', '2026-12-12T23:40:00-05:00', '2026-12-12T23:30:00-05:00',
                         'exact', 'prospective', 'manual_observation', 'quote', 'medium',
                         'Fictional DJ at Example Venue', event_id='E1', tier_id='GA', book_state='two_sided',
                         best_bid=30.0, best_ask=42.0, ask_qty=3, price_basis='all_in_buyer')
CUTOFF = FieldObservation('FO-20261213-001', '2026-12-13T00:50:00-05:00', '2026-12-13T00:45:00-05:00',
                          'approximate', 'prospective', 'manual_observation', 'cutoff', 'low',
                          'Fictional DJ at Example Venue', event_id='E1', cutoff_kind='platform_trading_close',
                          last_open_at='2026-12-13T00:20:00-05:00', first_closed_at='2026-12-13T00:45:00-05:00')


class FieldObservationTests(unittest.TestCase):
    def test_journal_roundtrip_and_adapter(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'journal.jsonl'
            j = FieldJournal(path)
            j.add(QUOTE)
            j.add(CUTOFF)
            j.add(replace(QUOTE, obs_id='FO-20261212-002', time_precision='recollection', mode='retrospective'))
            s = j.summary()
            self.assertEqual((s['observations'], s['usable_snapshots'], s['cutoff_evidence']), (3, 1, 1))
            snaps = ManualObservationAdapter(path).collect()
            self.assertEqual(len(snaps), 1)
            self.assertEqual((snaps[0].evidence_class, snaps[0].bids[0].quantity), ('manual_observation', None))
            cut = CUTOFF.to_cutoff_evidence()
            self.assertTrue(cut.censored)
            with self.assertRaises(ValueError):
                j.add(QUOTE)    # append-only: no overwrite
            with self.assertRaises(ValueError):
                j.add(replace(QUOTE, obs_id='FO-20261212-009', corrects='FO-0000'))
            j.add(replace(QUOTE, obs_id='FO-20261212-003', corrects='FO-20261212-001', best_ask=41.0))
            text = path.read_text().replace('42.0', '24.0')
            path.write_text(text)
            with self.assertRaises(ValueError):
                j.read()

    def test_personal_identifiers_rejected(self):
        for text in ('contact me at someone@example.com', 'order 4111 1111 1111 1111', 'call +1 (212) 555-0100',
                     'call 212-555-0100', 'order number 123456789012'):
            with self.assertRaises(ValueError):
                replace(QUOTE, notes=text).validate()
        for ok in ('Rain started near 11 pm; two other techno nights nearby.',
                   'Seen 2026-12-12 23:30 and 2026-12-13 00:45; ask $42 for 3 tickets, 1200 capacity.'):
            replace(QUOTE, notes=ok).validate()

    def test_semantics(self):
        bad = [replace(QUOTE, book_state='ask_only'),                  # bid recorded but state says none
               replace(QUOTE, evidence_class='own_transaction_record'),  # only own orders can be receipts
               replace(QUOTE, observed_at='2026-12-13T00:00:00-05:00'),  # observed after recorded
               replace(CUTOFF, stated_cutoff_at='2026-12-13T00:30:00-05:00'),
               replace(QUOTE, obs_id='001'),
               replace(QUOTE, evidence_class='authorized_import')]
        for b in bad:
            with self.assertRaises(ValueError):
                b.validate()
        replace(QUOTE, observation_type='own_purchase', evidence_class='own_transaction_record',
                price_paid_all_in=44.0).validate()

    def test_cli(self):
        with TemporaryDirectory() as tmp:
            out = io.StringIO()
            with redirect_stdout(out):
                main(['--journal', str(Path(tmp) / 'j.jsonl'), 'template'])
            template = json.loads(out.getvalue())
            self.assertIn('willingness_to_pay', template)
            f = Path(tmp) / 'obs.json'
            f.write_text(json.dumps([QUOTE.to_json(), CUTOFF.to_json()]))
            with redirect_stdout(io.StringIO()):
                main(['--journal', str(Path(tmp) / 'j.jsonl'), 'add', str(f)])
            self.assertEqual(len(FieldJournal(Path(tmp) / 'j.jsonl').read()), 2)
            with self.assertRaises(ValueError):
                FieldObservation.from_json({**QUOTE.to_json(), 'buyer_name': 'x'})


if __name__ == '__main__':
    unittest.main()
