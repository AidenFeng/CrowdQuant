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
import socket
import sqlite3
import subprocess
import sys
import time
import tomllib
from crowdquant import signing
from crowdquant.chain import append_chained, read_chained
from crowdquant.evidence import record_hash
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
    dev_validation: tuple = (('{python}', '-m', 'unittest', 'discover', '-s', 'tests'),
                             ('{python}', '-m', 'crowdquant.integrity', 'check'),
                             ('{python}', '-m', 'crowdquant.holdout', 'check'),
                             ('{python}', 'docs/assets/diagrams/build.py', '--check'),
                             ('{python}', '-m', 'ops', 'status', '--check'))
    dev_validation_timeout_seconds: int = 1800
    repo_dir: Path = Path('.')


def load_config(path, worker_id=None, state_dir=None):
    raw = tomllib.loads(Path(path).read_text(encoding='utf-8'))
    execs = {}
    for name, e in raw.pop('executors', {}).items():
        execs[name] = Executor(name, tuple(e['argv']), dict(e.get('params', {})), e.get('enabled', True),
                               e.get('worktree', True), e.get('note', ''), tuple(e.get('artifacts', ())),
                               bool(e.get('development', False)))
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
    if 'dev_validation' in raw:
        raw['dev_validation'] = tuple(tuple(a) for a in raw['dev_validation'])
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
    allowed = {'executor', 'params', 'requires', 'paths', 'budget', 'commit', 'priority'}
    if set(spec) - allowed:
        raise TaskError(f'unknown spec fields {sorted(set(spec) - allowed)}')
    return spec


def spec_sha256(spec):
    return record_hash(spec)


def executor_sha256(ex):
    return record_hash({'name': ex.name, 'argv': list(ex.argv), 'params': ex.params, 'enabled': ex.enabled,
                        'worktree': ex.worktree, 'artifacts': list(ex.artifacts), 'development': ex.development})


