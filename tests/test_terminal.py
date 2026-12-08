"""Offline research terminal (crowdquant/terminal.py): deterministic, self-contained, labelled."""
import json
import re
import unittest
from crowdquant import terminal


class TerminalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = terminal.build()

    def data(self):
        return json.loads(re.search(r'const D=(\{.*?\});\n', self.page, re.S).group(1))

    def test_deterministic(self):
        self.assertEqual(self.page, terminal.build())

    def test_self_contained_and_offline(self):
        self.assertIsNone(re.search(r'(?:src|href)="https?:', self.page))
        self.assertNotIn('fetch(', self.page)
        self.assertNotIn('XMLHttpRequest', self.page)
        self.assertIn('Synthetic diagnostics only', self.page)
        self.assertIn('not market evidence', self.page)

    def test_embedded_data(self):
        d = self.data()
        self.assertEqual(len(d['events']), 36)
        self.assertEqual({e['regime'] for e in d['events']}, {'declining', 'flat', 'rising'})
        for e in d['events']:
            lo, hi = e['interval']              # hours before the true cutoff: latest bound <= 0 <= earliest
            self.assertLessEqual(lo, 0)
            self.assertGreaterEqual(hi, 0)
            self.assertLessEqual(hi - lo, terminal.CENSOR_HOURS + 1e-6)
        self.assertEqual(len(d['risk']), len(terminal.RISK_RHOS) * len(terminal.RISK_EXIT))
        self.assertTrue(all(r['cvar_95'] >= -r['mean_pnl'] - 1e-6 for r in d['risk']))

    def test_committed_page_is_current(self):
        self.assertEqual(terminal.main(['--check']), 0, 'run python -m crowdquant.terminal')


if __name__ == '__main__':
    unittest.main()
