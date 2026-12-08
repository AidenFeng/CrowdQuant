"""Settlement sensitivity to interval-censored cutoffs (issue #14). Synthetic fixtures only."""
import hashlib
import json
import unittest
from crowdquant.adapters import SyntheticAdapter
from crowdquant.costs import CostScenario
from crowdquant.cutoffs import CutoffEvidence, CutoffRegistry
from crowdquant.evidence import parse_ts
from crowdquant.replay import (SCENARIOS, ConsumerWaitPolicy, ExecutionScenario, InventoryRoundTripPolicy, replay,
                               settlement_point, settlement_sensitivity)
from crowdquant.synthetic import synthetic_world
from test_replay_adversarial import COST, PERFECT, T, BuyOnce, cutoff, snap


def interval(eid, event, lo, hi, tier=None, supersedes=None):
    """Ex-post interval evidence: market seen open at lo and closed at hi (observed at hi)."""
    return CutoffEvidence(eid, event, 'platform_trading_close', T.format(hi), 'fixture', 'synthetic', 'medium',
                          last_open_at=T.format(lo), first_closed_at=T.format(hi), tier_id=tier,
                          supersedes=supersedes)


def censored_world():
    """Announced 20:00 (known 08:00); afterwards only bracketed in [18:00, 20:00]."""
    snaps = [snap('E1', 'GA', f'{h:02d}:{m}') for h in range(12, 20) for m in ('00', '30')]
    cuts = CutoffRegistry([cutoff('a', 'E1', '20:00'), interval('i', 'E1', '18:00', '20:00', supersedes='a')])
    return snaps, cuts


