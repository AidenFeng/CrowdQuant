"""Consumer optimal stopping (crowdquant/stopping.py, EXP-0005): exactness, monotonicity, leakage, determinism."""
from dataclasses import replace
from itertools import product
from statistics import mean, pstdev
import unittest

from crowdquant.adapters import SyntheticAdapter
from crowdquant.costs import CostScenario
from crowdquant.orderbook import Level
from crowdquant.replay import ExecutionScenario, replay
from crowdquant.stopping import (AskModel, StoppingPolicy, ar1_model, regime_mean_path, simulate_event,
                                 simulate_path, solve, table_act, terminal_hazard, window_act)
from crowdquant.synthetic import synthetic_world

W = 100.0


def tiny_model(hazard=(0.0, 0.1, 0.2, 0.3)):
    """Three prices, four snapshots, persistent (not i.i.d.) transitions."""
    k0 = ((0, .5), (1, .3), (2, .2))
    row = lambda a, b, c: tuple((j, p) for j, p in ((0, a), (1, b), (2, c)) if p)
    kern = (row(.6, .3, .1), row(.2, .5, .3), row(.1, .3, .6))
    kern2 = (row(.3, .3, .4), row(.3, .4, .3), row(.2, .2, .6))
    return AskModel((80.0, 100.0, 130.0), k0, (kern, kern2, kern), tuple(hazard)).validate()


def forward_value(model, table, q, L, latency, buffer_steps=1):
    """Exact expected utility of a fixed decision table by forward enumeration of every path (brute force)."""
    K, P = model.n_steps, model.prices
    D = K - 1 - buffer_steps

    def paths(k, i, steps):          # [(prob, index or None for no liquidity)] after `steps` snapshots
        if steps == 0:
            return [(1.0, i)]
        h = model.hazard[k + 1]
        out = [(h, None)] if h else []
        for j, p in model.kernels[k][i]:
            out += [(p * (1 - h) * pp, jj) for pp, jj in paths(k + 1, j, steps - 1)]
        return out

    def wait(k, i):                  # value of the waiting state at k with liquidity, ask index i
        if k > D:
            return -L
        def nxt():
            if k + 1 > K - 1:
                return -L
            return sum(p * (-L if j is None else wait(k + 1, j)) for p, j in paths(k, i, 1))
        if not table[k][i]:
            return nxt()
        if latency == 0:
            return q * (W - P[i]) + (1 - q) * nxt()
        if k + latency > K - 1:
            return -L
        total = 0.0
        for p, j in paths(k, i, latency):
            if j is None:
                total -= p * L
            elif P[j] <= P[i]:
                total += p * (q * (W - P[j]) + (1 - q) * wait(k + latency, j))
            else:
                total += p * wait(k + latency, j)
        return total

    return sum(p * wait(0, i) for i, p in model.initial)


def iid_model(n_steps=10, hazard=None):
    return ar1_model((90.0,) * n_steps, 0.0, 8.0, hazard, lo=60, hi=130)


def boundaries(sol):
    return [sol.boundary(k) if sol.boundary(k) is not None else float('-inf') for k in range(sol.decision_last + 1)]


