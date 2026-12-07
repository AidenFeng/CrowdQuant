from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from crowdquant.governance import (ExperimentRecord, ExperimentRegistry, GovernanceError, HumanApproval, ModelRecord,
                                   ModelRegistry, PromotionGate, compare)
from crowdquant.research import evaluate
from crowdquant.synthetic import generate

DATA = 'f' * 64
EXP = ExperimentRecord('EXP-0100', 'Test', ('H011',), 'authorized_import', 'event-disjoint expanding window',
                       'persistence', 'MAE', {'margin': 0.0}, 30, 1)
APPROVAL = HumanApproval('Researcher', '2026-11-01T00:00:00Z', 'Approved after review', 'ADR-9999')
CHAMP = {f'e{i}': [2.0, 2.0, 2.0] for i in range(40)}
BETTER = {f'e{i}': [1.0, 1.0, 1.5] for i in range(40)}
T0 = '2026-10-0{}T00:00:00+00:00'


def at(day):
    from crowdquant.evidence import parse_ts
    return parse_ts(T0.format(day))


def gate(**kw):
    base = dict(experiment_id='EXP-0100', comparison=compare(CHAMP, BETTER, 'authorized_import'),
                independent_temporal_holdout=True, calibration_checked=True, risk_review=True,
                compliance_review=True, evidence_refs=('research/experiments/EXP-0100.md',))
    base.update(kw)
    return PromotionGate(**base)


def experiments(tmp, record=EXP, negative=False):
    reg = ExperimentRegistry(Path(tmp) / 'e.jsonl')
    reg.propose(record, at=at(1))
    frozen = reg.register(record.experiment_id, DATA, at=at(2))
    reg.complete(record.experiment_id, {'mae': 1}, negative, 'abc', 'limits', protocol=frozen, at=at(3))
    return reg


def append_raw(path, obj):
    with open(path, 'a', encoding='utf-8') as f:
        f.write(json.dumps(obj, sort_keys=True) + '\n')


class ExperimentRegistryTests(unittest.TestCase):
    def test_lifecycle_and_freeze(self):
        with TemporaryDirectory() as tmp:
            reg = ExperimentRegistry(Path(tmp) / 'e.jsonl')
            reg.propose(EXP)
            with self.assertRaises(GovernanceError):
                reg.complete('EXP-0100', {}, False, 'abc', 'x')        # not registered yet
            with self.assertRaises(GovernanceError):
                reg.register('EXP-0100', 'x')                           # not a dataset hash
            frozen = reg.register('EXP-0100', DATA)
            self.assertTrue(frozen.protocol_sha256)
            moved = replace(frozen, thresholds={'margin': 0.5})          # moving the goalposts
            with self.assertRaises(GovernanceError):
                reg.complete('EXP-0100', {'mae': 1}, False, 'abc', 'none', protocol=moved)
            for neg, rev in ((None, 'abc'), ('no', 'abc'), (False, ' ')):
                with self.assertRaises(GovernanceError):
                    reg.complete('EXP-0100', {'mae': 1}, neg, rev, 'none')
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

    def test_committed_registry_is_valid(self):
        reg = ExperimentRegistry()
        self.assertEqual(reg.get('EXP-0002').status, 'completed')

    # Adversarial (PR-19 validation C-1, C-4, C-15)
    def test_tampered_thresholds_are_detected_without_protocol_argument(self):
        with TemporaryDirectory() as tmp:
            reg = ExperimentRegistry(Path(tmp) / 'e.jsonl')
            reg.propose(EXP, at=at(1))
            frozen = reg.register('EXP-0100', DATA, at=at(2))
            # A raw line that keeps the frozen hash but changes thresholds.
            append_raw(reg.log.path, asdict(replace(frozen, thresholds={'margin': -5.0})))
            with self.assertRaises(GovernanceError):
                reg.complete('EXP-0100', {'mae': 1}, False, 'abc', 'none')

    def test_reproposal_after_registration_is_rejected(self):
        with TemporaryDirectory() as tmp:
            reg = ExperimentRegistry(Path(tmp) / 'e.jsonl')
            reg.propose(EXP, at=at(1))
            reg.register('EXP-0100', DATA, at=at(2))
            with self.assertRaises(GovernanceError):
                reg.log._write(replace(reg.get('EXP-0100'), status='proposed', protocol_sha256='',
                                       dataset_sha256=''))

    def test_edit_delete_reorder_are_detected(self):
        with TemporaryDirectory() as tmp:
            reg = experiments(tmp, negative=True)
            lines = reg.log.path.read_text().splitlines(keepends=True)
            variants = {
                'edit': [lines[0], lines[1], lines[2].replace('"negative_result": true', '"negative_result": false')],
                'delete': [lines[0], lines[2]],
                'reorder': [lines[1], lines[0], lines[2]],
            }
            for name, content in variants.items():
                reg.log.path.write_text(''.join(content))
                with self.assertRaises(GovernanceError, msg=name):
                    reg.all()

    def test_invalid_record_and_backdating_rejected(self):
        with TemporaryDirectory() as tmp:
            reg = ExperimentRegistry(Path(tmp) / 'e.jsonl')
            reg.propose(EXP, at=at(5))
            with self.assertRaises(GovernanceError):
                reg.register('EXP-0100', DATA, at=at(1))
            append_raw(reg.log.path, {**asdict(EXP), 'experiment_id': 'EXP-0101', 'evidence_class': 'rumor'})
            with self.assertRaises(GovernanceError):
                reg.all()


