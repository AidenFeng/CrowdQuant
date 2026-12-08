"""Activation preflight (ops/preflight.py): read-only, fails closed on unsafe configuration."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import shutil
import sys
import subprocess
import unittest
from ops import preflight, taskrunner as tr


def ok_run(*a, **k):
    return subprocess.CompletedProcess(a, 0, 'abc\n', '')


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        root = Path(self.tmp.name)
        self.repo = root / 'repo'
        self.repo.mkdir()
        self.signers = root / 'trust' / 'allowed_signers'
        self.signers.parent.mkdir()
        self.signers.write_text('researcher ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExample\n')
        os.chmod(self.signers, 0o644)
        self.conf = root / 'runner.local.toml'
        self.conf.write_text('')
        os.chmod(self.conf, 0o600)
        self.cfg = tr.Config(repo='o/r', worker_id='mac-mini', capabilities=frozenset({'cpu'}),
                             executors={'claude_code': tr.Executor('claude_code', ('claude',), {}, False,
                                                                   development=True)},
                             state_dir=root / 'state', authorized_actors=('researcher',),
                             runner_actors=('runner-bot',), allowed_signers=self.signers, repo_dir=self.repo)

    def tearDown(self):
        self.tmp.cleanup()

    def results(self, cfg=None, **kw):
        kw.setdefault('gh_login', 'runner-bot')
        kw.setdefault('isolation', [])
        return {n: (s, d) for s, n, d in preflight.check(cfg or self.cfg, self.conf, run=ok_run, **kw)}

    def test_good_configuration_passes(self):
        r = self.results()
        self.assertEqual([n for n, (s, _) in r.items() if s != 'ok'], [], r)
        self.assertEqual(preflight.report(list((s, n, d) for n, (s, d) in r.items()))[1], 0)

    def test_failures(self):
        cases = [
            (replace(self.cfg, authorization='comment'), 'authorization mode'),
            (replace(self.cfg, allowed_signers=self.repo / 'allowed_signers'), 'approver key'),
            (replace(self.cfg, state_dir=Path('/Volumes/nas/runner')), 'state on local disk'),
            (replace(self.cfg, state_dir=Path('//server/share/runner')), 'state on local disk'),
            (replace(self.cfg, state_dir=self.repo / '.state'), 'state outside repository'),
            (replace(self.cfg, multi_worker=True), 'single worker'),
            (replace(self.cfg, require_reviewed_commit=False), 'reviewed commits only'),
            (replace(self.cfg, executors={'claude_code': replace(self.cfg.executors['claude_code'], enabled=True)}),
             'development executors disabled'),
        ]
        for cfg, name in cases:
            with self.subTest(name):
                self.assertEqual(self.results(cfg)[name][0], 'fail')

    def test_signers_inside_repository_or_writable_fail(self):
        inside = self.repo / 'allowed_signers'
        inside.write_text(self.signers.read_text())
        self.assertEqual(self.results(replace(self.cfg, allowed_signers=inside))
                         ['allowed_signers outside repository'][0], 'fail')
        if os.name != 'nt':
            os.chmod(self.signers, 0o666)
            self.assertEqual(self.results()['allowed_signers permissions'][0], 'fail')

    def test_empty_signers_fail(self):
        self.signers.write_text('# no keys yet\n')
        self.assertEqual(self.results()['approver key'][0], 'fail')

    def test_wrong_github_login_fails_and_offline_skips(self):
        self.assertEqual(self.results(gh_login='someone-else')['runner GitHub login'][0], 'fail')
        self.assertNotIn('runner GitHub login', self.results(offline=True))

    def test_shared_identity_is_a_warning(self):
        r = self.results(replace(self.cfg, runner_actors=('researcher',)), gh_login='researcher')
        self.assertEqual(r['separate runner identity'][0], 'warn')

    def test_unresolvable_reviewed_ref_fails(self):
        bad = lambda *a, **k: subprocess.CompletedProcess(a, 1, '', '')
        r = {n: s for s, n, _ in preflight.check(self.cfg, self.conf, offline=True, run=bad, isolation=[])}
        self.assertEqual(r['reviewed_ref resolves'], 'fail')

    def test_development_isolation_fails_closed(self):
        broken = ['sandboxed code could read a runner resource']
        self.assertEqual(self.results(isolation=broken)['development isolation'][0], 'warn')
        enabled = replace(self.cfg, executors={'claude_code': replace(self.cfg.executors['claude_code'], enabled=True)})
        self.assertEqual(self.results(enabled, isolation=broken)['development isolation'][0], 'fail')
        self.assertEqual(self.results(replace(self.cfg, dev_isolation='none'), isolation=None)
                         ['development isolation'][0], 'warn')

    def test_unrestricted_development_network_is_flagged(self):
        cc = self.cfg.executors['claude_code']
        warned = replace(self.cfg, executors={'claude_code': replace(cc, network=True)})
        self.assertEqual(self.results(warned)['development network egress'][0], 'warn')
        enabled = replace(self.cfg, executors={'claude_code': replace(cc, network=True, enabled=True)})
        self.assertEqual(self.results(enabled)['development network egress'][0], 'fail')

    def test_missing_trusted_controls_at_reviewed_ref(self):
        def run(argv, **k):
            return subprocess.CompletedProcess(argv, 1 if 'cat-file' in argv else 0, 'abc\n', '')
        r = {n: s for s, n, _ in preflight.check(self.cfg, self.conf, offline=True, run=run, isolation=[])}
        self.assertEqual(r['trusted validation controls'], 'warn')

    @unittest.skipUnless(sys.platform == 'darwin' and shutil.which('sandbox-exec'), 'macOS sandbox only')
    def test_real_sandbox_self_test(self):
        problems = preflight.isolation_problems(self.cfg)
        if problems and 'did not run' in problems[0]:
            self.skipTest('nested sandbox')
        self.assertEqual(problems, [])


if __name__ == '__main__':
    unittest.main()
