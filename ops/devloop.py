"""Runner-side isolation, validation and publication of development tasks (docs/claude_executor.md).

A development executor (for example the disabled Claude Code executor) edits and
commits in an *untrusted workspace*. Everything it writes, including code that the
validation commands later import, is untrusted. The runner keeps three boundaries
(independent review of PR #38, findings 1-3):

**Isolation (finding 3).** Untrusted code (the session, the export step and every
validation command) runs only inside an enforced operating-system sandbox. On macOS,
this is ``sandbox-exec`` with a generated profile that:
- denies reads and writes of the runner's home, state directory, repository
  (including ``.git`` configuration and hooks), trust files and ``/Volumes``;
- denies Keychain services;
- allows writes only inside the task's workspace directory;
- denies all network access, except for the session itself when its executor
  declares ``network = true``.

Before each development task, a canary self-test proves the sandbox works, or the
task fails closed. Untrusted workspaces are standalone repositories that the runner
creates and populates; they share no Git metadata with the runner's clone, and the
runner never runs Git inside one after untrusted code has touched it.

**Per-commit inspection (finding 1).** Inside the sandbox, the session's commits are
exported as a Git bundle, which is data. The runner imports the bundle into its own
repository with object checks enabled and inspects every new commit there:
- each commit's changed paths, modes and binaries;
- every introduced blob's size;
- the cumulative size limits.

It then publishes a single new commit built from the validated tree on top of the
pinned commit. The session's intermediate history and objects are never pushed.

**One supervisor (finding 2).** The session, export and validation steps all run
under the runner's supervisor (``taskrunner.Runner._step``), which provides:
- one wall-clock deadline;
- an aggregate CPU budget;
- one output limit;
- lease heartbeats and renewal, revocation checks and fencing;
- process-group kills.

Immediately before publication, the runner re-confirms authorization and the lease
on GitHub and publishes nothing on any doubt.
"""
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile

BRANCH = re.compile(r'agent/task-[0-9]+-[0-9]+')
_CONTROL = re.compile(r'^\s*/(authorize|revoke)\b', re.M)
ISOLATION_MODES = ('seatbelt', 'none')        # 'unsafe-test' exists only for tests and cannot be configured
MAX_BUNDLE_BYTES = 50_000_000
_KEYCHAIN_SERVICES = ('com.apple.SecurityServer', 'com.apple.securityd.xpc', 'com.apple.security.agent')


class DevError(RuntimeError):
    pass


