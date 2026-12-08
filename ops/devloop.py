"""Runner-side validation and publication of development tasks (docs/claude_executor.md).

A development executor (for example the disabled Claude Code executor) edits and
commits inside the task worktree. It never receives GitHub credentials and never
pushes. After it exits successfully the runner, not the session:

1. ``inspect``: collects the commits made on top of the pinned commit and the files
   they change. Uncommitted changes, merge commits, rewritten history, symlinks,
   submodules and executable-bit changes are rejected.
2. ``check_scope``: every changed path must lie inside the task spec's authorized
   ``paths`` and outside the runner's forbidden paths; changed files and diff lines
   are capped; commit messages may not carry control commands.
3. ``run_validation``: runs the configured validation commands (tests, integrity,
   holdout, diagram and status checks) in the worktree with the task environment.
4. ``publish``: pushes the validated head to ``agent/task-<issue>-<attempt>`` (never
   ``main``, never forced, idempotent) and opens a draft pull request. A human
   reviews and merges; the runner has no merge command.

Every step fails closed: any problem leaves nothing on GitHub except the report.
"""
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import PurePosixPath
import re
import subprocess

BRANCH = re.compile(r'agent/task-[0-9]+-[0-9]+')
_CONTROL = re.compile(r'^\s*/(authorize|revoke)\b', re.M)


class DevError(RuntimeError):
    pass


@dataclass
class Changes:
    base: str
    head: str
    commits: list = field(default_factory=list)          # [(sha, subject, body)]
    files: list = field(default_factory=list)            # [(status, path, old_mode, new_mode)]
    added: int = 0
    deleted: int = 0
    binary: list = field(default_factory=list)

    @property
    def paths(self):
        return sorted({f[1] for f in self.files})

    def summary(self):
        return {'base': self.base, 'head': self.head, 'commits': len(self.commits), 'files': len(self.paths),
                'lines_added': self.added, 'lines_deleted': self.deleted}


def _git(cwd, *args):
    proc = subprocess.run(['git', '-C', str(cwd), *args], capture_output=True, text=True, timeout=120)
    if proc.returncode:
        raise DevError(f"git {' '.join(args[:2])} failed: {proc.stderr.strip()[:300]}")
    return proc.stdout


def inspect(worktree, base):
    """What the session changed on top of ``base`` (the pinned commit). Raises DevError on unsafe history."""
    dirty = _git(worktree, 'status', '--porcelain', '--untracked-files=all').strip()
    if dirty:
        raise DevError('the session left uncommitted changes; only committed work is published')
    head = _git(worktree, 'rev-parse', 'HEAD').strip()
    if head == base:
        raise DevError('the session made no commits')
    if subprocess.run(['git', '-C', str(worktree), 'merge-base', '--is-ancestor', base, head]).returncode:
        raise DevError('the session rewrote history: the pinned commit is not an ancestor of HEAD')
    ch = Changes(base, head)
    for line in _git(worktree, 'rev-list', '--parents', f'{base}..{head}').splitlines():
        parts = line.split()
        if len(parts) != 2:
            raise DevError(f'merge or root commit {parts[0][:12]} is not allowed')
    log = _git(worktree, 'log', '--format=%H%x1f%s%x1f%b%x1e', f'{base}..{head}')
    for rec in filter(None, (r.strip() for r in log.split('\x1e'))):
        sha, subject, body = (rec.split('\x1f') + ['', ''])[:3]
        ch.commits.append((sha, subject, body))
    raw = _git(worktree, 'diff', '--raw', '--no-renames', '-z', base, head)
    fields = raw.split('\0')
    i = 0
    while i < len(fields) - 1:
        meta, path = fields[i], fields[i + 1]
        i += 2
        if not meta.startswith(':'):
            continue
        old_mode, new_mode, _, _, status = meta[1:].split()
        ch.files.append((status, path, old_mode, new_mode))
    for line in _git(worktree, 'diff', '--numstat', '--no-renames', base, head).splitlines():
        a, d, path = line.split('\t', 2)
        if a == '-':
            ch.binary.append(path)
        else:
            ch.added += int(a)
            ch.deleted += int(d)
    return ch


def _inside(path, prefix):
    prefix = prefix.rstrip('/')
    return path == prefix or path.startswith(prefix + '/') or fnmatch(path, prefix)


def check_scope(ch, authorized_paths, config):
    """Problems with the change set, or an empty list."""
    problems = []
    if not authorized_paths:
        problems.append('the task spec authorizes no paths; development tasks must list "paths"')
    for status, path, old_mode, new_mode in ch.files:
        parts = PurePosixPath(path).parts
        if '..' in parts or path.startswith('/'):
            problems.append(f'{path}: path escapes the repository')
        if any(_inside(path, f) for f in config.dev_forbidden_paths):
            problems.append(f'{path}: forbidden path')
        elif not any(_inside(path, a) for a in authorized_paths):
            problems.append(f'{path}: outside the authorized paths {list(authorized_paths)}')
        for mode in (new_mode,):
            if mode == '120000':
                problems.append(f'{path}: symbolic links are not allowed')
            elif mode == '160000':
                problems.append(f'{path}: submodules are not allowed')
            elif mode == '100755' and old_mode != '100755':
                problems.append(f'{path}: making files executable is not allowed')
    if len(ch.paths) > config.dev_max_changed_files:
        problems.append(f'{len(ch.paths)} files changed; the limit is {config.dev_max_changed_files}')
    if ch.added + ch.deleted > config.dev_max_diff_lines:
        problems.append(f'{ch.added + ch.deleted} changed lines; the limit is {config.dev_max_diff_lines}')
    for path in ch.binary:
        if not path.endswith('.png'):
            problems.append(f'{path}: binary files other than regenerated diagram PNGs are not allowed')
    for sha, subject, body in ch.commits:
        if _CONTROL.search(f'{subject}\n{body}'):
            problems.append(f'commit {sha[:12]}: commit messages may not contain /authorize or /revoke')
    return problems


def run_validation(worktree, commands, env, timeout, log):
    """Run each validation command; returns [(command, exit code or 'timeout')]."""
    results = []
    for argv in commands:
        log.write(f"\n[runner] validation: {' '.join(argv)}\n".encode())
        log.flush()
        try:
            proc = subprocess.run(list(argv), cwd=worktree, env=env, stdout=log, stderr=subprocess.STDOUT,
                                  stdin=subprocess.DEVNULL, timeout=timeout)
            results.append((' '.join(argv), proc.returncode))
        except subprocess.TimeoutExpired:
            results.append((' '.join(argv), 'timeout'))
        except OSError as exc:
            results.append((' '.join(argv), f'error: {exc}'))
    return results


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


def pull_body(issue, spec, ch, checks, worker):
    rows = '\n'.join(f'| `{cmd}` | {"pass" if code == 0 else code} |' for cmd, code in checks)
    files = '\n'.join(f'- `{p}`' for p in ch.paths[:60])
    return (f'Automated development task from #{issue} on `{worker}`. **Draft: human review required; the runner '
            f'never merges.**\n\n'
            f'- Pinned base commit: `{ch.base}`\n- Head: `{ch.head}` ({len(ch.commits)} commit(s), '
            f'+{ch.added}/-{ch.deleted} lines)\n- Authorized paths: {", ".join(f"`{p}`" for p in spec["paths"])}\n\n'
            f'| Validation | Result |\n|---|---|\n{rows}\n\nChanged files:\n{files}\n')
