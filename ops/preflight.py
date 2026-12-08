"""Read-only activation preflight for a runner machine (docs/activation.md).

``python -m ops preflight`` checks the local runner configuration against the
activation prerequisites and prints one line per check. It changes nothing, runs
no task, starts no executor and writes nothing to GitHub. The only network call is
an optional read of the authenticated GitHub login (skipped with ``--offline``). The
development-isolation check runs the sandbox self-test in a temporary directory that it removes.

A check is ``fail`` (activation must not proceed), ``warn`` (acceptable for a
supervised first run, but note it) or ``ok``. Exit status 1 if anything failed.
"""
from pathlib import Path
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from crowdquant import signing

# Path prefixes that indicate removable or network storage. This is a string check on the configured
# paths only: nothing is mounted, listed or probed.
_NON_LOCAL = ('/Volumes/', '/mnt/', '/media/', '/net/', '/Network/', '//')


def _writable_by_others(p):
    if os.name == 'nt':
        return False                     # POSIX modes do not apply; the Windows procedure covers ACLs
    return bool(p.stat().st_mode & (stat.S_IWGRP | stat.S_IWOTH))


def _inside(child, parent):
    child, parent = Path(child).resolve(), Path(parent).resolve()
    return child == parent or parent in child.parents


def isolation_problems(cfg):
    """Run the development sandbox self-test in a throw-away directory (ops/devloop.py). [] if it holds."""
    from . import devloop
    root = Path(tempfile.mkdtemp(prefix='crowdquant-preflight-'))
    try:
        private = root / 'private'
        denied = tuple(str(Path(d).expanduser().resolve()) for d in
                       (Path.home(), cfg.state_dir, cfg.repo_dir, private))
        iso = devloop.Isolation(cfg.dev_isolation, root / 'profiles', denied)
        return devloop.self_test(iso, root / 'workspace', private)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def check(cfg, config_path, offline=False, gh_login=None, run=subprocess.run, isolation=None):
    """[(status, name, detail)] for the configuration ``cfg`` loaded from ``config_path``."""
    out = []

    def add(ok, name, detail, level='fail'):
        out.append(('ok' if ok else level, name, detail))

    repo = Path(cfg.repo_dir).resolve()
    add(cfg.authorization == 'signed', 'authorization mode',
        f"authorization = {cfg.authorization!r}; activation requires 'signed'")
    signers = Path(cfg.allowed_signers).expanduser()
    principals = signing.allowed_principals(signers) if signers.exists() else []
    add(signers.exists() and bool(principals), 'approver key',
        f'{signers}: {len(principals)} principal(s)' if signers.exists() else f'{signers} does not exist')
    if signers.exists():
        add(not _inside(signers, repo), 'allowed_signers outside repository', str(signers))
        add(not _writable_by_others(signers), 'allowed_signers permissions', 'must not be group- or world-writable')
    cfg_path = Path(config_path)
    if cfg_path.exists():
        add(not _writable_by_others(cfg_path), 'runner config permissions',
            f'{cfg_path} must not be group- or world-writable')
        add(cfg_path.name != 'runner.toml', 'worker-local config',
            f'using {cfg_path}; copy ops/runner.toml to ops/runner.local.toml for worker-specific values', 'warn')
    state = Path(cfg.state_dir).expanduser()
    add(not _inside(state, repo), 'state outside repository', str(state))
    local = not str(state).replace('\\', '/').startswith(_NON_LOCAL)   # also catches \\server\share
    add(local, 'state on local disk', f'{state} (no NAS, network share or removable volume)')
    add(cfg.require_reviewed_commit, 'reviewed commits only', f'require_reviewed_commit = {cfg.require_reviewed_commit}')
    add(not cfg.multi_worker, 'single worker', f'multi_worker = {cfg.multi_worker}')
    add(cfg.max_concurrent == 1, 'one task at a time', f'max_concurrent = {cfg.max_concurrent}', 'warn')
    enabled_dev = sorted(n for n, e in cfg.executors.items() if e.development and e.enabled)
    add(not enabled_dev, 'development executors disabled',
        f'enabled: {enabled_dev}; enabling one needs a separate explicit approval' if enabled_dev else 'none enabled')
    # Autonomous development fails closed without an enforced, demonstrated sandbox (review of PR #38, finding 3).
    problems = isolation_problems(cfg) if isolation is None else isolation
    add(not problems, 'development isolation',
        f'dev_isolation = {cfg.dev_isolation!r}: ' + ('sandbox self-test passed' if not problems else
        '; '.join(problems) + ('' if enabled_dev else ' (autonomous development unavailable; other tasks unaffected)')),
        'fail' if enabled_dev else 'warn')
    # Follow-up review of PR #38: network = true is not domain-restricted until the model proxy exists
    # (docs/claude_executor.md section 5).
    open_net = sorted(n for n, e in cfg.executors.items() if e.development and e.network)
    add(not open_net, 'development network egress',
        f'{open_net}: network = true is not domain-restricted; the model proxy design is not implemented'
        if open_net else 'no development executor has unrestricted network',
        'fail' if set(open_net) & set(enabled_dev) else 'warn')
    overlap = sorted(set(cfg.runner_actors) & set(cfg.authorized_actors))
    add(not overlap, 'separate runner identity',
        f'{overlap} both authorize and post claims; prefer a machine account for runner_actors' if overlap
        else 'runner_actors and authorized_actors are disjoint', 'warn')
    for tool in ('git', 'gh', 'ssh-keygen'):
        add(shutil.which(tool) is not None, f'{tool} available', shutil.which(tool) or 'not found on PATH')
    ref = run(['git', '-C', str(repo), 'rev-parse', '--verify', '--quiet', f'{cfg.reviewed_ref}^{{commit}}'],
              capture_output=True, text=True)
    add(ref.returncode == 0, 'reviewed_ref resolves', f'{cfg.reviewed_ref} in {repo}')
    if ref.returncode == 0 and any(e.development for e in cfg.executors.values()):
        ctl = run(['git', '-C', str(repo), 'cat-file', '-e', f'{cfg.reviewed_ref}:ops/run_trusted.py'],
                  capture_output=True, text=True)
        add(ctl.returncode == 0, 'trusted validation controls',
            f'ops/run_trusted.py at {cfg.reviewed_ref}' + ('' if ctl.returncode == 0 else
            ' is missing; development tasks would fail closed in validation'), 'fail' if enabled_dev else 'warn')
    if sys.platform == 'win32':
        out.append(('warn', 'resource limits', 'CPU and memory limits are POSIX-only; only the timeout applies'))
    if not offline:
        if gh_login is None:
            proc = run(['gh', 'api', 'user', '--jq', '.login'], capture_output=True, text=True)
            gh_login = proc.stdout.strip() if proc.returncode == 0 else ''
        add(gh_login in cfg.runner_actors, 'runner GitHub login',
            f'gh is authenticated as {gh_login or "nobody"}; runner_actors = {list(cfg.runner_actors)}')
    return out


def report(results):
    width = max(len(n) for _, n, _ in results)
    lines = [f'{s.upper():4}  {n:<{width}}  {d}' for s, n, d in results]
    failed = sum(s == 'fail' for s, _, _ in results)
    lines.append(f'\n{failed} failed, {sum(s == "warn" for s, _, _ in results)} warnings. '
                 + ('Do not activate.' if failed else 'Preflight passed; continue with the supervised procedure.'))
    return '\n'.join(lines), failed