class ModelRegistryTests(unittest.TestCase):
    def setup(self, tmp, evidence='authorized_import', record=EXP, negative=False, model_data=DATA, model_id='M1-v1'):
        exps = experiments(tmp, record, negative)
        models = ModelRegistry(Path(tmp) / 'm.jsonl', exps)
        models.add(ModelRecord(model_id, 'ridge', 'ask_60m', evidence, model_data, (record.experiment_id,), 'abc',
                               'card.md'), at=at(4))
        models.transition(model_id, 'candidate', at=at(4))
        models.transition(model_id, 'challenger', at=at(4))
        return models

    def test_no_automatic_or_unapproved_promotion(self):
        with TemporaryDirectory() as tmp:
            models = self.setup(tmp)
            with self.assertRaises(GovernanceError):
                models.transition('M1-v1', 'champion')
            with self.assertRaises(GovernanceError):
                models.promote('M1-v1', gate(), None)
            for bad in (gate(comparison=compare(CHAMP, CHAMP, 'authorized_import')),
                        gate(independent_temporal_holdout=False), gate(evidence_refs=()),
                        gate(evidence_refs=(' ',)), gate(compliance_review=False), gate(comparison={})):
                with self.assertRaises(GovernanceError):
                    models.promote('M1-v1', bad, APPROVAL)
            champion = models.promote('M1-v1', gate(), APPROVAL)
            self.assertEqual(models.champion('ask_60m').model_id, 'M1-v1')
            self.assertEqual(champion.promotion['approval']['statement'], 'Approved after review')
            self.assertEqual(champion.promotion['gate']['comparison']['verdict'], 'challenger_better')

    def test_synthetic_never_promotable(self):
        with TemporaryDirectory() as tmp:
            models = self.setup(tmp, evidence='synthetic')
            blockers = models.promotion_blockers('M1-v1', gate(comparison=compare(CHAMP, BETTER, 'synthetic')))
            self.assertTrue(any('synthetic' in b for b in blockers))
            with self.assertRaises(GovernanceError):
                models.promote('M1-v1', gate(), APPROVAL)

    def test_candidate_requires_completed_experiment(self):
        with TemporaryDirectory() as tmp:
            exps = ExperimentRegistry(Path(tmp) / 'e.jsonl')
            exps.propose(EXP)
            models = ModelRegistry(Path(tmp) / 'm.jsonl', exps)
            models.add(ModelRecord('M2-v1', 'ridge', 'ask_60m', 'synthetic', DATA, ('EXP-0100',), 'a', 'c.md'))
            with self.assertRaises(GovernanceError):
                models.transition('M2-v1', 'candidate')

    # Adversarial (PR-19 validation C-2, C-4, C-5, C-6, C-7)
    def test_experiment_registry_is_required(self):
        with TemporaryDirectory() as tmp:
            with self.assertRaises(GovernanceError):
                ModelRegistry(Path(tmp) / 'm.jsonl', None)

    def test_gate_experiment_must_be_empirical_matching_and_positive(self):
        cases = {
            'synthetic experiment': dict(record=replace(EXP, evidence_class='synthetic')),
            'negative result': dict(negative=True),
            'dataset mismatch': dict(model_data='e' * 64),
        }
        for name, kw in cases.items():
            with self.subTest(name), TemporaryDirectory() as tmp:
                models = self.setup(tmp, **kw)
                self.assertTrue(models.promotion_blockers('M1-v1', gate()), name)
                with self.assertRaises(GovernanceError):
                    models.promote('M1-v1', gate(), APPROVAL)

    def test_comparison_must_meet_registered_thresholds(self):
        few = {k: v for k, v in list(CHAMP.items())[:10]}
        weak = compare(few, {k: BETTER[k] for k in few}, 'authorized_import', min_events=1)
        with TemporaryDirectory() as tmp:
            models = self.setup(tmp)
            self.assertTrue(any('preregistered minimum' in b for b in models.promotion_blockers('M1-v1',
                                                                                                gate(comparison=weak))))
            forged = {**compare(CHAMP, CHAMP, 'authorized_import'), 'verdict': 'challenger_better'}
            self.assertTrue(models.promotion_blockers('M1-v1', gate(comparison=forged)))

    def test_comparison_method_and_family_bound_to_registration(self):
        with TemporaryDirectory() as tmp:
            models = self.setup(tmp)
            legacy = {k: v for k, v in compare(CHAMP, BETTER, 'authorized_import').items() if k != 'method'}
            self.assertTrue(any('method' in b for b in models.promotion_blockers('M1-v1', gate(comparison=legacy))))
        with TemporaryDirectory() as tmp:
            models = self.setup(tmp, record=replace(EXP, thresholds={'margin': 0.0, 'family_size': 4}))
            blockers = models.promotion_blockers('M1-v1', gate())
            self.assertTrue(any('family_size' in b for b in blockers))
            ok = compare(CHAMP, BETTER, 'authorized_import', family_size=4)
            self.assertFalse(models.promotion_blockers('M1-v1', gate(comparison=ok)))

    def test_approval_must_be_meaningful_and_dated(self):
        with TemporaryDirectory() as tmp:
            models = self.setup(tmp)
            for bad in (replace(APPROVAL, approver=' '), replace(APPROVAL, approved_at='1990-01-01T00:00:00Z'),
                        replace(APPROVAL, approved_at='2999-01-01T00:00:00Z')):
                with self.assertRaises(GovernanceError):
                    models.promote('M1-v1', gate(), bad)

    def test_direct_champion_write_and_two_champions_detected(self):
        with TemporaryDirectory() as tmp:
            models = self.setup(tmp)
            rec = models.get('M1-v1')
            with self.assertRaises(GovernanceError):
                models.log._write(replace(rec, status='champion'))          # no embedded gate and approval
            append_raw(models.log.path, {**asdict(rec), 'status': 'champion',
                                         'promotion': {'gate': {}, 'approval': {}}})
            with self.assertRaises(GovernanceError):
                models.champion('ask_60m')                                   # unchained line after chain

    def test_champion_retirement_and_rollback_are_approved_and_recorded(self):
        with TemporaryDirectory() as tmp:
            models = self.setup(tmp)
            models.promote('M1-v1', gate(), APPROVAL)
            models.add(ModelRecord('M1-v2', 'ridge', 'ask_60m', 'authorized_import', DATA, ('EXP-0100',), 'abc',
                                   'card.md'))
            models.transition('M1-v2', 'candidate')
            models.transition('M1-v2', 'challenger')
            with self.assertRaises(GovernanceError):
                models.transition('M1-v1', 'retired')                        # no silent retirement
            models.promote('M1-v2', gate(), APPROVAL)
            self.assertEqual(models.get('M1-v1').status, 'retired')
            restored = models.rollback('ask_60m', 'M1-v1', APPROVAL, 'v2 drifted on new events')
            self.assertEqual(restored.status, 'champion')
            self.assertEqual(models.champion('ask_60m').model_id, 'M1-v1')
            self.assertEqual(models.get('M1-v2').status, 'retired')
            with self.assertRaises(GovernanceError):
                models.retire_champion('M1-v1', APPROVAL, ' ')
            models.retire_champion('M1-v1', APPROVAL, 'Withdrawn pending review')
            self.assertIsNone(models.champion('ask_60m'))


