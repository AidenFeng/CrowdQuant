"""Monte Carlo benchmark validation (research/benchmarks/montecarlo.py, issue #30). Stdlib paths always run."""
import unittest
from research.benchmarks import montecarlo as mc


class BenchmarkValidationTests(unittest.TestCase):
    def test_stdlib_agrees_with_exact_values(self):
        b = mc.make('stdlib', 3)
        est = {**mc.batch_estimates(b.risk(32_000), mc.risk_stats), **mc.batch_estimates(b.bootstrap(32_000),
                                                                                           mc.boot_stats)}
        checks = mc.validate({'stdlib': est}, 'stdlib')
        self.assertTrue(all(c['pass'] for c in checks), checks)
        self.assertEqual(len(checks), 3)

    def test_a_biased_backend_is_caught(self):
        b = mc.make('stdlib', 4)
        good = {**mc.batch_estimates(b.risk(32_000), mc.risk_stats),
                **mc.batch_estimates(b.bootstrap(32_000), mc.boot_stats)}
        biased_losses = [x * 1.03 for x in b.risk(32_000)]                       # 3% bias, as from a wrong kernel
        bad = {**mc.batch_estimates(biased_losses, mc.risk_stats),
               **mc.batch_estimates(b.bootstrap(32_000), mc.boot_stats)}
        checks = mc.validate({'stdlib': good, 'bad': bad}, 'stdlib')
        self.assertFalse(all(c['pass'] for c in checks if c['backend'] == 'bad'))
        self.assertTrue(all(c['pass'] for c in checks if c['backend'] == 'stdlib'))

    def test_deterministic_per_seed(self):
        self.assertEqual(mc.make('stdlib', 9).risk(200), mc.make('stdlib', 9).risk(200))

    def test_ratio_interval(self):
        r = mc.ratio_ci([10.0, 11.0, 9.0, 10.5, 9.5], [1.0, 1.1, 0.9, 1.05, 0.95])
        self.assertAlmostEqual(r['ratio'], 10.0)
        self.assertLessEqual(r['ci95'][0], 10.0)
        self.assertGreaterEqual(r['ci95'][1], 10.0)

    def test_resource_bounds(self):
        self.assertGreater(mc.check_bounds(1 << 20, 1 << 15, 7, 2048), 0)
        for args in ((mc.MAX_SIMS + 1, 1 << 15, 7, 1 << 20), (1 << 20, mc.MAX_STDLIB_SIMS + 1, 7, 1 << 20),
                     (1 << 20, 1 << 15, 0, 2048), (1 << 20, 1 << 15, mc.MAX_REPEATS + 1, 2048),
                     (1000, 1 << 15, 7, 2048), (mc.MAX_SIMS, 1 << 15, 7, 300)):   # last: over the memory budget
            with self.assertRaises(ValueError):
                mc.check_bounds(*args)
        with self.assertRaises(SystemExit):
            mc.main(['--backends', 'stdlib', '--sims', str(1 << 30)])

    def test_recorded_results_were_validated(self):
        import json
        from pathlib import Path
        for path in Path('research/benchmarks/results').glob('*.json'):
            r = json.loads(path.read_text())
            self.assertEqual(r['failed_backends'], [], path)
            self.assertEqual(set(r['timings']), set(r['validated_backends']), path)


class CudaCheckTests(unittest.TestCase):
    def test_reports_why_cuda_is_unusable_and_fails(self):
        from research.benchmarks import cuda_check
        out = cuda_check.report()
        if out['ok']:
            self.skipTest('a working CUDA device is present')
        self.assertIn('error', out)
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cuda_check.main([]), 1)


@unittest.skipUnless('numpy' in mc.available(), 'numpy not installed (optional)')
class NumpyAgreementTests(unittest.TestCase):
    def test_numpy_agrees_with_stdlib(self):
        res = mc.run(['stdlib', 'numpy'], 64_000, 32_000, repeats=2, seed=5)
        self.assertEqual(res['failed_backends'], [])


if __name__ == '__main__':
    unittest.main()
