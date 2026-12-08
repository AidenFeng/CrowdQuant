"""Registry and artifact integrity checks (issue #24).

Hash chains detect edits, deletions and reordering inside a registry file, but
not truncation, and not a wholesale rewrite in which every later hash is
recomputed. Two further checks close those gaps:

* ``research/registry/HEADS.json`` commits each registry's head digest and line
  count. CI fails when a registry and its committed head disagree, so dropping
  or rewriting lines requires also changing HEADS.json in the same reviewed diff.
* ``--since <git ref>`` checks that every registry at that revision is a byte
  prefix of the current file (append-only across Git history). CI runs it
  against the pull request base.

``check`` also reloads every evaluation artifact cited by a completed experiment
and verifies its hash and header.

Signed approvals are re-verified on every check (issue #34, item 1). The trusted
signer list is ``config/allowed_signers`` **as of the ``--since`` revision** (the
PR base in CI), never the working tree, so a change that adds a key cannot also
use it. A change to ``config/allowed_signers`` must be the only change in its
diff. Every champion line, and every champion retirement or rollback, must carry
an approval whose signature verifies against the trusted list at its
``approved_at`` time. Without ``--since`` the working-tree list is used and the
output says so.

    python -m crowdquant.integrity check [--since origin/main]
    python -m crowdquant.integrity update        # after an intended append; review the diff
"""
from pathlib import Path
import argparse
import json
import subprocess
import sys
import tempfile
from . import artifacts, signing
from .chain import ChainError, read_chained

HEADS = Path('research/registry/HEADS.json')
REGISTRIES = ('research/registry/experiments.jsonl', 'research/registry/models.jsonl',
              'research/registry/holdout_openings.jsonl')
SIGNERS = 'config/allowed_signers'


def head(path):
    rows, digest = read_chained(path)
    return {'head_sha256': digest, 'lines': len(rows)}


def current_heads(paths=REGISTRIES):
    return {p: head(p) for p in paths if Path(p).exists()}


def is_prefix(old_bytes, new_bytes):
    return new_bytes[:len(old_bytes)] == old_bytes


def _git_show(ref, path):
    proc = subprocess.run(['git', 'show', f'{ref}:{path}'], capture_output=True, timeout=30)
    return proc.stdout if proc.returncode == 0 else None


def check(heads_file=HEADS, since=None, paths=REGISTRIES):
    """Return a list of problems (empty when everything verifies)."""
    problems = []
    committed = json.loads(Path(heads_file).read_text(encoding='utf-8')) if Path(heads_file).exists() else {}
    for p in paths:
        exists = Path(p).exists()
        if not exists:
            if p in committed:
                problems.append(f'{p}: missing but has a committed head')
            continue
        try:
            now = head(p)
        except ChainError as exc:
            problems.append(f'{p}: {exc}')
            continue
        if committed.get(p) != now:
            problems.append(f'{p}: head {now} differs from {heads_file} {committed.get(p)}')
        if since:
            old = _git_show(since, p)
            if old is not None and not is_prefix(old, Path(p).read_bytes()):
                problems.append(f'{p}: not an append-only extension of {since}')
    problems += check_artifacts()
    problems += check_holdouts(paths)
    models = [p for p in paths if Path(p).name == 'models.jsonl']
    if since:
        problems += check_signer_change(since)
        trusted = _git_show(since, SIGNERS)
        if trusted is None and _git(['rev-parse', '--verify', '--quiet', f'{since}^{{commit}}']) is None:
            problems.append(f'cannot resolve {since} to read trusted signers')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'allowed_signers'
            path.write_bytes(trusted or b'')
            for m in models:
                problems += verify_signed_lines(m, path)
    else:
        for m in models:
            problems += verify_signed_lines(m, Path(SIGNERS))
    return problems


def check_holdouts(paths):
    """One opening per experiment and per event, cross-checked against the experiment registry (#34 item 2)."""
    from .governance import ExperimentRegistry, GovernanceError
    from .holdout import HoldoutError, HoldoutLedger
    ledgers = [p for p in paths if Path(p).name == 'holdout_openings.jsonl' and Path(p).exists()]
    exps = [p for p in paths if Path(p).name == 'experiments.jsonl']
    problems = []
    for p in ledgers:
        try:
            HoldoutLedger(p, ExperimentRegistry(exps[0]) if exps else None).check()
        except (HoldoutError, GovernanceError) as exc:
            problems.append(f'{p}: {exc}')
    return problems


def _git(args):
    proc = subprocess.run(['git', *args], capture_output=True, timeout=30)
    return proc.stdout if proc.returncode == 0 else None


