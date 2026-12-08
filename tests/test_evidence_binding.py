"""Can promotion evidence be fabricated or substituted? (issue #24)

Each test is an attack on the champion path. Before this change a caller-built
comparison dict was trusted, so tests 1 and 2 promoted a model on invented errors.
"""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import shutil
import subprocess
import unittest
from crowdquant import artifacts, integrity, signing
from crowdquant.chain import _digest
from crowdquant.governance import ExperimentRegistry, GovernanceError, ModelRecord, ModelRegistry, compare
from tests.test_governance import APPROVAL, BETTER, CHAMP, DATA, EXP, MODEL_SHA, at, evaluation, experiments, gate


def challenger(tmp, require_signed=False, signers=None, **kw):
    exps = experiments(tmp, **kw)
    models = ModelRegistry(Path(tmp) / 'm.jsonl', exps, allowed_signers=signers or Path(tmp) / 'none',
                           require_signed_approval=require_signed)
    models.add(ModelRecord('M1-v1', 'ridge', 'ask_60m', 'authorized_import', DATA, ('EXP-0100',), 'abc', 'card.md',
                           artifact_sha256=MODEL_SHA['M1-v1']), at=at(4))
    models.transition('M1-v1', 'candidate', at=at(4))
    models.transition('M1-v1', 'challenger', at=at(4))
    return models


class FabricationTests(unittest.TestCase):
    def test_invented_comparison_is_rejected(self):
        with TemporaryDirectory() as tmp:
            models = challenger(tmp, errors={'baseline:persistence': CHAMP, 'M1-v1': CHAMP})   # no real edge
            invented = compare({f'x{i}': [9.0] for i in range(40)}, {f'x{i}': [1.0] for i in range(40)},
                               'authorized_import')
            blockers = models.promotion_blockers('M1-v1', gate(comparison=invented))
            self.assertTrue(any('does not match' in b for b in blockers))
            self.assertTrue(any('verdict is inconclusive' in b for b in blockers))
            with self.assertRaises(GovernanceError):
                models.promote('M1-v1', gate(comparison=invented), APPROVAL)
            with self.assertRaises(GovernanceError):
                models.promote('M1-v1', gate(), APPROVAL)          # omitting it does not help

    def test_experiment_without_artifact_cannot_support_promotion(self):
        with TemporaryDirectory() as tmp:
            exps = ExperimentRegistry(Path(tmp) / 'e.jsonl')
            exps.propose(EXP, at=at(1))
            frozen = exps.register('EXP-0100', DATA, at=at(2))
            exps.complete('EXP-0100', {'mae': 1}, False, 'abc', 'limits', protocol=frozen, at=at(3))
            models = ModelRegistry(Path(tmp) / 'm.jsonl', exps, require_signed_approval=False)
            models.add(ModelRecord('M1-v1', 'ridge', 'ask_60m', 'authorized_import', DATA, ('EXP-0100',), 'a',
                                   'c.md', artifact_sha256=MODEL_SHA['M1-v1']), at=at(4))
            models.transition('M1-v1', 'candidate', at=at(4))
            models.transition('M1-v1', 'challenger', at=at(4))
            self.assertTrue(any('no registered evaluation artifact' in b
                                for b in models.promotion_blockers('M1-v1', gate())))


