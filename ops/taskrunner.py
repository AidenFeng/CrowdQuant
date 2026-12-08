"""Lightweight local task runner (Mac mini; optional Windows GPU worker).

GitHub Issues are the queue and the coordination channel; nothing else is shared
between machines (no NAS, no message broker, no shared database).

Lifecycle (status/task_lifecycle.json): an issue labeled ``agent:task`` carries a
fenced ``task`` JSON spec. It runs only after explicit authorization of that exact
spec hash (``/authorize sha256:<digest>`` comment, SSH-signed in the default
``signed`` mode). The digest binds the spec, the immutable commit the task runs
(``commit``, a full SHA), the executor definition and the runner policy, so a
moved ref, an edited spec, a changed executor or a changed policy all void it.
The checkout is verified before execution and the task fails closed on mismatch.

Safety properties, each tested in tests/test_taskrunner.py:

* Authorization: never inferred; never written by the runner; tied to the spec hash.
* No overlapping work: one runner process per state directory (lock file),
  per-task O_EXCL lock files, a GitHub claim comment with a lease (earliest
  active claim wins) that is renewed while the task runs, a clock-skew margin,
  fencing (the task is killed before its last renewed lease could expire), and
  path-scope conflicts. ``multi_worker = false`` (default) refuses any task that
  another worker has ever claimed.
* Executors are an allowlist of argv templates with typed parameters; no shell.
  The Claude Code executor is disabled unless enabled in the configuration.
* Budgets: attempts, wall-clock timeout, CPU seconds and memory (POSIX rlimits),
  output size, runs and CPU hours per day.
* Crash recovery: leases expire; on start, stale running tasks are marked
  ``interrupted`` and requeued or failed by their attempt count.
* Audit: every transition is appended to a hash-chained JSONL log.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
import base64
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import tomllib
from crowdquant import signing
from crowdquant.chain import append_chained, read_chained
from crowdquant.evidence import record_hash
from . import devloop
from .github import RUNNER_MARK, GitHubError

POLICY_VERSION = 'crowdquant.runner.policy/2'
ENV_ALLOWLIST = ('PATH', 'HOME', 'LANG', 'SYSTEMROOT', 'TEMP', 'TMP', 'USERPROFILE')
_SHA = re.compile(r'[0-9a-f]{40}')

TASK_LABEL = 'agent:task'
STATE_LABELS = {'claimed': 'agent:claimed', 'running': 'agent:running', 'done': 'agent:done',
                'failed': 'agent:failed', 'needs_authorization': 'agent:needs-authorization'}
STATES = ('discovered', 'invalid', 'needs_authorization', 'authorized', 'claimed', 'running', 'retry_wait', 'done',
          'failed', 'interrupted', 'cancelled')
TRANSITIONS = {
    'discovered': {'invalid', 'needs_authorization', 'authorized'},
    'invalid': {'needs_authorization', 'authorized', 'invalid'},
    'needs_authorization': {'authorized', 'invalid', 'cancelled'},
    'authorized': {'claimed', 'needs_authorization', 'invalid', 'cancelled'},
    'claimed': {'running', 'authorized', 'interrupted', 'cancelled'},
    'running': {'done', 'retry_wait', 'failed', 'interrupted', 'cancelled'},
    'retry_wait': {'claimed', 'needs_authorization', 'invalid', 'cancelled', 'authorized'},
    'interrupted': {'retry_wait', 'failed'},
    'done': set(), 'failed': set(), 'cancelled': set(),
}
_SPEC = re.compile(r'```task\s*\n(.*?)\n```', re.S)
_AUTH = re.compile(r'^\s*/authorize\s+sha256:([0-9a-f]{64})\s*$', re.M)
_REVOKE = re.compile(r'^\s*/revoke\b', re.M)
_PRINCIPAL = re.compile(r'^\s*principal:\s*(\S+)\s*$', re.M)
_SIG = re.compile(r'(-----BEGIN SSH SIGNATURE-----.*?-----END SSH SIGNATURE-----)', re.S)
_CLAIM = re.compile(r'<!-- crowdquant-claim (\{.*?\}) -->')
_ARTIFACT = re.compile(r'<!-- crowdquant-artifact (\{.*?\}) ([A-Za-z0-9+/=]*) -->')
MAX_ARTIFACT_BYTES = 40_000                     # base64 must fit in one GitHub comment (65,536 characters)


class TaskError(ValueError):
    pass


def now():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.isoformat().replace('+00:00', 'Z')


def parse_iso(s):
    return datetime.fromisoformat(s.replace('Z', '+00:00'))


# ------------------------------------------------------------------ config
@dataclass(frozen=True)
class Executor:
    name: str
    argv: tuple
    params: dict
    enabled: bool = True
    worktree: bool = True
    note: str = ''
    artifacts: tuple = ()                       # names of 'path' params whose files are returned via the issue
    development: bool = False                   # commits are validated and published by the runner (ops/devloop.py)
    network: bool = False                       # development sessions only: network inside the sandbox (model API)


@dataclass(frozen=True)
class Config:
    repo: str
    worker_id: str
    capabilities: frozenset
    executors: dict
    state_dir: Path
    authorization: str = 'signed'          # 'signed' (SSH signature) or 'comment' (weaker; see docs/autonomy.md)
    authorized_actors: tuple = ()
    runner_actors: tuple = ()                   # logins the runners post as; only their claim notes count
    task_authors: tuple = ()                    # issue authors whose task specs are read; default authorized_actors
    allowed_signers: Path = signing.DEFAULT_ALLOWED_SIGNERS
    max_concurrent: int = 1
    lease_minutes: int = 30
    heartbeat_seconds: int = 30
    max_attempts: int = 3
    retry_backoff_minutes: int = 10
    max_timeout_seconds: int = 3600
    max_cpu_seconds: int = 3600
    max_memory_mb: int = 4096
    max_output_bytes: int = 1_000_000
    max_runs_per_day: int = 20
    max_cpu_hours_per_day: float = 4.0
    reviewed_ref: str = 'origin/main'           # a pinned commit must be an ancestor of this ref
    require_reviewed_commit: bool = True
    max_clock_skew_seconds: int = 300           # remote leases count as active this long past their expiry
    multi_worker: bool = False                  # single-worker operation until multi-worker leasing is proven
    # Development tasks (ops/devloop.py): what a session may change and how its work is validated and published.
    dev_base_branch: str = 'main'
    dev_forbidden_paths: tuple = ('.github', 'ops', 'config', 'research/registry', '.claude', '.gitmodules',
                                  '.gitattributes', 'CLAUDE.md', 'AGENTS.md', 'pyproject.toml', 'uv.lock')
    dev_max_changed_files: int = 40
    dev_max_diff_lines: int = 1500
    # Validation (PR #38 review, immutable inputs). Every check reads read-only trees and writes only to its own
    # fresh scratch directory. Placeholders: {python}, {trusted} (reviewed checkout at the pinned commit), {base}.
    # Trusted controls run reviewed code with python -I against the candidate tree as data.
    dev_controls: tuple = (('{python}', '-I', '{trusted}/ops/run_trusted.py', 'crowdquant.integrity', 'check',
                            '--since', '{base}'),
                           ('{python}', '-I', '{trusted}/ops/run_trusted.py', 'crowdquant.holdout', 'check'))
    # Independent regression: the reviewed tests/ run against the candidate's code (candidate tree + reviewed tests).
    dev_regression: tuple = (('{python}', '-m', 'unittest', 'discover', '-s', 'tests'),)
    # Candidate checks: candidate-authored tests and generated-file checks; required, reported separately.
    dev_candidate_checks: tuple = (('{python}', '-m', 'unittest', 'discover', '-s', 'tests'),
                                   ('{python}', 'docs/assets/diagrams/build.py', '--check'),
                                   ('{python}', '-m', 'ops', 'status', '--check'))
    dev_max_blob_bytes: int = 1_000_000
    dev_isolation: str = 'seatbelt'             # enforced OS sandbox for untrusted code; 'none' refuses development
    repo_dir: Path = Path('.')


def load_config(path, worker_id=None, state_dir=None):
    raw = tomllib.loads(Path(path).read_text(encoding='utf-8'))
    execs = {}
    for name, e in raw.pop('executors', {}).items():
        execs[name] = Executor(name, tuple(e['argv']), dict(e.get('params', {})), e.get('enabled', True),
                               e.get('worktree', True), e.get('note', ''), tuple(e.get('artifacts', ())),
                               bool(e.get('development', False)), bool(e.get('network', False)))
        bad = [a for a in execs[name].artifacts if execs[name].params.get(a) != 'path']
        if bad:
            raise TaskError(f'executor {name}: artifacts {bad} must name path parameters')
    worker = raw.pop('worker', {})
    raw.setdefault('worker_id', worker_id or worker.get('id') or socket.gethostname())
    raw['capabilities'] = frozenset(worker.get('capabilities', ()))
    raw['state_dir'] = Path(os.path.expanduser(state_dir or raw.get('state_dir', '~/.crowdquant/runner')))
    for key in ('authorized_actors', 'runner_actors', 'task_authors'):
        raw[key] = tuple(raw.get(key, ()))
    if 'dev_forbidden_paths' in raw:
        raw['dev_forbidden_paths'] = tuple(raw['dev_forbidden_paths'])
    for key in ('dev_controls', 'dev_regression', 'dev_candidate_checks'):
        if key in raw:
            raw[key] = tuple(tuple(a) for a in raw[key])
    if 'dev_validation' in raw:
        raise TaskError('dev_validation was split into dev_controls, dev_regression and dev_candidate_checks')
    if raw.get('dev_isolation', 'seatbelt') not in ('seatbelt', 'none'):
        raise TaskError("dev_isolation must be 'seatbelt' or 'none' (development executors then refuse to run)")
    if not raw['runner_actors']:
        raise TaskError('runner_actors is required: claim notes from any other login are ignored (public repo)')
    if 'base_ref' in raw:
        raise TaskError('base_ref was removed: tasks pin an immutable commit; set reviewed_ref instead')
    for key in ('allowed_signers', 'repo_dir'):
        if key in raw:
            raw[key] = Path(os.path.expanduser(str(raw[key])))
    if raw.get('authorization', 'signed') not in ('signed', 'comment'):
        raise TaskError("authorization must be 'signed' or 'comment'")
    unbound = [n for n, e in execs.items() if not e.worktree]
    if unbound:
        raise TaskError(f'executors {unbound} must run in a worktree so the authorization binds a commit')
    repo = Path(raw.get('repo_dir', Path('.'))).resolve()
    signers = Path(raw.get('allowed_signers', signing.DEFAULT_ALLOWED_SIGNERS)).expanduser().resolve()
    if signers == repo or repo in signers.parents:
        raise TaskError('allowed_signers for the runner must live outside the repository, which agents edit')
    return Config(executors=execs, **raw)


# -------------------------------------------------------------------- specs
def parse_spec(body):
    m = _SPEC.search(body or '')
    if not m:
        raise TaskError('no ```task JSON block in the issue body')
    try:
        spec = json.loads(m.group(1))
    except json.JSONDecodeError as exc:
        raise TaskError(f'task block is not JSON: {exc.msg}') from None
    if not isinstance(spec, dict) or not isinstance(spec.get('executor'), str):
        raise TaskError('task spec needs an "executor"')
    allowed = {'executor', 'params', 'requires', 'paths', 'budget', 'commit', 'priority', 'allow_regression_changes'}
    if set(spec) - allowed:
        raise TaskError(f'unknown spec fields {sorted(set(spec) - allowed)}')
    return spec


def spec_sha256(spec):
    return record_hash(spec)


def executor_sha256(ex):
    return record_hash({'name': ex.name, 'argv': list(ex.argv), 'params': ex.params, 'enabled': ex.enabled,
                        'worktree': ex.worktree, 'artifacts': list(ex.artifacts), 'development': ex.development,
                        'network': ex.network})


def policy_sha256(c):
    """Everything in the runner configuration that changes what an authorized task may do."""
    return record_hash({'policy_version': POLICY_VERSION, 'authorization': c.authorization,
                        'reviewed_ref': c.reviewed_ref, 'require_reviewed_commit': c.require_reviewed_commit,
                        'env_allowlist': list(ENV_ALLOWLIST), 'max_timeout_seconds': c.max_timeout_seconds,
                        'max_cpu_seconds': c.max_cpu_seconds, 'max_memory_mb': c.max_memory_mb,
                        'max_output_bytes': c.max_output_bytes, 'max_attempts': c.max_attempts,
                        'dev_base_branch': c.dev_base_branch, 'dev_forbidden_paths': list(c.dev_forbidden_paths),
                        'dev_max_changed_files': c.dev_max_changed_files, 'dev_max_diff_lines': c.dev_max_diff_lines,
                        'dev_controls': [list(a) for a in c.dev_controls],
                        'dev_regression': [list(a) for a in c.dev_regression],
                        'dev_candidate_checks': [list(a) for a in c.dev_candidate_checks],
                        'dev_max_blob_bytes': c.dev_max_blob_bytes, 'dev_isolation': c.dev_isolation})


def authorization_payload(config, issue, spec):
    """What a human authorizes (and signs in signed mode). Its hash is the /authorize digest."""
    ex = config.executors.get(spec.get('executor'))
    return {'action': 'authorize_task', 'repo': config.repo, 'issue': issue, 'spec_sha256': spec_sha256(spec),
            'commit': spec.get('commit'), 'executor_sha256': executor_sha256(ex) if ex else None,
            'policy_sha256': policy_sha256(config)}


def authorization_digest(config, issue, spec):
    return record_hash(authorization_payload(config, issue, spec))


def _check_param(kind, value):
    if kind == 'int' or kind.startswith('int:'):
        lo, hi = 0, 10**9
        if kind != 'int':
            m = re.fullmatch(r'int:(\d+)\.\.(\d+)', kind)
            if not m:
                raise TaskError(f'bad integer range {kind!r}; use int:LO..HI')
            lo, hi = int(m.group(1)), int(m.group(2))
        if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
            raise TaskError(f'integer parameter must be between {lo} and {hi}')
        return str(value)
    if kind == 'path':
        p = Path(str(value))
        if not isinstance(value, str) or p.is_absolute() or '..' in p.parts or not value or value.startswith('-'):
            raise TaskError(f'path parameter must be relative inside the worktree: {value!r}')
        return value
    if kind == 'str':
        if not isinstance(value, str) or not value.strip() or len(value) > 4000:
            raise TaskError('string parameter empty or longer than 4000 characters')
        return value
    if kind.startswith('choice:'):
        options = kind.split(':', 1)[1].split('|')
        if value not in options:
            raise TaskError(f'parameter must be one of {options}')
        return value
    raise TaskError(f'unknown parameter type {kind}')


def fetch_artifact(comments, runner_actors, path=None):
    """Latest artifact posted by a runner login (optionally for ``path``), verified against its sha256."""
    found = None
    for c in comments:
        if c['author'] not in runner_actors:
            continue
        for m in _ARTIFACT.finditer(c['body']):
            meta = json.loads(m.group(1))
            if path is None or meta.get('path') == path:
                found = (meta, m.group(2))
    if not found:
        raise TaskError('no artifact from a runner login on this issue')
    meta, b64 = found
    data = base64.b64decode(b64, validate=True)
    if hashlib.sha256(data).hexdigest() != meta['sha256'] or len(data) != meta['bytes']:
        raise TaskError('artifact content does not match its recorded sha256')
    return meta, data


def build_argv(executor, params):
    if set(params) != set(executor.params):
        raise TaskError(f'{executor.name} takes exactly {sorted(executor.params)}')
    values = {k: _check_param(kind, params[k]) for k, kind in executor.params.items()}
    values['python'] = sys.executable
    out = []
    for part in executor.argv:
        m = re.fullmatch(r'\{(\w+)\}', part)
        if m:
            out.append(values[m.group(1)])          # whole-element substitution only; no shell, no splicing
        elif '{' in part:
            raise TaskError(f'executor {executor.name}: placeholders must be whole arguments')
        else:
            out.append(part)
    return out


def validate_spec(spec, config):
    ex = config.executors.get(spec['executor'])
    if ex is None:
        raise TaskError(f"executor {spec['executor']!r} is not in the allowlist")
    if not ex.enabled:
        raise TaskError(f'executor {ex.name} is disabled by configuration')
    if ex.development:
        paths = spec.get('paths')
        if not (isinstance(paths, list) and paths and all(isinstance(p, str) and p.strip() and not p.startswith('/')
                                                          and '..' not in p.split('/') for p in paths)):
            raise TaskError('development tasks must authorize a non-empty list of relative "paths"')
        forbidden = [p for p in paths if any(p.rstrip('/') == f or p.startswith(f + '/') or f.startswith(
            p.rstrip('/') + '/') for f in config.dev_forbidden_paths)]
        if forbidden:
            raise TaskError(f'authorized paths {forbidden} overlap forbidden paths')
    if not isinstance(spec.get('allow_regression_changes', False), bool):
        raise TaskError('allow_regression_changes must be true or false')
    if spec.get('allow_regression_changes') and not ex.development:
        raise TaskError('allow_regression_changes applies to development tasks only')
    if spec.get('priority', 'normal') not in PRIORITIES:
        raise TaskError(f'priority must be one of {list(PRIORITIES)}')
    commit = spec.get('commit')
    if ex.worktree and not (isinstance(commit, str) and _SHA.fullmatch(commit)):
        raise TaskError('commit must be a full 40-character lowercase commit SHA (refs and short SHAs are mutable '
                        'or ambiguous)')
    if not ex.worktree and commit is not None:
        raise TaskError(f'executor {ex.name} does not run in a worktree and cannot pin a commit')
    build_argv(ex, spec.get('params', {}))
    paths = spec.get('paths', [])
    if not isinstance(paths, list) or not all(isinstance(p, str) and p for p in paths):
        raise TaskError('paths must be a list of repository path prefixes')
    budget = spec.get('budget', {})
    limits = {'timeout_seconds': config.max_timeout_seconds, 'cpu_seconds': config.max_cpu_seconds,
              'memory_mb': config.max_memory_mb, 'max_attempts': config.max_attempts}
    for key, value in budget.items():
        if key not in limits:
            raise TaskError(f'unknown budget field {key}')
        if not isinstance(value, int) or value < 1 or value > limits[key]:
            raise TaskError(f'budget {key} must be between 1 and {limits[key]}')
    return ex


def paths_overlap(a, b):
    if not a or not b:
        return True                                  # an unscoped task conflicts with everything
    norm = lambda p: p.rstrip('/') + '/'
    return any(norm(x).startswith(norm(y)) or norm(y).startswith(norm(x)) for x in a for y in b)


# ------------------------------------------------------------------- locks
class FileLock:
    """Exclusive lock via O_CREAT|O_EXCL with owner and heartbeat; works on macOS, Linux and Windows."""

    def __init__(self, path, owner, stale_seconds):
        self.path, self.owner, self.stale_seconds = Path(path), owner, stale_seconds

    def _write(self, fd):
        os.write(fd, json.dumps({'owner': self.owner, 'pid': os.getpid(), 'host': socket.gethostname(),
                                 'heartbeat': time.time()}).encode())

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                if self.is_stale():
                    self.path.unlink(missing_ok=True)
                    continue
                return False
            try:
                self._write(fd)
            finally:
                os.close(fd)
            return True
        return False

    def info(self):
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return None

    def is_stale(self):
        info = self.info()
        if info is None:
            return True
        if time.time() - info.get('heartbeat', 0) > self.stale_seconds:
            return True
        if info.get('host') == socket.gethostname() and os.name == 'posix':
            try:
                os.kill(info['pid'], 0)              # POSIX only: on Windows os.kill terminates the process
            except ProcessLookupError:
                return True
            except PermissionError:
                return False
        return False

    def heartbeat(self):
        info = self.info()
        if not info or info.get('owner') != self.owner:
            raise TaskError(f'lost lock {self.path}')
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps({**info, 'heartbeat': time.time()}))
        os.replace(tmp, self.path)

    def release(self):
        info = self.info()
        if info and info.get('owner') == self.owner:
            self.path.unlink(missing_ok=True)


# ------------------------------------------------------------------- state
# Part of the authorized spec, so only the researcher's signed /authorize sets it; labels cannot reorder work.
PRIORITIES = {'high': 0, 'normal': 1, 'low': 2}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
  issue INTEGER PRIMARY KEY, title TEXT, spec TEXT, auth_sha256 TEXT, state TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0, not_before TEXT, lease_owner TEXT, lease_expires TEXT,
  pid INTEGER, last_error TEXT, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
  issue INTEGER, attempt INTEGER, worker TEXT, started_at TEXT, ended_at TEXT, exit_code INTEGER,
  outcome TEXT, wall_seconds REAL, cpu_seconds REAL, max_rss_kb INTEGER, log_path TEXT, log_sha256 TEXT,
  PRIMARY KEY (issue, attempt));
"""


