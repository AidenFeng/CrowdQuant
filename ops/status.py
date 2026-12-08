"""Machine-readable project status under status/ (read by ChatGPT and humans through GitHub).

Generated (``python -m ops status``; CI runs ``--check`` and fails on stale files):
  status/project.json         policies, registry heads, experiment counts, approvers, executors, test count
  status/experiments.json     latest state of every registered experiment
  status/task_lifecycle.json  task states, transitions, labels and authorization rules
Maintained by hand, validated by tests:
  status/roadmap.json         phases, gates, workstreams with issue and pull request numbers
Exported from the runner (``--tasks-from-runner``), not checked in CI:
  status/tasks.json           task states from the local runner database
No timestamps are generated, so unchanged inputs give byte-identical files.
"""
from pathlib import Path
import json
import tomllib
import unittest
from crowdquant import integrity, signing
from crowdquant.governance import ExperimentRegistry
from . import taskrunner

STATUS = Path('status')
SCHEMA = 'crowdquant.status/1'


def _dump(obj):
    return json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=True) + '\n'


def experiments():
    reg = ExperimentRegistry()
    out = []
    for eid, r in sorted(reg.all().items()):
        out.append({'experiment_id': eid, 'title': r.title, 'status': r.status, 'hypothesis_ids': list(r.hypothesis_ids),
                    'evidence_class': r.evidence_class, 'negative_result': r.negative_result,
                    'dataset_sha256': r.dataset_sha256, 'protocol_sha256': r.protocol_sha256,
                    'git_revision': r.git_revision, 'evaluation_artifact': r.evaluation_artifact or None,
                    'history_lines': len(reg.log.history(eid)), 'note': f'research/experiments/{eid}.md'})
    return {'schema': SCHEMA, 'kind': 'experiments', 'source': 'research/registry/experiments.jsonl',
            'unregistered': [{'experiment_id': 'EXP-0001', 'reason': 'Predates the registry; see '
                                                                     'research/experiments/EXP-0001.md'}],
            'experiments': out}


def lifecycle():
    return {'schema': SCHEMA, 'kind': 'task_lifecycle', 'states': list(taskrunner.STATES),
            'transitions': {k: sorted(v) for k, v in taskrunner.TRANSITIONS.items()},
            'labels': {'task': taskrunner.TASK_LABEL, **taskrunner.STATE_LABELS},
            'authorization': {
                'command': '/authorize sha256:<authorization digest> (issue comment by an authorized actor)',
                'digest_covers': ['repo', 'issue', 'spec_sha256', 'commit (full SHA)', 'executor_sha256',
                                  'policy_sha256'],
                'signed_mode': 'comment also carries "principal: <name>" and an SSH signature over the '
                               'authorization payload, namespace crowdquant-approval',
                'checkout_verified': True,
                'remote_lease': 'renewed every lease/3 while running; killed before the last confirmed lease '
                                'minus lease/6; others treat leases as active for max_clock_skew_seconds longer',
                'multi_worker_default': False,
                'revocation': '/revoke (stops a running task at the next check)',
                'runner_never_authorizes': True, 'spec_edit_voids_authorization': True},
            'development_tasks': {
                'isolation': 'untrusted code (session, export, validation) runs only in an enforced OS sandbox '
                             '(macOS sandbox-exec): no runner home, state, repository, trust files, Keychain or '
                             '/Volumes; validation has no network; a canary self-test precedes every task, '
                             'otherwise the task fails closed (isolation_failed)',
                'workspaces': 'standalone repositories created by the runner; no shared Git metadata',
                'session_credentials': 'none: isolated HOME and TMPDIR inside the workspace, no Git configuration, '
                                       'no tokens',
                'post_run_checks': ['session commits exported as a bundle, imported with fsck into the runner '
                                    'repository',
                                    'every commit checked: authorized and forbidden paths, symlinks, submodules, '
                                    'new executables, non-diagram binaries, control commands',
                                    'cumulative changed paths and lines, per-file-version size',
                                    'validation on read-only runner-made trees with a fresh writable scratch per '
                                    'check, in three separately reported groups: trusted controls from the pinned '
                                    'reviewed revision, reviewed regression tests against candidate code, '
                                    'candidate-authored checks',
                                    'all trees re-hashed unchanged after validation; validation report bound to '
                                    'the candidate tree hash (audit, state reports, commit trailers, draft PR)'],
                'model_credentials': 'design only (docs/claude_executor.md section 5): runner-side proxy with a '
                                     'spending-limited key and per-task token, sandbox egress only to the proxy '
                                     'port; not implemented, so the executor cannot authenticate and stays '
                                     'disabled',
                'supervision': 'one deadline, aggregate CPU budget, output limit, lease renewal, revocation and '
                               'fencing across session, export and validation; synchronous lease and revocation '
                               'confirmation before publication',
                'publication': 'runner builds one commit whose tree must equal the validation report tree, on the '
                               'pinned commit (session '
                               'history never pushed), pushes agent/task-<issue>-<attempt> without force and '
                               'opens a draft PR; never main, never merges',
                'duplicates': 'an identical development spec on another active or done issue is refused',
                'retries': 'validation_failed counts as an attempt; bounded by max_attempts'},
            'spec_format': 'Fenced ```task JSON block: executor, params, requires, paths, budget, commit, priority, '
                           'allow_regression_changes (development only)'}