class SubstitutionTests(unittest.TestCase):
    def test_edited_errors_after_completion(self):
        with TemporaryDirectory() as tmp:
            models = challenger(tmp, errors={'baseline:persistence': CHAMP, 'M1-v1': CHAMP})
            path = Path(models.experiments.get('EXP-0100').evaluation_artifact['path'])
            body = json.loads(path.read_text())
            body['event_errors']['M1-v1'] = BETTER
            path.write_text(json.dumps(body))
            self.assertTrue(any('does not match its registered hash' in b
                                for b in models.promotion_blockers('M1-v1', gate())))
            self.assertTrue(integrity.check_artifacts(models.experiments.log.path))

    def test_artifact_from_another_experiment(self):
        with TemporaryDirectory() as tmp:
            exps = ExperimentRegistry(Path(tmp) / 'e.jsonl')
            other = replace(EXP, experiment_id='EXP-0200')
            for rec in (EXP, other):
                exps.propose(rec, at=at(1))
            frozen = {r.experiment_id: exps.register(r.experiment_id, DATA, at=at(2)) for r in (EXP, other)}
            foreign = evaluation(tmp, frozen['EXP-0200'], reg=exps)
            with self.assertRaises(GovernanceError):
                exps.complete('EXP-0100', {}, False, 'abc', 'limits', evaluation_artifact=foreign, at=at(3))

    def test_artifact_for_a_different_dataset_or_protocol(self):
        with TemporaryDirectory() as tmp:
            exps = ExperimentRegistry(Path(tmp) / 'e.jsonl')
            exps.propose(EXP, at=at(1))
            frozen = exps.register('EXP-0100', DATA, at=at(2))
            for name, fake in (('dataset', replace(frozen, dataset_sha256='e' * 64)),
                               ('protocol', replace(frozen, protocol_sha256='d' * 64))):
                with self.subTest(name):
                    path = Path(tmp) / f'{name}.json'
                    artifacts.write(path, artifacts.build(fake, ('baseline:persistence', None),
                                                          {'M1-v1': MODEL_SHA['M1-v1']},
                                                          {'baseline:persistence': CHAMP, 'M1-v1': BETTER}))
                    with self.assertRaises(GovernanceError):
                        exps.complete('EXP-0100', {}, False, 'abc', 'limits', evaluation_artifact=path, at=at(3))

    def test_different_model_version(self):
        with TemporaryDirectory() as tmp:
            models = challenger(tmp)
            models.add(ModelRecord('M1-v1b', 'ridge', 'ask_60m', 'authorized_import', DATA, ('EXP-0100',), 'a',
                                   'c.md', artifact_sha256='3' * 64), at=at(4))
            models.transition('M1-v1b', 'candidate', at=at(4))
            models.transition('M1-v1b', 'challenger', at=at(4))
            self.assertTrue(any('not a challenger in the evaluation artifact' in b
                                for b in models.promotion_blockers('M1-v1b', gate())))
        with TemporaryDirectory() as tmp:
            models = challenger(tmp, challengers={'M1-v1': '4' * 64})           # scored a different build
            self.assertTrue(any('different version' in b for b in models.promotion_blockers('M1-v1', gate())))

    def test_wrong_champion_in_artifact(self):
        with TemporaryDirectory() as tmp:
            models = challenger(tmp, champion=('baseline:naive_zero', None),
                                errors={'baseline:naive_zero': CHAMP, 'M1-v1': BETTER})
            self.assertTrue(any('baseline:persistence' in b for b in models.promotion_blockers('M1-v1', gate())))

    def test_artifacts_are_immutable(self):
        with TemporaryDirectory() as tmp:
            exps = ExperimentRegistry(Path(tmp) / 'e.jsonl')
            exps.propose(EXP, at=at(1))
            frozen = exps.register('EXP-0100', DATA, at=at(2))
            evaluation(tmp, frozen, reg=exps)
            with self.assertRaises(artifacts.ArtifactError):
                evaluation(tmp, frozen, errors={'baseline:persistence': CHAMP, 'M1-v1': CHAMP}, open_holdout=False)


