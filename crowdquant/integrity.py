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

    python -m crowdquant.integrity check [--since origin/main]
    python -m crowdquant.integrity update        # after an intended append; review the diff
"""
from pathlib import Path
import argparse
import json
import subprocess
import sys
from . import artifacts
from .chain import ChainError, read_chained

HEADS = Path('research/registry/HEADS.json')
REGISTRIES = ('research/registry/experiments.jsonl', 'research/registry/models.jsonl')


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
