"""EXP-0006 regime classifier and exit-risk functions (crowdquant.regimes)."""
from dataclasses import replace
from itertools import product
from random import Random
import unittest

from crowdquant import regimes as rg
from crowdquant.adapters import SyntheticAdapter
from crowdquant.lab import snapshot_hash
from crowdquant.orderbook import from_quote
from crowdquant.synthetic import generate, regime_labels

EXP0002_HASH = '17ce1870bffd9d5c89c1e1006d6f26b2dc6e757a407fec854b62597041894dac'


def fitted(n=24, seed=5, h=4.0):
    quotes = generate(n, seed)
    labels = regime_labels(n)
    paths = rg.event_paths(quotes)
    ids = sorted(paths)
    clf = rg.MultinomialLogit(iterations=400).fit([rg.features(paths[e], h) for e in ids], [labels[e] for e in ids])
    return quotes, labels, paths, clf


class GeneratorDefaults(unittest.TestCase):
    def test_default_output_unchanged(self):
        self.assertEqual(snapshot_hash(SyntheticAdapter(36, 42).collect()), EXP0002_HASH)
        explicit = generate(36, 42, regime_scale=1.0, depth_scale=1.0, noise_scale=1.0, regime_seed=None)
        self.assertEqual(explicit, generate(36, 42))
        self.assertEqual(snapshot_hash([from_quote(q) for q in explicit]), EXP0002_HASH)

    def test_default_labels_are_index_mod_3(self):
        self.assertEqual(regime_labels(6), {'SYN-000': -1, 'SYN-001': 0, 'SYN-002': 1,
                                            'SYN-003': -1, 'SYN-004': 0, 'SYN-005': 1})

    def test_options_change_output_and_random_regimes_are_reproducible(self):
        weak = generate(12, 42, regime_scale=0.5, depth_scale=0.5, noise_scale=2.0, regime_seed=4242)
        self.assertNotEqual(weak, generate(12, 42))
        self.assertEqual(weak, generate(12, 42, regime_scale=0.5, depth_scale=0.5, noise_scale=2.0, regime_seed=4242))
        self.assertEqual(regime_labels(12, 4242), regime_labels(12, 4242))
        self.assertNotEqual(list(regime_labels(30, 4242).values()), list(regime_labels(30).values()))


class Posterior(unittest.TestCase):
    def test_posteriors_sum_to_one(self):
        _, _, paths, clf = fitted()
        for p in paths.values():
            for h in (10.0, 4.0, 0.5):
                probs = clf.predict_proba(rg.features(p, h))
                self.assertAlmostEqual(sum(probs), 1.0, places=12)
                self.assertTrue(all(0 < x < 1 for x in probs))
        self.assertAlmostEqual(sum(rg.base_rates([-1, -1, 0])), 1.0)

    def test_no_leakage_after_forecast_time(self):
        quotes, _, paths, clf = fitted()
        h = 4.0
        eid = sorted(paths)[0]
        before = rg.features(paths[eid], h)
        tampered = [replace(q, bid=q.bid * 3, ask=q.ask * 3, bid_qty=q.bid_qty + 40, ask_qty=1)
                    if q.event_id == eid and q.hours < h - 1e-9 else q for q in quotes]
        after_paths = rg.event_paths(tampered)
        self.assertNotEqual(after_paths[eid], paths[eid])
        self.assertEqual(rg.features(after_paths[eid], h), before)
        self.assertEqual(clf.predict_proba(rg.features(after_paths[eid], h)), clf.predict_proba(before))

    def test_cutoff_not_yet_known_is_dropped(self):
        q = generate(1, 1)
        late = [replace(x, cutoff_known_at=q[10].timestamp) for x in q]
        self.assertEqual(len(rg.event_paths(late)['SYN-000'].hours), len(q) - 10)

    def test_determinism(self):
        _, _, paths, a = fitted()
        _, _, _, b = fitted()
        self.assertEqual(a.W, b.W)
        p = paths[sorted(paths)[3]]
        self.assertEqual(a.predict_proba(rg.features(p, 4.0)), b.predict_proba(rg.features(p, 4.0)))
        labels = regime_labels(24)
        m1 = rg.ConditionalLossModel.fit(paths, labels, 4.0, sims=3, seed=1)
        m2 = rg.ConditionalLossModel.fit(paths, labels, 4.0, sims=3, seed=1)
        self.assertEqual(m1.samples, m2.samples)

    def test_scores(self):
        self.assertAlmostEqual(rg.log_loss((1/3, 1/3, 1/3), 0), 1.0986122886681098)
        self.assertAlmostEqual(rg.brier((0.0, 1.0, 0.0), 0), 0.0)
        self.assertAlmostEqual(rg.brier((1.0, 0.0, 0.0), 0), 2.0)
        self.assertAlmostEqual(rg.expected_calibration_error([(0.1, 0.8, 0.1)] * 10, [0] * 8 + [-1] * 2), 0.0)


class Risk(unittest.TestCase):
    def test_cvar_matches_brute_force(self):
        r = Random(3)
        for n, alpha in product((1, 7, 20, 33), (0.5, 0.9, 0.95)):
            vals = [round(r.gauss(0, 10), 3) for _ in range(n)]
            wts = [r.randint(1, 5) for _ in range(n)]
            self.assertAlmostEqual(rg.cvar(vals, alpha), rg.cvar_brute_force(vals, alpha), places=9)
            self.assertAlmostEqual(rg.cvar(vals, alpha, wts), rg.cvar_brute_force(vals, alpha, wts), places=9)
            expanded = [v for v, w in zip(vals, wts) for _ in range(w)]
            self.assertAlmostEqual(rg.cvar(vals, alpha, wts), rg.cvar_brute_force(expanded, alpha), places=9)

    def test_cvar_of_twenty_is_worst_value(self):
        self.assertEqual(rg.cvar(list(range(20)), 0.95), 19)

    def test_mixture_cvar_at_least_weighted_average(self):
        _, labels, paths, clf = fitted()
        m = rg.ConditionalLossModel.fit(paths, labels, 4.0, sims=5, seed=2)
        for a in rg.feasible_actions(4.0):
            d = m.decompose(a, (0.3, 0.3, 0.4))
            self.assertGreaterEqual(d['regime_uncertainty_premium'], -1e-12)
            self.assertAlmostEqual(d['p_expire'], sum(0.3 * v['p_expire'] if k != 'rising' else 0.4 * v['p_expire']
                                                      for k, v in d['by_regime'].items()))

    def test_exit_simulation(self):
        p = rg.event_paths(generate(1, 1))['SYN-000']
        n = len(p.hours)
        loss, expired, held = rg.simulate_exit(p, 4.0, 'exit_now', [0.0] * n)    # always fills at once
        self.assertFalse(expired)
        self.assertAlmostEqual(loss, 0.0)
        self.assertEqual(held, 0.0)
        loss, expired, held = rg.simulate_exit(p, 4.0, 'exit_now', [1.0] * n)    # never fills
        self.assertTrue(expired)
        self.assertEqual(loss, rg.mark(p, 4.0))
        _, _, held = rg.simulate_exit(p, 4.0, 'hold_to_1h', [0.0] * n)
        self.assertAlmostEqual(held, 3.0)
        self.assertEqual(rg.feasible_actions(1.0), ['exit_now'])
        self.assertEqual(rg.feasible_actions(4.0), ['exit_now', 'hold_to_2h', 'hold_to_1h'])
        self.assertAlmostEqual(rg.sale_probability(15), 0.25)


if __name__ == '__main__':
    unittest.main()