class HoldoutBindingTests(unittest.TestCase):
    """Promotion evidence must come from a recorded opening of exactly the sealed holdout (#34, item 2)."""

    def blockers(self, **kw):
        with TemporaryDirectory() as tmp:
            models = challenger(tmp, **kw)
            return models.promotion_blockers('M1-v1', gate()), models

    def test_bound_evidence_passes(self):
        blockers, _ = self.blockers()
        self.assertEqual(blockers, [])

    def test_artifact_without_an_opening_is_blocked(self):
        blockers, _ = self.blockers(open_holdout=False)
        self.assertIn('evaluation artifact is not bound to a recorded holdout opening', blockers)

    def test_fabricated_opening_hash_is_blocked(self):
        blockers, _ = self.blockers(opening_sha='5' * 64)
        self.assertIn('holdout opening cited by the evaluation artifact is not in the ledger', blockers)

    def test_scoring_other_events_than_the_opened_holdout_is_blocked(self):
        # Opened d0..d39 (the real holdout) but reported errors on e0..e39 (for example development folds).
        blockers, _ = self.blockers(opened_events=[f'd{i}' for i in range(40)])
        self.assertIn('evaluation artifact events are not exactly the opened holdout events', blockers)
        blockers, _ = self.blockers(opened_events=[f'e{i}' for i in range(41)])          # a superset
        self.assertIn('evaluation artifact events are not exactly the opened holdout events', blockers)

    def test_tampered_ledger_blocks_promotion(self):
        with TemporaryDirectory() as tmp:
            models = challenger(tmp)
            path = Path(tmp) / 'holdout_openings.jsonl'
            path.write_text(path.read_text().replace('final holdout', 'something else'))
            self.assertTrue(any(b.startswith('holdout ledger rejected') for b in models.promotion_blockers(
                'M1-v1', gate())))

    def test_opening_of_another_experiment_is_blocked(self):
        from crowdquant.evidence import record_hash
        from crowdquant.holdout import HoldoutLedger
        with TemporaryDirectory() as tmp:
            exps = ExperimentRegistry(Path(tmp) / 'e.jsonl')
            other = replace(EXP, experiment_id='EXP-0200')
            exps.propose(other, at=at(1))
            exps.register('EXP-0200', DATA, at=at(2))
            line = HoldoutLedger(Path(tmp) / 'holdout_openings.jsonl', exps).record(
                'EXP-0200', sorted(CHAMP), DATA, '0' * 64, 'Researcher', 'other', at=at(2))
            models = challenger(tmp, reg=exps, open_holdout=False, opening_sha=record_hash(line))
            self.assertIn('holdout opening belongs to a different experiment or dataset',
                          models.promotion_blockers('M1-v1', gate()))

    def test_signed_subject_names_the_opening(self):
        with TemporaryDirectory() as tmp:
            subject = challenger(tmp).promotion_subject('M1-v1', gate())
        self.assertRegex(subject['holdout_opening_sha256'], '^[0-9a-f]{64}$')


class RegistryRewriteTests(unittest.TestCase):
    def rewrite(self, path, mutate):
        """Full rehash attack: edit a line and recompute every later chain hash."""
        import hashlib
        lines = [json.loads(x) for x in Path(path).read_text().splitlines()]
        running, out = hashlib.sha256(), []
        for d in lines:
            body = {k: v for k, v in d.items() if not k.startswith('_')}
            body = mutate(body)
            line = json.dumps({**body, '_prev_sha256': running.hexdigest(), '_sha256': _digest(body)},
                              sort_keys=True) + '\n'
            running.update(line.encode())
            out.append(line)
        Path(path).write_text(''.join(out))

    def test_rehashed_registry_and_truncation_fail_head_check(self):
        with TemporaryDirectory() as tmp:
            exps = experiments(tmp)
            path, heads = exps.log.path, Path(tmp) / 'HEADS.json'
            integrity.update(heads, [str(path)])
            self.assertEqual(integrity.check(heads, paths=[str(path)]), [])
            original = path.read_bytes()

            def swap(body):
                return {**body, 'evaluation_artifact': {**body['evaluation_artifact'], 'sha256': 'a' * 64}} \
                    if body.get('evaluation_artifact') else body
            self.rewrite(path, swap)
            ExperimentRegistry(path).all()                       # the rehashed chain itself still reads
            self.assertTrue(integrity.check(heads, paths=[str(path)]))
            self.assertFalse(integrity.is_prefix(original, path.read_bytes()))
            path.write_bytes(b''.join(original.splitlines(keepends=True)[:2]))     # truncation
            self.assertTrue(any('differs' in p for p in integrity.check(heads, paths=[str(path)])))
            self.assertTrue(integrity.is_prefix(path.read_bytes(), original))

    def test_committed_registries_match_heads(self):
        self.assertEqual(integrity.check(), [])