class SettlementModeTests(unittest.TestCase):
    def test_bounds_give_different_outcomes(self):
        snaps, cuts = censored_world()
        eff = cuts.ex_post_cutoff('E1', tier_id='GA')
        self.assertTrue(eff.censored)
        runs = {b: replay(snaps, BuyOnce(sell_at='19:00'), cuts, COST, PERFECT, budget=1000, settlement_bound=b)
                for b in ('earliest', 'latest')}
        # Earliest bound: the market is deemed closed at 18:00, so the 19:00 sale cannot happen.
        self.assertEqual([lot['outcome'] for lot in runs['earliest'].lots], ['expired'])
        self.assertAlmostEqual(runs['earliest'].metrics['net_pnl'], -55.0)
        # Latest bound: the sale at 19:00 is inside the open market (bid 50 - fee 5 - cost 55).
        self.assertEqual([lot['outcome'] for lot in runs['latest'].lots], ['sold'])
        self.assertAlmostEqual(runs['latest'].metrics['net_pnl'], -10.0)
        for r in runs.values():
            self.assertAlmostEqual(r.metrics['cash_identity_error'], 0.0)

    # -- independent validation of PR #40: decision information versus endogenous action paths
    def traced(self, bound, closure):
        snaps, cuts = censored_world()
        return replay(snaps, BuyOnce(sell_at='19:00'), cuts, COST, PERFECT, budget=1000, settlement_bound=bound,
                      closure_observation=closure, trace=True)

    def test_observed_closure_changes_the_decision_path(self):
        # With an observed closure the same rule and point-in-time information produce different action paths:
        # under the earliest bound the tier is closed at 18:00 and the policy is never asked again.
        early, late = self.traced('earliest', 'observed'), self.traced('latest', 'observed')
        before = lambda r: [d for d in r.decisions if d['time'] < T.format('18:00')]
        self.assertEqual(before(early), before(late))                 # identical up to the closure
        self.assertEqual([d['time'] for d in early.decisions if d['time'] >= T.format('18:00')], [])
        sells = [d for d in late.decisions if d['order'] and d['order']['side'] == 'sell']
        self.assertEqual([d['time'] for d in sells], [T.format('19:00')])
        self.assertEqual([o['side'] for o in early.orders], ['buy'])  # no sell order exists in the earliest run
        self.assertEqual([(o['side'], o['status']) for o in late.orders],
                         [('buy', 'simulated_fill'), ('sell', 'simulated_fill')])

    def test_latent_closure_keeps_decisions_and_records_rejection(self):
        # With a latent closure the decision traces are identical up to and including the first order whose
        # market outcome differs: the 19:00 sale is attempted in both runs and rejected only after the latent
        # closure. After that the paths diverge endogenously (the rejected run still holds the ticket).
        early, late = self.traced('earliest', 'latent'), self.traced('latest', 'latent')
        upto = lambda r: [d for d in r.decisions if d['time'] <= T.format('19:00')]
        self.assertEqual(upto(early), upto(late))
        after = lambda r: [d['holding'] for d in r.decisions if d['time'] > T.format('19:00')]
        self.assertEqual((after(early), after(late)), ([1], [0]))
        self.assertIn({'side': 'sell', 'limit': 50.0},
                      [d['order'] for d in early.decisions if d['time'] == T.format('19:00')])
        status = lambda r: [(o['side'], o['status']) for o in r.orders]
        self.assertEqual(status(early), [('buy', 'simulated_fill'), ('sell', 'missed_cutoff')])
        self.assertEqual(status(late), [('buy', 'simulated_fill'), ('sell', 'simulated_fill')])
        self.assertEqual([(lot['outcome'], lot['closed_at']) for lot in early.lots],
                         [('expired', T.format('18:00'))])
        self.assertAlmostEqual(early.metrics['net_pnl'], -55.0)
        self.assertAlmostEqual(late.metrics['net_pnl'], -10.0)
        for r in (early, late):
            self.assertAlmostEqual(r.metrics['cash_identity_error'], 0.0)

    def test_trace_is_opt_in_and_closure_mode_validated(self):
        snaps, cuts = censored_world()
        self.assertNotIn('decisions', replay(snaps, BuyOnce(), cuts, COST, PERFECT).to_json())
        with self.assertRaises(ValueError):
            replay(snaps, BuyOnce(), cuts, COST, PERFECT, closure_observation='psychic')

    def test_sensitivity_reports_extrema_not_bounds(self):
        snaps, cuts = censored_world()
        rep = settlement_sensitivity(snaps, lambda: BuyOnce(sell_at='19:00'), cuts, COST, [PERFECT], budget=1000,
                                     closure_observation='latent')
        self.assertEqual(rep['closure_observation'], 'latent')
        self.assertIn('not identified worst-case bounds', rep['disclaimer'])

    def test_sensitivity_report_ranges(self):
        snaps, cuts = censored_world()
        rep = settlement_sensitivity(snaps, lambda: BuyOnce(sell_at='19:00'), cuts, COST, [PERFECT],
                                     sampled_seeds=range(5), budget=1000)
        self.assertEqual(rep['objective'], 'inventory')
        self.assertEqual(rep['cutoff_intervals'], {'tiers': 1, 'exact': 0, 'censored': 1, 'conflicting': 0,
                                                   'unknown': 0, 'max_width_hours': 2.0, 'mean_width_hours': 2.0})
        row = rep['scenarios'][0]
        self.assertTrue(row['bounds_differ'])
        self.assertEqual(len(row['runs']), 7)
        self.assertEqual(row['ranges']['net_pnl'], {'min': -55.0, 'max': -10.0, 'spread': 45.0, 'missing_runs': 0})
        self.assertEqual(row['ranges']['settled_lots']['spread'], 0)
        for run in row['runs'][2:]:                     # sampled cutoffs lie between the bounds
            self.assertIn(run['net_pnl'], (-55.0, -10.0))
        with self.assertRaises(ValueError):
            settlement_sensitivity(snaps, BuyOnce, cuts, COST, [PERFECT], settlement_bound='latest')

    def test_degenerate_bounds_coincide(self):
        snaps = [snap('E1', 'GA', f'{h:02d}:00') for h in range(12, 20)]
        # Exact evidence inside an interval: the intersection is a point, not censored.
        cuts = CutoffRegistry([cutoff('a', 'E1', '18:30'), interval('i', 'E1', '18:00', '20:00')])
        eff = cuts.ex_post_cutoff('E1', tier_id='GA')
        self.assertEqual(eff.earliest, eff.latest)
        for seed in range(10):
            self.assertEqual(settlement_point(eff, 'sampled', seed), eff.earliest)
        rep = settlement_sensitivity(snaps, lambda: BuyOnce(sell_at='15:00'), cuts, COST,
                                     [PERFECT, ExecutionScenario('lag', 1.0, 30.0)], sampled_seeds=(0, 1), budget=1000)
        for row in rep['scenarios']:
            self.assertFalse(row['bounds_differ'])
            self.assertTrue(all(v['spread'] == 0 for v in row['ranges'].values()))
        self.assertEqual(rep['cutoff_intervals']['exact'], 1)

    def test_sampled_mode_is_deterministic(self):
        snaps, cuts = censored_world()
        eff = cuts.ex_post_cutoff('E1', tier_id='GA')
        points = [settlement_point(eff, 'sampled', s) for s in range(50)]
        self.assertEqual(points, [settlement_point(eff, 'sampled', s) for s in range(50)])
        self.assertTrue(all(eff.earliest <= p <= eff.latest for p in points))
        self.assertGreater(len(set(points)), 40)
        a = replay(snaps, BuyOnce(sell_at='19:00'), cuts, COST, SCENARIOS['central'], budget=1000,
                   settlement_bound='sampled', settlement_seed=4)
        b = replay(snaps, BuyOnce(sell_at='19:00'), cuts, COST, SCENARIOS['central'], budget=1000,
                   settlement_bound='sampled', settlement_seed=4)
        self.assertEqual(json.dumps(a.to_json(), sort_keys=True), json.dumps(b.to_json(), sort_keys=True))
        self.assertEqual(a.metrics['settlement_seed'], 4)
        # Unsold inventory expires at the sampled point, whatever the fill seed.
        for fill_seed in (1, 99):
            c = replay(snaps, BuyOnce(), cuts, COST, PERFECT, budget=1000, seed=fill_seed,
                       settlement_bound='sampled', settlement_seed=4)
            self.assertEqual(c.lots[0]['closed_at'], settlement_point(eff, 'sampled', 4).isoformat())

    def test_sampled_draw_shared_by_tiers_of_one_event(self):
        cuts = CutoffRegistry([interval('g', 'E1', '18:00', '20:00', 'GA'), interval('v', 'E1', '17:00', '21:00', 'VIP')])
        ga, vip = (cuts.ex_post_cutoff('E1', tier_id=t) for t in ('GA', 'VIP'))
        for seed in range(5):
            u_ga = (settlement_point(ga, 'sampled', seed) - ga.earliest) / (ga.latest - ga.earliest)
            u_vip = (settlement_point(vip, 'sampled', seed) - vip.earliest) / (vip.latest - vip.earliest)
            self.assertAlmostEqual(u_ga, u_vip, places=6)

    def test_conflicting_and_unknown_cutoffs_reported(self):
        snaps = [snap('E1', 'GA', '12:00'), snap('E2', 'GA', '12:00')]
        cuts = CutoffRegistry([cutoff('a', 'E1', '18:00'), cutoff('b', 'E1', '19:00', known='09:00')])
        rep = settlement_sensitivity(snaps, BuyOnce, cuts, COST, [PERFECT], budget=1000)
        self.assertEqual(rep['cutoff_intervals']['conflicting'], 1)
        self.assertEqual(rep['cutoff_intervals']['unknown'], 1)
        row = rep['scenarios'][0]
        self.assertEqual(row['ranges']['unsettled_lots'], {'min': 1, 'max': 1, 'spread': 0, 'missing_runs': 0})
        self.assertEqual(row['ranges']['settled_lots']['max'], 1)
        closed = {r['settlement_bound']: r for r in row['runs']}
        self.assertEqual(closed['earliest']['expired'], 1)

    def test_invalid_bound(self):
        snaps, cuts = censored_world()
        with self.assertRaises(ValueError):
            replay(snaps, BuyOnce(), cuts, COST, PERFECT, settlement_bound='middle')
        with self.assertRaises(ValueError):
            settlement_point(cuts.ex_post_cutoff('E1'), 'middle')
        self.assertIsNone(settlement_point(None, 'sampled'))


