"""Local task runner: authorization, claiming, locking, retries, budgets, recovery, audit (ops/)."""
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import shutil
import subprocess
import unittest
from crowdquant import signing
from crowdquant.chain import ChainError, read_chained
from ops import taskrunner as tr
from ops.github import RUNNER_MARK, FakeGitHub, GitHubError

HUMAN = 'researcher-login'


def body(executor='ok', **spec):
    return 'Run it.\n\n```task\n' + json.dumps({'executor': executor, **spec}) + '\n```\n'


def ex(name, code, params=None, enabled=True):
    return tr.Executor(name, ('{python}', '-c', code, *(f'{{{p}}}' for p in (params or {}))), params or {},
                       enabled, worktree=False)


EXECUTORS = {e.name: e for e in (
    ex('ok', "print('hello from task')"),
    ex('fail', 'import sys; sys.exit(3)'),
    ex('sleep', 'import time; time.sleep(30)'),
    ex('echo', 'import sys; print(sys.argv[1])', {'input': 'path'}),
    ex('disabled', "print('should never run')", enabled=False))}


class Clock:
    def __init__(self):
        self.offset = timedelta()

    def __call__(self):
        return tr.now() + self.offset


class RunnerTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.gh = FakeGitHub()
        self.clock = Clock()
        self.cfg = tr.Config(repo='o/r', worker_id='w1', capabilities=frozenset({'cpu'}), executors=EXECUTORS,
                             state_dir=Path(self.tmp.name) / 'state', authorization='comment',
                             authorized_actors=(HUMAN,), runner_actors=('runner-account',), repo_dir=Path(self.tmp.name),
                             retry_backoff_minutes=1,
                             heartbeat_seconds=1)

    def tearDown(self):
        self.tmp.cleanup()

    def runner(self, **kw):
        return tr.Runner(replace(self.cfg, **kw), self.gh, clock=self.clock)

    def authorize(self, n, author=HUMAN, cfg=None):
        digest = tr.authorization_digest(cfg or self.cfg, n, tr.parse_spec(self.gh.issues[n]['body']))
        self.gh.add_comment(n, author, f'/authorize sha256:{digest}')
        return digest