@unittest.skipUnless(shutil.which('ssh-keygen'), 'ssh-keygen not available')
class SignedApprovalTests(unittest.TestCase):
    """Ephemeral test keys only. A real approver key is never created or read by code or agents."""

    def keypair(self, tmp, name):
        key = Path(tmp) / name
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', name, '-f', str(key)], check=True)
        return key

    def sign(self, key, payload):
        msg = key.parent / f'{key.name}.msg'
        msg.write_bytes(signing.payload_bytes(payload))
        subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(key), '-n', signing.NAMESPACE, str(msg)],
                       check=True, capture_output=True)
        return (msg.parent / f'{msg.name}.sig').read_text()

    def setUp(self):
        self.tmp = TemporaryDirectory()
        tmp = self.tmp.name
        self.human = self.keypair(tmp, 'human')
        self.agent = self.keypair(tmp, 'agent')
        self.signers = Path(tmp) / 'allowed_signers'
        pub = (Path(tmp) / 'human.pub').read_text().split()
        self.signers.write_text(f'researcher namespaces="{signing.NAMESPACE}" {pub[0]} {pub[1]}\n')
        self.models = challenger(tmp, require_signed=True, signers=self.signers)
        self.approval = replace(APPROVAL, principal='researcher')

    def tearDown(self):
        self.tmp.cleanup()

    def payload(self, approval, g):
        return self.models.approval_payload('promote', approval, **self.models.promotion_subject('M1-v1', g))

    def test_unsigned_and_wrong_key_rejected(self):
        with self.assertRaises(GovernanceError):
            self.models.promote('M1-v1', gate(), self.approval)
        forged = replace(self.approval, signature=self.sign(self.agent, self.payload(self.approval, gate())))
        with self.assertRaises(GovernanceError):
            self.models.promote('M1-v1', gate(), forged)
        unknown = replace(forged, principal='agent')
        with self.assertRaises(GovernanceError):
            self.models.promote('M1-v1', gate(), unknown)

    def test_signature_bound_to_subject_and_statement(self):
        sig = self.sign(self.human, self.payload(self.approval, gate()))
        signed = replace(self.approval, signature=sig)
        with self.assertRaises(GovernanceError):                     # different statement than signed
            self.models.promote('M1-v1', gate(), replace(signed, statement='Something else'))
        with self.assertRaises(GovernanceError):                     # different gate than signed
            self.models.promote('M1-v1', gate(risk_review=True, evidence_refs=('other.md',)), signed)
        champion = self.models.promote('M1-v1', gate(), signed)
        self.assertTrue(champion.promotion['approval_authenticated'])
        self.assertEqual(champion.promotion['subject']['model_artifact_sha256'], MODEL_SHA['M1-v1'])

    def test_signature_cannot_be_reused_for_retirement(self):
        sig = self.sign(self.human, self.payload(self.approval, gate()))
        self.models.promote('M1-v1', gate(), replace(self.approval, signature=sig))
        with self.assertRaises(GovernanceError):
            self.models.retire_champion('M1-v1', replace(self.approval, signature=sig), 'withdrawn')

    # -- re-verification in CI (issue #34, item 1)
    def promoted(self):
        sig = self.sign(self.human, self.payload(self.approval, gate()))
        self.models.promote('M1-v1', gate(), replace(self.approval, signature=sig))
        return self.models.log.path

    def signers_with(self, *keys, options=''):
        path = Path(self.tmp.name) / f'signers_{len(keys)}_{abs(hash(options))}'
        lines = []
        for principal, key in keys:
            pub = (key.parent / f'{key.name}.pub').read_text().split()
            lines.append(f'{principal} namespaces="{signing.NAMESPACE}"{options} {pub[0]} {pub[1]}')
        path.write_text('\n'.join(lines) + '\n')
        return path

    def test_committed_signed_lines_reverify(self):
        self.assertEqual(integrity.verify_signed_lines(self.promoted(), self.signers), [])

    def test_agent_key_added_to_working_tree_fails_against_trusted_signers(self):
        rogue = self.signers_with(('researcher', self.human), ('agent', self.agent))   # agent edits the file
        other = Path(self.tmp.name) / 'agent_run'
        other.mkdir()
        models = challenger(str(other), require_signed=True, signers=rogue)
        approval = replace(APPROVAL, principal='agent')
        payload = models.approval_payload('promote', approval, **models.promotion_subject('M1-v1', gate()))
        models.promote('M1-v1', gate(), replace(approval, signature=self.sign(self.agent, payload)))
        self.assertEqual(integrity.verify_signed_lines(models.log.path, rogue), [])       # self-consistent
        problems = integrity.verify_signed_lines(models.log.path, self.signers)           # trusted base list
        self.assertTrue(problems and 'does not verify' in problems[0], problems)

    def test_unauthenticated_or_unsigned_champion_lines_fail(self):
        with TemporaryDirectory() as tmp:
            models = challenger(tmp, require_signed=False)
            models.promote('M1-v1', gate(), APPROVAL)
            problems = integrity.verify_signed_lines(models.log.path, self.signers)
            self.assertTrue(any('unauthenticated' in p for p in problems), problems)
        path = self.promoted()
        from crowdquant.chain import append_chained
        rec = json.loads(path.read_text().splitlines()[-1])
        body = {k: v for k, v in rec.items() if not k.startswith('_')}
        body['promotion'] = {}                                         # champion line written around the code
        append_chained(path, [{**body, 'model_id': 'M9-v9'}])
        problems = integrity.verify_signed_lines(path, self.signers)
        self.assertTrue(any('M9-v9' in p and 're-verifiable' in p for p in problems), problems)

    def test_edited_signed_fields_fail(self):
        path = self.promoted()
        from crowdquant.chain import append_chained, read_chained
        rows, _ = read_chained(path)
        last = dict(rows[-1][1])
        last['promotion'] = {**last['promotion'],
                             'approval_subject': {**last['promotion']['approval_subject'], 'model_id': 'M1-v2'}}
        tampered = Path(self.tmp.name) / 'tampered.jsonl'
        append_chained(tampered, [d for _, d in rows[:-1]] + [last])
        self.assertTrue(integrity.verify_signed_lines(tampered, self.signers))

    def test_retired_key_still_verifies_its_past_approvals_only(self):
        path = self.promoted()                                     # approved_at 2026-11-01
        retired = self.signers_with(('researcher', self.human), options=',valid-before="20261115"')
        self.assertEqual(integrity.verify_signed_lines(path, retired), [])
        early = self.signers_with(('researcher', self.human), options=',valid-before="20261015"')
        self.assertTrue(integrity.verify_signed_lines(path, early))
        removed = self.signers_with(('researcher', self.agent))
        self.assertTrue(integrity.verify_signed_lines(path, removed))

    def test_committed_allowed_signers_has_no_keys(self):
        self.assertEqual(signing.allowed_principals(signing.DEFAULT_ALLOWED_SIGNERS), [])