class DefaultUnchangedTests(unittest.TestCase):
    # SHA-256 of this replay output computed with crowdquant/replay.py before issue #14. The default
    # settlement (earliest bound) must remain byte-identical; change only with a recorded reason.
    PINNED = '5677228f9eee7d9bc174fa6460df48fe7253723aca30598024ede6f46c5a9eef'

    def test_default_output_byte_identical(self):
        a = SyntheticAdapter(6)
        snaps = a.collect()
        reg, cuts = synthetic_world(a.quotes)
        face = {k: t.face_value for k, t in reg.tiers.items()}
        cost = CostScenario('test $5/$5', 5.0, 5.0)
        inv = lambda **kw: replay(snaps, InventoryRoundTripPolicy(face, max_entry_to_face=2.0), cuts, cost,
                                  SCENARIOS['central'], registry=reg, budget=300, seed=3, **kw).to_json()
        out = [inv(), replay(snaps, ConsumerWaitPolicy(100.0), cuts, cost, SCENARIOS['central'], registry=reg,
                             budget=10000, wtp=100.0).to_json()]
        self.assertEqual(hashlib.sha256(json.dumps(out, sort_keys=True).encode()).hexdigest(), self.PINNED)
        self.assertNotIn('settlement_seed', out[0]['metrics'])
        self.assertEqual(inv(), inv(settlement_bound='earliest'))
        # Exact synthetic cutoffs: every mode agrees.
        self.assertEqual(inv(settlement_bound='latest')['metrics']['net_pnl'], out[0]['metrics']['net_pnl'])
        self.assertEqual(inv(settlement_bound='sampled', settlement_seed=5)['lots'], out[0]['lots'])


if __name__ == '__main__':
    unittest.main()
