"""Runner activation blockers from the independent review of PR #32 (adversarial).

Finding 1: authorization did not bind the executable revision (a moved ref ran unreviewed code).
Finding 2: the GitHub lease was not renewed while running (a second worker could start the same task).
Both reproduced at 8f7ca45; see the PR #32 review response.
"""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import shutil
import subprocess
import threading
import time
import unittest
from ops import taskrunner as tr
from ops.github import FakeGitHub, GitHubError

HUMAN = 'researcher-login'


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def task(issue_body):
    return '```task\n' + json.dumps(issue_body) + '\n```\n'


@unittest.skipUnless(shutil.which('git'), 'git not available')
class RevisionBindingTests(unittest.TestCase):
    """Finding 1."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        root = Path(self.tmp.name)
        origin, self.repo = root / 'origin.git', root / 'clone'
        subprocess.run(['git', 'init', '-q', '--bare', '-b', 'main', str(origin)], check=True)
        subprocess.run(['git', 'clone', '-q', str(origin), str(self.repo)], check=True, capture_output=True)
        git(self.repo, 'config', 'user.email', 'test@example.invalid')
        git(self.repo, 'config', 'user.name', 'test')
        git(self.repo, 'checkout', '-q', '-b', 'main')
        (self.repo / 'crowdquant').mkdir()
        (self.repo / 'scripts').mkdir()
        (self.repo / 'crowdquant' / '__init__.py').write_text("VERSION = 'reviewed'\n")
        (self.repo / 'scripts' / 'run.py').write_text(
            "import os, crowdquant\nprint('VERSION', crowdquant.VERSION)\nprint('FILE', crowdquant.__file__)\n"
            "print('TOKEN', os.environ.get('GH_TOKEN'))\nprint('COMMIT', os.environ.get('CROWDQUANT_COMMIT'))\n")
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'reviewed')
        git(self.repo, 'push', '-q', 'origin', 'main')
        self.reviewed = git(self.repo, 'rev-parse', 'HEAD')
        self.gh = FakeGitHub()
        self.ex = tr.Executor('probe', ('{python}', 'scripts/run.py'), {}, True, worktree=True)
        self.cfg = tr.Config(repo='o/r', worker_id='w1', capabilities=frozenset({'cpu'}), executors={'probe': self.ex},
                             state_dir=root / 'state', authorization='comment', authorized_actors=(HUMAN,),
                             runner_actors=('runner-account',),
                             repo_dir=self.repo, heartbeat_seconds=1)

    def tearDown(self):
        self.tmp.cleanup()

    def advance(self, branch='main', text='unreviewed'):
        git(self.repo, 'checkout', '-q', '-B', branch)
        (self.repo / 'crowdquant' / '__init__.py').write_text(f"VERSION = '{text}'\n")
        git(self.repo, 'commit', '-qam', text)
        git(self.repo, 'push', '-q', '-f', 'origin', branch)
        return git(self.repo, 'rev-parse', 'HEAD')

    def authorized(self, n, spec, cfg=None):
        self.gh.add_issue(n, task(spec))
        digest = tr.authorization_digest(cfg or self.cfg, n, spec)
        self.gh.add_comment(n, HUMAN, f'/authorize sha256:{digest}')

    def output(self, n):
        return self.gh.notes[n][-1]['body']

    def test_moved_ref_does_not_change_what_runs(self):
        self.authorized(1, {'executor': 'probe', 'commit': self.reviewed})
        self.advance()                                               # main moves after authorization
        os.environ['GH_TOKEN'] = 'secret-for-test'
        try:
            self.assertEqual(tr.Runner(self.cfg, self.gh).run_once(), [(1, 'succeeded')])
        finally:
            del os.environ['GH_TOKEN']
        out = self.output(1)
        self.assertIn('VERSION reviewed', out)
        self.assertNotIn('unreviewed', out)
        self.assertIn(f'COMMIT {self.reviewed}', out)
        self.assertIn('TOKEN None', out)                             # secrets are not passed to tasks
        worktree = (self.cfg.state_dir / 'worktrees' / 'task-1').resolve()
        file_line = next(l for l in out.splitlines() if l.startswith('FILE'))
        self.assertIn(str(worktree), file_line)                     # imports come from the pinned checkout

    def test_refs_and_short_shas_are_not_accepted(self):
        for n, commit in ((1, 'main'), (2, 'origin/main'), (3, self.reviewed[:12]), (4, None),
                          (5, self.reviewed.upper())):
            spec = {'executor': 'probe', **({'commit': commit} if commit else {})}
            self.authorized(n, spec)
        r = tr.Runner(self.cfg, self.gh)
        self.assertEqual(r.run_once(), [])
        for n in range(1, 6):
            self.assertEqual(r.task(n)['state'], 'invalid')

    def test_unreviewed_or_missing_commit_fails_closed(self):
        side = self.advance('feature', 'side-branch')                # not contained in origin/main
        self.authorized(1, {'executor': 'probe', 'commit': side})
        self.authorized(2, {'executor': 'probe', 'commit': 'f' * 40})
        r = tr.Runner(self.cfg, self.gh)
        self.assertEqual(r.run_once(), [(1, 'revision_rejected')])
        self.assertEqual(r.run_once(), [(2, 'revision_rejected')])
        for n in (1, 2):
            self.assertEqual(r.task(n)['state'], 'failed')
            self.assertNotIn('VERSION', self.output(n))
        self.assertIn('not contained in origin/main', self.output(1))

    def test_checkout_mismatch_fails_closed(self):
        self.authorized(1, {'executor': 'probe', 'commit': self.reviewed})
        r = tr.Runner(self.cfg, self.gh)
        real = r._git

        def lying(*args, **kw):
            proc = real(*args, **kw)
            if args[:2] == ('rev-parse', 'HEAD'):
                proc.stdout = 'e' * 40 + '\n'
            return proc
        r._git = lying
        self.assertEqual(r.run_once(), [(1, 'revision_rejected')])
        self.assertIn('checkout mismatch', self.output(1))

    def test_executor_or_policy_change_voids_authorization(self):
        spec = {'executor': 'probe', 'commit': self.reviewed}
        self.authorized(1, spec)
        changed_ex = replace(self.cfg, executors={'probe': replace(self.ex, argv=('{python}', '-c', 'print(1)'))})
        r = tr.Runner(changed_ex, self.gh)
        self.assertEqual(r.run_once(), [])
        self.assertEqual(r.task(1)['state'], 'needs_authorization')
        looser = replace(self.cfg, max_timeout_seconds=7200, state_dir=self.cfg.state_dir.parent / 'other')
        r2 = tr.Runner(looser, self.gh)
        self.assertEqual(r2.run_once(), [])
        self.assertEqual(r2.task(1)['state'], 'needs_authorization')
        # Restoring exactly the authorized executor and policy makes the original authorization valid again.
        self.assertEqual(tr.Runner(self.cfg, self.gh).run_once(), [(1, 'succeeded')])

    def test_config_file_rules(self):
        root = Path(self.tmp.name)
        bad = {'base_ref': 'base_ref = "origin/main"\n',
               'unbound': '[executors.x]\nargv = ["{python}", "-V"]\nworktree = false\n',
               'signers_in_repo': f'allowed_signers = "{self.repo / "config" / "allowed_signers"}"\n'}
        for name, extra in bad.items():
            with self.subTest(name):
                cfg = root / f'{name}.toml'
                cfg.write_text(f'repo = "o/r"\nrepo_dir = "{self.repo}"\n' + extra)
                with self.assertRaises(tr.TaskError):
                    tr.load_config(cfg, state_dir=root / 's')


class LeaseTests(unittest.TestCase):
    """Finding 2: two workers with independent state directories sharing one GitHub."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.marks = self.root / 'marks.txt'
        code = (f"import time; f = open({str(self.marks)!r}, 'a'); f.write('start %f\\n' % time.time()); f.flush(); "
                "time.sleep(4); f.write('end %f\\n' % time.time())")
        slow = tr.Executor('slow', ('{python}', '-c', code), {}, True, worktree=False)
        self.gh = FakeGitHub()
        self.cfg = tr.Config(repo='o/r', worker_id='A', capabilities=frozenset({'cpu'}), executors={'slow': slow},
                             state_dir=self.root / 'A', authorization='comment', authorized_actors=(HUMAN,),
                             runner_actors=('runner-account',),
                             repo_dir=self.root, lease_minutes=0.03, heartbeat_seconds=0.1,
                             max_clock_skew_seconds=0, multi_worker=True)
        self.gh.add_issue(1, task({'executor': 'slow'}))
        self.gh.add_comment(1, HUMAN, '/authorize sha256:' + tr.authorization_digest(self.cfg, 1, {'executor': 'slow'}))

    def tearDown(self):
        self.tmp.cleanup()

    def worker_a(self, out):
        t = threading.Thread(target=lambda: out.setdefault('A', tr.Runner(self.cfg, self.gh).run_once()))
        t.start()
        return t

    def worker_b(self, **kw):
        return tr.Runner(replace(self.cfg, worker_id='B', state_dir=self.root / 'B', **kw), self.gh).run_once()

    def test_renewed_lease_blocks_second_worker_past_initial_expiry(self):
        out = {}
        a = self.worker_a(out)
        time.sleep(2.6)                                             # initial 1.8 s lease has expired
        out['B'] = self.worker_b()
        a.join()
        self.assertEqual(out['A'], [(1, 'succeeded')])
        self.assertEqual(out['B'], [])
        renewals = [n for n in tr.Runner(self.cfg, self.gh).claim_notes(self.gh.comments(1)) if n.get('renew')]
        self.assertGreaterEqual(len(renewals), 2)

    def test_failed_renewal_fences_before_anyone_else_can_start(self):
        real = self.gh.comment

        def flaky(number, text):
            if '"renew": true' in text:
                raise GitHubError('network timeout (outcome unknown)')
            return real(number, text)
        self.gh.comment = flaky
        out = {}
        a = self.worker_a(out)
        time.sleep(2.2)
        out['B'] = self.worker_b()                                  # A fenced at ~1.5 s; lease expired at 1.8 s
        a.join()
        self.assertEqual(out['A'], [(1, 'lease_lost')])
        lines = self.marks.read_text().split('\n')
        starts = [float(l.split()[1]) for l in lines if l.startswith('start')]
        ends = [l for l in lines if l.startswith('end')]
        self.assertEqual(len(starts), 2 if out['B'] else 1)
        self.assertFalse(ends)                                      # A was killed, never finished
        audit = [b for _, b in tr.read_chained(self.cfg.state_dir / 'audit.jsonl')[0]]
        self.assertTrue(any(e['event'] == 'fenced' for e in audit))
        if out['B']:
            fenced_at = tr.parse_iso(next(e['at'] for e in audit if e['event'] == 'fenced')).timestamp()
            self.assertLess(fenced_at, starts[1])                   # no overlapping execution

    def test_clock_skew_margin(self):
        other = tr.Runner(replace(self.cfg, worker_id='Z', state_dir=self.root / 'Z'), self.gh)
        other._claim_note(1, 'Z-claim')
        time.sleep(2.0)                                             # Z's lease expired 0.2 s ago by our clock
        self.assertEqual(self.worker_b(max_clock_skew_seconds=60), [])
        self.assertEqual(self.worker_b(max_clock_skew_seconds=0)[0][0], 1)

    def test_ambiguous_claim_failure_does_not_run_and_blocks_others(self):
        real = self.gh.comment

        def lands_then_fails(number, text):
            real(number, text)
            if 'crowdquant-claim' in text and '"claimed_at"' in text:
                raise GitHubError('502 after write')
        self.gh.comment = lands_then_fails
        self.assertEqual(tr.Runner(self.cfg, self.gh).run_once(), [])
        self.gh.comment = real
        self.assertEqual(self.worker_b(), [])                       # the landed claim still blocks B
        self.assertFalse(self.marks.exists())

    def test_single_worker_mode_refuses_foreign_claims(self):
        other = tr.Runner(replace(self.cfg, worker_id='Z', state_dir=self.root / 'Z'), self.gh)
        other._claim_note(1, 'Z-claim')
        other._claim_note(1, 'Z-claim', release=True)
        self.assertEqual(self.worker_b(multi_worker=False), [])
        self.assertEqual(self.worker_b(multi_worker=True)[0][0], 1)


if __name__ == '__main__':
    unittest.main()
