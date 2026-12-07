from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from crowdquant.governance import (ExperimentRecord, ExperimentRegistry, GovernanceError, HumanApproval, ModelRecord,
                                   ModelRegistry, PromotionGate, compare)
from crowdquant.research import evaluate
from crowdquant.synthetic import generate

EXP = ExperimentRecord('EXP-0100', 'Test', ('H011',), 'authorized_import', 'event-disjoint expanding window',
                       'persistence', 'MAE', {'margin': 0.0}, 30, 1)
APPROVAL = HumanApproval('Researcher', '2027-01-01T00:00:00Z', 'Approved after review', 'ADR-9999')


def gate(**kw):
    base = dict(experiment_id='EXP-0100', independent_temporal_holdout=True, holdout_events=40,
                comparison_verdict='challenger_better', calibration_checked=True, risk_review=True,
                compliance_review=True, evidence_refs=('research/experiments/EXP-0100.md',))
    base.update(kw)
    return PromotionGate(**base)


class ExperimentRegistryTests(unittest.TestCase):
    def test_lifecycle_and_freeze(self):
        with TemporaryDirectory() as tmp:
            reg = ExperimentRegistry(Path(tmp) / 'e.jsonl')
            reg.propose(EXP)
            with self.assertRaises(GovernanceError):
                reg.complete('EXP-0100', {}, False, 'abc', 'x')        # not registered yet
            frozen = reg.register('EXP-0100', 'f' * 64)
            self.assertTrue(frozen.protocol_sha256)
            moved = replace(frozen, thresholds={'margin': 0.5})          # moving the goalposts
            with self.assertRaises(GovernanceError):
                reg.complete('EXP-0100', {'mae': 1}, False, 'abc', 'none', protocol=moved)
            with self.assertRaises(GovernanceError):
                reg.complete('EXP-0100', {'mae': 1}, None, 'abc', 'none')  # must state negative or not
            reg.complete('EXP-0100', {'mae': 1}, True, 'abc', 'synthetic only', protocol=frozen)
            self.assertEqual(reg.get('EXP-0100').status, 'completed')
            self.assertEqual(len(reg.log.history('EXP-0100')), 3)       # append-only history
            with self.assertRaises(GovernanceError):
                reg.reject('EXP-0100', 'too late')

    def test_validation(self):
        for bad in (replace(EXP, experiment_id='E1'), replace(EXP, hypothesis_ids=('H01',)),
                    replace(EXP, evidence_class='rumor'), replace(EXP, min_independent_events=0)):
            with self.assertRaises(ValueError):
                bad.validate()


class ModelRegistryTests(unittest.TestCase):
    def setup(self, tmp, evidence='authorized_import'):
        exps = ExperimentRegistry(Path(tmp) / 'e.jsonl')
        exps.propose(EXP)
        frozen = exps.register('EXP-0100', 'f' * 64)
        exps.complete('EXP-0100', {}, False, 'abc', 'limits', protocol=frozen)
        models = ModelRegistry(Path(tmp) / 'm.jsonl', exps)
        models.add(ModelRecord('M1-v1', 'ridge', 'ask_60m', evidence, 'f' * 64, ('EXP-0100',), 'abc', 'card.md'))
        models.transition('M1-v1', 'candidate')
        models.transition('M1-v1', 'challenger')
        return models

    def test_no_automatic_or_unapproved_promotion(self):
        with TemporaryDirectory() as tmp:
            models = self.setup(tmp)
            with self.assertRaises(GovernanceError):
                models.transition('M1-v1', 'champion')
            with self.assertRaises(GovernanceError):
                models.promote('M1-v1', gate(), None)
            for bad in (gate(comparison_verdict='inconclusive'), gate(independent_temporal_holdout=False),
                        gate(holdout_events=5), gate(evidence_refs=()), gate(compliance_review=False)):
                with self.assertRaises(GovernanceError):
                    models.promote('M1-v1', bad, APPROVAL)
            models.promote('M1-v1', gate(), APPROVAL)
            self.assertEqual(models.champion('ask_60m').model_id, 'M1-v1')

    def test_synthetic_never_promotable(self):
        with TemporaryDirectory() as tmp:
            models = self.setup(tmp, evidence='synthetic')
            blockers = models.promotion_blockers('M1-v1', gate())
            self.assertTrue(any('synthetic' in b for b in blockers))
            with self.assertRaises(GovernanceError):
                models.promote('M1-v1', gate(), APPROVAL)

    def test_candidate_requires_completed_experiment(self):
        with TemporaryDirectory() as tmp:
            exps = ExperimentRegistry(Path(tmp) / 'e.jsonl')
            exps.propose(EXP)
            models = ModelRegistry(Path(tmp) / 'm.jsonl', exps)
            models.add(ModelRecord('M2-v1', 'ridge', 'ask_60m', 'synthetic', 'f' * 64, ('EXP-0100',), 'a', 'c.md'))
            with self.assertRaises(GovernanceError):
                models.transition('M2-v1', 'candidate')


class CompareTests(unittest.TestCase):
    def test_event_clustered_verdicts(self):
        champ = {f'e{i}': [2.0, 2.0, 2.0] for i in range(40)}
        better = {f'e{i}': [1.0, 1.0, 1.5] for i in range(40)}
        r = compare(champ, better, 'authorized_import')
        self.assertEqual(r['verdict'], 'challenger_better')
        self.assertLess(r['ci95'][1], 0)
        self.assertEqual(compare(champ, champ, 'authorized_import')['verdict'], 'inconclusive')
        self.assertEqual(compare(better, champ, 'authorized_import')['verdict'], 'challenger_worse')
        few = {k: v for k, v in list(champ.items())[:5]}
        self.assertEqual(compare(few, {k: better[k] for k in few}, 'authorized_import')['verdict'],
                         'insufficient_events')
        with self.assertRaises(ValueError):
            compare(champ, {'e0': [1.0]}, 'authorized_import')

    def test_synthetic_comparison_is_not_promotion_evidence(self):
        r = evaluate(generate(12), return_event_errors=True)
        out = compare(r['event_errors']['persistence'], r['event_errors']['ridge'], 'synthetic', min_events=6)
        self.assertFalse(out['promotion_eligible_evidence'])
        self.assertIn('cannot support promotion', out['note'])
        self.assertNotIn('event_errors', evaluate(generate(12)))   # default output unchanged


if __name__ == '__main__':
    unittest.main()