def policy_sha256(c):
    """Everything in the runner configuration that changes what an authorized task may do."""
    return record_hash({'policy_version': POLICY_VERSION, 'authorization': c.authorization,
                        'reviewed_ref': c.reviewed_ref, 'require_reviewed_commit': c.require_reviewed_commit,
                        'env_allowlist': list(ENV_ALLOWLIST), 'max_timeout_seconds': c.max_timeout_seconds,
                        'max_cpu_seconds': c.max_cpu_seconds, 'max_memory_mb': c.max_memory_mb,
                        'max_output_bytes': c.max_output_bytes, 'max_attempts': c.max_attempts,
                        'dev_base_branch': c.dev_base_branch, 'dev_forbidden_paths': list(c.dev_forbidden_paths),
                        'dev_max_changed_files': c.dev_max_changed_files, 'dev_max_diff_lines': c.dev_max_diff_lines,
                        'dev_validation': [list(a) for a in c.dev_validation],
                        'dev_validation_timeout_seconds': c.dev_validation_timeout_seconds})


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
        try:
            cwd = self._worktree(issue, spec) if ex.worktree else self.c.repo_dir
        except (TaskError, subprocess.SubprocessError, OSError) as exc:
            self.audit('revision_rejected', issue=issue, reason=str(exc))
            self._claim_note(issue, claim_id, release=True, text=f'Not run: revision check failed ({exc}).')
            lock.release()
            self.move(issue, 'running', attempts=attempt)
            self.move(issue, 'failed', last_error=f'revision_rejected: {exc}', lease_owner=None, lease_expires=None)
            return 'revision_rejected'
        started = self.clock()
        self.db.execute('INSERT OR REPLACE INTO runs (issue, attempt, worker, started_at) VALUES (?,?,?,?)',
                        (issue, attempt, self.c.worker_id, iso(started)))
        self.move(issue, 'running', attempts=attempt)
        self.audit('start', issue=issue, attempt=attempt, argv=argv, cwd=str(cwd), timeout_seconds=timeout)
        outcome, code = self._run(issue, argv, cwd, log_path, timeout, budget, lock, claim_id, lease_expires,
                                  spec.get('commit'), development=ex.development)
        report = ''
        if outcome == 'succeeded' and ex.development:
            outcome, report = self._develop(issue, attempt, spec, cwd, log_path)
        if outcome == 'succeeded' and ex.artifacts:
            try:
                self._return_artifacts(issue, attempt, ex, spec.get('params', {}), cwd)
            except TaskError as exc:
                self.audit('artifact_error', issue=issue, attempt=attempt, reason=str(exc))
                with open(log_path, 'ab') as f:
                    f.write(f'\n[runner] artifact error: {exc}\n'.encode())
                outcome = 'artifact_error'
        data = log_path.read_bytes()
        cpu, rss = self._usage_delta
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
        if outcome == 'lease_lost':
            self.db.execute('UPDATE tasks SET last_error=? WHERE issue=?', (outcome, issue))
            self._retry_or_fail(issue, attempt, outcome)
        elif outcome == 'cancelled':
            self.move(issue, 'cancelled', lease_owner=None, lease_expires=None, last_error='revoked')
        elif outcome == 'succeeded':
            self.move(issue, 'done', lease_owner=None, lease_expires=None, last_error=None)
        elif outcome != 'lease_lost':
            self.db.execute('UPDATE tasks SET last_error=? WHERE issue=?', (outcome, issue))
            self._retry_or_fail(issue, attempt, outcome)
        return outcome

    def _develop(self, issue, attempt, spec, cwd, log_path):
        """Validate a development session's commits and publish them as a draft PR. Returns (outcome, report)."""
        from . import devloop
        try:
            ch = devloop.inspect(cwd, spec['commit'])
        except devloop.DevError as exc:
            self.audit('dev_rejected', issue=issue, attempt=attempt, reason=str(exc))
            return 'validation_failed', f'Not published: {exc}\n\n'
        problems = devloop.check_scope(ch, spec.get('paths', []), self.c)
        if problems:
            self.audit('dev_rejected', issue=issue, attempt=attempt, problems=problems, **ch.summary())
            return 'validation_failed', 'Not published. Scope check failed:\n' + ''.join(
                f'- {p}\n' for p in problems[:20]) + '\n'
        commands = [tuple(sys.executable if a == '{python}' else a for a in argv) for argv in self.c.dev_validation]
        with open(log_path, 'ab') as log:
            checks = devloop.run_validation(cwd, commands, self._task_env(issue, cwd, spec['commit'], True),
                                            self.c.dev_validation_timeout_seconds, log)
        failed = [c for c in checks if c[1] != 0]
        self.audit('dev_validated', issue=issue, attempt=attempt, checks=[list(c) for c in checks], **ch.summary())
        if failed:
            return 'validation_failed', 'Not published. Validation failed:\n' + ''.join(
                f'- `{c}`: {r}\n' for c, r in failed) + '\n'
        branch = f'agent/task-{issue}-{attempt}'
        try:
            pushed = devloop.push_branch(self.c.repo_dir, ch.head, branch)
            pr = self.gh.find_pull(branch) or self.gh.create_draft_pull(
                self.c.dev_base_branch, branch, f'Agent task #{issue}: {self.task(issue)["title"]}'[:120],
                devloop.pull_body(issue, spec, ch, checks, self.c.worker_id))
        except (devloop.DevError, GitHubError) as exc:
            self.audit('dev_publish_failed', issue=issue, attempt=attempt, reason=str(exc))
            return 'publish_failed', f'Validated but not published: {exc}\n\n'
        self.audit('dev_published', issue=issue, attempt=attempt, branch=branch, head=ch.head, push=pushed,
                   pull=pr.get('url'))
        return 'succeeded', f'Draft pull request: {pr.get("url")} (branch `{branch}`, head `{ch.head[:12]}`).\n\n'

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

    def _worktree(self, issue, spec):
        """Check out exactly the authorized commit in a fresh worktree, or raise (fail closed)."""
        commit = spec['commit']
        path = self.c.state_dir / 'worktrees' / f'task-{issue}'
        self._git('fetch', '--quiet', 'origin', check=False)
        if self._git('cat-file', '-e', f'{commit}^{{commit}}', check=False).returncode:
            raise TaskError(f'commit {commit} is not available locally after fetch')
        if self.c.require_reviewed_commit and \
                self._git('merge-base', '--is-ancestor', commit, self.c.reviewed_ref, check=False).returncode:
            raise TaskError(f'commit {commit} is not contained in {self.c.reviewed_ref}')
        if path.exists():
            self._git('worktree', 'remove', '--force', str(path), check=False)
        self._git('worktree', 'add', '--detach', str(path), commit)
        head = self._git('rev-parse', 'HEAD', cwd=path).stdout.strip()
        dirty = self._git('status', '--porcelain', '--untracked-files=all', cwd=path).stdout.strip()
        if head != commit or dirty:
            raise TaskError(f'checkout mismatch: HEAD {head}, expected {commit}' + (' (dirty)' if dirty else ''))
        return path

    def _limits(self, budget):
        if os.name != 'posix':
            return None
        import resource
        cpu = budget.get('cpu_seconds', self.c.max_cpu_seconds)
        mem = budget.get('memory_mb', self.c.max_memory_mb) * 1024 * 1024

        def apply():
            os.setsid() if hasattr(os, 'setsid') else None
            resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 5))
            for name in ('RLIMIT_AS', 'RLIMIT_DATA'):
                try:
                    resource.setrlimit(getattr(resource, name), (mem, mem))
                except (ValueError, OSError, AttributeError):
                    pass                                     # not enforced on every platform (macOS); documented
        return apply

    def _task_env(self, issue, cwd, commit, development=False):
        env = {k: v for k, v in os.environ.items() if k in ENV_ALLOWLIST}
        env['CROWDQUANT_TASK'] = str(issue)
        # Imports must come from the pinned checkout, not from the runner's own installation.
        env['PYTHONPATH'] = str(Path(cwd).resolve())
        if commit:
            env['CROWDQUANT_COMMIT'] = commit
        if development:
            # Keep the runner's own Git and GitHub credentials out of reach of the session and of validation:
            # an empty home (no ~/.ssh, ~/.config/gh, ~/.gitconfig), no global or system Git configuration
            # (no credential helper), no prompts. The dedicated OS user remains the real boundary.
            home = self.c.state_dir / 'homes' / f'task-{issue}'
            home.mkdir(parents=True, exist_ok=True)
            env.update({'HOME': str(home), 'USERPROFILE': str(home), 'GIT_CONFIG_GLOBAL': os.devnull,
                        'GIT_CONFIG_NOSYSTEM': '1', 'GIT_TERMINAL_PROMPT': '0', 'GIT_ASKPASS': '',
                        'SSH_ASKPASS': '', 'GIT_AUTHOR_NAME': 'CrowdQuant agent',
                        'GIT_AUTHOR_EMAIL': 'agent@example.invalid', 'GIT_COMMITTER_NAME': 'CrowdQuant agent',
                        'GIT_COMMITTER_EMAIL': 'agent@example.invalid'})
        return env

    def _run(self, issue, argv, cwd, log_path, timeout, budget, lock, claim_id, lease_expires, commit,
             development=False):
        before = self._children_usage()
        env = self._task_env(issue, cwd, commit, development)
        renew_every = self.c.lease_minutes * 60 / 3
        fence_margin = renew_every / 2
        remote_expiry = lease_expires
        outcome, code = 'failed', None
        with open(log_path, 'wb') as log:
            proc = subprocess.Popen(argv, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    env=env, preexec_fn=self._limits(budget))
            self.db.execute('UPDATE tasks SET pid=? WHERE issue=?', (proc.pid, issue))
            deadline = time.monotonic() + timeout
            last_beat = last_renew = time.monotonic()
            while True:
                try:
                    code = proc.wait(timeout=min(1.0, self.c.heartbeat_seconds))
                    break
                except subprocess.TimeoutExpired:
                    pass
                t = time.monotonic()
                if t > deadline:
                    self._kill(proc)
                    outcome, code = 'timeout', proc.wait()
                    break
                if log.tell() > self.c.max_output_bytes:
                    self._kill(proc)
                    outcome, code = 'output_limit', proc.wait()
                    break
                if t - last_beat >= self.c.heartbeat_seconds:
                    lock.heartbeat()
                    self.process_lock.heartbeat()
                    self.db.execute('UPDATE tasks SET lease_expires=? WHERE issue=?',
                                    (iso(self.clock() + timedelta(minutes=self.c.lease_minutes)), issue))
                    last_beat = t
                if t - last_renew >= renew_every:
                    last_renew = t
                    try:
                        comments = self.gh.comments(issue)
                        if self.revoked(comments):
                            self._kill(proc)
                            outcome, code = 'cancelled', proc.wait()
                            break
                        rival = [c for c in self.active_claims(comments)
                                 if c['owner'] != self.owner and c['claim_id'] != claim_id]
                        if rival:
                            self._kill(proc)
                            outcome, code = 'lease_lost', proc.wait()
                            self.audit('fenced', issue=issue, reason='another active claim appeared')
                            break
                        note = self._claim_note(issue, claim_id, renew=True)
                        remote_expiry = parse_iso(note['lease_expires'])
                        self.audit('lease_renewed', issue=issue, lease_expires=note['lease_expires'])
                    except GitHubError as exc:
                        # The renewal may or may not have landed; only a confirmed expiry is relied on.
                        self.audit('lease_renewal_failed', issue=issue, reason=str(exc))
                # Fencing: stop before the last renewal we know of could expire for other workers.
                if self.clock() >= remote_expiry - timedelta(seconds=fence_margin):
                    self._kill(proc)
                    outcome, code = 'lease_lost', proc.wait()
                    self.audit('fenced', issue=issue, reason='remote lease could not be renewed in time')
                    break
        if outcome == 'failed' and code == 0:
            outcome = 'succeeded'
        if os.name == 'posix' and code is not None and code < 0 and outcome == 'failed':
            outcome = 'resource_limit' if -code in (24, 9) else 'failed'      # SIGXCPU or SIGKILL
        after = self._children_usage()
        self._usage_delta = (max(0.0, after[0] - before[0]), after[1])
        if outcome not in ('succeeded', 'cancelled'):
            with open(log_path, 'ab') as log:
                log.write(f'\n[runner] outcome={outcome} exit={code}\n'.encode())
        return outcome, code

    @staticmethod
    def _children_usage():
        if os.name != 'posix':
            return (0.0, 0)
        import resource
        u = resource.getrusage(resource.RUSAGE_CHILDREN)
        rss = u.ru_maxrss // 1024 if sys.platform == 'darwin' else u.ru_maxrss      # bytes on macOS, KiB on Linux
        return (u.ru_utime + u.ru_stime, rss)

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


def verify_audit(path):
    rows, head = read_chained(path)
    return {'events': len(rows), 'head_sha256': head}