class AuthorizationTests(RunnerTestCase):
    def test_nothing_runs_without_authorization(self):
        self.gh.add_issue(1, body())
        r = self.runner()
        self.assertEqual(r.run_once(), [])
        self.assertEqual(r.task(1)['state'], 'needs_authorization')
        self.assertIn('agent:needs-authorization', self.gh.issues[1]['labels'])
        self.assertIn('Awaiting `/authorize sha256:', self.gh.notes[1][-1]['body'])

    def test_authorized_task_runs_once_and_is_audited(self):
        self.gh.add_issue(1, body())
        self.authorize(1)
        r = self.runner()
        self.assertEqual(r.run_once(), [(1, 'succeeded')])
        self.assertEqual(r.task(1)['state'], 'done')
        self.assertIn('agent:done', self.gh.issues[1]['labels'])
        self.assertIn('hello from task', self.gh.notes[1][-1]['body'])
        self.assertEqual(r.run_once(), [])                                    # never re-run
        events = [b['event'] for _, b in read_chained(r.audit_path)[0]]
        self.assertIn('start', events)
        self.assertIn('end', events)

    def test_only_authorized_actors_and_never_runner_comments(self):
        self.gh.add_issue(1, body())
        digest = self.authorize(1, author='someone-else')
        self.gh.add_comment(1, HUMAN, f'<!-- crowdquant-runner -->\n/authorize sha256:{digest}')
        r = self.runner()
        r.run_once()
        self.assertEqual(r.task(1)['state'], 'needs_authorization')
        with self.assertRaises(GitHubError):
            self.gh.comment(1, f'/authorize sha256:{digest}')                 # the runner cannot authorize

    def test_editing_the_spec_voids_authorization(self):
        self.gh.add_issue(1, body())
        self.authorize(1)
        self.gh.issues[1]['body'] = body('echo', params={'input': 'README.md'})
        r = self.runner()
        self.assertEqual(r.run_once(), [])
        self.assertEqual(r.task(1)['state'], 'needs_authorization')

    def test_revocation(self):
        self.gh.add_issue(1, body())
        self.authorize(1)
        self.gh.add_comment(1, HUMAN, '/revoke')
        r = self.runner()
        self.assertEqual(r.run_once(), [])
        self.assertEqual(r.task(1)['state'], 'needs_authorization')

    def test_invalid_specs(self):
        cases = {2: body('disabled'), 3: body('rm'), 4: body('echo', params={'input': '../secrets'}),
                 5: body('echo', params={'input': '/etc/passwd'}), 6: body('ok', budget={'timeout_seconds': 10**6}),
                 7: body('ok', shell='rm -rf /'), 8: 'no spec', 9: body('echo', params={'input': '--help'})}
        for n, b in cases.items():
            self.gh.add_issue(n, b)
            self.authorize(n) if '```task' in b and 'shell' not in b else None
        r = self.runner()
        self.assertEqual(r.run_once(), [])
        for n in cases:
            self.assertEqual(r.task(n)['state'], 'invalid', n)

    @unittest.skipUnless(shutil.which('ssh-keygen'), 'ssh-keygen not available')
    def test_signed_authorization(self):
        key = Path(self.tmp.name) / 'k'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True)
        signers = Path(self.tmp.name) / 'allowed'
        pub = (key.parent / 'k.pub').read_text().split()
        signers.write_text(f'researcher namespaces="{signing.NAMESPACE}" {pub[0]} {pub[1]}\n')
        self.gh.add_issue(1, body())
        r = self.runner(authorization='signed', allowed_signers=signers)
        digest = self.authorize(1, cfg=r.c)                                 # unsigned: not enough in signed mode
        self.assertEqual(r.run_once(), [])
        msg = Path(self.tmp.name) / 'payload'
        msg.write_bytes(signing.payload_bytes(tr.authorization_payload(r.c, 1, tr.parse_spec(body()))))
        subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(key), '-n', signing.NAMESPACE, str(msg)],
                       check=True, capture_output=True)
        sig = (Path(str(msg) + '.sig')).read_text()
        self.gh.add_comment(1, HUMAN, f'/authorize sha256:{digest}\nprincipal: researcher\n{sig}')
        self.assertEqual(r.run_once(), [(1, 'succeeded')])


class ExecutionTests(RunnerTestCase):
    def test_retry_limit(self):
        self.gh.add_issue(1, body('fail', budget={'max_attempts': 2}))
        self.authorize(1)
        r = self.runner()
        self.assertEqual(r.run_once(), [(1, 'failed')])
        self.assertEqual(r.task(1)['state'], 'retry_wait')
        self.assertEqual(r.run_once(), [])                                   # backoff not elapsed
        self.clock.offset += timedelta(minutes=5)
        self.assertEqual(r.run_once(), [(1, 'failed')])
        self.assertEqual(r.task(1)['state'], 'failed')
        self.assertEqual(r.task(1)['attempts'], 2)
        self.clock.offset += timedelta(hours=1)
        self.assertEqual(r.run_once(), [])

    def test_timeout_is_enforced(self):
        self.gh.add_issue(1, body('sleep', budget={'timeout_seconds': 1, 'max_attempts': 1}))
        self.authorize(1)
        r = self.runner()
        self.assertEqual(r.run_once(), [(1, 'timeout')])
        self.assertEqual(r.task(1)['state'], 'failed')

    def test_parameters_are_whole_arguments(self):
        self.gh.add_issue(1, body('echo', params={'input': 'a b;c'}))
        self.authorize(1)
        r = self.runner()
        self.assertEqual(r.run_once(), [(1, 'succeeded')])
        self.assertIn('a b;c', self.gh.notes[1][-1]['body'])

    def test_capabilities(self):
        self.gh.add_issue(1, body(requires=['gpu']))
        self.authorize(1)
        self.assertEqual(self.runner().run_once(), [])
        gpu = self.runner(worker_id='win-5090', capabilities=frozenset({'cpu', 'gpu'}),
                          state_dir=Path(self.tmp.name) / 'gpu-state')
        self.assertEqual(gpu.run_once(), [(1, 'succeeded')])

    def test_daily_budget(self):
        for n in (1, 2):
            self.gh.add_issue(n, body())
            self.authorize(n)
        r = self.runner(max_runs_per_day=1)
        self.assertEqual(r.run_once(), [(1, 'succeeded')])
        self.assertEqual(r.run_once(), [])
        self.clock.offset += timedelta(days=1, minutes=1)
        self.assertEqual(r.run_once(), [(2, 'succeeded')])