class Runner:
    def __init__(self, config, github, clock=now):
        self.c, self.gh, self.clock = config, github, clock
        if not self.c.runner_actors:
            raise TaskError('runner_actors is required: claim notes from any other login are ignored')
        self.c.state_dir.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.c.state_dir / 'state.sqlite3', isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(_SCHEMA)
        self.audit_path = self.c.state_dir / 'audit.jsonl'
        self.owner = f'{self.c.worker_id}:{os.getpid()}'
        self.process_lock = FileLock(self.c.state_dir / 'runner.lock', self.owner,
                                     stale_seconds=max(3 * self.c.heartbeat_seconds, 60))

    # -- audit and state
    def audit(self, event, **fields):
        append_chained(self.audit_path, [{'at': iso(self.clock()), 'worker': self.c.worker_id, 'event': event,
                                          **fields}])

    def task(self, issue):
        return self.db.execute('SELECT * FROM tasks WHERE issue=?', (issue,)).fetchone()

    def move(self, issue, state, **fields):
        row = self.task(issue)
        old = row['state'] if row else None
        if old is not None and state != old and state not in TRANSITIONS[old]:
            raise TaskError(f'task {issue}: transition {old} -> {state} not allowed')
        fields['updated_at'] = iso(self.clock())
        if row is None:
            fields.setdefault('title', '')
            cols = ['issue', 'state', *fields]
            self.db.execute(f"INSERT INTO tasks ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                            (issue, state, *fields.values()))
        else:
            sets = ', '.join(f'{k}=?' for k in ['state', *fields])
            self.db.execute(f'UPDATE tasks SET {sets} WHERE issue=?', (state, *fields.values(), issue))
        if old != state:
            self.audit('transition', issue=issue, old=old, new=state,
                       **{k: v for k, v in fields.items() if k in ('auth_sha256', 'last_error', 'attempts')})
            label = STATE_LABELS.get(state)
            stale = [l for s, l in STATE_LABELS.items() if s != state]
            self.gh.labels(issue, add=[label] if label else [], remove=stale if label else [])

    # -- authorization
    def authorized(self, issue, payload, comments):
        """True if a valid authorization of exactly this payload exists and no later revocation."""
        digest, ok = record_hash(payload), False
        for c in comments:
            body = c['body']
            if RUNNER_MARK in body:
                continue                                     # runner output is never a control message
            if c['author'] not in self.c.authorized_actors:
                continue
            if _REVOKE.search(body):
                ok = False
                continue
            m = _AUTH.search(body)
            if not m or m.group(1) != digest:
                continue
            if self.c.authorization == 'signed':
                sig, principal = _SIG.search(body), _PRINCIPAL.search(body)
                try:
                    signing.verify(payload, sig and sig.group(1),
                                   principal and principal.group(1), self.c.allowed_signers)
                except signing.SignatureError as exc:
                    self.audit('authorization_rejected', issue=issue, reason=str(exc))
                    continue
            ok = True
        return ok

    def revoked(self, comments):
        last_auth = last_rev = -1
        for i, c in enumerate(comments):
            if RUNNER_MARK in c['body'] or c['author'] not in self.c.authorized_actors:
                continue
            if _REVOKE.search(c['body']):
                last_rev = i
            elif _AUTH.search(c['body']):
                last_auth = i
        return last_rev > last_auth

    # -- GitHub claims
    def claim_notes(self, comments):
        """Claim notes posted by a runner login. Anyone can comment on a public repository, so notes from
        other logins are ignored. A malformed note from a runner login counts as a foreign claim for one
        lease (fail closed)."""
        out = []
        for c in comments:
            if c['author'] not in self.c.runner_actors or RUNNER_MARK not in c['body']:
                continue
            m = _CLAIM.search(c['body'])
            if not m:
                continue
            try:
                d = json.loads(m.group(1))
                if not isinstance(d, dict) or not isinstance(d.get('claim_id'), str) or not isinstance(
                        d.get('worker'), str) or not (d.get('release') or parse_iso(d['lease_expires'])):
                    raise ValueError('incomplete claim note')
            except (ValueError, KeyError, TypeError):
                created = parse_iso(c['created_at'])
                d = {'claim_id': f"malformed-{c['id']}", 'worker': '?', 'owner': '?',
                     'claimed_at': iso(created), 'lease_expires': iso(created + timedelta(minutes=self.c.lease_minutes))}
            out.append(d)
        return out

    def active_claims(self, comments):
        """Claims not released whose latest lease (claim or renewal) has not expired, allowing for clock skew."""
        claims, expiry, released = {}, {}, set()
        for d in self.claim_notes(comments):
            cid = d['claim_id']
            if d.get('release'):
                released.add(cid)
                continue
            if not d.get('renew'):
                claims.setdefault(cid, d)
            if cid in claims:
                when = parse_iso(d['lease_expires'])
                expiry[cid] = max(expiry.get(cid, when), when)
        horizon = self.clock() - timedelta(seconds=self.c.max_clock_skew_seconds)
        return [{**d, 'lease_expires': iso(expiry[cid])} for cid, d in claims.items()
                if cid not in released and expiry[cid] > horizon]

    def _claim_note(self, issue, claim_id, release=False, text='', renew=False):
        d = {'claim_id': claim_id, 'worker': self.c.worker_id, 'owner': self.owner, 'issue': issue}
        if release:
            d['release'] = True
        else:
            d['renew' if renew else 'claimed_at'] = True if renew else iso(self.clock())
            d['lease_expires'] = iso(self.clock() + timedelta(minutes=self.c.lease_minutes))
        self.gh.comment(issue, f'<!-- crowdquant-claim {json.dumps(d, sort_keys=True)} -->\n{text}')
        return d

    # -- sync
    def sync(self):
        """Discover tasks and (re)evaluate validity and authorization. Never authorizes anything itself."""
        for issue in self.gh.tasks(TASK_LABEL):
            n, row = issue['number'], self.task(issue['number'])
            if row and row['state'] in ('claimed', 'running', 'done', 'failed', 'cancelled'):
                continue
            if row is None:
                self.move(n, 'discovered', title=issue['title'])
                row = self.task(n)
            trusted = self.c.task_authors or self.c.authorized_actors
            if issue.get('author') not in trusted:
                err = f"issue author {issue.get('author')!r} is not a trusted task author"
                if row['state'] != 'invalid' or row['last_error'] != err:
                    self.move(n, 'invalid', last_error=err, spec=None, auth_sha256=None)
                continue
            try:
                spec = parse_spec(issue['body'])
                validate_spec(spec, self.c)
            except TaskError as exc:
                if row['state'] != 'invalid' or row['last_error'] != str(exc):
                    self.move(n, 'invalid', last_error=str(exc), spec=None, auth_sha256=None)
                continue
            dup = self._duplicate_of(n, spec)
            if dup:
                err = f'duplicate of task #{dup}: an identical development spec is active or done'
                if row['state'] != 'invalid' or row['last_error'] != err:
                    self.move(n, 'invalid', last_error=err, spec=None, auth_sha256=None)
                continue
            payload = authorization_payload(self.c, n, spec)
            digest = record_hash(payload)
            comments = self.gh.comments(n)
            if row['auth_sha256'] and row['auth_sha256'] != digest:
                self.audit('authorization_subject_changed', issue=n, old=row['auth_sha256'], new=digest)
            target = 'authorized' if self.authorized(n, payload, comments) else 'needs_authorization'
            if row['state'] == 'retry_wait' and target == 'authorized' and row['auth_sha256'] == digest:
                continue
            if target != row['state'] or row['auth_sha256'] != digest:
                self.move(n, target, spec=json.dumps(spec, sort_keys=True), auth_sha256=digest)
                if target == 'needs_authorization':
                    self.gh.comment(n, f'Task spec is valid. Awaiting `/authorize sha256:{digest}` '
                                       f'({self.c.authorization} mode). The digest covers:\n\n```json\n'
                                       f'{json.dumps(payload, indent=1, sort_keys=True)}\n```\n'
                                       'The runner will not start the task otherwise.')

    def _duplicate_of(self, issue, spec):
        """Another issue with an identical development spec that is not failed or cancelled (overlapping work)."""
        ex = self.c.executors.get(spec.get('executor'))
        if not (ex and ex.development):
            return None
        mine = spec_sha256(spec)
        for row in self.db.execute("SELECT issue, spec FROM tasks WHERE issue != ? AND spec IS NOT NULL AND state "
                                   "NOT IN ('failed', 'cancelled', 'invalid')", (issue,)).fetchall():
            if spec_sha256(json.loads(row['spec'])) == mine:
                return row['issue']
        return None

    # -- crash recovery
    def recover(self):
        """Requeue or fail tasks left claimed or running by a crashed runner.

        Called while holding the process lock, so any claimed or running task owned by
        another process of this worker belongs to a runner that is gone. Its child
        process, if still alive, is killed. Tasks of other workers are recovered only
        when their lease has expired.
        """
        t = self.clock()
        for row in self.db.execute("SELECT * FROM tasks WHERE state IN ('claimed','running')").fetchall():
            owner = row['lease_owner'] or ''
            orphan = owner.split(':')[0] == self.c.worker_id and owner != self.owner
            expired = bool(row['lease_expires']) and parse_iso(row['lease_expires']) <= t
            if not (orphan or expired):
                continue
            if row['pid'] and self._alive(row['pid']):
                # Tasks run as session leaders (setsid), so their pid is their process group id. A reused pid
                # belonging to an unrelated process is almost never a group leader; skip it if it is not.
                try:
                    if os.getpgid(row['pid']) == row['pid']:
                        os.killpg(row['pid'], 9)
                    else:
                        self.audit('orphan_not_killed', issue=row['issue'], pid=row['pid'],
                                   reason='pid is not a process group leader (possible pid reuse)')
                except (ProcessLookupError, PermissionError, OSError):
                    pass
            self.move(row['issue'], 'interrupted', last_error='runner stopped during the task (crash or expired '
                                                              'lease)')
            self.db.execute("UPDATE runs SET ended_at=?, outcome='interrupted' WHERE issue=? AND attempt=? AND "
                            "ended_at IS NULL", (iso(t), row['issue'], row['attempts']))
            self._retry_or_fail(row['issue'], row['attempts'], 'interrupted')
            (self.c.state_dir / 'locks' / f"task-{row['issue']}.lock").unlink(missing_ok=True)
            self.audit('recovered', issue=row['issue'], previous_owner=owner)

    @staticmethod
    def _alive(pid):
        if not pid or os.name != 'posix':
            return False
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True

    def _max_attempts(self, issue):
        spec = json.loads(self.task(issue)['spec'] or '{}')
        return min(spec.get('budget', {}).get('max_attempts', self.c.max_attempts), self.c.max_attempts)

    def _retry_or_fail(self, issue, attempts, reason):
        if attempts < self._max_attempts(issue):
            self.move(issue, 'retry_wait', not_before=iso(self.clock() + timedelta(
                minutes=self.c.retry_backoff_minutes * attempts)), lease_owner=None, lease_expires=None)
        else:
            self.move(issue, 'failed', last_error=f'{reason}; attempt limit reached', lease_owner=None,
                      lease_expires=None)
            self.gh.comment(issue, f'Task failed after {attempts} attempt(s): {reason}. Not retried.')

    # -- budgets
    def budget_left(self):
        since = iso(self.clock() - timedelta(days=1))
        runs, cpu = self.db.execute('SELECT COUNT(*), COALESCE(SUM(cpu_seconds), 0) FROM runs WHERE started_at>=?',
                                    (since,)).fetchone()
        return runs < self.c.max_runs_per_day and cpu < self.c.max_cpu_hours_per_day * 3600

    # -- selection
    def runnable(self):
        t = self.clock()
        running = [json.loads(r['spec']).get('paths', []) for r in
                   self.db.execute("SELECT spec FROM tasks WHERE state IN ('claimed','running')").fetchall()]
        if len(running) >= self.c.max_concurrent:
            return []
        out = []
        for row in self.db.execute("SELECT * FROM tasks WHERE state IN ('authorized','retry_wait') "
                                   "ORDER BY issue").fetchall():
            if row['not_before'] and parse_iso(row['not_before']) > t:
                continue
            spec = json.loads(row['spec'])
            if not set(spec.get('requires', [])) <= self.c.capabilities:
                continue
            if any(paths_overlap(spec.get('paths', []), p) for p in running):
                continue
            out.append(row)
        # Highest priority first; within a priority, fresh tasks before retries, then oldest issue.
        return sorted(out, key=lambda r: (PRIORITIES[json.loads(r['spec']).get('priority', 'normal')],
                                          r['state'] == 'retry_wait', r['issue']))

    # -- claim and execute
    def claim(self, row):
        issue = row['issue']
        try:
            comments = self.gh.comments(issue)
        except GitHubError as exc:
            self.audit('claim_skipped', issue=issue, reason=f'GitHub unavailable: {exc}')
            return None
        payload = authorization_payload(self.c, issue, json.loads(row['spec']))
        if record_hash(payload) != row['auth_sha256'] or self.revoked(comments) or \
                not self.authorized(issue, payload, comments):
            self.move(issue, 'needs_authorization')
            return None
        if [c for c in self.active_claims(comments) if c['owner'] != self.owner]:
            self.audit('claim_skipped', issue=issue, reason='active claim by another worker')
            return None
        if not self.c.multi_worker and any(d['worker'] != self.c.worker_id for d in self.claim_notes(comments)):
            self.audit('claim_skipped', issue=issue, reason='another worker has claimed this task; multi_worker is off')
            return None
        lock = FileLock(self.c.state_dir / 'locks' / f'task-{issue}.lock', self.owner, self.c.lease_minutes * 60)
        if not lock.acquire():
            self.audit('claim_skipped', issue=issue, reason='local task lock held')
            return None
        claim_id = f'{self.c.worker_id}-{issue}-{row["attempts"] + 1}-{int(time.time() * 1000)}'
        try:
            mine = self._claim_note(issue, claim_id, text=f'Claimed by `{self.c.worker_id}` (attempt '
                                                           f'{row["attempts"] + 1}).')
            # Race resolution: re-read; the earliest active claim wins.
            active = sorted(self.active_claims(self.gh.comments(issue)),
                            key=lambda d: (d['claimed_at'], d['claim_id']))
        except GitHubError as exc:
            # Ambiguous: the claim may or may not exist remotely. Do not run. A claim that did land blocks
            # other workers until its lease expires, which errs toward no overlap.
            lock.release()
            self.audit('claim_error', issue=issue, claim_id=claim_id, reason=str(exc))
            return None
        if active and active[0]['claim_id'] != claim_id:
            self._claim_note(issue, claim_id, release=True, text='Lost the claim race; released.')
            lock.release()
            self.audit('claim_lost', issue=issue)
            return None
        self.move(issue, 'claimed', lease_owner=self.owner, lease_expires=mine['lease_expires'])
        return lock, claim_id, parse_iso(mine['lease_expires'])

    def execute(self, row, lock, claim_id, lease_expires):
        issue, spec = row['issue'], json.loads(row['spec'])
        ex = self.c.executors[spec['executor']]
        argv = build_argv(ex, spec.get('params', {}))
        attempt = row['attempts'] + 1
        budget = spec.get('budget', {})
        timeout = budget.get('timeout_seconds', self.c.max_timeout_seconds)
        log_path = self.c.state_dir / 'logs' / f'task-{issue}-attempt-{attempt}.log'
        log_path.parent.mkdir(parents=True, exist_ok=True)
        sandbox = self._isolation(issue) if ex.development else None
        ws_root = self.c.state_dir / 'workspaces' / f'task-{issue}'
        try:
            if ex.development:
                # Untrusted work happens in a standalone repository, never in a worktree of the runner's clone.
                self._verify_commit(spec['commit'])
                if ws_root.exists():
                    shutil.rmtree(ws_root)
                cwd = devloop.prepare_workspace(self.c.repo_dir, spec['commit'], ws_root / 'session')
            else:
                cwd = self._worktree(issue, spec) if ex.worktree else self.c.repo_dir
        except (TaskError, devloop.DevError, subprocess.SubprocessError, OSError) as exc:
            return self._reject(issue, claim_id, lock, attempt, 'revision_rejected', exc, 'revision check failed')
        if ex.development:
            problems = devloop.self_test(sandbox, ws_root / 'selftest', self.c.state_dir / 'selftest')
            if problems:
                return self._reject(issue, claim_id, lock, attempt, 'isolation_failed', '; '.join(problems),
                                    'the sandbox for untrusted code could not be demonstrated')
        started = self.clock()
        self.db.execute('INSERT OR REPLACE INTO runs (issue, attempt, worker, started_at) VALUES (?,?,?,?)',
                        (issue, attempt, self.c.worker_id, iso(started)))
        self.move(issue, 'running', attempts=attempt)
        self.audit('start', issue=issue, attempt=attempt, argv=argv, cwd=str(cwd), timeout_seconds=timeout,
                   isolation=sandbox.mode if sandbox else None)
        report = ''
        with open(log_path, 'wb') as log:
            sup = _Supervision(self, issue, claim_id, lease_expires, lock, budget, timeout, log)
            env = self._task_env(issue, cwd, spec.get('commit'), ex.development, ws_root)
            run_argv = sandbox.wrap(argv, [ws_root / 'session', ws_root / 'home', ws_root / 'tmp'],
                                    network=ex.network, name='session') if ex.development else argv
            outcome, code = sup.step(run_argv, cwd, env)
            if outcome == 'succeeded' and ex.development:
                outcome, report = self._develop(issue, attempt, spec, ws_root, sup, sandbox, log)
            if outcome not in ('succeeded', 'cancelled'):
                log.write(f'\n[runner] outcome={outcome} exit={code}\n'.encode())
        cpu, rss = sup.cpu_used(), self._children_usage()[1]
        self._usage_delta = (cpu, rss)
        if outcome == 'succeeded' and ex.artifacts:
            try:
                self._return_artifacts(issue, attempt, ex, spec.get('params', {}), cwd)
            except TaskError as exc:
                self.audit('artifact_error', issue=issue, attempt=attempt, reason=str(exc))
                with open(log_path, 'ab') as f:
                    f.write(f'\n[runner] artifact error: {exc}\n'.encode())
                outcome = 'artifact_error'
        data = log_path.read_bytes()
        self.db.execute('UPDATE runs SET ended_at=?, exit_code=?, outcome=?, wall_seconds=?, cpu_seconds=?, '
                        'max_rss_kb=?, log_path=?, log_sha256=? WHERE issue=? AND attempt=?',
                        (iso(self.clock()), code, outcome, (self.clock() - started).total_seconds(), cpu, rss,
                         str(log_path), record_hash(data.decode(errors='replace')), issue, attempt))
        self.audit('end', issue=issue, attempt=attempt, outcome=outcome, exit_code=code, cpu_seconds=cpu)
        tail = data[-1500:].decode(errors='replace')
        self._claim_note(issue, claim_id, release=True, text=(
            f'Attempt {attempt} on `{self.c.worker_id}`: **{outcome}** (exit {code}, CPU {cpu:.1f} s).\n\n{report}'
            f'```text\n{tail}\n```'))
        lock.release()
        if outcome == 'cancelled':
            self.move(issue, 'cancelled', lease_owner=None, lease_expires=None, last_error='revoked')
        elif outcome == 'succeeded':
            self.move(issue, 'done', lease_owner=None, lease_expires=None, last_error=None)
        else:
            self.db.execute('UPDATE tasks SET last_error=? WHERE issue=?', (outcome, issue))
            self._retry_or_fail(issue, attempt, outcome)
        return outcome

    def _reject(self, issue, claim_id, lock, attempt, outcome, reason, text):
        """Fail an attempt before anything ran (fail closed, no retry)."""
        self.audit(outcome, issue=issue, reason=str(reason))
        self._claim_note(issue, claim_id, release=True, text=f'Not run: {text} ({reason}).')
        lock.release()
        self.move(issue, 'running', attempts=attempt)
        self.move(issue, 'failed', last_error=f'{outcome}: {reason}', lease_owner=None, lease_expires=None)
        return outcome

    def _isolation(self, issue):
        """Sandbox for untrusted code: the runner's home, state, repository and trust files are out of reach."""
        denied = {Path.home(), self.c.state_dir, self.c.repo_dir, Path(self.c.allowed_signers).parent,
                  Path('/Volumes')}
        denied = tuple(sorted({str(Path(d).expanduser().resolve()) for d in denied}))
        prefixes = {sys.prefix, sys.base_prefix, sys.exec_prefix, os.path.dirname(os.path.realpath(sys.executable))}
        readable = tuple(sorted(p for p in {str(Path(x).resolve()) for x in prefixes}
                                if any(p == d or p.startswith(d + os.sep) for d in denied)))
        return devloop.Isolation(self.c.dev_isolation, self.c.state_dir / 'profiles' / f'task-{issue}', denied,
                                 readable)

    def _develop(self, issue, attempt, spec, ws_root, sup, sandbox, log):
        """Export, inspect, validate and publish a development session. Returns (outcome, report).

        Every untrusted step runs through ``sup`` inside the sandbox; inspection and publication run in the
        runner's own repository. Nothing is pushed unless the lease and authorization are re-confirmed.
        """
        base, py = spec['commit'], sys.executable
        stop = ('timeout', 'cancelled', 'lease_lost', 'output_limit', 'resource_limit')

        def reject(problems, kind='Scope check failed'):
            self.audit('dev_rejected', issue=issue, attempt=attempt, problems=problems)
            return 'validation_failed', f'Not published. {kind}:\n' + ''.join(f'- {p}\n' for p in problems[:20]) + '\n'

        session = ws_root / 'session'
        export = ws_root / 'export'
        export.mkdir(parents=True, exist_ok=True)
        log.write(b'\n[runner] export\n')
        outcome, code = sup.step(sandbox.wrap([py, '-I', '-c', devloop.EXPORT, base, str(export / 'session.bundle')],
                                              [session, export, ws_root / 'home', ws_root / 'tmp'], name='export'),
                                 session,
                                 self._task_env(issue, session, base, True, ws_root))
        if outcome in stop:
            return outcome, f'Not published: {outcome} during export.\n\n'
        if code in devloop.EXPORT_ERRORS:
            return reject([devloop.EXPORT_ERRORS[code]], 'History check failed')
        try:
            head = devloop.import_bundle(self.c.repo_dir, export / 'session.bundle',
                                         f'refs/crowdquant/task-{issue}-{attempt}')
            ch = devloop.inspect(self.c.repo_dir, base, head)
        except devloop.DevError as exc:
            return reject([str(exc)], 'History check failed')
        problems = devloop.check_scope(ch, spec.get('paths', []), self.c)
        if problems:
            return reject(problems)
        # Validation inputs are built by the runner from its own repository and mounted read-only by the sandbox:
        # the candidate tree, the reviewed revision (trusted controls) and candidate code with reviewed tests.
        try:
            trees = {'candidate': devloop.prepare_workspace(self.c.repo_dir, head, ws_root / 'candidate'),
                     'trusted': devloop.prepare_workspace(self.c.repo_dir, base, ws_root / 'trusted')}
            expected = {'candidate': head, 'trusted': base}
            regression_commit = None
            if self.c.dev_regression:
                regression_commit = devloop.regression_tree(self.c.repo_dir, base, head)
                trees['regression'] = devloop.prepare_workspace(self.c.repo_dir, regression_commit,
                                                                ws_root / 'regression')
                expected['regression'] = regression_commit
        except devloop.DevError as exc:
            return reject([str(exc)], 'Validation setup failed')
        tree = devloop._git(self.c.repo_dir, 'rev-parse', f'{head}^{{tree}}').strip()
        allow_regression = bool(spec.get('allow_regression_changes'))
        checks = []
        groups = (('control', self.c.dev_controls, trees['candidate']),
                  ('regression', self.c.dev_regression, trees.get('regression')),
                  ('candidate', self.c.dev_candidate_checks, trees['candidate']))
        k = 0
        for kind, commands, cwd in groups:
            for template in commands:
                k += 1
                argv = [py if a == '{python}' else a.replace('{trusted}', str(trees['trusted']))
                        .replace('{base}', base) for a in template]
                scratch = ws_root / 'scratch' / f'{k:02d}-{kind}'
                if scratch.exists():
                    shutil.rmtree(scratch)
                scratch.mkdir(parents=True)
                env = self._task_env(issue, trees['trusted'] if kind == 'control' else cwd, base, True, ws_root,
                                     scratch)
                log.write(f"\n[runner] {kind}: {' '.join(argv)}\n".encode())
                outcome, code = sup.step(sandbox.wrap(argv, [scratch], name=f'validate-{k:02d}',
                                                      readable=list(trees.values())), cwd, env)
                if outcome in stop:
                    self.audit('dev_stopped', issue=issue, attempt=attempt, outcome=outcome, step=' '.join(argv))
                    return outcome, f'Not published: {outcome} during validation (`{" ".join(argv)}`).\n\n'
                checks.append({'kind': kind, 'argv': ' '.join(template), 'exit': code,
                               **({'allowed': True} if kind == 'regression' and code != 0 and allow_regression
                                  else {})})
        # Bind the results to the bytes: every tree must be exactly its commit after all checks ran.
        changed = [f'{name}: {p}' for name, path in trees.items()
                   for p in devloop.verify_checkout(self.c.repo_dir, expected[name], path)]
        if changed:
            return reject(changed, 'A validation input changed during validation')
        report, report_sha = devloop.validation_report(issue, attempt, base, head, tree, regression_commit, checks,
                                                       True)
        reports = self.c.state_dir / 'reports'
        reports.mkdir(parents=True, exist_ok=True)
        (reports / f'task-{issue}-attempt-{attempt}.json').write_text(json.dumps(report, indent=1, sort_keys=True))
        self.audit('dev_validated', issue=issue, attempt=attempt, report_sha256=report_sha, candidate_tree=tree,
                   checks=checks, **ch.summary())
        failed = [c for c in checks if c['exit'] != 0 and not c.get('allowed')]
        if failed:
            return 'validation_failed', 'Not published. Validation failed:\n' + ''.join(
                f'- {c["kind"]} `{c["argv"]}`: exit {c["exit"]}\n' for c in failed) + '\n'
        branch = f'agent/task-{issue}-{attempt}'
        try:
            published, published_tree = devloop.squash(self.c.repo_dir, base, head,
                                                       devloop.commit_message(issue, attempt, ch, tree, report_sha))
            if published_tree != report['candidate_tree']:
                raise devloop.DevError('published tree differs from the tree named in the validation report')
        except devloop.DevError as exc:
            return 'publish_failed', f'Validated but not published: {exc}\n\n'
        # Last check before anything leaves the machine: still authorized, still our lease, within budget.
        outcome = sup.confirm()
        if outcome:
            self.audit('dev_not_published', issue=issue, attempt=attempt, reason=outcome)
            return outcome, f'Validated but not published: {outcome} at the pre-publication check.\n\n'
        try:
            pushed = devloop.push_branch(self.c.repo_dir, published, branch)
            pr = self.gh.find_pull(branch) or self.gh.create_draft_pull(
                self.c.dev_base_branch, branch, f'Agent task #{issue}: {self.task(issue)["title"]}'[:120],
                devloop.pull_body(issue, spec, ch, checks, self.c.worker_id, published, tree, report, report_sha))
        except (devloop.DevError, GitHubError) as exc:
            self.audit('dev_publish_failed', issue=issue, attempt=attempt, reason=str(exc))
            return 'publish_failed', f'Validated but not published: {exc}\n\n'
        self.audit('dev_published', issue=issue, attempt=attempt, branch=branch, session_head=head,
                   published=published, tree=tree, report_sha256=report_sha, push=pushed, pull=pr.get('url'))
        return 'succeeded', (f'Draft pull request: {pr.get("url")} (branch `{branch}`, commit `{published[:12]}` '
                             f'built from the validated tree).\n\n')

    def _return_artifacts(self, issue, attempt, ex, params, cwd):
        """Copy declared result files out of the worktree and post them, hash-bound, on the issue.

        The worktree is replaced on the next attempt, so results are kept under state_dir/artifacts and
        returned through GitHub (python -m ops fetch-artifact). Files must stay inside the worktree (no
        symlink escape) and be small UTF-8 text.
        """
        root = Path(cwd).resolve()
        for name in ex.artifacts:
            rel = params[name]
            path = (root / rel)
            if path.is_symlink() or not path.resolve().is_relative_to(root):
                raise TaskError(f'artifact {rel!r} leaves the worktree')
            if not path.is_file():
                raise TaskError(f'artifact {rel!r} was not written')
            data = path.read_bytes()
            if len(data) > MAX_ARTIFACT_BYTES:
                raise TaskError(f'artifact {rel!r} is {len(data)} bytes; the limit is {MAX_ARTIFACT_BYTES}')
            try:
                data.decode('utf-8')
            except UnicodeDecodeError:
                raise TaskError(f'artifact {rel!r} is not UTF-8 text') from None
            digest = hashlib.sha256(data).hexdigest()
            keep = self.c.state_dir / 'artifacts' / f'task-{issue}' / f'attempt-{attempt}'
            keep.mkdir(parents=True, exist_ok=True)
            (keep / Path(rel).name).write_bytes(data)
            meta = {'issue': issue, 'attempt': attempt, 'worker': self.c.worker_id, 'path': rel, 'bytes': len(data),
                    'sha256': digest, 'encoding': 'base64'}
            self.gh.comment(issue, f'<!-- crowdquant-artifact {json.dumps(meta, sort_keys=True)} '
                                   f'{base64.b64encode(data).decode()} -->\n'
                                   f'Result file `{rel}` ({len(data)} bytes, sha256 `{digest}`). Retrieve with '
                                   f'`python -m ops fetch-artifact {issue} --path {rel}`.')
            self.audit('artifact', issue=issue, attempt=attempt, path=rel, sha256=digest, bytes=len(data))

    def _git(self, *args, cwd=None, check=True):
        proc = subprocess.run(['git', '-C', str(cwd or self.c.repo_dir), *args], capture_output=True, text=True,
                              timeout=300)
        if check and proc.returncode:
            raise TaskError(f'git {args[0]} failed: {proc.stderr.strip()[:300]}')
        return proc

    def _verify_commit(self, commit):
        self._git('fetch', '--quiet', 'origin', check=False)
        if self._git('cat-file', '-e', f'{commit}^{{commit}}', check=False).returncode:
            raise TaskError(f'commit {commit} is not available locally after fetch')
        if self.c.require_reviewed_commit and \
                self._git('merge-base', '--is-ancestor', commit, self.c.reviewed_ref, check=False).returncode:
            raise TaskError(f'commit {commit} is not contained in {self.c.reviewed_ref}')

    def _worktree(self, issue, spec):
        """Check out exactly the authorized commit in a fresh worktree, or raise (fail closed)."""
        commit = spec['commit']
        path = self.c.state_dir / 'worktrees' / f'task-{issue}'
        self._verify_commit(commit)
        if path.exists():
            self._git('worktree', 'remove', '--force', str(path), check=False)
        self._git('worktree', 'add', '--detach', str(path), commit)
        head = self._git('rev-parse', 'HEAD', cwd=path).stdout.strip()
        dirty = self._git('status', '--porcelain', '--untracked-files=all', cwd=path).stdout.strip()
        if head != commit or dirty:
            raise TaskError(f'checkout mismatch: HEAD {head}, expected {commit}' + (' (dirty)' if dirty else ''))
        return path

    def _limits(self, cpu, memory_mb):
        if os.name != 'posix':
            return None
        import resource
        cpu = max(1, int(cpu + 0.999))
        mem = memory_mb * 1024 * 1024

        def apply():
            os.setsid() if hasattr(os, 'setsid') else None
            resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 5))
            for name in ('RLIMIT_AS', 'RLIMIT_DATA'):
                try:
                    resource.setrlimit(getattr(resource, name), (mem, mem))
                except (ValueError, OSError, AttributeError):
                    pass                                     # not enforced on every platform (macOS); documented
        return apply

    def _task_env(self, issue, cwd, commit, development=False, ws_root=None, scratch=None):
        env = {k: v for k, v in os.environ.items() if k in ENV_ALLOWLIST}
        env['CROWDQUANT_TASK'] = str(issue)
        # Imports must come from the pinned checkout, not from the runner's own installation.
        env['PYTHONPATH'] = str(Path(cwd).resolve())
        if commit:
            env['CROWDQUANT_COMMIT'] = commit
        if development:
            # Defence in depth; the enforced boundary is the sandbox (devloop.Isolation). No Git or GitHub
            # configuration, credential helper, prompts or tokens; home and temporary files inside the workspace.
            home, tmp = (scratch / 'home', scratch / 'tmp') if scratch else (ws_root / 'home', ws_root / 'tmp')
            home.mkdir(parents=True, exist_ok=True)
            tmp.mkdir(parents=True, exist_ok=True)
            env.update({'HOME': str(home), 'USERPROFILE': str(home), 'TMPDIR': str(tmp), 'TEMP': str(tmp),
                        'TMP': str(tmp), 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1',
                        'GIT_TERMINAL_PROMPT': '0', 'GIT_ASKPASS': '', 'SSH_ASKPASS': '',
                        'GIT_AUTHOR_NAME': 'CrowdQuant agent', 'GIT_AUTHOR_EMAIL': 'agent@example.invalid',
                        'GIT_COMMITTER_NAME': 'CrowdQuant agent', 'GIT_COMMITTER_EMAIL': 'agent@example.invalid'})
            if scratch:
                env['PYTHONDONTWRITEBYTECODE'] = '1'           # validation trees are read-only
        return env

    @staticmethod
    def _children_usage():
        if os.name != 'posix':
            return (0.0, 0)
        import resource
        u = resource.getrusage(resource.RUSAGE_CHILDREN)
        rss = u.ru_maxrss // 1024 if sys.platform == 'darwin' else u.ru_maxrss      # bytes on macOS, KiB on Linux
        return (u.ru_utime + u.ru_stime, rss)

    @staticmethod
    def _kill_group(pid):
        if os.name == 'posix':
            try:
                os.killpg(pid, 9)
            except (ProcessLookupError, PermissionError, OSError):
                pass

    @staticmethod
    def _kill(proc):
        try:
            if os.name == 'posix':
                os.killpg(proc.pid, 9)
            else:
                proc.kill()
        except (ProcessLookupError, PermissionError, OSError):
            proc.kill()

    # -- one pass
    def run_once(self):
        if not self.process_lock.acquire():
            raise TaskError(f'another runner holds {self.process_lock.path}')
        try:
            self.audit('pass_start')
            self.recover()
            self.sync()
            ran = []
            if not self.budget_left():
                self.audit('budget_exhausted')
                return ran
            for row in self.runnable():
                claimed = self.claim(row)
                if claimed:
                    ran.append((row['issue'], self.execute(self.task(row['issue']), *claimed)))
                    break                                     # one task per pass keeps budgets simple
            return ran
        finally:
            self.process_lock.release()

    def export(self):
        """Task states for status/tasks.json (no logs, no paths outside the repository)."""
        rows = self.db.execute('SELECT issue, title, state, attempts, auth_sha256, last_error, updated_at '
                               'FROM tasks ORDER BY issue').fetchall()
        return [dict(r) for r in rows]