def project(root=Path('.')):
    cfg = tomllib.loads((root / 'ops/runner.toml').read_text(encoding='utf-8'))
    roadmap = json.loads((root / STATUS / 'roadmap.json').read_text(encoding='utf-8'))
    exps = ExperimentRegistry().all().values()
    counts = {}
    for e in exps:
        counts[e.status] = counts.get(e.status, 0) + 1
    tests = unittest.defaultTestLoader.discover(str(root / 'tests')).countTestCases()
    return {'schema': SCHEMA, 'kind': 'project', 'project': 'CrowdQuant',
            'summary': 'Research platform for electronic music (EDM) event ticket market microstructure. '
                       'Offline research only.',
            'current_phase': roadmap['current_phase'],
            'policies': {'live_trading': 'disabled', 'automated_data_collection': 'not authorized',
                         'automatic_model_promotion': 'disabled', 'merge_to_main': 'explicit human approval only',
                         'network_storage': 'not used (no NAS)', 'research_package_network_access': 'none'},
            'registries': integrity.current_heads(),
            'experiment_counts': dict(sorted(counts.items())),
            'champions': [],
            'approvers_configured': len(signing.allowed_principals(signing.DEFAULT_ALLOWED_SIGNERS)),
            'runner': {'activation': 'not activated; supervised procedure in docs/activation.md '
                                     '(python -m ops preflight)',
                       'authorization': cfg.get('authorization'), 'workers_documented': ['mac-mini', 'windows-rtx5090'],
                       'executors': {k: v.get('enabled', True) for k, v in sorted(cfg.get('executors', {}).items())},
                       'development_executors': sorted(k for k, v in cfg.get('executors', {}).items()
                                                       if v.get('development'))},
            'tests': tests,
            'status_files': ['status/project.json', 'status/roadmap.json', 'status/experiments.json',
                             'status/task_lifecycle.json', 'status/tasks.json']}


def write(check=False, tasks=None, root=Path('.')):
    files = {STATUS / 'experiments.json': _dump(experiments()), STATUS / 'task_lifecycle.json': _dump(lifecycle()),
             STATUS / 'project.json': _dump(project(root))}
    if tasks is not None:
        files[STATUS / 'tasks.json'] = _dump({'schema': SCHEMA, 'kind': 'tasks', 'source': 'runner export',
                                              'tasks': tasks})
    problems = []
    for path, text in files.items():
        path = root / path
        if check:
            if not path.exists() or path.read_text(encoding='utf-8') != text:
                problems.append(str(path))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')
    return problems
