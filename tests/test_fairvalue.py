"""EXP-0004 model checks: analytical limits, terminal condition, leakage and determinism."""
import unittest
from dataclasses import replace
from math import exp, log
from crowdquant.fairvalue import (REGIMES, EventSeries, FairValueError, ProcessParams, covered, deterministic_value,
                                  fit, forecast_baseline, forecast_model, gauss_hermite, information_set,
                                  mean_pinball, panel_from_snapshots, pinball, pit_histogram, realized_sale,
                                  simulate_panel, simulate_policy_value, solve_plugin, solve_value, tau_of,
                                  to_snapshots, total_variation_from_uniform)

P = ProcessParams()
ZERO_VOL = replace(P, sigma_inf=0.0, sigma_near=0.0)


class QuadratureTest(unittest.TestCase):
    def test_moments_of_standard_normal(self):
        z, w = gauss_hermite(9)
        self.assertAlmostEqual(sum(w), 1.0, places=12)
        self.assertAlmostEqual(sum(wi * zi for zi, wi in zip(z, w)), 0.0, places=12)
        self.assertAlmostEqual(sum(wi * zi ** 2 for zi, wi in zip(z, w)), 1.0, places=12)
        self.assertAlmostEqual(sum(wi * zi ** 4 for zi, wi in zip(z, w)), 3.0, places=10)


class FairValueTest(unittest.TestCase):
    def test_zero_volatility_is_deterministic_value(self):
        for regime in REGIMES:
            g = solve_value(80.0, ZERO_VOL, regime, fee=5.0)
            x, prices = log(80.0), []
            target = log(80.0) + P.level(regime)
            for k in range(g.n_steps):
                prices.append(exp(x))
                x += P.kappa * (target - x) * g.dt
            want = deterministic_value(prices, g.half_spreads, 5.0, 0.0)
            for k in (0, 10, 30, 47):
                self.assertAlmostEqual(g.value(k, prices[k]), want[k], delta=0.02 * want[k] + 0.05, msg=(regime, k))

    def test_value_at_cutoff_equals_recovery(self):
        for recovery in (0.0, 12.5):
            g = solve_value(70.0, P, 'balanced', recovery=recovery)
            self.assertTrue(all(v == recovery for v in g.values[g.n_steps]))
            for price in (5.0, 70.0, 200.0):
                self.assertEqual(g.value(g.n_steps, price), recovery)
                # one step before the cutoff the continuation is exactly the recovery
                self.assertAlmostEqual(g.continuation_value(g.n_steps - 1, price), recovery, places=9)

    def test_value_at_least_immediate_net_sale_and_recovery(self):
        for regime in REGIMES:
            g = solve_value(60.0, P, regime, recovery=3.0)
            for k in range(0, g.n_steps, 5):
                for price in (2.0, 20.0, 60.0, 150.0):
                    v = g.value(k, price)
                    self.assertGreaterEqual(v + 1e-9, g.sell_value(k, price))
                    self.assertGreaterEqual(v + 1e-9, 3.0)

    def test_value_non_decreasing_in_price(self):
        for regime in (*REGIMES, None):
            g = solve_value(90.0, P, regime)
            for k in (0, 20, 40, 47):
                row = g.values[k]
                self.assertTrue(all(b >= a - 1e-9 for a, b in zip(row, row[1:])), (regime, k))

    def test_sale_optimal_at_last_step_and_liquidation(self):
        g = solve_value(80.0, P, 'liquidation')
        self.assertTrue(g.sell_now(0, 80.0))
        for regime in REGIMES:
            self.assertTrue(solve_value(80.0, P, regime).sell_now(47, 80.0))
        self.assertFalse(solve_value(80.0, P, 'squeeze').sell_now(0, 80.0))

    def test_monte_carlo_matches_backward_induction(self):
        g = solve_value(80.0, P, 'balanced')
        m, se = simulate_policy_value(g, 80.0, P, 'balanced', n_paths=1500, seed=3)
        self.assertLess(abs(m - g.value(0, 80.0)), max(4 * se, 0.01 * m))

    def test_invalid_inputs(self):
        with self.assertRaises(FairValueError):
            solve_value(0.0, P)
        with self.assertRaises(FairValueError):
            gauss_hermite(0)

    def test_determinism(self):
        a, b = solve_value(75.0, P, 'squeeze'), solve_value(75.0, P, 'squeeze')
        self.assertEqual(a.values, b.values)
        self.assertEqual(simulate_panel(9, seed=5), simulate_panel(9, seed=5))
        self.assertNotEqual(simulate_panel(9, seed=5), simulate_panel(9, seed=6))