class _Supervision:
    """One bounded supervisor for every process of an attempt (independent review of PR #38, finding 2).

    The session, the export step and each validation command share:
    - one wall-clock deadline;
    - one aggregate CPU budget (each process gets the remainder as its rlimit, and the total is checked
      after each process);
    - one output limit over the attempt's log;
    - lease heartbeats, lease renewal, revocation and rival-claim checks, and fencing.

    ``confirm()`` repeats the GitHub checks synchronously before publication and treats any failure to confirm
    as a lost lease.
    """

    def __init__(self, runner, issue, claim_id, lease_expires, lock, budget, timeout, log):
        self.r, self.c, self.issue, self.claim_id, self.lock, self.log = runner, runner.c, issue, claim_id, lock, log
        self.deadline = time.monotonic() + timeout
        self.cpu_budget = budget.get('cpu_seconds', self.c.max_cpu_seconds)
        self.memory_mb = budget.get('memory_mb', self.c.max_memory_mb)
        self.cpu0 = runner._children_usage()[0]
        self.remote_expiry = lease_expires
        self.renew_every = self.c.lease_minutes * 60 / 3
        self.fence_margin = self.renew_every / 2
        self.last_beat = self.last_renew = time.monotonic()

    def cpu_used(self):
        return max(0.0, self.r._children_usage()[0] - self.cpu0)

    def _github(self, strict):
        try:
            comments = self.r.gh.comments(self.issue)
            if self.r.revoked(comments):
                return 'cancelled'
            rival = [c for c in self.r.active_claims(comments)
                     if c['owner'] != self.r.owner and c['claim_id'] != self.claim_id]
            if rival:
                self.r.audit('fenced', issue=self.issue, reason='another active claim appeared')
                return 'lease_lost'
            note = self.r._claim_note(self.issue, self.claim_id, renew=True)
            self.remote_expiry = parse_iso(note['lease_expires'])
            self.r.audit('lease_renewed', issue=self.issue, lease_expires=note['lease_expires'])
        except GitHubError as exc:
            # The renewal may or may not have landed; only a confirmed expiry is relied on.
            self.r.audit('lease_renewal_failed', issue=self.issue, reason=str(exc))
            if strict:
                self.r.audit('fenced', issue=self.issue, reason=f'could not confirm the lease: {exc}')
                return 'lease_lost'
        return None

    def _fenced(self):
        if self.r.clock() >= self.remote_expiry - timedelta(seconds=self.fence_margin):
            self.r.audit('fenced', issue=self.issue, reason='remote lease could not be renewed in time')
            return 'lease_lost'
        return None

    def tick(self):
        """Periodic checks while a process runs. Returns a stop outcome or None."""
        t = time.monotonic()
        if t > self.deadline:
            return 'timeout'
        if self.log.tell() > self.c.max_output_bytes:
            return 'output_limit'
        if self.cpu_used() > self.cpu_budget:
            return 'resource_limit'
        if t - self.last_beat >= self.c.heartbeat_seconds:
            self.lock.heartbeat()
            self.r.process_lock.heartbeat()
            self.r.db.execute('UPDATE tasks SET lease_expires=? WHERE issue=?',
                              (iso(self.r.clock() + timedelta(minutes=self.c.lease_minutes)), self.issue))
            self.last_beat = t
        if t - self.last_renew >= self.renew_every:
            self.last_renew = t
            stop = self._github(strict=False)
            if stop:
                return stop
        return self._fenced()

    def confirm(self):
        """Synchronous pre-publication check: within budget, authorized, lease confirmed with margin."""
        stop = self.tick() or self._github(strict=True)
        if stop:
            return stop
        self.last_renew = time.monotonic()
        return self._fenced()

    def step(self, argv, cwd, env):
        """Run one process under the shared budget. Returns (outcome, exit code)."""
        stop = self.tick()
        if stop:
            return stop, None
        remaining = self.cpu_budget - self.cpu_used()
        self.log.flush()
        proc = subprocess.Popen(argv, cwd=cwd, stdout=self.log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                env=env, preexec_fn=self.r._limits(remaining, self.memory_mb))
        self.r.db.execute('UPDATE tasks SET pid=? WHERE issue=?', (proc.pid, self.issue))
        while True:
            try:
                code = proc.wait(timeout=min(1.0, self.c.heartbeat_seconds))
                break
            except subprocess.TimeoutExpired:
                pass
            stop = self.tick()
            if stop:
                self.r._kill(proc)            # the whole process group: sandbox-exec, the command, its children
                return stop, proc.wait()
        self.r._kill_group(proc.pid)          # stray children that outlived a finished command
        if os.name == 'posix' and code < 0 and -code in (24, 9):
            return 'resource_limit', code     # SIGXCPU or SIGKILL
        if self.cpu_used() > self.cpu_budget:
            return 'resource_limit', code
        return ('succeeded' if code == 0 else 'failed'), code



def verify_audit(path):
    rows, head = read_chained(path)
    return {'events': len(rows), 'head_sha256': head}