class OverlapTests(RunnerTestCase):
    def test_active_claim_by_another_worker_blocks(self):
        self.gh.add_issue(1, body())
        self.authorize(1)
        other = self.runner(worker_id='w2', state_dir=Path(self.tmp.name) / 'w2')
        other._claim_note(1, 'w2-claim')
        multi = dict(multi_worker=True)
        self.assertEqual(self.runner(**multi).run_once(), [])
        self.clock.offset += timedelta(minutes=31)                             # lease expired, within skew margin
        self.assertEqual(self.runner(**multi).run_once(), [])
        self.clock.offset += timedelta(minutes=5)                              # past expiry plus skew
        self.assertEqual(self.runner().run_once(), [])                           # single-worker mode still refuses
        self.assertEqual(self.runner(**multi).run_once(), [(1, 'succeeded')])

    def test_claim_race_earliest_wins(self):
        self.gh.add_issue(1, body())
        self.authorize(1)
        r = self.runner()
        gh, real = self.gh, FakeGitHub.comment

        def racing(number, text):
            if 'crowdquant-claim' in text and '"release"' not in text:
                gh.add_comment(number, 'runner-account', '<!-- crowdquant-runner -->\n<!-- crowdquant-claim ' +
                               json.dumps({'claim_id': 'w2-early', 'worker': 'w2', 'owner': 'w2:1', 'issue': number,
                                           'claimed_at': '2000-01-01T00:00:00Z',
                                           'lease_expires': tr.iso(tr.now() + timedelta(hours=1))}) + ' -->')
            real(gh, number, text)
        gh.comment = racing
        self.assertEqual(r.run_once(), [])
        self.assertIn('Lost the claim race', gh.notes[1][-1]['body'])
        self.assertEqual(r.task(1)['state'], 'authorized')

    def test_one_runner_per_state_directory_and_task_locks(self):
        r1, r2 = self.runner(), self.runner()
        self.assertTrue(r1.process_lock.acquire())
        with self.assertRaises(tr.TaskError):
            r2.run_once()
        r1.process_lock.release()
        lock = Path(self.tmp.name) / 'l.lock'
        a, b = tr.FileLock(lock, 'a', 60), tr.FileLock(lock, 'b', 60)
        self.assertTrue(a.acquire())
        self.assertFalse(b.acquire())
        data = json.loads(lock.read_text())
        lock.write_text(json.dumps({**data, 'heartbeat': 0}))                     # stale heartbeat
        self.assertTrue(b.acquire())
        with self.assertRaises(tr.TaskError):
            a.heartbeat()                                                       # a lost it

    def test_path_scopes(self):
        self.assertTrue(tr.paths_overlap(['crowdquant/'], ['crowdquant/replay.py']))
        self.assertFalse(tr.paths_overlap(['docs/'], ['crowdquant/']))
        self.assertTrue(tr.paths_overlap([], ['docs/']))


