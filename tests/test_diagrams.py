"""Documentation diagrams are generated, current and follow docs/visual_design.md."""
from pathlib import Path
import importlib.util
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
DIAGRAMS = ROOT / 'docs' / 'assets' / 'diagrams'


def load_builder():
    spec = importlib.util.spec_from_file_location('diagram_build', DIAGRAMS / 'build.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DiagramTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = load_builder()
        cls.rendered = cls.build.render_all()

    def test_committed_svgs_match_source(self):
        for name, svg in self.rendered.items():
            path = DIAGRAMS / name
            self.assertTrue(path.exists(), f'{name} missing: run docs/assets/diagrams/build.py')
            self.assertEqual(path.read_text(encoding='utf-8'), svg,
                             f'{name} is stale: run docs/assets/diagrams/build.py')

    def test_every_diagram_has_light_dark_and_adaptive_variants(self):
        for name in self.build.DIAGRAMS:
            for suffix in ('', '.light', '.dark'):
                self.assertIn(f'{name}{suffix}.svg', self.rendered)
        self.assertIn('prefers-color-scheme: dark', self.rendered['architecture.svg'])

    def test_palette_is_neutral_and_english_only(self):
        mermaid_defaults = {'#ECECFF', '#9370DB', '#CCCCFF', '#FFFFDE', '#AAAA33'}
        for name, svg in self.rendered.items():
            colors = {c.upper() for c in re.findall(r'#[0-9A-Fa-f]{6}', svg)}
            self.assertFalse(colors & mermaid_defaults, name)
            text = ' '.join(re.findall(r'>([^<]+)<', svg))
            self.assertFalse(re.search(r'[^\x00-\x7F·]', text), f'{name}: non-English glyphs')
            self.assertIn('<title', svg)
            self.assertIn('<desc', svg)

    def test_overflowing_text_fails_the_build(self):
        card = {'id': 'x', 'x': 0, 'y': 0, 'w': 200, 'h': 118, 'icon': 'flask', 'status': 'implemented',
                'title': 'A title far too long to fit inside this card', 'desc': 'short'}
        with self.assertRaises(ValueError):
            self.build.card(card)
        card.update(title='Short', desc='word ' * 80)
        with self.assertRaises(ValueError):
            self.build.card(card)


if __name__ == '__main__':
    unittest.main()
