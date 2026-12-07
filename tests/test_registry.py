from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from crowdquant.evidence import parse_ts, record_hash
from crowdquant.registry import DJ, Event, Registry, TicketTier, Venue


def small_registry():
    reg = Registry()
    reg.add_venue(Venue('V1', 'Fictional Warehouse', 'New York', 'America/New_York', 1200))
    reg.add_dj(DJ('D1', 'Fictional DJ One', genres=('techno',)))
    reg.add_dj(DJ('D2', 'Fictional DJ Two'))
    reg.add_event(Event('E1', 'Fictional Night', 'V1', ('D1', 'D2'), '2026-03-01T22:00:00-05:00',
                        'synthetic', 'unit test'))
    reg.add_tier(TicketTier('E1', 'GA', 'General admission', 60.0, 'held_qr'))
    return reg


class RegistryTests(unittest.TestCase):
    def test_roundtrip(self):
        reg = small_registry()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'registry.json'
            reg.save(path)
            again = Registry.load(path)
        self.assertEqual(again.to_json(), reg.to_json())
        self.assertEqual(again.venue_of('E1').timezone, 'America/New_York')
        self.assertEqual([e.event_id for e in again.events_for_dj('D2')], ['E1'])

    def test_referential_integrity(self):
        reg = small_registry()
        with self.assertRaises(ValueError):
            reg.add_event(Event('E2', 'x', 'NOPE', ('D1',), '2026-03-02T22:00:00-05:00', 'synthetic', 't'))
        with self.assertRaises(ValueError):
            reg.add_event(Event('E2', 'x', 'V1', ('D9',), '2026-03-02T22:00:00-05:00', 'synthetic', 't'))
        with self.assertRaises(ValueError):
            reg.add_tier(TicketTier('E9', 'GA', 'x'))

    def test_conflicting_duplicate(self):
        reg = small_registry()
        reg.add_dj(DJ('D1', 'Fictional DJ One', genres=('techno',)))  # identical: idempotent
        with self.assertRaises(ValueError):
            reg.add_dj(DJ('D1', 'Different name'))

    def test_validation(self):
        with self.assertRaises(ValueError):
            Venue('V', 'n', 'c', 'Not/AZone').validate()
        base = Event('E', 'n', 'V', (), '2026-03-01T22:00:00-05:00', 'synthetic', 's')
        for bad in (replace(base, doors_at='2026-03-01T22:00:00'),  # naive timestamp
                    replace(base, evidence_class='rumor'),
                    replace(base, status='sold'),
                    replace(base, starts_at='2026-03-01T21:00:00-05:00')):
            with self.assertRaises(ValueError):
                bad.validate()
        with self.assertRaises(ValueError):
            TicketTier('E', 'GA', 'x', face_value=-1).validate()
        with self.assertRaises(ValueError):
            TicketTier('E', 'GA', 'x', delivery_method='carrier pigeon').validate()

    def test_evidence_helpers(self):
        self.assertEqual(record_hash({'b': 1, 'a': 2}), record_hash({'a': 2, 'b': 1}))
        with self.assertRaises(ValueError):
            parse_ts('2026-01-01T00:00:00')


if __name__ == '__main__':
    unittest.main()