class RecoveryAndAuditTests(RunnerTestCase):
    def test_crash_recovery_requeues_with_attempt_counted(self):
        self.gh.add_issue(1, body(budget={'max_attempts': 2}))
        self.authorize(1)
        crashed = self.runner()
        crashed.sync()
        row = crashed.task(1)
        crashed.move(1, 'claimed', lease_owner='w1:999999', lease_expires=tr.iso(tr.now() + timedelta(hours=1)))
        crashed.move(1, 'running', attempts=1)
        r = self.runner()
        r.recover()
        self.assertEqual(r.task(1)['state'], 'retry_wait')
        self.assertEqual(r.task(1)['attempts'], 1)
        self.clock.offset += timedelta(minutes=5)
        self.assertEqual(r.run_once(), [(1, 'succeeded')])
        self.assertTrue(row)

    def test_foreign_task_recovered_only_after_lease_expiry(self):
        self.gh.add_issue(1, body(budget={'max_attempts': 1}))
        self.authorize(1)
        r = self.runner()
        r.sync()
        r.move(1, 'claimed', lease_owner='w9:1', lease_expires=tr.iso(tr.now() + timedelta(minutes=10)))
        r.recover()
        self.assertEqual(r.task(1)['state'], 'claimed')
        self.clock.offset += timedelta(minutes=11)
        r.recover()
        self.assertEqual(r.task(1)['state'], 'retry_wait')                    # claimed, never started: no attempt
        self.assertEqual(r.task(1)['attempts'], 0)

    def test_illegal_transition_and_audit_tamper(self):
        self.gh.add_issue(1, body())
        r = self.runner()
        r.sync()
        with self.assertRaises(tr.TaskError):
            r.move(1, 'done')
        lines = r.audit_path.read_text().splitlines()
        lines[0] = lines[0].replace('pass_start', 'transition').replace('discovered', 'done')
        r.audit_path.write_text('\n'.join(lines) + '\n')
        with self.assertRaises(ChainError):
            read_chained(r.audit_path)

    def test_committed_config_is_safe(self):
        cfg = tr.load_config('ops/runner.toml', state_dir=self.tmp.name)
        self.assertEqual(cfg.authorization, 'signed')
        self.assertTrue(cfg.require_reviewed_commit)
        self.assertFalse(cfg.multi_worker)
        self.assertTrue(all(e.worktree for e in cfg.executors.values()))
        self.assertNotIn(Path('.').resolve(), cfg.allowed_signers.resolve().parents)
        self.assertFalse(cfg.executors['claude_code'].enabled)
        self.assertTrue(cfg.runner_actors and cfg.task_authors)                # public repository
        self.assertNotIn('nas', json.dumps({k: str(v) for k, v in cfg.__dict__.items()}).lower())
        self.assertTrue(str(cfg.state_dir).startswith(os.path.expanduser('~')) or
                        str(cfg.state_dir).startswith(self.tmp.name))


class PublicRepositoryTests(RunnerTestCase):
    """Anyone can open issues and comment on a public repository (repository made public 2026-12-07)."""

    def forged_claim(self, n, author, expires_minutes=60, raw=None):
        note = raw or json.dumps({'claim_id': 'forged', 'worker': 'w9', 'owner': 'w9:1', 'issue': n,
                                  'claimed_at': '2026-01-01T00:00:00Z',
                                  'lease_expires': tr.iso(tr.now() + timedelta(minutes=expires_minutes))})
        self.gh.add_comment(n, author, f'{RUNNER_MARK}\n<!-- crowdquant-claim {note} -->',
                            created_at=tr.iso(tr.now()))

    def test_forged_claim_from_a_stranger_neither_blocks_nor_wins(self):
        self.gh.add_issue(1, body())
        self.authorize(1)
        self.forged_claim(1, 'stranger')
        r = self.runner()
        self.assertEqual(r.claim_notes(self.gh.comments(1)), [])
        self.assertEqual(r.run_once(), [(1, 'succeeded')])

    def test_claim_from_a_runner_login_still_blocks(self):
        self.gh.add_issue(1, body())
        self.authorize(1)
        self.forged_claim(1, 'runner-account')
        self.assertEqual(self.runner().run_once(), [])

    def test_malformed_claim_from_runner_login_fails_closed_for_one_lease(self):
        self.gh.add_issue(1, body())
        self.authorize(1)
        self.forged_claim(1, 'runner-account', raw='{"claim_id": "x"}')
        self.forged_claim(1, 'stranger', raw='{not json')                     # ignored, no crash
        r = self.runner()
        notes = r.claim_notes(self.gh.comments(1))
        self.assertEqual([n['worker'] for n in notes], ['?'])
        self.assertEqual(r.run_once(), [])
        self.clock.offset += timedelta(minutes=self.cfg.lease_minutes) + timedelta(
            seconds=self.cfg.max_clock_skew_seconds + 1)
        r2 = self.runner(multi_worker=True)
        self.assertEqual(r2.run_once(), [(1, 'succeeded')])

    def test_issue_by_untrusted_author_is_never_a_task(self):
        self.gh.add_issue(1, body(), author='stranger')
        self.authorize(1)                                                     # even if a human authorizes it
        r = self.runner()
        self.assertEqual(r.run_once(), [])
        self.assertEqual(r.task(1)['state'], 'invalid')
        self.assertIn('not a trusted task author', r.task(1)['last_error'])

    def test_runner_actors_are_required(self):
        with self.assertRaises(tr.TaskError):
            self.runner(runner_actors=())


