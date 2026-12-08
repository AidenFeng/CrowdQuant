"""Research chart toolkit (crowdquant/charts.py): tokens, evidence labels, validation, determinism."""
from pathlib import Path
from tempfile import TemporaryDirectory
import importlib.util
import re
import unittest

from crowdquant import charts
from crowdquant.charts import ChartError, Figure, Panel, Series

ROOT = Path(__file__).resolve().parents[1]


def fig(**kw):
    p = Panel('A / Line', 'subtitle', 'x', 'y', series=[
        Series('first', [0, 1, 2], [1.0, 2.0, None], band=([0.5, 1.5, None], [1.5, 2.5, None])),
        Series('second', [0, 1, 2], [2.0, 1.0, 0.0])], hlines=[(1.5, 'reference')])
    b = Panel('B / Bars', categories=['a', 'b'], kind='bars', series=[Series('s1', [], [1, -2]),
                                                                      Series('s2', [], [3, 4])], value_labels=True)
    h = Panel('C / Map', kind='heatmap', z=[[0, 1], [None, 2]], rows=['r1', 'r2'], cols=['c1', 'c2'], zlabel='p')
    args = dict(name='t', title='Test figure', subtitle='Sub', panels=[p, b, h], evidence='synthetic',
                source='tests', notes=['A note.'])
    args.update(kw)
    return Figure(**args)


class ChartTests(unittest.TestCase):
    def test_tokens_match_the_diagram_build(self):
        spec = importlib.util.spec_from_file_location('build', ROOT / 'docs/assets/diagrams/build.py')
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        for theme, tokens in charts.THEMES.items():
            for k, v in tokens.items():
                self.assertEqual(build.THEMES[theme][k], v, (theme, k))

    def test_render_is_deterministic_and_labelled(self):
        a, b = charts.render(fig()), charts.render(fig())
        self.assertEqual(a, b)
        self.assertIn('not market evidence', a)
        self.assertIn('prefers-color-scheme: dark', a)
        self.assertNotIn('prefers-color-scheme', charts.render(fig(), 'light'))
        self.assertFalse(re.search(r'#(?:[0-9a-fA-F]{6})', a.split('</style>')[1]), 'colors only via tokens')
        for status in ('implemented', 'proposed', 'disabled'):
            self.assertNotIn(f'var(--{status})', a)

    def test_write_three_variants(self):
        with TemporaryDirectory() as d:
            paths = charts.write(fig(), d)
            self.assertEqual([p.name for p in paths], ['t.svg', 't.light.svg', 't.dark.svg'])

    def test_validation(self):
        with self.assertRaises(ChartError):
            fig(evidence='anecdotal')
        with self.assertRaises(ChartError):
            charts.render(fig(title='x' * 200))
        with self.assertRaises(ChartError):
            charts.render(fig(columns=1, panel_height=900))
        bad = Panel('Bad', series=[Series('s', [0, 1], [1])])
        with self.assertRaises(ChartError):
            charts.render(fig(panels=[bad]))

    def test_nice_ticks(self):
        self.assertEqual(charts.nice_ticks(0, 10), [0, 2, 4, 6, 8, 10])
        t = charts.nice_ticks(-923.4, -815.9)
        self.assertLessEqual(t[0], -923.4)
        self.assertGreaterEqual(t[-1], -815.9)


if __name__ == '__main__':
    unittest.main()
