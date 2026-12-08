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
import subprocess
import unittest
from ops import devloop, taskrunner as tr
from ops.github import FakeGitHub

HUMAN = 'researcher-login'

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
elif mode == 'envdump':
    keys = ['HOME', 'GIT_CONFIG_GLOBAL', 'GIT_CONFIG_NOSYSTEM', 'GH_TOKEN', 'GITHUB_TOKEN', 'SSH_AUTH_SOCK',
            'ANTHROPIC_API_KEY']
    with open(os.path.join(os.environ['HOME'], 'env.json'), 'w') as f:
        json.dump({k: os.environ.get(k) for k in keys}, f)
    commit('docs/note.md', 'fine\\n')
'''

CHECK = '''import pathlib, sys
bad = [str(p) for p in pathlib.Path('docs').rglob('*.md') if 'BAD' in p.read_text()]
print('validation', 'failed' if bad else 'passed', bad)
sys.exit(1 if bad else 0)
'''

MODES = 'good|bad|forbidden|outside|nocommit|dirty|slow|symlink|control|big|rewrite|envdump'


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


class Clock:
    def __init__(self):
        self.offset = timedelta()

    def __call__(self):
        return tr.now() + self.offset


@unittest.skipUnless(shutil.which('git'), 'git not available')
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
        for rel, text in (('scripts/mock_session.py', MOCK_SESSION), ('scripts/check.py', CHECK),
                          ('docs/README.md', 'docs\n'), ('ops/runner.py', 'policy = 1\n'),
                          ('crowdquant/__init__.py', '')):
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
                             retry_backoff_minutes=1, dev_validation=(('{python}', 'scripts/check.py'),),
                             dev_max_diff_lines=1000)

    def tearDown(self):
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
        env = json.loads((self.cfg.state_dir / 'homes' / 'task-1' / 'env.json').read_text())
        self.assertEqual(env['HOME'], str(self.cfg.state_dir / 'homes' / 'task-1'))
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
        self.assert_not_published('forbidden', 'ops/evil.py: forbidden path')

    def test_forbidden_path_even_if_authorized(self):
        # The spec cannot authorize a forbidden path: validate_spec rejects it before anything runs.
        spec = self.spec('forbidden', paths=['docs/', 'ops/'])
        with self.assertRaisesRegex(tr.TaskError, 'overlap forbidden paths'):
            tr.validate_spec(spec, self.cfg)
        ch = devloop.Changes(self.base, 'x', files=[('A', 'ops/evil.py', '000000', '100644')])
        self.assertIn('ops/evil.py: forbidden path', devloop.check_scope(ch, ['docs/', 'ops/'], self.cfg))

    def test_outside_authorized_scope(self):
        self.assert_not_published('outside', 'crowdquant/x.py: outside the authorized paths')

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


if __name__ == '__main__':
    unittest.main()
