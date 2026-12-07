from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from crowdquant.costs import CostModel, CostScenario, FeeRecord, all_in_buy, seller_net
from crowdquant.cutoffs import CutoffEvidence, CutoffRegistry
from crowdquant.evidence import parse_ts
from crowdquant.orderbook import BookSnapshot, Level, from_quote
from crowdquant.synthetic import generate

T = '2026-03-01T{}:00-05:00'


def exact(eid, value, observed, kind='platform_trading_close', **kw):
    return CutoffEvidence(eid, 'E1', kind, observed, 'unit test', 'manual_observation', 'medium',
                          value_at=value, **kw)


class CutoffTests(unittest.TestCase):
    def test_point_in_time(self):
        reg = CutoffRegistry([exact('c1', T.format('23:30'), T.format('12:00'))])
        self.assertIsNone(reg.effective_cutoff('E1', T.format('11:59')))
        eff = reg.effective_cutoff('E1', T.format('12:00'), buffer_minutes=15)
        self.assertEqual(eff.effective, parse_ts(T.format('23:15')))
        self.assertFalse(eff.censored)
        with self.assertRaises(ValueError):
            reg.effective_cutoff('E1', None)

    def test_revision_not_visible_before_known(self):
        reg = CutoffRegistry([exact('c1', T.format('23:30'), T.format('12:00'))])
        reg.add(exact('c2', T.format('22:00'), T.format('20:00'), supersedes='c1'))
        self.assertEqual(reg.effective_cutoff('E1', T.format('19:00'), buffer_minutes=0).earliest,
                         parse_ts(T.format('23:30')))
        self.assertEqual(reg.effective_cutoff('E1', T.format('20:00'), buffer_minutes=0).earliest,
                         parse_ts(T.format('22:00')))
        self.assertEqual(reg.revisions('E1'), ['c1'])

    def test_interval_censoring_and_ex_post(self):
        rec = CutoffEvidence('c3', 'E1', 'platform_trading_close', T.format('23:45'), 'field journal',
                             'manual_observation', 'low', last_open_at=T.format('23:10'),
                             first_closed_at=T.format('23:40'))
        reg = CutoffRegistry([rec])
        self.assertIsNone(reg.effective_cutoff('E1', T.format('23:20')))   # not yet known in real time
        post = reg.ex_post_cutoff('E1')
        self.assertTrue(post.censored)
        self.assertEqual((post.earliest, post.latest), (parse_ts(T.format('23:10')), parse_ts(T.format('23:40'))))

    def test_earliest_kind_and_conflict(self):
        reg = CutoffRegistry([exact('a', T.format('23:30'), T.format('10:00')),
                              exact('b', T.format('22:00'), T.format('10:00'), kind='provider_transfer_close')])
        eff = reg.ex_post_cutoff('E1')
        self.assertEqual(eff.earliest, parse_ts(T.format('22:00')))
        self.assertEqual(eff.kinds, ('platform_trading_close', 'provider_transfer_close'))
        reg2 = CutoffRegistry([exact('a', T.format('23:30'), T.format('10:00')),
                               exact('b', T.format('23:00'), T.format('10:00'))])
        eff2 = reg2.ex_post_cutoff('E1')
        self.assertTrue(eff2.conflicting)
        self.assertEqual(eff2.earliest, parse_ts(T.format('23:00')))

    def test_validation_and_persistence(self):
        bad = [exact('x', None, T.format('10:00')),
               exact('x', T.format('23:00'), T.format('10:00'), last_open_at=T.format('22:00')),
               replace(exact('x', T.format('23:00'), T.format('10:00')), kind='midnight_rule'),
               CutoffEvidence('x', 'E1', 'platform_trading_close', T.format('23:00'), 's', 'manual_observation',
                              'low', last_open_at=T.format('22:00'), first_closed_at=T.format('23:30'))]
        for b in bad:
            with self.assertRaises(ValueError):
                b.validate()
        reg = CutoffRegistry([exact('c1', T.format('23:30'), T.format('12:00'))])
        with self.assertRaises(ValueError):
            reg.add(exact('c1', T.format('23:00'), T.format('12:00')))
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / 'cutoffs.jsonl'
            reg.save(p)
            self.assertEqual(CutoffRegistry.load(p).records, reg.records)