@unittest.skipUnless(shutil.which('git'), 'git not available')
class SignerChangeTests(unittest.TestCase):
    """A change to config/allowed_signers must be reviewed on its own (issue #34, item 1)."""

    def repo(self, tmp):
        def git(*a):
            subprocess.run(['git', '-C', tmp, *a], check=True, capture_output=True)
        git('init', '-q')
        git('-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-q', '--allow-empty', '-m', 'base')
        (Path(tmp) / 'config').mkdir()
        (Path(tmp) / 'config/allowed_signers').write_text('# none\n')
        git('add', '.')
        git('-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-q', '-m', 'signers')
        return git

    def in_repo(self, tmp):
        import os
        old = os.getcwd()
        os.chdir(tmp)
        self.addCleanup(os.chdir, old)

    def test_signer_change_alone_passes_with_other_files_fails(self):
        with TemporaryDirectory() as tmp:
            self.repo(tmp)
            self.in_repo(tmp)
            Path('config/allowed_signers').write_text('agent namespaces="x" ssh-ed25519 AAAA\n')
            self.assertEqual(integrity.check_signer_change('HEAD'), [])
            Path('models.jsonl').write_text('{}\n')                       # untracked files count too
            self.assertTrue(integrity.check_signer_change('HEAD'))
            Path('config/allowed_signers').write_text('# none\n# a reworded comment grants nothing\n')
            self.assertEqual(integrity.check_signer_change('HEAD'), [])   # comment-only edits may travel with code

    def test_trusted_signers_come_from_the_base_revision(self):
        with TemporaryDirectory() as tmp:
            self.repo(tmp)
            self.in_repo(tmp)
            Path('config/allowed_signers').write_text('agent namespaces="x" ssh-ed25519 AAAA\n')
            self.assertEqual(integrity._git_show('HEAD', integrity.SIGNERS), b'# none\n')
            self.assertTrue(any('cannot resolve' in p for p in integrity.check(
                heads_file=Path(tmp) / 'none.json', since='no-such-ref', paths=[])))


if __name__ == '__main__':
    unittest.main()