def writer(name, code):
    e = ex(name, code, {'out': 'path'})
    return replace(e, artifacts=('out',))


class ArtifactTests(RunnerTestCase):
    """Result files leave the worktree only as small, hash-bound issue comments (issue #34, item 7)."""

    def run_writer(self, code, out='results/r.json'):
        execs = {**EXECUTORS, 'w': writer('w', code)}
        self.cfg = replace(self.cfg, executors=execs)
        self.gh.add_issue(1, body('w', params={'out': out}))
        self.authorize(1)
        return self.runner().run_once()

    WRITE = ("import sys, os, json; os.makedirs(os.path.dirname(sys.argv[1]), exist_ok=True); "
             "open(sys.argv[1], 'w').write(json.dumps(dict(ok=True)) + '\\n')")

    def test_result_is_posted_and_fetched_with_its_hash(self):
        self.assertEqual(self.run_writer(self.WRITE), [(1, 'succeeded')])
        meta, data = tr.fetch_artifact(self.gh.comments(1), ('runner-account',), 'results/r.json')
        self.assertEqual(json.loads(data), {'ok': True})
        self.assertEqual(meta['sha256'], __import__('hashlib').sha256(data).hexdigest())
        kept = Path(self.cfg.state_dir) / 'artifacts' / 'task-1' / 'attempt-1' / 'r.json'
        self.assertEqual(kept.read_bytes(), data)

    def test_tampered_or_foreign_artifacts_are_rejected(self):
        self.run_writer(self.WRITE)
        with self.assertRaises(tr.TaskError):                              # only runner logins count
            tr.fetch_artifact(self.gh.comments(1), ('someone-else',))
        note = next(c for c in self.gh.notes[1] if 'crowdquant-artifact' in c['body'])
        import base64
        forged = base64.b64encode(b'{"ok": false}\n').decode()
        note['body'] = tr._ARTIFACT.sub(lambda m: f'<!-- crowdquant-artifact {m.group(1)} {forged} -->', note['body'])
        with self.assertRaisesRegex(tr.TaskError, 'sha256'):
            tr.fetch_artifact(self.gh.comments(1), ('runner-account',))

    def test_missing_oversized_or_escaping_artifacts_fail_the_attempt(self):
        cases = {
            'missing': "pass",
            'oversized': "import sys, os; os.makedirs('results', exist_ok=True); open(sys.argv[1], 'w').write('x' * 50000)",
            'symlink': "import sys, os; os.makedirs('results', exist_ok=True); os.symlink('/etc/hosts', sys.argv[1])",
        }
        for label, code in cases.items():
            with self.subTest(label):
                self.tearDown()
                self.setUp()
                self.cfg = replace(self.cfg, max_attempts=1)
                self.assertEqual(self.run_writer(code), [(1, 'artifact_error')])
                self.assertFalse(any('crowdquant-artifact' in c['body'] for c in self.gh.notes[1]))

    def test_artifacts_must_name_path_parameters_and_bind_the_digest(self):
        a, b = writer('w', 'pass'), replace(writer('w', 'pass'), artifacts=())
        self.assertNotEqual(tr.executor_sha256(a), tr.executor_sha256(b))
        cfg = Path(self.tmp.name) / 'bad.toml'
        cfg.write_text('repo = "o/r"\nrunner_actors = ["r"]\n[executors.x]\nargv = ["{python}", "{n}"]\n'
                       'params = { n = "int" }\nartifacts = ["n"]\n')
        with self.assertRaisesRegex(tr.TaskError, 'path parameters'):
            tr.load_config(cfg, state_dir=self.tmp.name)

    def test_integer_ranges_bound_benchmark_parameters(self):
        e = tr.Executor('b', ('{python}', '{sims}'), {'sims': 'int:32000..8388608'}, True)
        self.assertEqual(tr.build_argv(e, {'sims': 1 << 20})[1], str(1 << 20))
        for bad in (1 << 30, 10, -1, True, '100000'):
            with self.assertRaises(tr.TaskError):
                tr.build_argv(e, {'sims': bad})
        cfg = tr.load_config('ops/runner.toml', state_dir=self.tmp.name)
        self.assertEqual(cfg.executors['benchmark'].params['sims'], 'int:32000..8388608')
        self.assertEqual(cfg.executors['benchmark'].artifacts, ('out',))



