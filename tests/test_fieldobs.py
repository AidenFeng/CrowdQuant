from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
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


def rehashed_edit(line):
    """Edit a journal line and recompute every hash on it, as an informed tamperer would."""
    from crowdquant.chain import CHAIN_FIELDS, _digest
    from crowdquant.evidence import record_hash
    d = json.loads(line)
    body = {k: v for k, v in d.items() if k not in CHAIN_FIELDS}
    body['observation']['best_ask'] = 99.0
    body['sha256'] = record_hash(body['observation'])
    return json.dumps({**body, '_prev_sha256': d['_prev_sha256'], '_sha256': _digest(body)}, sort_keys=True) + '\n'


class AdversarialPrivacyTests(unittest.TestCase):
    """PR-19 validation C-12, C-13, C-14 and S-1."""

    def test_identifier_formats_rejected(self):
        notes = ['Seller Jane, meet at 12 Elm Street', 'paid via venmo @jdoe-22', 'handle @jane.doe_tix',
                 'call (212)555-0100', 'text 555-0100', '212 5550100', '+44 20 7946 0958', 'order #CV-8F3K2Q9Z',
                 'order number 84512230', 'card 4111.1111.1111.1111', 'card ending in 4242', 'exp 09/28',
                 'jane dot doe at gmail dot com', 'jane@gmail', 'from 192.168.1.20', 'conf: AB12CD34']
        for text in notes:
            with self.subTest(text=text), self.assertRaises(ValueError):
                replace(QUOTE, notes=text).validate()

    def test_every_text_field_is_scanned(self):
        for bad in (replace(QUOTE, djs=('DJ Example', 'call 212-555-0100')), replace(QUOTE, event_id='jane@x.com'),
                    replace(QUOTE, tier_id='GA 212 555 0100'), replace(QUOTE, source_note='ref ABC12345')):
            with self.assertRaises(ValueError):
                bad.validate()

    def test_ordinary_notes_accepted(self):
        for text in ('Ask moved from $120 to $95 between 21:30 and 22:15', 'Fee shown $14.50 on $1,250.00',
                     'Seasons 2023 to 2026', 'Doors 2026-12-12T22:00, two tiers visible',
                     'Rain expected; lineup B2B set at 01:30'):
            with self.subTest(text=text):
                replace(QUOTE, notes=text).validate()

    def test_journal_tampering_detected(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'j.jsonl'
            journal = FieldJournal(path)
            for i in (1, 2, 3):
                journal.add(replace(QUOTE, obs_id=f'FO-{i}'))
            lines = path.read_text().splitlines(keepends=True)
            head = journal.head()
            for name, content in {'delete': [lines[0], lines[2]], 'reorder': [lines[2], lines[1], lines[0]],
                                  'edit+rehash': [rehashed_edit(lines[0])] + lines[1:]}.items():
                path.write_text(''.join(content))
                with self.subTest(name), self.assertRaises(ValueError):
                    FieldJournal(path).read()
            path.write_text(''.join(lines[:2]))
            self.assertNotEqual(FieldJournal(path).head(), head)          # truncation visible against the head

    def test_cli_refuses_journal_in_tracked_repository_paths(self):
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            main(['--journal', 'research/field_journal/private.jsonl', 'summary'])


if __name__ == '__main__':
    unittest.main()
