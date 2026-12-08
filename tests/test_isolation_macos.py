"""macOS Seatbelt regression tests for the development sandbox profile (docs/claude_executor.md).

Harmless fixtures only: temporary directories and loopback listeners. No real secrets, no network beyond
loopback, no NAS. Skipped off macOS and when already inside a sandbox (nested sandbox-exec fails).
"""
from pathlib import Path
import os
import socket
import subprocess
import sys
import tempfile
import unittest

from ops import devloop


def _can_listen():
    try:
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
        return True
    except OSError:
        return False


SEATBELT = (sys.platform == 'darwin' and Path('/usr/bin/sandbox-exec').exists() and _can_listen()
            and subprocess.run(['/usr/bin/sandbox-exec', '-p', '(version 1)(allow default)', '/usr/bin/true'],
                               capture_output=True).returncode == 0)


REQUIRED = os.environ.get('CROWDQUANT_REQUIRE_SEATBELT') == '1'


class RequiredSandboxTests(unittest.TestCase):
    def test_seatbelt_is_usable_when_required(self):
        if not REQUIRED:
            self.skipTest('set CROWDQUANT_REQUIRE_SEATBELT=1 to require the sandbox')
        self.assertTrue(SEATBELT, 'sandbox-exec is unusable here; isolation tests would be skipped')


@unittest.skipUnless(SEATBELT, 'requires macOS sandbox-exec outside a sandbox')
class SeatbeltProfileTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='cq-iso-')).resolve()
        self.addCleanup(subprocess.run, ['rm', '-rf', str(self.root)])
        self.denied = self.root / 'denied'
        self.scratch = self.denied / 'ws' / 'scratch'
        self.tree = self.denied / 'ws' / 'candidate'
        for d in (self.scratch, self.tree, self.denied / 'secret'):
            d.mkdir(parents=True)
        (self.tree / 'input.txt').write_text('original\n')
        (self.denied / 'secret' / 'canary.txt').write_text('canary\n')
        self.iso = devloop.Isolation('seatbelt', self.root / 'profiles', (str(self.denied),), ())

    def run_py(self, code, network=False):
        argv = self.iso.wrap([sys.executable, '-I', '-c', code], [self.scratch], network=network, name='t',
                             readable=[self.tree])
        env = {'PATH': '/usr/bin:/bin', 'HOME': str(self.scratch), 'TMPDIR': str(self.scratch)}
        return subprocess.run(argv, env=env, capture_output=True, text=True, timeout=60)

    def test_read_only_tree_scratch_writable_and_secrets_denied(self):
        code = (f"import os\nr = []\n"
                f"for f in ({str(self.tree / 'input.txt')!r}, {str(self.tree / 'new.txt')!r}):\n"
                f"    try: open(f, 'a').write('x'); r.append('W')\n"
                f"    except OSError: r.append('-')\n"
                f"open({str(self.scratch / 'ok')!r}, 'w').write('ok'); r.append('S')\n"
                f"r.append(open({str(self.tree / 'input.txt')!r}).read().strip())\n"
                f"try: open({str(self.denied / 'secret' / 'canary.txt')!r}).read(); r.append('LEAK')\n"
                f"except OSError: r.append('-')\n"
                f"try: os.listdir({str(self.denied)!r}); r.append('LIST')\n"
                f"except OSError: r.append('-')\n"
                f"os.stat({str(self.denied)!r}); r.append('stat')\n"
                f"print(' '.join(r))\n")
        p = self.run_py(code)
        self.assertEqual(p.stdout.split(), ['-', '-', 'S', 'original', '-', '-', 'stat'], p.stderr)
        self.assertEqual((self.tree / 'input.txt').read_text(), 'original\n')

    def test_sqlite_works_in_scratch_under_a_denied_ancestor(self):
        db = self.scratch / 'x.sqlite'
        p = self.run_py(f"import sqlite3\nc = sqlite3.connect({str(db)!r}); c.execute('create table t(x)');"
                        f" c.commit(); print('ok')")
        self.assertEqual(p.stdout.strip(), 'ok', p.stderr)

    def _listeners(self, n):
        socks = []
        for _ in range(n):
            s = socket.socket()
            s.bind(('127.0.0.1', 0))
            s.listen(4)
            socks.append(s)
            self.addCleanup(s.close)               # the kernel completes the handshake from the backlog
        return [s.getsockname()[1] for s in socks]

    def _connect_code(self, ports):
        return ("import socket\nr = []\n"
                f"for p in {ports!r}:\n"
                "    try:\n"
                "        socket.create_connection(('127.0.0.1', p), timeout=3).close(); r.append('open')\n"
                "    except OSError: r.append('blocked')\n"
                "try:\n"
                "    socket.getaddrinfo('example.invalid', 443); r.append('dns')\n"
                "except OSError: r.append('nodns')\n"
                "print(' '.join(r))\n")

    def test_no_network_blocks_loopback(self):
        proxy, other = self._listeners(2)
        p = self.run_py(self._connect_code([proxy, other]), network=False)
        self.assertEqual(p.stdout.split()[:2], ['blocked', 'blocked'], p.stderr)

    def test_proxy_port_is_the_only_reachable_destination(self):
        # Credential delivery design: the session reaches only the runner's local model proxy.
        proxy, other = self._listeners(2)
        p = self.run_py(self._connect_code([proxy, other]), network=proxy)
        self.assertEqual(p.stdout.split()[:2], ['open', 'blocked'], p.stderr)

    def test_profile_is_rebuilt_per_step_and_lists_only_given_paths(self):
        text = self.iso.profile([self.scratch], False, [self.tree])
        self.assertIn('(deny network*)', text)
        self.assertIn(f'(allow file-read* file-write* (subpath "{self.scratch}"))', text)
        self.assertIn(f'(allow file-read* (subpath "{self.tree}"))', text)
        self.assertNotIn(f'file-write* (subpath "{self.tree}")', text)


if __name__ == '__main__':
    unittest.main()