class CompareTests(unittest.TestCase):
    def test_event_clustered_verdicts(self):
        r = compare(CHAMP, BETTER, 'authorized_import')
        self.assertEqual(r['verdict'], 'challenger_better')
        self.assertLess(r['ci95'][1], 0)
        self.assertEqual(compare(CHAMP, CHAMP, 'authorized_import')['verdict'], 'inconclusive')
        self.assertEqual(compare(BETTER, CHAMP, 'authorized_import')['verdict'], 'challenger_worse')
        few = {k: v for k, v in list(CHAMP.items())[:5]}
        self.assertEqual(compare(few, {k: BETTER[k] for k in few}, 'authorized_import')['verdict'],
                         'insufficient_events')
        with self.assertRaises(ValueError):
            compare(CHAMP, {'e0': [1.0]}, 'authorized_import')

    def test_invalid_parameters_rejected(self):
        for kw in ({'n_boot': 0}, {'n_boot': 10}, {'margin': -1}, {'weighting': 'snapshot'}):
            with self.assertRaises(ValueError):
                compare(CHAMP, BETTER, 'authorized_import', **kw)

    def test_one_large_event_does_not_dominate_by_default(self):
        champ = {f'e{i}': [2.0] for i in range(30)}
        chall = {f'e{i}': [1.0] for i in range(30)}
        champ['big'], chall['big'] = [1.0] * 2000, [4.0] * 2000
        by_event = compare(champ, chall, 'authorized_import')
        by_label = compare(champ, chall, 'authorized_import', weighting='label')
        self.assertLess(by_event['mae_difference'], 0)
        self.assertGreater(by_label['mae_difference'], 0)
        self.assertEqual(by_event['mae_difference_label_pooled'], by_label['mae_difference'])

    def test_false_verdict_rate_near_nominal_with_skewed_effects(self):
        from random import Random
        rng, false, trials = Random(3), 0, 200
        for t in range(trials):
            champ, chall = {}, {}
            for i in range(30):
                n = rng.randint(5, 80)
                shift = rng.expovariate(1.0) - 1.0                         # mean-zero, skewed
                champ[f'e{i}'] = [2.0] * n
                chall[f'e{i}'] = [2.0 + shift + rng.gauss(0, 0.2) for _ in range(n)]
            v = compare(champ, chall, 'authorized_import', n_boot=1000, seed=t)['verdict']
            false += v in ('challenger_better', 'challenger_worse')
        self.assertLessEqual(false / trials, 0.09)

    def test_synthetic_comparison_is_not_promotion_evidence(self):
        r = evaluate(generate(12), return_event_errors=True)
        out = compare(r['event_errors']['persistence'], r['event_errors']['ridge'], 'synthetic', min_events=6)
        self.assertFalse(out['promotion_eligible_evidence'])
        self.assertIn('cannot support promotion', out['note'])
        self.assertNotIn('event_errors', evaluate(generate(12)))   # default output unchanged


if __name__ == '__main__':
    unittest.main()
