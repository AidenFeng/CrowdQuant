"""Champion-challenger statistics under skew, dependence, small samples and selection (issue #22)."""
from random import Random
import unittest
from crowdquant.governance import COMPARE_METHOD, compare, compare_many
from research.validation.compare_simulation import errors, rate, selection


class NullCalibrationTests(unittest.TestCase):
    """Regression guards. Thresholds sit about 2.5 Monte Carlo standard errors above the 5% nominal rate;
    precise rates are recorded in research/validation/compare_simulation.json (400 trials)."""

    def test_skewed_null_at_30_events(self):
        self.assertLessEqual(rate(300, 30, lambda r: r.expovariate(1.0) - 1.0, seed=11), 0.085)

    def test_clustered_shocks_need_cluster_resampling(self):
        sym = lambda r: r.gauss(0, 1)
        clustered = rate(120, 60, sym, seed=12, week_size=4, week_sd=1.0)
        naive = rate(120, 60, sym, use_clusters=False, seed=12, week_size=4, week_sd=1.0)
        self.assertLessEqual(clustered, 0.10)
        self.assertGreaterEqual(naive, 0.12)

    def test_family_correction_controls_best_of_k(self):
        family = selection(60, 5, 30, family=True, seed=13)
        separate = selection(60, 5, 30, family=False, seed=13)
        self.assertLessEqual(family, 0.12)
        self.assertGreater(separate, family)

    def test_power_for_real_improvement(self):
        self.assertGreaterEqual(rate(80, 30, lambda r: r.gauss(-0.5, 1), seed=14, count=('challenger_better',)),
                                0.6)


class InterfaceTests(unittest.TestCase):
    def setUp(self):
        self.champ, self.chall, self.clusters = errors(Random(5), 40, lambda r: r.gauss(-0.6, 1))

    def test_compare_is_single_member_family(self):
        a = compare(self.champ, self.chall, 'authorized_import', seed=3)
        b = compare_many(self.champ, {'challenger': self.chall}, 'authorized_import', seed=3)['challenger']
        self.assertEqual(a, b)
        self.assertEqual(a['method'], COMPARE_METHOD)

    def test_few_clusters_are_insufficient(self):
        few = {e: f'w{i % 4}' for i, e in enumerate(sorted(self.champ))}
        r = compare(self.champ, self.chall, 'authorized_import', clusters=few)
        self.assertEqual(r['clusters'], 4)
        self.assertEqual(r['verdict'], 'insufficient_clusters')

    def test_family_size_widens_and_is_validated(self):
        one = compare(self.champ, self.chall, 'authorized_import')
        ten = compare(self.champ, self.chall, 'authorized_import', family_size=10)
        self.assertGreater(ten['ci95'][1] - ten['ci95'][0], one['ci95'][1] - one['ci95'][0])
        with self.assertRaises(ValueError):
            compare_many(self.champ, {'a': self.chall, 'b': self.chall}, 'authorized_import', family_size=1)
        with self.assertRaises(ValueError):
            compare(self.champ, self.chall, 'authorized_import', clusters={'e000': 'w'})



class HeavyTailRuleTests(unittest.TestCase):
    """Issue #31 / #34 item 3: research/validation/heavy_tail_study.md."""

    def sample(self, n, seed=3):
        rng = Random(seed)
        champ = {f'e{i}': [2.0] for i in range(n)}
        # A challenger that is usually slightly better but occasionally much worse: right-skewed differences.
        chall = {e: [2.0 - 0.3 + (8.0 if rng.random() < 0.05 else 0.0) + rng.gauss(0, 0.05)] for e in champ}
        return champ, chall

    def test_skewed_small_sample_is_refused_and_recorded(self):
        champ, chall = self.sample(40)
        r = compare(champ, chall, 'authorized_import', min_clusters=1, n_boot=1000)
        self.assertTrue(r['heavy_tail_rule_applied'])
        self.assertGreater(r['cluster_skewness'], 1.0)
        self.assertEqual(r['verdict'], 'insufficient_events_heavy_tail')
        self.assertAlmostEqual(r['alpha_used'], 0.01)
        off = compare(champ, chall, 'authorized_import', min_clusters=1, n_boot=1000, tail_rule=False)
        self.assertEqual(off['method'], 'cluster_bootstrap_t')                # the gate refuses this method
        self.assertNotEqual(off['verdict'], 'insufficient_events_heavy_tail')

    def test_symmetric_sample_is_unaffected(self):
        rng = Random(4)
        champ = {f'e{i}': [2.0] for i in range(40)}
        chall = {e: [1.5 + rng.gauss(0, 0.3)] for e in champ}
        r = compare(champ, chall, 'authorized_import', min_clusters=1, n_boot=1000)
        self.assertFalse(r['heavy_tail_rule_applied'])
        self.assertEqual(r['verdict'], 'challenger_better')
        self.assertEqual(r['method'], COMPARE_METHOD)


if __name__ == '__main__':
    unittest.main()
