"""Smoke tests for the local dashboard and weekly report (PR-19 validation D-3)."""
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import sys
import unittest


def run(*args):
    return subprocess.run([sys.executable, '-m', *args], check=True, capture_output=True, text=True)


class ReportSmokeTests(unittest.TestCase):
    def test_dashboard_and_weekly_report_render(self):
        with TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            csv, raw, html = tmp / 'synthetic.csv', tmp / 'run.json', tmp / 'dashboard.html'
            run('crowdquant', 'demo', '--output', str(csv), '--events', '9')
            run('crowdquant', 'research', '--input', str(csv), '--output', str(raw))
            run('crowdquant.report', '--input', str(raw), '--output', str(html))
            text = html.read_text(encoding='utf-8')
            self.assertIn('<html', text.lower())
            self.assertIn('synthetic', text.lower())
            run('crowdquant.weekly', '--input', str(csv), '--output-root', str(tmp / 'weekly'))
            reports = list((tmp / 'weekly').glob('*/*.md'))
            self.assertEqual(len(reports), 1)
            self.assertIn('not a new independent holdout', reports[0].read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