class PanelTest(unittest.TestCase):
    def test_balanced_regimes_and_snapshot_roundtrip(self):
        panel = simulate_panel(12, seed=1)
        self.assertEqual(sorted(e.regime for e in panel).count('squeeze'), 4)
        snaps = to_snapshots(panel)
        self.assertEqual(len(snaps), 12 * 48)
        back = panel_from_snapshots(snaps, {e.event_id: e.cutoff for e in panel},
                                    {e.event_id: e.face for e in panel})
        for a, b in zip(panel, back):
            self.assertEqual((a.bids, a.asks, a.cutoff), (b.bids, b.asks, b.cutoff))
            self.assertEqual(b.regime, '')            # ground truth is not carried in observable data
        self.assertTrue(all(s.time < e.cutoff for e in panel for s in snaps if s.event_id == e.event_id))


def _perturb(e, from_k):
    """Same event with every quote from snapshot ``from_k`` on doubled."""
    return replace(e, bids=e.bids[:from_k] + tuple(2 * b for b in e.bids[from_k:]),
                   asks=e.asks[:from_k] + tuple(2 * a for a in e.asks[from_k:]))


class LeakageTest(unittest.TestCase):
    def setUp(self):
        self.panel = simulate_panel(10, seed=11)
        self.target = self.panel[6].event_id

    def _forecasts(self, panel, k):
        info = information_set(panel, self.target, k)
        fitted = fit(info, horizons=(2, 8))
        g = solve_plugin(self.panel[6].face, fitted)
        return ([forecast_model(info, fitted, h).quantiles for h in (2, 8)],
                [forecast_baseline(info, fitted, h).quantiles for h in (2, 8)], g.values[k])

    def test_future_own_quotes_do_not_change_forecasts(self):
        k = 20
        base = self._forecasts(self.panel, k)
        altered = [(_perturb(e, k + 1) if e.event_id == self.target else e) for e in self.panel]
        self.assertEqual(base, self._forecasts(altered, k))

    def test_future_events_do_not_change_forecasts(self):
        k = 20
        base = self._forecasts(self.panel, k)
        altered = self.panel[:7] + [_perturb(e, 0) for e in self.panel[7:]]
        self.assertEqual(base, self._forecasts(altered, k))

    def test_past_information_does_change_forecasts(self):
        k = 20
        base = self._forecasts(self.panel, k)
        # a level jump inside a completed event (a uniform rescaling would leave log returns unchanged)
        self.assertTrue(base != self._forecasts([_perturb(e, 24) if e is self.panel[2] else e
                                                 for e in self.panel], k))
        self.assertTrue(base != self._forecasts([_perturb(e, 10) if e.event_id == self.target else e
                                                 for e in self.panel], k))

    def test_information_set_contents(self):
        info = information_set(self.panel, self.target, 5)
        self.assertEqual(len(info.own_mids), 6)
        self.assertEqual(len(info.completed), 6)       # events 0..5 have closed before event 6 trades

    def test_horizon_past_cutoff_refused(self):
        info = information_set(self.panel, self.target, 45)
        with self.assertRaises(FairValueError):
            forecast_model(info, fit(info), 8)


class MetricTest(unittest.TestCase):
    def test_pinball_and_coverage(self):
        self.assertEqual(pinball(10.0, 12.0, 0.9), 0.9 * 2.0)
        self.assertAlmostEqual(pinball(10.0, 8.0, 0.9), 0.1 * 2.0)
        panel = simulate_panel(6, seed=2)
        info = information_set(panel, panel[4].event_id, 10)
        fitted = fit(info, horizons=(4,))
        f = forecast_model(info, fitted, 4)
        med = f.quantiles[0.5]
        self.assertTrue(covered(f, med, 50))
        self.assertAlmostEqual(f.cdf(med), 0.5, places=9)
        self.assertGreater(mean_pinball(f, med * 1.5), mean_pinball(f, med))
        b = forecast_baseline(info, fitted, 4)
        self.assertTrue(0 <= b.cdf(med) <= 1)

    def test_pit_uniformity(self):
        uniform = [(i + 0.5) / 1000 for i in range(1000)]
        self.assertAlmostEqual(total_variation_from_uniform(pit_histogram(uniform)), 0.0, places=12)
        self.assertAlmostEqual(total_variation_from_uniform(pit_histogram([0.05] * 10)), 0.9, places=12)

    def test_realized_sale(self):
        self.assertEqual(realized_sale((10.0, 20.0, 30.0), 5.0, 0.0, lambda k: k == 1), (15.0, 1))
        self.assertEqual(realized_sale((10.0,), 5.0, 1.5, lambda k: False), (1.5, None))

    def test_tau(self):
        self.assertEqual(tau_of(0), 12.0)
        self.assertEqual(tau_of(47), 0.25)
        self.assertEqual(tau_of(48), 0.0)


if __name__ == '__main__':
    unittest.main()
