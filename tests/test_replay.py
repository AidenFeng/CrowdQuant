from dataclasses import replace
import unittest
from crowdquant.adapters import SyntheticAdapter
from crowdquant.costs import CostModel, CostScenario
from crowdquant.replay import (SCENARIOS, ConsumerWaitPolicy, ExecutionScenario, InventoryRoundTripPolicy, Policy,
                               Order, correlated_inventory_risk, replay)
from crowdquant.synthetic import synthetic_world

COST = CostScenario('test $5/$5', 5.0, 5.0)


class Always(Policy):
    """Buy at any ask, never sell: isolates expiry accounting."""
    def decide(self, v):
        if not v.holding and v.snapshot.best_ask is not None:
            return Order('buy', v.snapshot.best_ask)
        return None


class ReplayTests(unittest.TestCase):
    def setUp(self):
        a = SyntheticAdapter(6)
        self.snaps = a.collect()
        self.registry, self.cutoffs = synthetic_world(a.quotes)
        self.face = {k: t.face_value for k, t in self.registry.tiers.items()}

    def run_policy(self, policy, scenario=SCENARIOS['optimistic'], cost=COST, **kw):
        return replay(self.snaps, policy, self.cutoffs, cost, scenario, registry=self.registry, **kw)

    def test_expiry_full_loss(self):
        perfect = ExecutionScenario('perfect', 1.0, 0.0)
        r = self.run_policy(Always(), perfect, budget=10_000)
        self.assertEqual(r.metrics['positions'], 6)
        self.assertEqual(r.metrics['expired'], 6)
        self.assertAlmostEqual(r.metrics['net_pnl'], -sum(lot['cost'] for lot in r.lots))
        half = self.run_policy(Always(), replace(perfect, recovery_rate=0.5), budget=10_000)
        self.assertAlmostEqual(half.metrics['net_pnl'], -0.5 * sum(lot['cost'] for lot in half.lots))

    def test_costs_charged_and_unknown_fee_blocks(self):
        r = self.run_policy(Always(), ExecutionScenario('perfect', 1.0, 0.0), budget=10_000)
        self.assertAlmostEqual(r.metrics['fees_paid'], 5.0 * 6)
        blind = self.run_policy(Always(), cost=CostModel([]))
        self.assertEqual(blind.metrics['positions'], 0)
        self.assertIn('fee_unknown', blind.metrics['order_status'])

    def test_budget_and_inventory_limits(self):
        r = self.run_policy(Always(), ExecutionScenario('perfect', 1.0, 0.0), budget=100)
        self.assertLessEqual(r.metrics['peak_capital_at_risk'], 100)
        self.assertIn('insufficient_cash', r.metrics['order_status'])
        self.assertEqual(r.metrics['pre_trade_rejections'], r.metrics['order_status']['insufficient_cash'])
        self.assertEqual(r.metrics['simulated_fill_rate'], 1.0)   # rejections excluded from the denominator

    def test_execution_uncertainty_is_reproducible_and_monotone(self):
        pol = lambda: InventoryRoundTripPolicy(self.face, max_entry_to_face=2.0)
        a = self.run_policy(pol(), SCENARIOS['central'], seed=3)
        b = self.run_policy(pol(), SCENARIOS['central'], seed=3)
        self.assertEqual(a.to_json(), b.to_json())
        none = self.run_policy(pol(), ExecutionScenario('never', 0.0, 0.0))
        self.assertEqual(none.metrics['positions'], 0)

    def test_latency_uses_later_snapshot(self):
        r = self.run_policy(Always(), ExecutionScenario('slow', 1.0, 30.0), budget=10_000)
        fills = [o for o in r.orders if o['status'] == 'simulated_fill']
        self.assertTrue(fills)
        for o in fills:
            self.assertGreater(o['evaluated_at'], o['decided_at'])

    def test_no_orders_after_buffered_cutoff(self):
        r = self.run_policy(Always(), ExecutionScenario('perfect', 1.0, 0.0), budget=10_000)
        for o in r.orders:
            eff = self.cutoffs.ex_post_cutoff(o['event_id'], tier_id=o['tier_id'])
            self.assertLess(o['decided_at'], (eff.earliest).isoformat())

    def test_proceeds_locked_until_payout(self):
        pol = InventoryRoundTripPolicy(self.face, max_entry_to_face=2.0, target_margin=-1.0)
        r = self.run_policy(pol, ExecutionScenario('perfect', 1.0, 0.0), budget=100)
        self.assertGreater(r.metrics['sold'], 0)
        self.assertGreater(r.metrics['peak_locked_proceeds'], 0)

    def test_consumer_objective(self):
        r = self.run_policy(ConsumerWaitPolicy(willingness_to_pay=500), ExecutionScenario('perfect', 1.0, 0.0),
                            budget=10_000, wtp=500, consumer_missed_event_loss=50)
        self.assertEqual(r.metrics['acquisition_rate'], 1.0)
        self.assertTrue(all(lot['outcome'] == 'attended' for lot in r.lots))
        zero = self.run_policy(ConsumerWaitPolicy(1), wtp=1, consumer_missed_event_loss=50)
        self.assertEqual(zero.metrics['total_consumer_utility'], -300)

    def test_single_evidence_class(self):
        mixed = self.snaps[:5] + [replace(self.snaps[5], evidence_class='manual_observation')]
        with self.assertRaises(ValueError):
            replay(mixed, Always(), self.cutoffs, COST, SCENARIOS['central'])


class CorrelatedRiskTests(unittest.TestCase):
    def positions(self):
        return [{'cost': 65.0, 'exit_proceeds': 85.0, 'p_exit': 0.8, 'group': f'night-{i % 4}'} for i in range(20)]

    def test_correlation_widens_tails_not_mean(self):
        ind = correlated_inventory_risk(self.positions(), n_sims=4000)
        cor = correlated_inventory_risk(self.positions(), rho_market=0.2, rho_group=0.3, n_sims=4000)
        expected = 20 * (0.8 * 85 - 65)
        self.assertAlmostEqual(ind['mean_pnl'], expected, delta=10)
        self.assertAlmostEqual(cor['mean_pnl'], expected, delta=25)
        self.assertGreater(cor['cvar_95'], ind['cvar_95'])
        self.assertGreater(cor['sd_pnl'], 1.5 * ind['sd_pnl'])

    def test_edges(self):
        sure = [{'cost': 10.0, 'exit_proceeds': 12.0, 'p_exit': 1.0, 'group': 'a'}]
        self.assertEqual(correlated_inventory_risk(sure, n_sims=10)['worst'], 2.0)
        with self.assertRaises(ValueError):
            correlated_inventory_risk(sure, rho_market=0.6, rho_group=0.5)
        with self.assertRaises(ValueError):
            correlated_inventory_risk([])


if __name__ == '__main__':
    unittest.main()