def check_signer_change(since):
    """A change to the trusted signer list must be reviewed on its own."""
    changed = _git(['diff', '--name-only', since, '--'])
    if changed is None:
        return [f'cannot diff against {since}']
    names = {n for n in changed.decode().splitlines() if n}
    untracked = _git(['ls-files', '--others', '--exclude-standard'])
    names |= {n for n in (untracked or b'').decode().splitlines() if n}
    if SIGNERS in names and len(names) > 1 and _signer_entries(_git_show(since, SIGNERS)) != _signer_entries(
            Path(SIGNERS).read_bytes() if Path(SIGNERS).exists() else None):
        return [f'{SIGNERS} entries changed together with {len(names) - 1} other file(s); change them in a PR of '
                'their own']
    return []


def _signer_entries(data):
    """Key lines of an allowed_signers file (comments and blank lines cannot grant anything)."""
    lines = (data or b'').decode(errors='replace').splitlines()
    return sorted(' '.join(l.split()) for l in lines if l.strip() and not l.lstrip().startswith('#'))


def verify_signed_lines(models_path, allowed_signers):
    """Re-verify every approval recorded in the model registry against ``allowed_signers``."""
    from .governance import ModelRecord
    if not Path(models_path).exists():
        return []
    try:
        raw, _ = read_chained(models_path)
    except ChainError as exc:
        return [str(exc)]
    problems, status = [], {}
    rows = [(n, ModelRecord.from_json(d)) for n, d in raw]
    for i, (n, rec) in enumerate(rows):
        prev = status.get(rec.model_id)
        status[rec.model_id] = rec.status
        promo = rec.promotion or {}
        needs = rec.status == 'champion' or (prev == 'champion' and rec.status == 'retired')
        if not needs:
            continue
        if rec.status == 'retired' and not promo.get('approval'):
            # Retired by a promotion of its successor: the next line must be that verified champion line.
            nxt = rows[i + 1][1] if i + 1 < len(rows) else None
            if not (nxt and nxt.status == 'champion' and nxt.target == rec.target
                    and nxt.updated_at == rec.updated_at):
                problems.append(f'{models_path}:{n}: champion {rec.model_id} retired without a signed approval')
            continue
        where = f'{models_path}:{n} ({rec.model_id} {rec.status})'
        approval = promo.get('approval')
        action, subject = promo.get('approval_action'), promo.get('approval_subject')
        if not approval or not action or not isinstance(subject, dict):
            problems.append(f'{where}: no re-verifiable approval (approval, action and subject are required)')
            continue
        if promo.get('approval_authenticated') is not True:
            problems.append(f'{where}: approval recorded as unauthenticated')
            continue
        fields = {k: v for k, v in approval.items() if k != 'signature'}
        payload = {'action': action, 'subject': subject, 'approval': fields}
        if subject.get('model_id') not in (rec.model_id, None) and action != 'rollback':
            problems.append(f'{where}: approval names a different model')
            continue
        try:
            signing.verify(payload, approval.get('signature', ''), approval.get('principal', ''), allowed_signers,
                           at=approval.get('approved_at'))
        except (signing.SignatureError, ValueError) as exc:
            problems.append(f'{where}: approval signature does not verify against trusted signers: {exc}')
    return problems


def check_artifacts(experiments_path=REGISTRIES[0]):
    from .governance import ExperimentRegistry, GovernanceError, check_artifact_header
    problems = []
    if not Path(experiments_path).exists():
        return problems
    try:
        latest = ExperimentRegistry(experiments_path).all()
    except GovernanceError as exc:
        return [str(exc)]
    for rec in latest.values():
        ref = rec.evaluation_artifact
        if not ref:
            continue
        try:
            check_artifact_header(artifacts.load(ref['path'], ref['sha256']), rec)
        except (artifacts.ArtifactError, GovernanceError, ValueError) as exc:
            problems.append(f'{rec.experiment_id}: {exc}')
    return problems


def update(heads_file=HEADS, paths=REGISTRIES):
    heads = current_heads(paths)
    Path(heads_file).write_text(json.dumps(heads, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    return heads


def main(argv=None):
    p = argparse.ArgumentParser(description='Verify registry heads, append-only history and artifacts')
    sub = p.add_subparsers(dest='command', required=True)
    c = sub.add_parser('check')
    c.add_argument('--since', help='Git ref whose registries must be prefixes of the current files')
    sub.add_parser('update')
    args = p.parse_args(argv)
    if args.command == 'update':
        print(json.dumps(update(), indent=1, sort_keys=True))
        return
    problems = check(since=args.since)
    for problem in problems:
        print('FAIL', problem)
    if problems:
        sys.exit(1)
    print('Registries and artifacts verify.')


if __name__ == '__main__':
    main()
