"""Champion-challenger statistics under skew, dependence, small samples and selection (issue #22)."""
from random import Random
import unittest
from crowdquant.governance import compare, compare_many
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
        self.assertEqual(a['method'], 'cluster_bootstrap_t')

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


if __name__ == '__main__':
    unittest.main()
