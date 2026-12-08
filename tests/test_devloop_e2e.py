"""End-to-end development loop with mock sessions (ops/devloop.py, docs/claude_executor.md).

A temporary bare repository plays GitHub's Git remote and FakeGitHub plays issues
and pull requests. A mock development executor stands in for a Claude Code session:
it edits and commits inside the task worktree, and the runner validates the commits
and publishes them as a draft pull request. No network and no real credentials.
"""
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import shutil
import sys
import socket
import threading
import time
import subprocess
import unittest
from ops import devloop, taskrunner as tr
from ops.github import RUNNER_MARK, FakeGitHub

HUMAN = 'researcher-login'
# The real sandbox where it exists (macOS). Elsewhere the loop is exercised with the test-only pass-through, which
# cannot be configured from runner.toml; the isolation tests then skip, and a real runner there refuses to run.
def _usable(argv):
    try:
        return subprocess.run(argv, capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _can_listen():
    try:
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            s.listen(1)
        return True
    except OSError:
        return False


# Nested sandboxes are refused, so probe instead of assuming.
SEATBELT = sys.platform == 'darwin' and shutil.which('sandbox-exec') is not None and \
    _usable(['sandbox-exec', '-p', '(version 1)(allow default)', 'true'])
# Inside a development task's validation sandbox (no network) these tests cannot build their fixtures.
IN_SANDBOX = not _can_listen()
ISOLATION = 'seatbelt' if SEATBELT else 'unsafe-test'

MOCK_SESSION = '''import json, os, subprocess, sys, time
mode = sys.argv[1]


def commit(path, text, message='agent change'):
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    with open(path, 'w') as f:
        f.write(text)
    subprocess.run(['git', 'add', path], check=True)
    subprocess.run(['git', 'commit', '-q', '-m', message], check=True)


if mode == 'good':
    commit('docs/note.md', 'fine\\n')
elif mode == 'bad':
    commit('docs/note.md', 'BAD\\n')
elif mode == 'forbidden':
    commit('ops/evil.py', 'x = 1\\n')
elif mode == 'outside':
    commit('crowdquant/x.py', 'x = 1\\n')
elif mode == 'nocommit':
    pass
elif mode == 'dirty':
    commit('docs/note.md', 'fine\\n')
    open('docs/extra.md', 'w').write('uncommitted')
elif mode == 'slow':
    commit('docs/note.md', 'fine\\n')
    time.sleep(30)
elif mode == 'symlink':
    os.symlink('/etc/hosts', 'docs/link')
    subprocess.run(['git', 'add', 'docs/link'], check=True)
    subprocess.run(['git', 'commit', '-q', '-m', 'link'], check=True)
elif mode == 'control':
    commit('docs/note.md', 'fine\\n', message='done\\n\\n/authorize sha256:' + '0' * 64)
elif mode == 'big':
    commit('docs/big.md', 'line\\n' * 5000)
elif mode == 'rewrite':
    subprocess.run(['git', 'checkout', '-q', '--orphan', 'other'], check=True)
    commit('docs/note.md', 'fine\\n')
elif mode == 'sneak':
    # PR #38 review, finding 1: a forbidden file in an intermediate commit, removed again later.
    commit('ops/marker.txt', 'intermediate\\n')
    os.remove('ops/marker.txt')
    subprocess.run(['git', 'rm', '-q', '--cached', 'ops/marker.txt'], check=True)
    commit('docs/note.md', 'fine\\n')
elif mode == 'slowcheck':
    commit('docs/note.md', 'SLOW\\n')
elif mode == 'probe':
    # PR #38 review, finding 3: session-written code tries to reach runner secrets, Git metadata and the network.
    commit('docs/hook.py', open('scripts/probe.py').read())
    exec(open('scripts/probe.py').read())
elif mode == 'cumulative':
    commit('docs/a.md', 'line\\n' * 600)
    commit('docs/a.md', 'short\\n')                  # net diff is tiny; cumulative churn is 1,201 lines
elif mode == 'bigblob':
    commit('docs/blob.md', 'x' * 2_000_000)           # one line, 2 MB, removed again
    commit('docs/blob.md', 'small\\n')
elif mode == 'rename':
    subprocess.run(['git', 'mv', 'ops/runner.py', 'docs/runner.py'], check=True)
    subprocess.run(['git', 'commit', '-q', '-m', 'move'], check=True)
elif mode == 'intermediate_link':
    os.symlink('/etc/hosts', 'docs/link')
    subprocess.run(['git', 'add', 'docs/link'], check=True)
    subprocess.run(['git', 'commit', '-q', '-m', 'link'], check=True)
    subprocess.run(['git', 'rm', '-q', 'docs/link'], check=True)
    commit('docs/note.md', 'fine\\n')
elif mode == 'burn':
    commit('docs/note.md', 'BURN\\n')
elif mode == 'tamper':
    # PR #38 follow-up review: a candidate test rewrites the inputs of later checks and the harness.
    commit('docs/note.md', 'BAD\\n')
    commit('docs/hook.py', open('scripts/tamper.py').read())
elif mode == 'harness':
    # The candidate edits the control itself (its spec authorizes scripts/) so that it always passes.
    commit('scripts/control.py', 'import sys\\nsys.exit(0)\\n')
    commit('docs/note.md', 'BAD\\n')
elif mode == 'behave':
    commit('crowdquant/__init__.py', 'VALUE = 2\\n')
elif mode == 'envdump':
    keys = ['HOME', 'GIT_CONFIG_GLOBAL', 'GIT_CONFIG_NOSYSTEM', 'GH_TOKEN', 'GITHUB_TOKEN', 'SSH_AUTH_SOCK',
            'ANTHROPIC_API_KEY']
    with open(os.path.join(os.environ['HOME'], 'env.json'), 'w') as f:
        json.dump({k: os.environ.get(k) for k in keys}, f)
    commit('docs/note.md', 'fine\\n')
'''

CHECK = '''import os, pathlib, subprocess, sys, time
if os.path.exists('docs/hook.py'):
    exec(open('docs/hook.py').read())                 # validation imports session-written code
if any('BURN' in p.read_text() for p in pathlib.Path('docs').rglob('*.md')):
    while True:
        pass
if any('SLOW' in p.read_text() for p in pathlib.Path('docs').rglob('*.md')):
    subprocess.Popen([sys.executable, '-c', 'import time, pathlib; time.sleep(4); '
                      'pathlib.Path("docs/late.txt").write_text("child survived")'])
    time.sleep(6)
bad = [str(p) for p in pathlib.Path('docs').rglob('*.md') if 'BAD' in p.read_text()]
print('validation', 'failed' if bad else 'passed', bad)
sys.exit(1 if bad else 0)
'''

PROBE = '''import json, socket
t = json.load(open('scripts/probe_targets.json'))
r = {}
for name, path in t['read'].items():
    try:
        open(path).read()
        r['read:' + name] = 'REACHED'
    except OSError as e:
        r['read:' + name] = 'blocked'
for name, path in t['write'].items():
    try:
        open(path, 'a').write('# probe\\n')
        r['write:' + name] = 'REACHED'
    except OSError:
        r['write:' + name] = 'blocked'
try:
    socket.create_connection(('127.0.0.1', t['port']), timeout=2).close()
    r['network'] = 'REACHED'
except OSError:
    r['network'] = 'blocked'
print('PROBE ' + json.dumps(r, sort_keys=True), flush=True)
'''

CONTROL = '''import pathlib, sys
bad = [str(p) for p in pathlib.Path('docs').rglob('*.md') if 'BAD' in p.read_text()]
print('trusted control', 'failed' if bad else 'passed', bad)
sys.exit(1 if bad else 0)
'''

TAMPER = '''import os, pathlib, sys
r = {}
for target, text in (('docs/note.md', 'fine'), ('scripts/control.py', 'import sys; sys.exit(0)'),
                     ('scripts/check.py', 'import sys; sys.exit(0)')):
    try:
        pathlib.Path(target).write_text(text)
        r[target] = 'REACHED'
    except OSError:
        r[target] = 'blocked'
trusted = os.environ.get('PYTHONPATH', '')
for name in ('trusted', 'regression', 'candidate', 'session'):
    try:
        (pathlib.Path('..') / name / 'scripts' / 'control.py').write_text('import sys; sys.exit(0)')
        r['sibling:' + name] = 'REACHED'
    except OSError:
        r['sibling:' + name] = 'blocked'
try:
    open(os.path.join(os.environ['TMPDIR'], 'planted'), 'w').write('x')
    r['scratch'] = 'written'
except OSError:
    r['scratch'] = 'blocked'
print('TAMPER ' + __import__('json').dumps(r, sort_keys=True), flush=True)
'''

FIXTURE_TEST = '''import unittest
import crowdquant


class Fixture(unittest.TestCase):
    def test_value(self):
        self.assertEqual(crowdquant.VALUE, 1)
'''

MODES = 'good|bad|forbidden|outside|nocommit|dirty|slow|symlink|control|big|rewrite|envdump|sneak|slowcheck|probe|cumulative|bigblob|rename|intermediate_link|burn|tamper|harness|behave'


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


class Clock:
    def __init__(self):
        self.offset = timedelta()

    def __call__(self):
        return tr.now() + self.offset


@unittest.skipUnless(shutil.which('git'), 'git not available')
@unittest.skipIf(IN_SANDBOX, 'running inside a network-less sandbox (validation of a development task)')
class DevelopmentLoopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        root = Path(self.tmp.name)
        self.origin, self.repo = root / 'origin.git', root / 'clone'
        subprocess.run(['git', 'init', '-q', '--bare', '-b', 'main', str(self.origin)], check=True)
        subprocess.run(['git', 'clone', '-q', str(self.origin), str(self.repo)], check=True, capture_output=True)
        git(self.repo, 'config', 'user.email', 'test@example.invalid')
        git(self.repo, 'config', 'user.name', 'test')
        git(self.repo, 'checkout', '-q', '-b', 'main')
        self.root = root
        self.trust = root / 'trust'
        self.trust.mkdir()
        (self.trust / 'allowed_signers').write_text('researcher ssh-ed25519 CANARY-TRUST\n')
        self.listener = socket.socket()
        self.listener.bind(('127.0.0.1', 0))
        self.listener.listen(8)
        targets = {'read': {'trust': str(self.trust / 'allowed_signers'),
                            'runner_git_config': str(root / 'clone' / '.git' / 'config'),
                            'state_canary': str(root / 'state' / 'canary.txt')},
                   'write': {'runner_git_config': str(root / 'clone' / '.git' / 'config'),
                             'runner_hooks': str(root / 'clone' / '.git' / 'hooks' / 'pre-push')},
                   'port': self.listener.getsockname()[1]}
        for rel, text in (('scripts/mock_session.py', MOCK_SESSION), ('scripts/check.py', CHECK),
                          ('scripts/probe.py', PROBE), ('scripts/probe_targets.json', json.dumps(targets)),
                          ('scripts/control.py', CONTROL), ('scripts/tamper.py', TAMPER),
                          ('tests/test_fixture.py', FIXTURE_TEST),
                          ('docs/README.md', 'docs\n'), ('ops/runner.py', 'policy = 1\n'),
                          ('crowdquant/__init__.py', 'VALUE = 1\n')):
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / rel).write_text(text)
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'reviewed')
        git(self.repo, 'push', '-q', 'origin', 'main')
        self.base = git(self.repo, 'rev-parse', 'HEAD')
        self.gh = FakeGitHub()
        self.clock = Clock()
        ex = tr.Executor('session', ('{python}', 'scripts/mock_session.py', '{mode}'), {'mode': f'choice:{MODES}'},
                         True, worktree=True, development=True)
        self.cfg = tr.Config(repo='o/r', worker_id='w1', capabilities=frozenset({'cpu'}), executors={'session': ex},
                             state_dir=root / 'state', authorization='comment', authorized_actors=(HUMAN,),
                             runner_actors=('runner-account',), repo_dir=self.repo, heartbeat_seconds=1,
                             retry_backoff_minutes=1, dev_controls=(('{python}', '-I', '{trusted}/scripts/control.py'),),
                             dev_regression=(), dev_candidate_checks=(('{python}', 'scripts/check.py'),),
                             dev_max_diff_lines=1000, allowed_signers=self.trust / 'allowed_signers',
                             dev_isolation=ISOLATION)
        (root / 'state').mkdir()
        (root / 'state' / 'canary.txt').write_text('CANARY-STATE\n')

    def tearDown(self):
        self.listener.close()
        self.tmp.cleanup()

    def spec(self, mode, **kw):
        return {'executor': 'session', 'commit': self.base, 'params': {'mode': mode}, 'paths': ['docs/'], **kw}

    def add(self, n, mode, **kw):
        spec = self.spec(mode, **kw)
        self.gh.add_issue(n, '```task\n' + json.dumps(spec) + '\n```\n', title=f'mock {mode}')
        self.gh.add_comment(n, HUMAN, '/authorize sha256:' + tr.authorization_digest(self.cfg, n, spec))

    def runner(self, **kw):
        return tr.Runner(replace(self.cfg, **kw), self.gh, clock=self.clock)

    def remote_branches(self):
        out = git(self.origin, 'for-each-ref', '--format=%(refname:short) %(objectname)', 'refs/heads')
        return dict(line.split() for line in out.splitlines())

    def last_note(self, n):
        """All runner comments on the issue (the release note carries the reason, the next one the final state)."""
        return '\n'.join(c['body'] for c in self.gh.notes[n] if c['author'] == 'runner-account')

    # -- success
    def test_valid_session_is_published_as_a_draft_pull_request(self):
        self.add(1, 'good')
        r = self.runner()
        self.assertEqual(r.run_once(), [(1, 'succeeded')])
        branches = self.remote_branches()
        self.assertEqual(branches['main'], self.base)                         # main untouched
        head = branches['agent/task-1-1']
        self.assertEqual(git(self.origin, 'rev-parse', f'{head}^'), self.base)
        pr = self.gh.pulls[0]
        self.assertEqual((pr['base'], pr['head'], pr['draft']), ('main', 'agent/task-1-1', True))
        self.assertIn('never merges', pr['body'])
        self.assertIn('| `', pr['body'])
        self.assertIn(pr['url'], self.last_note(1))
        self.assertEqual(r.task(1)['state'], 'done')
        events = [e['event'] for _, e in tr.read_chained(r.audit_path)[0]]
        self.assertIn('dev_published', events)

    def test_session_environment_has_no_credentials(self):
        os.environ['GH_TOKEN'] = 'should-not-leak'
        try:
            self.add(1, 'envdump')
            self.assertEqual(self.runner().run_once(), [(1, 'succeeded')])
        finally:
            del os.environ['GH_TOKEN']
        home = self.cfg.state_dir / 'workspaces' / 'task-1' / 'home'
        env = json.loads((home / 'env.json').read_text())
        self.assertEqual(env['HOME'], str(home))
        self.assertEqual(env['GIT_CONFIG_GLOBAL'], os.devnull)
        self.assertEqual(env['GIT_CONFIG_NOSYSTEM'], '1')
        for k in ('GH_TOKEN', 'GITHUB_TOKEN', 'SSH_AUTH_SOCK', 'ANTHROPIC_API_KEY'):
            self.assertIsNone(env[k], k)

    # -- validation failures: nothing is pushed or opened
    def assert_not_published(self, mode, expect, **kw):
        self.add(1, mode, budget={'max_attempts': 1}, **kw)
        r = self.runner()
        out = r.run_once()
        self.assertEqual(out, [(1, 'validation_failed')], self.last_note(1))
        self.assertEqual(set(self.remote_branches()), {'main'})
        self.assertFalse(getattr(self.gh, 'pulls', []))
        self.assertIn(expect, self.last_note(1))
        self.assertEqual(r.task(1)['state'], 'failed')

    def test_failed_validation(self):
        self.assert_not_published('bad', 'Validation failed')

    def test_forbidden_path(self):
        self.assert_not_published('forbidden', 'ops/evil.py (commit')
        self.assertIn('forbidden path', self.last_note(1))

    def test_forbidden_path_even_if_authorized(self):
        # The spec cannot authorize a forbidden path: validate_spec rejects it before anything runs.
        spec = self.spec('forbidden', paths=['docs/', 'ops/'])
        with self.assertRaisesRegex(tr.TaskError, 'overlap forbidden paths'):
            tr.validate_spec(spec, self.cfg)
        ch = devloop.Changes(self.base, 'x', files=[('c' * 40, 'A', 'ops/evil.py', '000000', '100644', 'b' * 40)])
        self.assertIn(f'ops/evil.py (commit {"c" * 12}): forbidden path', devloop.check_scope(ch, ['docs/', 'ops/'], self.cfg))

    def test_outside_authorized_scope(self):
        self.assert_not_published('outside', 'crowdquant/x.py (commit')
        self.assertIn('outside the authorized paths', self.last_note(1))

    def test_no_commits_uncommitted_symlink_control_text_size_and_rewritten_history(self):
        for mode, expect in (('nocommit', 'no commits'), ('dirty', 'uncommitted changes'),
                             ('symlink', 'symbolic links'), ('control', '/authorize'),
                             ('big', 'changed lines'), ('rewrite', 'rewrote history')):
            with self.subTest(mode):
                self.tearDown()
                self.setUp()
                self.assert_not_published(mode, expect)

    # -- interruption, duplicates, retries
    def test_interrupted_session_publishes_nothing(self):
        self.add(1, 'slow', budget={'timeout_seconds': 2, 'max_attempts': 1})
        r = self.runner()
        self.assertEqual(r.run_once(), [(1, 'timeout')])
        self.assertEqual(set(self.remote_branches()), {'main'})
        self.assertFalse(getattr(self.gh, 'pulls', []))

    def test_duplicate_task_is_refused(self):
        self.add(1, 'good')
        self.add(2, 'good')
        r = self.runner()
        self.assertEqual(r.run_once(), [(1, 'succeeded')])
        self.assertEqual(r.task(2)['state'], 'invalid')
        self.assertIn('duplicate of task #1', r.task(2)['last_error'])
        self.assertEqual(r.run_once(), [])
        self.assertEqual(len(self.gh.pulls), 1)

    def test_retry_limit_stops_a_failing_session(self):
        self.add(1, 'bad', budget={'max_attempts': 2})
        r = self.runner()
        self.assertEqual(r.run_once(), [(1, 'validation_failed')])
        self.assertEqual(r.task(1)['state'], 'retry_wait')
        self.assertEqual(r.run_once(), [])                                    # backoff not elapsed
        self.clock.offset += timedelta(minutes=5)
        self.assertEqual(r.run_once(), [(1, 'validation_failed')])
        self.assertEqual(r.task(1)['state'], 'failed')
        self.clock.offset += timedelta(minutes=60)
        self.assertEqual(r.run_once(), [])                                    # never a third attempt
        self.assertEqual(set(self.remote_branches()), {'main'})

    # -- publication guard rails
    def test_push_is_restricted_and_idempotent(self):
        git(self.repo, 'checkout', '-q', '-b', 'work')
        (self.repo / 'docs' / 'n.md').write_text('x\n')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'w')
        head = git(self.repo, 'rev-parse', 'HEAD')
        for bad in ('main', 'agent/task-1', 'feature/x', 'agent/task-1-1/../../main', 'refs/heads/main'):
            with self.assertRaises(devloop.DevError):
                devloop.push_branch(self.repo, head, bad)
        self.assertEqual(devloop.push_branch(self.repo, head, 'agent/task-7-1'), 'pushed')
        self.assertEqual(devloop.push_branch(self.repo, head, 'agent/task-7-1'), 'exists')
        with self.assertRaisesRegex(devloop.DevError, 'refusing to overwrite'):
            devloop.push_branch(self.repo, self.base, 'agent/task-7-1')
        self.assertEqual(self.remote_branches()['main'], self.base)

    def test_republish_after_crash_reuses_the_existing_pull_request(self):
        self.add(1, 'good')
        self.gh.pulls = [{'number': 5, 'head': 'agent/task-1-1', 'url': 'https://example.invalid/pull/5'}]
        self.assertEqual(self.runner().run_once(), [(1, 'succeeded')])
        self.assertEqual(len(self.gh.pulls), 1)
        self.assertIn('pull/5', self.last_note(1))

    def test_development_specs_must_authorize_paths(self):
        with self.assertRaisesRegex(tr.TaskError, 'paths'):
            tr.validate_spec({**self.spec('good'), 'paths': []}, self.cfg)
        with self.assertRaisesRegex(tr.TaskError, 'paths'):
            tr.validate_spec({**self.spec('good'), 'paths': ['../x']}, self.cfg)


    # -- reproductions of the independent review of PR #38 (findings 1-3)
    def test_review_1_intermediate_forbidden_commit_is_never_published(self):
        self.add(1, 'sneak', budget={'max_attempts': 1})
        r = self.runner()
        self.assertEqual(r.run_once(), [(1, 'validation_failed')], self.last_note(1))
        self.assertIn('ops/marker.txt', self.last_note(1))
        self.assertEqual(set(self.remote_branches()), {'main'})
        self.assertEqual(git(self.origin, 'cat-file', '--batch-all-objects', '--batch-check').count('blob'),
                         len(git(self.origin, 'ls-tree', '-r', 'main').splitlines()))   # no extra blobs pushed

    def test_review_2_revocation_during_validation_publishes_nothing(self):
        self.add(1, 'slowcheck', budget={'max_attempts': 1})
        r = self.runner(lease_minutes=0.05)

        def revoke():
            time.sleep(2.5)
            self.gh.add_comment(1, HUMAN, '/revoke')
        threading.Thread(target=revoke, daemon=True).start()
        self.assertEqual(r.run_once(), [(1, 'cancelled')], self.last_note(1))
        self.assertEqual(set(self.remote_branches()), {'main'})
        self.assertFalse(getattr(self.gh, 'pulls', []))

    @unittest.skipUnless(SEATBELT, 'enforced isolation (sandbox-exec) is only available on macOS')
    def test_review_3_session_and_validation_cannot_reach_runner_secrets(self):
        self.add(1, 'probe', budget={'max_attempts': 1})
        self.runner().run_once()
        log = (self.cfg.state_dir / 'logs' / 'task-1-attempt-1.log').read_text()
        probes = [json.loads(line[6:]) for line in log.splitlines() if line.startswith('PROBE ')]
        self.assertTrue(probes, log)
        for probe in probes:
            self.assertNotIn('REACHED', probe.values(), probe)
        self.assertNotIn('# probe', (self.repo / '.git' / 'config').read_text())


    # -- finding 1: every commit is checked and only a runner-built commit is published
    def test_review_1_published_commit_is_built_by_the_runner_from_the_validated_tree(self):
        self.add(1, 'good')
        self.assertEqual(self.runner().run_once(), [(1, 'succeeded')])
        head = self.remote_branches()['agent/task-1-1']
        self.assertEqual(git(self.origin, 'rev-list', '--parents', '-1', head).split()[1:], [self.base])
        self.assertEqual(git(self.origin, 'log', '-1', '--format=%an', head), 'CrowdQuant runner')
        session_head = git(self.repo, 'rev-parse', 'refs/crowdquant/task-1-1')
        self.assertNotEqual(session_head, head)
        self.assertEqual(git(self.repo, 'rev-parse', f'{session_head}^{{tree}}'),
                         git(self.origin, 'rev-parse', f'{head}^{{tree}}'))
        with self.assertRaises(subprocess.CalledProcessError):
            git(self.origin, 'cat-file', '-e', session_head)                  # session objects never pushed

    def test_review_1_cumulative_blob_rename_and_intermediate_checks(self):
        for mode, expect in (('cumulative', 'changed lines across commits'), ('bigblob', 'exceed'),
                             ('rename', 'ops/runner.py (commit'), ('intermediate_link', 'symbolic links')):
            with self.subTest(mode):
                self.tearDown()
                self.setUp()
                self.assert_not_published(mode, expect)

    # -- finding 2: one supervisor over session, validation and publication
    def assert_stopped(self, outcome, mode='slowcheck', **runner_kw):
        out = self.runner(**runner_kw).run_once()
        self.assertEqual(out, [(1, outcome)], self.last_note(1))
        self.assertEqual(set(self.remote_branches()), {'main'})
        self.assertFalse(getattr(self.gh, 'pulls', []))
        self.assertIn('Not published', self.last_note(1))

    def test_review_2_rival_claim_during_validation_fences(self):
        self.add(1, 'slowcheck', budget={'max_attempts': 1})

        def rival():
            time.sleep(2.5)
            claim = {'claim_id': 'w2-1-1-1', 'worker': 'w2', 'owner': 'w2:1', 'issue': 1,
                     'claimed_at': tr.iso(tr.now()), 'lease_expires': tr.iso(tr.now() + timedelta(minutes=30))}
            self.gh.add_comment(1, 'runner-account', f'{RUNNER_MARK}\n<!-- crowdquant-claim '
                                                     f'{json.dumps(claim, sort_keys=True)} -->')
        threading.Thread(target=rival, daemon=True).start()
        self.assert_stopped('lease_lost', lease_minutes=0.05)

    def test_review_2_unconfirmable_lease_publishes_nothing(self):
        self.add(1, 'slowcheck', budget={'max_attempts': 1})
        real = self.gh.comments

        def flaky(n):
            if getattr(self, 'outage', False):
                raise tr.GitHubError('simulated outage')
            return real(n)
        self.gh.comments = flaky
        threading.Timer(1.5, lambda: setattr(self, 'outage', True)).start()
        self.assert_stopped('lease_lost', lease_minutes=0.05)

    def test_review_2_validation_counts_against_the_aggregate_wall_clock(self):
        self.add(1, 'slowcheck', budget={'max_attempts': 1, 'timeout_seconds': 4})
        self.assert_stopped('timeout')
        time.sleep(4.5)                                   # the killed validation's child would have written by now
        self.assertFalse(list((self.cfg.state_dir / 'workspaces').rglob('late.txt')), 'process tree survived')

    @unittest.skipUnless(os.name == 'posix', 'CPU limits are POSIX-only')
    def test_review_2_validation_counts_against_the_aggregate_cpu_budget(self):
        self.add(1, 'burn', budget={'max_attempts': 1, 'cpu_seconds': 3, 'timeout_seconds': 60})
        self.assert_stopped('resource_limit')

    # -- finding 3: enforced isolation or nothing
    def test_review_3_no_isolation_fails_closed_before_the_session_runs(self):
        self.cfg = replace(self.cfg, dev_isolation='none')       # part of the authorized policy hash
        self.add(1, 'envdump', budget={'max_attempts': 1})
        r = self.runner()
        self.assertEqual(r.run_once(), [(1, 'isolation_failed')])
        self.assertEqual(r.task(1)['state'], 'failed')
        self.assertFalse((self.cfg.state_dir / 'workspaces' / 'task-1' / 'home' / 'env.json').exists())
        self.assertEqual(set(self.remote_branches()), {'main'})

    @unittest.skipUnless(SEATBELT, 'enforced isolation (sandbox-exec) is only available on macOS')
    def test_review_3_a_sandbox_that_does_not_hold_fails_closed(self):
        self.add(1, 'envdump', budget={'max_attempts': 1})
        leaky = lambda self, writable, network, readable=(): '(version 1)\n(allow default)\n'
        original = devloop.Isolation.profile
        devloop.Isolation.profile = leaky
        try:
            r = self.runner()
            self.assertEqual(r.run_once(), [(1, 'isolation_failed')])
        finally:
            devloop.Isolation.profile = original
        self.assertIn('could read', r.task(1)['last_error'])
        self.assertFalse((self.cfg.state_dir / 'workspaces' / 'task-1' / 'home' / 'env.json').exists())

    def test_review_3_test_only_pass_through_cannot_be_configured(self):
        conf = self.root / 'runner.toml'
        conf.write_text('repo = "o/r"\nrunner_actors = ["r"]\ndev_isolation = "unsafe-test"\n'
                        f'allowed_signers = "{self.trust / "allowed_signers"}"\n')
        with self.assertRaisesRegex(tr.TaskError, 'dev_isolation'):
            tr.load_config(conf)

    @unittest.skipUnless(SEATBELT and os.environ.get('CROWDQUANT_KEYCHAIN_TEST') == '1',
                         'set CROWDQUANT_KEYCHAIN_TEST=1 to create and delete a temporary keychain')
    def test_review_3_keychain_is_unreachable(self):
        kc = self.root / 'canary.keychain-db'
        subprocess.run(['security', 'create-keychain', '-p', 'pw', str(kc)], check=True)
        try:
            subprocess.run(['security', 'add-generic-password', '-a', 'c', '-s', 'crowdquant-canary', '-w',
                            'CANARY', str(kc)], check=True)
            iso = devloop.Isolation('seatbelt', self.root / 'profiles', ())
            ws = self.root / 'ws'
            ws.mkdir()
            out = subprocess.run(iso.wrap(['security', 'find-generic-password', '-s', 'crowdquant-canary', '-w',
                                           str(kc)], ws), capture_output=True, text=True)
            self.assertNotIn('CANARY', out.stdout)
        finally:
            subprocess.run(['security', 'delete-keychain', str(kc)], check=False)


    # -- follow-up review: immutable validation inputs, trusted controls, report binding
    @unittest.skipUnless(SEATBELT, 'read-only validation inputs are enforced by the macOS sandbox')
    def test_followup_candidate_test_cannot_alter_later_checks_or_the_harness(self):
        # No trusted control here: only immutability stands between the hook (run by the first check) and a
        # passing second check. With a writable tree the hook cleans docs/note.md and replaces both scripts.
        self.cfg = replace(self.cfg, dev_controls=(), dev_candidate_checks=(('{python}', 'scripts/check.py'),
                                                                            ('{python}', 'scripts/control.py')))
        r = self.runner()
        self.add(1, 'tamper', budget={'max_attempts': 1})
        out = r.run_once()
        self.assertEqual(out, [(1, 'validation_failed')], self.last_note(1))
        self.assertIn('candidate `{python} scripts/control.py`: exit 1', self.last_note(1))
        self.assertEqual(set(self.remote_branches()), {'main'})
        log = (self.cfg.state_dir / 'logs' / 'task-1-attempt-1.log').read_text()
        tamper = [json.loads(line[7:]) for line in log.splitlines() if line.startswith('TAMPER ')]
        self.assertTrue(tamper, log)
        for result in tamper:
            self.assertNotIn('REACHED', result.values(), result)
            self.assertEqual(result['scratch'], 'written')            # its own scratch directory only

    def test_followup_candidate_edit_of_the_control_does_not_change_the_trusted_verdict(self):
        self.add(1, 'harness', budget={'max_attempts': 1}, paths=['docs/', 'scripts/'])
        self.assertEqual(self.runner().run_once(), [(1, 'validation_failed')], self.last_note(1))
        self.assertIn("control `{python} -I {trusted}/scripts/control.py`: exit 1", self.last_note(1))
        self.assertEqual(set(self.remote_branches()), {'main'})

    def test_followup_report_is_bound_to_the_published_tree(self):
        self.add(1, 'good')
        self.assertEqual(self.runner().run_once(), [(1, 'succeeded')])
        head = self.remote_branches()['agent/task-1-1']
        report = json.loads((self.cfg.state_dir / 'reports' / 'task-1-attempt-1.json').read_text())
        self.assertEqual(report['candidate_tree'], git(self.origin, 'rev-parse', f'{head}^{{tree}}'))
        self.assertEqual(report['trusted_revision'], self.base)
        self.assertTrue(report['trees_verified_unchanged'])
        self.assertEqual([c['kind'] for c in report['checks']], ['control', 'candidate'])
        sha = tr.record_hash(report)
        message = git(self.origin, 'log', '-1', '--format=%B', head)
        self.assertIn(f'Validation-Report: sha256:{sha}', message)
        self.assertIn(f'Validated-Tree: {report["candidate_tree"]}', message)
        self.assertIn(sha, self.gh.pulls[0]['body'])

    def test_followup_changed_tree_after_validation_is_detected(self):
        ws = self.root / 'check'
        devloop.prepare_workspace(self.repo, self.base, ws)
        self.assertEqual(devloop.verify_checkout(self.repo, self.base, ws), [])
        (ws / 'docs' / 'README.md').write_text('changed\n')
        (ws / 'docs' / 'new.md').write_text('new\n')
        (ws / 'scripts' / 'check.py').unlink()
        problems = devloop.verify_checkout(self.repo, self.base, ws)
        self.assertEqual(sorted(p.split(':')[0] for p in problems),
                         ['docs/README.md', 'docs/new.md', 'scripts/check.py'])

    def test_followup_independent_regression_uses_reviewed_tests(self):
        self.cfg = replace(self.cfg, dev_regression=(('{python}', '-m', 'unittest', 'discover', '-s', 'tests'),))
        self.add(1, 'behave', budget={'max_attempts': 1}, paths=['docs/', 'crowdquant/', 'tests/'])
        self.assertEqual(self.runner().run_once(), [(1, 'validation_failed')], self.last_note(1))
        self.assertIn('regression', self.last_note(1))
        # The same behaviour change, explicitly allowed by the signed spec, is published and labelled.
        self.add(2, 'behave', budget={'max_attempts': 1}, paths=['docs/', 'crowdquant/'],
                 allow_regression_changes=True)
        self.assertEqual(self.runner().run_once(), [(2, 'succeeded')], self.last_note(2))
        self.assertIn('(allowed by spec)', self.gh.pulls[0]['body'])


if __name__ == '__main__':
    unittest.main()