class BruteForceTests(unittest.TestCase):
    def test_dp_equals_best_of_all_markov_policies_on_a_tiny_grid(self):
        m = tiny_model()
        for q, L, lat in ((1.0, 50.0, 0), (0.6, 50.0, 0), (0.6, 30.0, 1), (0.3, 80.0, 1), (0.5, 40.0, 2)):
            sol = solve(m, W, L, q, lat)
            D, n = sol.decision_last, len(m.prices)
            best = max(forward_value(m, [bits[k * n:(k + 1) * n] for k in range(D + 1)], q, L, lat)
                       for bits in product((False, True), repeat=(D + 1) * n))
            self.assertAlmostEqual(sol.initial_value, best, places=9, msg=(q, L, lat))
            self.assertAlmostEqual(forward_value(m, sol.buy, q, L, lat), best, places=9)

    def test_q1_no_latency_matches_closed_form_reservation_recursion(self):
        # i.i.d. asks, q = 1, no latency, no hazard: b_D = W + L and b_k = E[min(X, b_{k+1})].
        m = iid_model()
        for L in (0.0, 20.0, 60.0):
            sol = solve(m, W, L, 1.0, 0)
            dist = [(m.prices[j], p) for j, p in m.kernels[0][0]]
            b = W + L
            for k in range(sol.decision_last, -1, -1):
                grid = [x for x in m.prices if x <= b + 1e-9]
                self.assertEqual(sol.boundary(k), grid[-1] if grid else None, (L, k))
                b = sum(p * min(x, b) for x, p in dist)

    def test_general_q_no_latency_matches_closed_form(self):
        # i.i.d. asks, no latency, no hazard: b_k = b_{k+1} - q E[(b_{k+1} - X)^+], b_D = W + L.
        m = iid_model()
        dist = [(m.prices[j], p) for j, p in m.kernels[0][0]]
        for q in (0.25, 0.7):
            sol = solve(m, W, 40.0, q, 0)
            b = W + 40.0
            for k in range(sol.decision_last, -1, -1):
                self.assertEqual(sol.boundary(k), max(x for x in m.prices if x <= b + 1e-9), (q, k))
                b -= q * sum(p * max(b - x, 0.0) for x, p in dist)


class MonotonicityTests(unittest.TestCase):
    def setUp(self):
        self.models = [ar1_model(regime_mean_path(80, r), 0.7, 5.0, terminal_hazard()) for r in
                       ('declining', 'flat', 'rising')]

    def test_threshold_structure_without_latency(self):
        for m in self.models:
            for q in (0.2, 0.6, 1.0):
                sol = solve(m, W, 100.0, q, 0)
                self.assertTrue(all(sol.is_lower_interval(k) for k in range(sol.decision_last + 1)))

    def test_boundary_nondecreasing_in_L_without_latency(self):
        for m in self.models:
            for q in (0.3, 1.0):
                prev = None
                for L in (0.0, 25.0, 50.0, 100.0, 200.0):
                    b = boundaries(solve(m, W, L, q, 0))
                    if prev:
                        self.assertTrue(all(x >= y for x, y in zip(b, prev)), (q, L))
                    prev = b

    def test_boundary_nonincreasing_in_q_without_latency(self):
        for m in self.models:
            for L in (25.0, 100.0):
                prev = None
                for q in (0.2, 0.4, 0.6, 0.8, 1.0):
                    b = boundaries(solve(m, W, L, q, 0))
                    if prev:
                        self.assertTrue(all(x <= y for x, y in zip(b, prev)), (L, q))
                    prev = b

    def test_value_nondecreasing_in_q_with_any_latency(self):
        m = self.models[1]
        for lat in (0, 1, 2):
            vals = [solve(m, W, 100.0, q, lat).initial_value for q in (0.2, 0.5, 0.8, 1.0)]
            self.assertEqual(vals, sorted(vals), lat)

    def test_boundary_rises_toward_cutoff_for_homogeneous_iid_asks(self):
        for q in (0.4, 1.0):
            b = boundaries(solve(iid_model(12), W, 50.0, q, 0))
            self.assertEqual(b, sorted(b))


