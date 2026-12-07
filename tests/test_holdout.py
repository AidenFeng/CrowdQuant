"""Final-holdout access control (issue #34, item 2): one recorded opening per experiment and per event."""
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import tempfile
import unittest
from crowdquant.evaluation import EvaluationConfig, dataset_sha256, evaluate
from crowdquant.governance import ExperimentRecord, ExperimentRegistry
from crowdquant.holdout import HoldoutAccess, HoldoutError, HoldoutLedger
from crowdquant.synthetic import generate

T0 = datetime(2026, 10, 1, tzinfo=timezone.utc)
CFG = EvaluationConfig(holdout_events=6, evaluate_holdout=True)


def experiment(eid):
    return ExperimentRecord(eid, 'Holdout test', ('H011',), 'synthetic', 'event-disjoint expanding window',
                            'persistence', 'MAE', {'margin': 0.0}, 6, 1)


def registry(root, quotes, *ids):
    reg = ExperimentRegistry(Path(root) / 'experiments.jsonl')
    for eid in ids:
        reg.propose(experiment(eid), at=T0)
        reg.register(eid, dataset_sha256(quotes), at=T0 + timedelta(hours=1))
    return reg


@contextmanager
def open_holdout(quotes, config, eid='EXP-0900'):
    with tempfile.TemporaryDirectory() as d:
        reg = registry(d, quotes, eid)
        yield HoldoutLedger(Path(d) / 'holdout.jsonl', reg).open(eid, quotes, config, 'Researcher', 'final test',
                                                                  at=T0 + timedelta(days=1))


class HoldoutLedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.q = generate(24)
        self.reg = registry(self.tmp.name, self.q, 'EXP-0901', 'EXP-0902')
        self.ledger = HoldoutLedger(Path(self.tmp.name) / 'holdout.jsonl', self.reg)

    def open(self, eid='EXP-0901', quotes=None, cfg=CFG, days=1):
        return self.ledger.open(eid, quotes or self.q, cfg, 'Researcher', 'final test', at=T0 + timedelta(days=days))

    def test_single_opening_then_evaluation(self):
        access = self.open()
        r = evaluate(self.q, config=CFG, holdout_access=access)
        self.assertTrue(r['holdout']['evaluated'])
        self.assertEqual(r['holdout']['opening_sha256'], access.opening_sha256)
        self.assertEqual(len(self.ledger.check()), 1)
        line = self.ledger.path.read_text()
        self.assertNotIn(self.q[-1].event_id, line)               # raw event ids are not stored

    def test_second_opening_by_same_experiment_is_refused(self):
        self.open()
        with self.assertRaisesRegex(HoldoutError, 'more than once'):
            self.open(days=2)

    def test_reusing_holdout_events_in_another_experiment_is_refused(self):
        self.open()
        with self.assertRaisesRegex(HoldoutError, 'already opened'):
            self.open('EXP-0902', days=2)
        overlapping = replace(CFG, holdout_events=3)              # a subset of the same newest events
        with self.assertRaisesRegex(HoldoutError, 'already opened'):
            self.open('EXP-0902', cfg=overlapping, days=2)

    def test_unregistered_completed_or_mismatched_experiments_cannot_open(self):
        with self.assertRaises(Exception):
            self.open('EXP-0999')                                 # unknown
        self.reg.propose(experiment('EXP-0903'), at=T0)
        with self.assertRaisesRegex(HoldoutError, 'proposed'):
            self.open('EXP-0903')
        self.reg.complete('EXP-0902', {'mae': 1.0}, False, 'abc123', 'none', at=T0 + timedelta(hours=2))
        with self.assertRaisesRegex(HoldoutError, 'completed'):
            self.open('EXP-0902')
        with self.assertRaisesRegex(HoldoutError, 'registered dataset'):
            self.open(quotes=generate(25))
        with self.assertRaisesRegex(HoldoutError, 'before the experiment was registered'):
            self.ledger.open('EXP-0901', self.q, CFG, 'Researcher', 'x', at=T0)
        with self.assertRaisesRegex(HoldoutError, 'evaluates it'):
            self.open(cfg=replace(CFG, evaluate_holdout=False))

    def test_evaluation_refuses_forged_or_mismatched_access(self):
        access = self.open()
        forged = replace(access, opening_sha256='0' * 64)
        with self.assertRaisesRegex(HoldoutError, 'does not match any recorded opening'):
            evaluate(self.q, config=CFG, holdout_access=forged)
        with self.assertRaisesRegex(HoldoutError, 'different'):
            evaluate(self.q, config=replace(CFG, penalty=0.5), holdout_access=access)
        with self.assertRaisesRegex(HoldoutError, 'recorded opening'):
            evaluate(self.q, config=CFG)

    def test_tampered_or_duplicated_ledger_lines_fail_the_check(self):
        self.open()
        raw = self.ledger.path.read_text()
        self.ledger.path.write_text(raw.replace('final test', 'other test'))
        with self.assertRaisesRegex(HoldoutError, 'hash'):
            self.ledger.check()
        self.ledger.path.write_text(raw)
        body = {k: v for k, v in json.loads(raw).items() if not k.startswith('_')}
        from crowdquant.chain import append_chained
        append_chained(self.ledger.path, [body])                  # a validly chained duplicate opening
        with self.assertRaisesRegex(HoldoutError, 'more than once'):
            self.ledger.check()

    def test_check_cross_references_the_experiment_registry(self):
        from crowdquant.chain import append_chained
        rec = {'kind': 'holdout_opening', 'experiment_id': 'EXP-0777', 'holdout_sha256': 'a' * 64,
               'event_sha256s': ['b' * 64], 'events': 1, 'dataset_sha256': 'c' * 64, 'config_sha256': 'd' * 64,
               'evidence_class': 'synthetic', 'opened_by': 'x', 'purpose': 'y', 'opened_at': T0.isoformat()}
        append_chained(self.ledger.path, [rec])
        with self.assertRaisesRegex(HoldoutError, 'without a registered experiment'):
            self.ledger.check()


if __name__ == '__main__':
    unittest.main()
