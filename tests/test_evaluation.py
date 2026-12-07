"""Point-in-time evaluation framework (issue #20)."""
from dataclasses import replace
from datetime import timedelta
import unittest
from crowdquant.cutoffs import CutoffEvidence, CutoffRegistry
from crowdquant.evaluation import EvaluationConfig, build_examples, cutoffs_from_quotes, evaluate
from crowdquant.market import timestamp
from crowdquant import research
from crowdquant.synthetic import generate, generate_regime_switching


def shift(q, delta):
    f = lambda s: (timestamp(s) + delta).isoformat()
    return replace(q, timestamp=f(q.timestamp), cutoff=f(q.cutoff), cutoff_known_at=f(q.cutoff_known_at))


class ReproducibilityTests(unittest.TestCase):
    def test_v0_and_exp0001_unchanged(self):
        # EXP-0001 reports 4.6947 and 3.0294. Last-bit differences between platform math libraries (macOS vs
        # Linux log1p) are tolerated; anything larger than 1e-9 is a change to V0.
        r = research.evaluate(generate(36, 42))
        self.assertAlmostEqual(r['mae']['persistence'], 4.694696969696969, delta=1e-9)
        self.assertAlmostEqual(r['mae']['ridge'], 3.029353632139609, delta=1e-9)

    def test_generate_unchanged_by_new_generator(self):
        self.assertEqual([q.ask for q in generate(3)][:5], [q.ask for q in generate(3)][:5])
        self.assertNotEqual(generate_regime_switching(3)[0].event_id[:3], 'SYN')

    def test_deterministic_and_parameters_echoed(self):
        cfg = EvaluationConfig(horizon_minutes=30, embargo_minutes=60, penalty=1.0)
        a, b = evaluate(generate(18), config=cfg), evaluate(generate(18), config=cfg)
        self.assertEqual(a, b)
        self.assertEqual(a['config']['horizon_minutes'], 30)
        self.assertEqual(a['config']['embargo_minutes'], 60)
        self.assertNotEqual(a['config_sha256'], evaluate(generate(18))['config_sha256'])
        self.assertEqual(set(a['mae']), {'persistence', 'drift', 'ridge'})


class IntegrityTests(unittest.TestCase):
    def test_invalid_quotes_raise(self):
        q = generate(12)
        bad = q[:5] + [replace(q[5], ask=q[5].bid - 1)] + q[6:]
        with self.assertRaises(ValueError):
            evaluate(bad)

    def test_overlapping_events_are_purged(self):
        # Events 6 hours apart with 12-hour trading windows: every training window overlaps a test event.
        quotes = [shift(q, -timedelta(hours=42) * int(q.event_id[4:])) for q in generate(24)]
        for embargo in (0, 90):
            r = evaluate(quotes, config=EvaluationConfig(embargo_minutes=embargo))
            for f in r['folds']:
                self.assertLess(timestamp(f['train_label_end_max']),
                                timestamp(f['test_start']) - timedelta(minutes=embargo))
        loose = evaluate(quotes)['folds'][0]['train_events']
        self.assertGreaterEqual(loose, evaluate(quotes, config=EvaluationConfig(embargo_minutes=600))
                                ['folds'][0]['train_events'])

    def test_revised_cutoff_keeps_labels_before_ex_post_cutoff(self):
        """V0 drops labels whose future quote states a different cutoff; the new framework keeps them."""
        quotes = generate(6)
        e0 = [q for q in quotes if q.event_id == 'SYN-000']
        mid = e0[len(e0) // 2].time
        later = (e0[0].expiry + timedelta(hours=2)).isoformat()
        revised = [replace(q, cutoff=later) if q.event_id == 'SYN-000' and q.time < mid else q for q in quotes]
        cutoffs = cutoffs_from_quotes(revised)
        self.assertTrue(cutoffs.revisions('SYN-000'))
        new, _ = build_examples(revised, cutoffs, EvaluationConfig())
        v0 = research.examples(revised)
        spanning_new = [e for e in new if e.event_id == 'SYN-000' and e.decided_at < mid <= e.label_at]
        spanning_v0 = [r for r in v0 if r[0].event_id == 'SYN-000' and r[0].time < mid <= r[1].time]
        self.assertTrue(spanning_new)
        self.assertFalse(spanning_v0)

    def test_features_use_point_in_time_cutoff(self):
        quotes = generate(6)
        late = CutoffRegistry([CutoffEvidence(f'c{i}', f'SYN-{i:03}', 'platform_trading_close',
                                              quotes[-1].timestamp, 'fixture', 'synthetic', 'high',
                                              value_at=q.cutoff, tier_id='GA')
                               for i, q in enumerate(quotes[::48])])
        ex, dropped = build_examples(quotes, late, EvaluationConfig())
        self.assertGreater(dropped['no_cutoff_known'], 0)
        self.assertLess(len(ex), len(build_examples(quotes, cutoffs_from_quotes(quotes), EvaluationConfig())[0]))

    def test_holdout_is_sealed_by_default(self):
        cfg = EvaluationConfig(holdout_events=6)
        r = evaluate(generate(24), config=cfg)
        held = {q.event_id for q in generate(24)[-6 * 48:]}
        self.assertFalse(r['holdout']['evaluated'])
        self.assertFalse(held & set(r['event_errors']['ridge']))
        from crowdquant.holdout import HoldoutError
        with self.assertRaises(HoldoutError):                    # opening requires a recorded ledger entry
            evaluate(generate(24), config=replace(cfg, evaluate_holdout=True))
        from test_holdout import open_holdout
        with open_holdout(generate(24), replace(cfg, evaluate_holdout=True)) as access:
            opened = evaluate(generate(24), config=replace(cfg, evaluate_holdout=True), holdout_access=access)
        self.assertEqual(set(opened['holdout']['event_errors']['ridge']), held)

    def test_config_validation(self):
        for bad in (EvaluationConfig(horizon_minutes=0), EvaluationConfig(evaluate_holdout=True),
                    EvaluationConfig(n_folds=0)):
            with self.assertRaises(ValueError):
                bad.validate()
        with self.assertRaises(ValueError):
            evaluate(generate(6), config=EvaluationConfig(n_folds=5))


if __name__ == '__main__':
    unittest.main()