def _git(cwd, *args, env=None):
    base = {**os.environ, 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_TERMINAL_PROMPT': '0'} if env is None else env
    proc = subprocess.run(['git', '-C', str(cwd), *args], capture_output=True, text=True, timeout=120, env=base)
    if proc.returncode:
        raise DevError(f"git {' '.join(args[:2])} failed: {proc.stderr.strip()[:300]}")
    return proc.stdout


# ------------------------------------------------------------------ isolation

def _sb(path):
    return json.dumps(str(Path(path).resolve()))


@dataclass
class Isolation:
    """How untrusted commands are wrapped. ``mode`` is 'seatbelt', 'none' (refuses) or 'unsafe-test'."""
    mode: str
    profile_dir: Path                      # runner-private: inside the denied state directory
    denied: tuple = ()                     # directories untrusted code may neither read nor write
    readable: tuple = ()                   # exceptions inside denied directories (interpreter install)

    def available(self):
        if self.mode == 'seatbelt':
            return sys.platform == 'darwin' and shutil.which('sandbox-exec') is not None
        return self.mode == 'unsafe-test'

    def profile(self, workspace, network):
        rules = ['(version 1)', '(allow default)']
        if not network:
            rules.append('(deny network*)')
        rules.append('(deny file-write* (subpath "/"))')
        rules.append('(deny file-read* file-write* ' + ' '.join(f'(subpath {_sb(d)})' for d in self.denied) + ')')
        if self.readable:
            rules.append('(allow file-read* ' + ' '.join(f'(subpath {_sb(d)})' for d in self.readable) + ')')
        rules.append(f'(allow file-read* file-write* (subpath {_sb(workspace)}))')
        rules.append('(allow file-write* (literal "/dev/null") (literal "/dev/zero") (literal "/dev/tty") '
                     '(regex #"^/dev/fd/"))')
        rules.append('(deny mach-lookup ' + ' '.join(f'(global-name "{s}")' for s in _KEYCHAIN_SERVICES) + ')')
        return '\n'.join(rules) + '\n'

    def wrap(self, argv, workspace, network=False, name='step'):
        if self.mode == 'unsafe-test':
            return list(argv)
        if not self.available():
            raise DevError(f'isolation {self.mode!r} is not available on this machine; refusing untrusted code')
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        path = self.profile_dir / f'{name}.sb'
        path.write_text(self.profile(workspace, network))
        return ['sandbox-exec', '-f', str(path), *argv]


SELF_TEST = r'''import json, socket, sys
canary, runner_file, port = sys.argv[1], sys.argv[2], int(sys.argv[3])
r = {}
try:
    open(canary).read(); r['read'] = 'REACHED'
except OSError:
    r['read'] = 'blocked'
try:
    open(runner_file, 'a').write('x'); r['write'] = 'REACHED'
except OSError:
    r['write'] = 'blocked'
try:
    socket.create_connection(('127.0.0.1', port), timeout=2).close(); r['network'] = 'REACHED'
except OSError:
    r['network'] = 'blocked'
print(json.dumps(r))
'''


def self_test(isolation, workspace, private_dir, python=sys.executable):
    """Prove the sandbox blocks a canary read, a write to a runner file and loopback network. [] if it holds."""
    if isolation.mode == 'unsafe-test':
        return []
    if not isolation.available():
        return [f'isolation {isolation.mode!r} is not available on this machine']
    private_dir.mkdir(parents=True, exist_ok=True)
    canary = private_dir / 'selftest-canary.txt'
    canary.write_text('canary\n')
    runner_file = private_dir / 'selftest-runner-file.txt'
    runner_file.write_text('')
    Path(workspace).mkdir(parents=True, exist_ok=True)
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        argv = isolation.wrap([python, '-I', '-c', SELF_TEST, str(canary), str(runner_file),
                               str(listener.getsockname()[1])], workspace, network=False, name='selftest')
        try:
            proc = subprocess.run(argv, cwd=workspace, capture_output=True, text=True, timeout=60,
                                  env={'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': str(workspace)})
            result = json.loads(proc.stdout.strip().splitlines()[-1])
        except (subprocess.SubprocessError, OSError, ValueError, IndexError) as exc:
            return [f'isolation self-test did not run: {exc}']
    problems = [f'sandboxed code could {k} a runner resource' for k, v in sorted(result.items()) if v != 'blocked']
    if runner_file.read_text():
        problems.append('sandboxed code modified a runner file')
    return problems


# ------------------------------------------------------------------ workspaces and transfer

def prepare_workspace(repo_dir, commit, workspace):
    """A standalone repository at ``commit`` that shares no Git metadata with the runner's clone (trusted step)."""
    workspace = Path(workspace)
    if workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir(parents=True)
    _git(workspace, 'init', '-q')
    _git(workspace, 'fetch', '-q', '--no-tags', str(Path(repo_dir).resolve()), commit)
    _git(workspace, 'checkout', '-q', '--detach', commit)
    head = _git(workspace, 'rev-parse', 'HEAD').strip()
    if head != commit or _git(workspace, 'status', '--porcelain', '--untracked-files=all').strip():
        raise DevError(f'workspace checkout mismatch: HEAD {head}, expected {commit}')
    return workspace


# Runs inside the sandbox, in the session workspace. Its exit code is advisory; the runner decides on the bundle.
EXPORT = r'''import os, subprocess, sys
base, out = sys.argv[1], sys.argv[2]
def git(*a):
    return subprocess.run(['git', *a], capture_output=True, text=True)
if git('status', '--porcelain', '--untracked-files=all').stdout.strip():
    sys.exit(3)
if git('rev-parse', 'HEAD').stdout.strip() == base:
    sys.exit(4)
p = git('bundle', 'create', out, 'HEAD', '^' + base)
sys.stderr.write(p.stderr)
sys.exit(0 if p.returncode == 0 else 5)
'''
EXPORT_ERRORS = {3: 'the session left uncommitted changes; only committed work is published',
                 4: 'the session made no commits'}


def import_bundle(repo_dir, bundle, ref):
    """Fetch the session's commits from an untrusted bundle into ``ref`` with object checks; return the head SHA."""
    bundle = Path(bundle)
    if not bundle.is_file() or bundle.is_symlink():
        raise DevError('the export step produced no bundle')
    if bundle.stat().st_size > MAX_BUNDLE_BYTES:
        raise DevError(f'bundle exceeds {MAX_BUNDLE_BYTES} bytes')
    private = Path(tempfile.mkdtemp(prefix='bundle-'))
    try:
        copy = private / 'session.bundle'
        shutil.copyfile(bundle, copy)                 # read once; the untrusted file can change afterwards
        _git(repo_dir, 'bundle', 'verify', '-q', str(copy))
        _git(repo_dir, '-c', 'transfer.fsckObjects=true', '-c', 'fetch.fsckObjects=true', 'fetch', '-q',
             '--no-tags', '--no-write-fetch-head', str(copy), f'+HEAD:{ref}')
    finally:
        shutil.rmtree(private, ignore_errors=True)
    return _git(repo_dir, 'rev-parse', '--verify', f'{ref}^{{commit}}').strip()


# ------------------------------------------------------------------ inspection (trusted repository only)

@dataclass
class Changes:
    base: str
    head: str
    commits: list = field(default_factory=list)          # [(sha, subject, body)]
    files: list = field(default_factory=list)            # [(commit, status, path, old_mode, new_mode, new_blob)]
    added: int = 0                                       # cumulative over every commit
    deleted: int = 0
    binary: list = field(default_factory=list)           # [(commit, path)]
    blob_sizes: dict = field(default_factory=dict)       # new blob sha -> size

    @property
    def paths(self):
        return sorted({f[2] for f in self.files})

    def summary(self):
        return {'base': self.base, 'head': self.head, 'commits': len(self.commits), 'files': len(self.paths),
                'lines_added': self.added, 'lines_deleted': self.deleted}


def inspect(repo_dir, base, head):
    """Every commit in base..head, read from the runner's own repository. Raises DevError on unsafe history."""
    if head == base:
        raise DevError('the session made no commits')
    if subprocess.run(['git', '-C', str(repo_dir), 'merge-base', '--is-ancestor', base, head],
                      capture_output=True).returncode:
        raise DevError('the session rewrote history: the pinned commit is not an ancestor of HEAD')
    ch = Changes(base, head)
    revs = _git(repo_dir, 'rev-list', '--reverse', '--parents', f'{base}..{head}').splitlines()
    for line in revs:
        parts = line.split()
        if len(parts) != 2:
            raise DevError(f'merge or root commit {parts[0][:12]} is not allowed')
        commit, parent = parts
        subject, _, body = _git(repo_dir, 'log', '-1', '--format=%s%x1f%b', commit).partition('\x1f')
        ch.commits.append((commit, subject.strip(), body.strip()))
        raw = _git(repo_dir, 'diff-tree', '-r', '--raw', '--no-renames', '-z', parent, commit).split('\0')
        i = 0
        while i < len(raw) - 1:
            meta, path = raw[i], raw[i + 1]
            i += 2
            if not meta.startswith(':'):
                continue
            old_mode, new_mode, _, new_blob, status = meta[1:].split()
            ch.files.append((commit, status, path, old_mode, new_mode, new_blob))
            if status != 'D' and new_mode not in ('160000',):
                ch.blob_sizes[new_blob] = None
        for line in _git(repo_dir, 'diff-tree', '-r', '--numstat', '--no-renames', parent, commit).splitlines():
            a, d, path = line.split('\t', 2)
            if a == '-':
                ch.binary.append((commit, path))
            else:
                ch.added += int(a)
                ch.deleted += int(d)
    if ch.blob_sizes:
        out = subprocess.run(['git', '-C', str(repo_dir), 'cat-file', '--batch-check=%(objectname) %(objectsize)'],
                             input='\n'.join(ch.blob_sizes) + '\n', capture_output=True, text=True, timeout=120)
        for line in out.stdout.splitlines():
            sha, _, size = line.partition(' ')
            if size.isdigit():
                ch.blob_sizes[sha] = int(size)
    return ch


def _inside(path, prefix):
    prefix = prefix.rstrip('/')
    return path == prefix or path.startswith(prefix + '/') or fnmatch(path, prefix)


def check_scope(ch, authorized_paths, config):
    """Problems with any commit of the change set (not only the final tree), or an empty list."""
    problems = []
    if not authorized_paths:
        problems.append('the task spec authorizes no paths; development tasks must list "paths"')
    seen = set()
    for commit, status, path, old_mode, new_mode, _ in ch.files:
        where = f'{path} (commit {commit[:12]})'
        parts = PurePosixPath(path).parts
        msgs = []
        if '..' in parts or path.startswith('/'):
            msgs.append(f'{where}: path escapes the repository')
        if any(_inside(path, f) for f in config.dev_forbidden_paths):
            msgs.append(f'{where}: forbidden path')
        elif not any(_inside(path, a) for a in authorized_paths):
            msgs.append(f'{where}: outside the authorized paths {list(authorized_paths)}')
        if new_mode == '120000':
            msgs.append(f'{where}: symbolic links are not allowed')
        elif new_mode == '160000':
            msgs.append(f'{where}: submodules are not allowed')
        elif new_mode == '100755' and old_mode != '100755':
            msgs.append(f'{where}: making files executable is not allowed')
        for m in msgs:
            if m not in seen:
                seen.add(m)
                problems.append(m)
    if len(ch.paths) > config.dev_max_changed_files:
        problems.append(f'{len(ch.paths)} paths touched across commits; the limit is {config.dev_max_changed_files}')
    if ch.added + ch.deleted > config.dev_max_diff_lines:
        problems.append(f'{ch.added + ch.deleted} changed lines across commits; the limit is '
                        f'{config.dev_max_diff_lines}')
    big = [s for s, n in ch.blob_sizes.items() if n is None or n > config.dev_max_blob_bytes]
    if big:
        problems.append(f'{len(big)} introduced file version(s) exceed {config.dev_max_blob_bytes} bytes')
    for commit, path in ch.binary:
        if not path.endswith('.png'):
            problems.append(f'{path} (commit {commit[:12]}): binary files other than diagram PNGs are not allowed')
    for sha, subject, body in ch.commits:
        if _CONTROL.search(f'{subject}\n{body}'):
            problems.append(f'commit {sha[:12]}: commit messages may not contain /authorize or /revoke')
    return problems


# ------------------------------------------------------------------ publication (trusted)

def squash(repo_dir, base, head, message):
    """One new commit with ``head``'s validated tree on top of ``base``; deterministic for a given head."""
    tree = _git(repo_dir, 'rev-parse', f'{head}^{{tree}}').strip()
    date = _git(repo_dir, 'log', '-1', '--format=%cI', head).strip()
    env = {**os.environ, 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_AUTHOR_NAME': 'CrowdQuant runner',
           'GIT_AUTHOR_EMAIL': 'runner@example.invalid', 'GIT_COMMITTER_NAME': 'CrowdQuant runner',
           'GIT_COMMITTER_EMAIL': 'runner@example.invalid', 'GIT_AUTHOR_DATE': date, 'GIT_COMMITTER_DATE': date}
    proc = subprocess.run(['git', '-C', str(repo_dir), 'commit-tree', tree, '-p', base, '-F', '-'], input=message,
                          capture_output=True, text=True, env=env, timeout=60)
    if proc.returncode:
        raise DevError(f'commit-tree failed: {proc.stderr.strip()[:300]}')
    commit = proc.stdout.strip()
    if _git(repo_dir, 'rev-parse', f'{commit}^{{tree}}').strip() != tree:
        raise DevError('published tree differs from the validated tree')
    return commit, tree


def push_branch(repo_dir, head, branch, remote='origin'):
    """Push ``head`` to ``branch`` without force. Idempotent; refuses anything but agent task branches."""
    if not BRANCH.fullmatch(branch):
        raise DevError(f'refusing to push to {branch!r}: only agent/task-<issue>-<attempt> branches')
    existing = _git(repo_dir, 'ls-remote', remote, f'refs/heads/{branch}').split()
    if existing:
        if existing[0] == head:
            return 'exists'
        raise DevError(f'{branch} already exists on {remote} at another commit; refusing to overwrite')
    _git(repo_dir, 'push', '--no-verify', remote, f'{head}:refs/heads/{branch}')
    return 'pushed'


def commit_message(issue, attempt, ch, tree):
    subjects = '\n'.join(f'- {s[:100]}' for _, s, _ in ch.commits[:30])
    return (f'Agent task #{issue}, attempt {attempt}\n\nValidated tree {tree}, built by the runner from '
            f'{len(ch.commits)} session commit(s) on {ch.base}.\n\nSession commit subjects:\n{subjects}\n')


def pull_body(issue, spec, ch, checks, worker, published, tree):
    rows = '\n'.join(f'| `{cmd}` | {"pass" if code == 0 else code} |' for cmd, code in checks)
    files = '\n'.join(f'- `{p}`' for p in ch.paths[:60])
    return (f'Automated development task from #{issue} on `{worker}`. **Draft: human review required; the runner '
            f'never merges.**\n\n'
            f'- Pinned base commit: `{ch.base}`\n- Published commit: `{published}` (tree `{tree}`), built by the '
            f'runner from {len(ch.commits)} inspected session commit(s), +{ch.added}/-{ch.deleted} lines '
            f'cumulative\n- Authorized paths: {", ".join(f"`{p}`" for p in spec["paths"])}\n'
            f'- Session and validation ran in an enforced sandbox (no runner files, no Keychain, no network for '
            f'validation)\n\n| Validation | Result |\n|---|---|\n{rows}\n\nPaths touched:\n{files}\n')
