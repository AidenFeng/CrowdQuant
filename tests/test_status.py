"""Machine-readable status files (ops/status.py)."""
import json
import unittest
from pathlib import Path
from ops import status


class StatusTests(unittest.TestCase):
    def test_roadmap_is_well_formed(self):
        road = json.loads(Path('status/roadmap.json').read_text())
        ids = [p['id'] for p in road['phases']]
        self.assertIn(road['current_phase'], ids)
        allowed = {'in_progress', 'in_review', 'blocked', 'done', 'planned'}
        for p in road['phases']:
            self.assertIn(p['status'], allowed)
            self.assertTrue(p['title'] and p['exit_gate'])
            self.assertTrue(all(isinstance(n, int) for n in p.get('issues', []) + p.get('pull_requests', [])))

    def test_generated_files_are_deterministic_and_english(self):
        a = status.experiments(), status.lifecycle()
        self.assertEqual(a, (status.experiments(), status.lifecycle()))
        for path in Path('status').glob('*.json'):
            text = path.read_text()
            json.loads(text)
            self.assertTrue(text.isascii(), path)

    def test_policies_stay_closed(self):
        project = json.loads(Path('status/project.json').read_text())
        self.assertEqual(project['policies']['live_trading'], 'disabled')
        self.assertEqual(project['policies']['automatic_model_promotion'], 'disabled')
        self.assertFalse(project['runner']['executors']['claude_code'])
        self.assertEqual(project['champions'], [])


if __name__ == '__main__':
    unittest.main()