class SimulationTests(unittest.TestCase):
    def test_simulated_dp_policy_matches_its_value(self):
        m = ar1_model(regime_mean_path(80, 'flat'), 0.7, 5.0, terminal_hazard())
        sol = solve(m, W, 100.0, 0.6, 1)
        u = [simulate_event(simulate_path(m, f'p{e}', f'f{e}'), m.prices, table_act(sol), 0.6, W, 100.0, 1)['utility']
             for e in range(3000)]
        se = pstdev(u) / len(u) ** .5
        self.assertLess(abs(mean(u) - sol.initial_value), 4 * se)

    def test_determinism_and_common_random_numbers(self):
        m = ar1_model(regime_mean_path(70, 'rising'), 0.7, 5.0, terminal_hazard())
        self.assertEqual(simulate_path(m, 'a', 'b'), simulate_path(m, 'a', 'b'))
        self.assertEqual(solve(m, W, 50.0, 0.4, 1), solve(m, W, 50.0, 0.4, 1))
        path = simulate_path(m, 'a', 'b')
        act = window_act(2.0, 140.0)
        r1 = simulate_event(path, m.prices, act, 0.4, W, 50.0, 1)
        self.assertEqual(r1, simulate_event(path, m.prices, act, 0.4, W, 50.0, 1))
        # Monotone coupling: the same uniforms decide fills, so a fill at q also fills at q' > q (same attempts).
        always = lambda k, x: True
        for e in range(200):
            p = simulate_path(m, f'x{e}', f'y{e}')
            lo = simulate_event(p, m.prices, always, 0.3, W, 50.0, 0)
            hi = simulate_event(p, m.prices, always, 0.7, W, 50.0, 0)
            if lo['acquired']:
                self.assertTrue(hi['acquired'])
                self.assertLessEqual(hi['step'], lo['step'])


class LeakageTests(unittest.TestCase):
    def test_simulated_decisions_ignore_future_asks(self):
        m = ar1_model(regime_mean_path(80, 'declining'), 0.7, 5.0, terminal_hazard())
        sol = solve(m, W, 100.0, 0.5, 1)
        for e in range(50):
            p = simulate_path(m, f'l{e}', f'f{e}')
            t = 20
            altered = replace(p, asks=p.asks[:t] + tuple(max(0, a - 30) for a in p.asks[t:]))
            seen = {}
            for name, path in (('orig', p), ('alt', altered)):
                calls = []
                def act(k, x, calls=calls):
                    calls.append((k, x))
                    return sol.should_buy(k, x)
                simulate_event(path, m.prices, act, 0.5, W, 100.0, 1)
                seen[name] = [c for c in calls if c[0] < t]
            self.assertEqual(seen['orig'], seen['alt'])

    def test_replay_decisions_before_a_change_do_not_depend_on_later_quotes(self):
        a = SyntheticAdapter(3)
        snaps = a.collect()
        _, cutoffs = synthetic_world(a.quotes)
        sols = {}
        for i, ev in enumerate(sorted({s.event_id for s in snaps})):
            m = ar1_model(regime_mean_path(60 + 10 * (i % 5), ('declining', 'flat', 'rising')[i % 3]), 0.0, 2.13)
            sols[ev] = solve(m, W, 100.0, 0.7, 1)
        t_change = sorted(s.time for s in snaps)[len(snaps) // 2]
        later = [replace(s, asks=(Level(round(s.best_ask * 0.5 + 1, 2), s.asks[0].quantity),),
                         bids=(Level(round(s.best_ask * 0.5, 2), s.bids[0].quantity),))
                 if s.time >= t_change else s for s in snaps]
        cost, sc = CostScenario('test $5/$5', 5.0, 5.0), ExecutionScenario('t', 0.7, 15.0)
        runs = [replay(x, StoppingPolicy(sols), cutoffs, cost, sc, budget=1e4, trace=True, wtp=W) for x in (snaps, later)]
        before = [[d for d in r.decisions if d['time'] < t_change.isoformat()] for r in runs]
        self.assertTrue(before[0])
        self.assertEqual(before[0], before[1])

    def test_replay_step_index_matches_snapshot_clock(self):
        a = SyntheticAdapter(1)
        snaps = a.collect()
        _, cutoffs = synthetic_world(a.quotes)
        seen = []

        class Probe(StoppingPolicy):
            def decide(self, v):
                seen.append((round(v.hours_to_cutoff * 60 + self.buffer), v.snapshot.time))
                return None
        m = ar1_model(regime_mean_path(60, 'flat'), 0.0, 2.0)
        replay(snaps, Probe(solve(m, W, 0.0, 1.0, 0)), cutoffs, CostScenario('t', 5.0, 5.0),
               ExecutionScenario('t', 1.0, 0.0), budget=1e4)
        minutes = [mm for mm, _ in seen]
        self.assertEqual(minutes, list(range(720, 15, -15)))   # k = 0 .. 46 = decision_last


if __name__ == '__main__':
    unittest.main()