class PriorityTests(RunnerTestCase):
    def test_signed_priority_orders_work_and_is_validated(self):
        self.gh.add_issue(1, body('ok', priority='low'))
        self.gh.add_issue(2, body('ok'))
        self.gh.add_issue(3, body('ok', priority='high'))
        self.gh.add_issue(4, body('ok', priority='urgent'))
        for n in (1, 2, 3, 4):
            self.authorize(n)
        r = self.runner()
        r.sync()
        self.assertEqual([row['issue'] for row in r.runnable()], [3, 2, 1])
        self.assertIn('priority', r.task(4)['last_error'])
        self.assertEqual(r.run_once(), [(3, 'succeeded')])


class InboxTests(unittest.TestCase):
    def test_only_feedback_after_the_head_commit_and_not_runner_output(self):
        from ops.inbox import pending_feedback
        prs = [{'number': 32, 'title': 'Runner', 'head_committed_at': '2026-12-07T10:00:00Z', 'items': [
            {'kind': 'review', 'author': 'reviewer', 'at': '2026-12-07T11:00:00Z', 'body': 'Blocker: X', 'url': ''},
            {'kind': 'comment', 'author': 'reviewer', 'at': '2026-12-07T09:00:00Z', 'body': 'old', 'url': ''},
            {'kind': 'comment', 'author': 'bot', 'at': '2026-12-07T12:00:00Z', 'body': RUNNER_MARK + ' x', 'url': ''}]},
            {'number': 33, 'title': 'Worker', 'head_committed_at': '2026-12-07T13:00:00Z', 'items': []}]
        out = pending_feedback(prs)
        self.assertEqual([p['number'] for p in out], [32])
        self.assertEqual([i['body'] for i in out[0]['pending']], ['Blocker: X'])


class ClaudeExecutorPolicyTests(unittest.TestCase):
    """docs/claude_executor.md: disabled, and bounded if it is ever enabled."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ex = tr.load_config('ops/runner.toml', state_dir=self.tmp.name).executors['claude_code']

    def test_disabled_and_bounded(self):
        self.assertFalse(self.ex.enabled)
        self.assertTrue(self.ex.development)                 # its commits go through ops/devloop.py
        argv = list(self.ex.argv)
        for flag in ('--bare', '--strict-mcp-config', '--no-session-persistence', '--max-turns', '--max-budget-usd'):
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index('--permission-mode') + 1], 'dontAsk')
        self.assertEqual(argv[argv.index('--settings') + 1], 'ops/claude/settings.json')
        self.assertNotIn('bypassPermissions', argv)
        self.assertEqual(self.ex.params['max_turns'], 'int:1..40')
        self.assertEqual(self.ex.params['max_budget_usd'], 'int:1..10')
        with self.assertRaises(tr.TaskError):
            tr.build_argv(self.ex, {'prompt': 'x', 'max_turns': 500, 'max_budget_usd': 1})

    def test_settings_deny_credentials_push_and_network(self):
        cfg = json.loads(Path('ops/claude/settings.json').read_text())
        deny = set(cfg['permissions']['deny'])
        for rule in ('Read(~/.ssh/**)', 'Read(~/.crowdquant/**)', 'Read(~/.config/gh/**)', 'Bash(git push *)',
                     'Bash(gh *)', 'Bash(curl *)', 'WebFetch', 'Edit(./.github/**)', 'Edit(./ops/**)',
                     'Edit(./config/**)', 'Edit(./research/registry/**)'):
            self.assertIn(rule, deny)
        self.assertEqual(cfg['permissions']['defaultMode'], 'dontAsk')
        self.assertEqual(cfg['permissions']['disableBypassPermissionsMode'], 'disable')
        self.assertTrue(cfg['sandbox']['enabled'] and cfg['sandbox']['failIfUnavailable'])
        self.assertFalse(cfg['sandbox']['allowUnsandboxedCommands'])
        self.assertEqual(cfg['sandbox']['network']['allowedDomains'], [])
        allowed = cfg['permissions']['allow']
        self.assertFalse(any(a.startswith(('Bash(git push', 'Bash(gh', 'WebFetch')) for a in allowed))


if __name__ == '__main__':
    unittest.main()