class OrderBookTests(unittest.TestCase):
    def snap(self, **kw):
        base = dict(event_id='E1', tier_id='GA', observed_at=T.format('20:00'), available_at=T.format('20:00'),
                    source='unit', evidence_class='synthetic', state='two_sided',
                    bids=(Level(50, 3), Level(45, 2)), asks=(Level(60, 1), Level(70, None)))
        base.update(kw)
        return BookSnapshot(**base)

    def test_metrics_and_missing_quantities(self):
        s = self.snap().validate()
        self.assertEqual((s.best_bid, s.best_ask, s.mid, s.spread), (50, 60, 55, 10))
        self.assertEqual(s.imbalance(1), 0.5)
        self.assertIsNone(s.depth('ask'))          # hidden quantity at level 2 stays unknown
        self.assertEqual(BookSnapshot.from_json(s.to_json()), s)

    def test_states_preserved(self):
        for state in ('empty', 'closed', 'unknown'):
            s = self.snap(state=state, bids=(), asks=()).validate()
            self.assertIsNone(s.mid)
            self.assertIsNone(s.imbalance())
        self.snap(state='ask_only', bids=()).validate()
        with self.assertRaises(ValueError):
            self.snap(state='empty').validate()
        with self.assertRaises(ValueError):
            self.snap(bids=(Level(45, 1), Level(50, 1))).validate()
        with self.assertRaises(ValueError):
            self.snap(available_at=T.format('19:59')).validate()

    def test_crossed_flagged_not_rejected(self):
        s = self.snap(bids=(Level(65, 1),)).validate()
        self.assertTrue(s.crossed)
        self.assertIsNone(s.mid)

    def test_from_quote(self):
        q = generate(6)[0]
        s = from_quote(q)
        self.assertEqual((s.best_bid, s.best_ask, s.price_basis), (q.bid, q.ask, 'before_fees'))


class CostTests(unittest.TestCase):
    def test_no_default_fee(self):
        model = CostModel([FeeRecord('f1', 'buyer', T.format('20:00'), 'own_transaction_record', 'receipt',
                                     fixed=2.0, event_id='E1')])
        self.assertIsNone(model.fee('buyer', 50, 'E2', 'GA', T.format('21:00')))
        self.assertIsNone(model.fee('seller', 50, 'E1', 'GA', T.format('21:00')))
        self.assertIsNone(model.fee('buyer', 50, 'E1', 'GA', T.format('19:00')))  # not yet observed
        self.assertEqual(model.fee('buyer', 50, 'E1', 'GA', T.format('21:00')), 2.0)
        self.assertIsNone(all_in_buy(50, None))

    def test_specificity(self):
        model = CostModel([
            FeeRecord('rule', 'seller', T.format('10:00'), 'platform_documentation', 'doc', percent=0.1),
            FeeRecord('tier', 'seller', T.format('11:00'), 'own_transaction_record', 'r', fixed=3, event_id='E1',
                      tier_id='GA')])
        self.assertEqual(model.fee('seller', 50, 'E1', 'GA', T.format('12:00')), 3)
        self.assertEqual(model.fee('seller', 50, 'E1', 'VIP', T.format('12:00')), 5)
        self.assertEqual(seller_net(50, 5), 45)

    def test_validation(self):
        with self.assertRaises(ValueError):   # platform-wide rule from a single receipt
            FeeRecord('x', 'buyer', T.format('10:00'), 'own_transaction_record', 'r', fixed=2).validate()
        with self.assertRaises(ValueError):
            FeeRecord('x', 'buyer', T.format('10:00'), 'platform_documentation', 'r', percent=5).validate()
        with self.assertRaises(ValueError):
            CostScenario('', 1, 1)
        self.assertEqual(CostScenario('test', 2, 3, seller_percent=0.1).fee('seller', 50), 8)


if __name__ == '__main__':
    unittest.main()
