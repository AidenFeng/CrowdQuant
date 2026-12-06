from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from crowdquant.synthetic import generate
from crowdquant.market import load_csv, save_csv
from crowdquant.research import evaluate, examples
from crowdquant.backtest import consumer_replay, inventory_stress
from crowdquant.risk import PaperOrder, validate_basket


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.quotes = generate(12)

    def test_roundtrip(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'quotes.csv'
            save_csv(path,self.quotes)
            self.assertEqual(len(load_csv(path)),576)

    def test_cutoff(self):
        q = self.quotes[0]
        for bad in [replace(q, timestamp=q.cutoff), replace(q, cutoff_known_at=q.cutoff), replace(q, ask=float('nan'))]:
            with self.assertRaises(ValueError):
                bad.validate()

    def test_duplicate(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/'q.csv'
            save_csv(p,[self.quotes[0]]*2)
            with self.assertRaises(ValueError): load_csv(p)

    def test_no_future_leakage(self):
        for q,f,_ in examples(self.quotes):
            self.assertEqual(q.key,f.key)
            self.assertGreater(f.time,q.time)
            self.assertLess(f.time,q.expiry)
        report=evaluate(self.quotes)
        self.assertGreater(len(report['folds']),0)
        self.assertIn('BLOCKED',report['promotion'])

    def test_consumption(self):
        r=consumer_replay(self.quotes,budget=0)
        self.assertEqual(r['policies']['wait']['quote_availability_rate'],0)

    def test_expiry_loss(self):
        r=inventory_stress(self.quotes,exit_probability=0)
        self.assertAlmostEqual(r['scenario_total_pnl'],r['total_expiry_loss'])

    def test_basket(self):
        order=PaperOrder('a','GA',1,Decimal('80'),Decimal('5'))
        self.assertEqual(validate_basket([order],Decimal('85')),Decimal('85'))
        with self.assertRaises(ValueError): validate_basket([order],Decimal('85'),committed=Decimal('1'))
        with self.assertRaises(ValueError): validate_basket([order,order],Decimal('200'))

if __name__ == '__main__': unittest.main()
