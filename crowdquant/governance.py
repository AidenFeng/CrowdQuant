"""Experiment registry, model registry and champion-challenger evaluation.

Registries are append-only JSON Lines files committed under research/registry/.
Each line is a new version of a record; the latest line per id is its state.

Integrity (PR-19 validation, findings C-1, C-4):
- Lines are hash-chained (crowdquant.chain), so editing, deleting or
  reordering any earlier line, including lines written before chaining
  existed, is detected on read. Truncation of the newest lines is only
  detectable against Git history; the registries are committed.
- On read, each record is validated and every id's history is replayed against
  the allowed lifecycle; invalid histories raise ``GovernanceError``.

Nothing here can promote a model automatically: promotion requires a passing
gate, a completed empirical experiment on the same dataset, and a human approval.
Models or experiments on synthetic or unverified manual data are never eligible
(docs/champion_challenger.md).

Evidence binding (issue #24): an experiment is completed with a content-addressed
evaluation artifact (crowdquant.artifacts) whose header names the experiment, its
frozen protocol hash, dataset hash and evidence class, and each model's artifact
hash. At promotion the registry reloads the artifact, checks every binding and
recomputes the comparison with the registered parameters; a caller-supplied
comparison is only accepted if it equals the recomputation. Approvals are SSH
signatures over a payload naming the model, the experiment and both artifact
hashes (crowdquant.signing), verified against config/allowed_signers.
"""
from dataclasses import dataclass, asdict, field, replace
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
import json
import re
from ._compat import utc_now
from . import artifacts as _artifacts
from . import signing as _signing
from .chain import ChainError, append_chained, read_chained
from .stats import cluster_bootstrap_t, paired_differences
from .evidence import EMPIRICAL_CLASSES, canonical_json, check_evidence_class, parse_ts, record_hash

EXPERIMENT_STATUSES = ('proposed', 'registered', 'completed', 'rejected')
MODEL_STATUSES = ('experimental', 'candidate', 'challenger', 'champion', 'retired')
_PROTOCOL_FIELDS = ('hypothesis_ids', 'evidence_class', 'dataset_sha256', 'split_policy', 'baseline',
                    'primary_metric', 'thresholds', 'min_independent_events', 'seed')
_HEX64 = re.compile(r'[0-9a-f]{64}')
_EXPERIMENT_MOVES = {('proposed', 'registered'), ('proposed', 'rejected'), ('registered', 'completed'),
                     ('registered', 'rejected')}


class GovernanceError(ValueError):
    pass


def _nonempty(value):
    return isinstance(value, str) and bool(value.strip())


class _Log:
    """Append-only, hash-chained JSON Lines log (crowdquant.chain). Use the registry methods, not ``_write``."""

    def __init__(self, path, key, factory, check_history=None):
        self.path, self.key, self.factory, self.check_history = Path(path), key, factory, check_history

    def _rows(self):
        try:
            raw, _ = read_chained(self.path)
        except ChainError as exc:
            raise GovernanceError(str(exc)) from None
        rows = []
        for n, d in raw:
            try:
                rows.append(self.factory(d).validate())
            except (TypeError, KeyError, ValueError) as exc:
                raise GovernanceError(f'{self.path}:{n}: invalid record ({exc})') from None
        return rows

    def history(self, item_id=None):
        rows = self._rows()
        if self.check_history:
            self.check_history(rows)
        return [r for r in rows if item_id is None or getattr(r, self.key) == item_id]

    def latest(self):
        out = {}
        for r in self.history():
            out[getattr(r, self.key)] = r
        return out

    def get(self, item_id):
        rec = self.latest().get(item_id)
        if rec is None:
            raise GovernanceError(f'Unknown id {item_id}')
        return rec

    def _write(self, record):
        rows = self._rows()
        if self.check_history:
            self.check_history(rows + [record.validate()])
        try:
            append_chained(self.path, [asdict(record)])
        except ChainError as exc:
            raise GovernanceError(str(exc)) from None
        return record


def _stamp(at, previous=''):
    when = at or utc_now()
    if previous and when < parse_ts(previous, 'updated_at'):
        raise GovernanceError('Timestamps must not go backwards within a record history')
    return when.isoformat()


# ---------------------------------------------------------------- experiments
@dataclass(frozen=True)
class ExperimentRecord:
    experiment_id: str
    title: str
    hypothesis_ids: tuple
    evidence_class: str
    split_policy: str
    baseline: str
    primary_metric: str
    thresholds: dict
    min_independent_events: int
    seed: int | None
    status: str = 'proposed'
    dataset_sha256: str = ''
    protocol_sha256: str = ''
    updated_at: str = ''
    git_revision: str = ''
    results: dict = field(default_factory=dict)
    negative_result: bool | None = None
    limitations: str = ''
    note: str = ''
    evaluation_artifact: dict = field(default_factory=dict)    # {'path', 'sha256'}; set at completion

    @classmethod
    def from_json(cls, d):
        return cls(**{**d, 'hypothesis_ids': tuple(d['hypothesis_ids'])})

    def protocol(self):
        return {k: (list(v) if isinstance(v, tuple) else v) for k, v in asdict(self).items() if k in _PROTOCOL_FIELDS}

    def validate(self):
        if not re.fullmatch(r'EXP-\d{4}', self.experiment_id):
            raise GovernanceError('experiment_id must look like EXP-0002')
        if not self.hypothesis_ids or not all(re.fullmatch(r'H\d{3}', h) for h in self.hypothesis_ids):
            raise GovernanceError('hypothesis_ids must reference the canonical H001-style registry')
        check_evidence_class(self.evidence_class)
        if self.status not in EXPERIMENT_STATUSES:
            raise GovernanceError(f'status must be one of {EXPERIMENT_STATUSES}')
        for name in ('title', 'split_policy', 'baseline', 'primary_metric'):
            if not _nonempty(getattr(self, name)):
                raise GovernanceError(f'{name} is required')
        if not isinstance(self.min_independent_events, int) or self.min_independent_events < 1:
            raise GovernanceError('min_independent_events must be a positive integer')
        if not isinstance(self.thresholds, dict):
            raise GovernanceError('thresholds must be a mapping')
        if self.status in ('registered', 'completed'):
            if not _HEX64.fullmatch(self.dataset_sha256 or ''):
                raise GovernanceError('a registered experiment needs a 64-hex dataset_sha256')
            if self.protocol_sha256 != record_hash(self.protocol()):
                raise GovernanceError('protocol does not match its frozen protocol_sha256')
        if self.status == 'completed':
            if not isinstance(self.negative_result, bool):
                raise GovernanceError('negative_result must be True or False')
            if not _nonempty(self.git_revision) or not _nonempty(self.limitations):
                raise GovernanceError('a completed experiment needs a git revision and limitations')
        if self.evaluation_artifact:
            if self.status != 'completed':
                raise GovernanceError('an evaluation artifact is recorded only at completion')
            if not _nonempty(self.evaluation_artifact.get('path')) or \
                    not _HEX64.fullmatch(self.evaluation_artifact.get('sha256') or ''):
                raise GovernanceError('evaluation_artifact needs a path and a 64-hex sha256')
        if self.updated_at:
            parse_ts(self.updated_at, 'updated_at')
        return self


def check_artifact_header(body, exp):
    """Raise GovernanceError unless an evaluation artifact belongs to this registered experiment."""
    for key, want in (('experiment_id', exp.experiment_id), ('protocol_sha256', exp.protocol_sha256),
                      ('dataset_sha256', exp.dataset_sha256), ('evidence_class', exp.evidence_class)):
        if body.get(key) != want:
            raise GovernanceError(f'evaluation artifact {key} does not match {exp.experiment_id}')


def _check_experiment_history(rows):
    by_id = {}
    for r in rows:
        by_id.setdefault(r.experiment_id, []).append(r)
    for eid, hist in by_id.items():
        if hist[0].status != 'proposed':
            raise GovernanceError(f'{eid}: history must start with a proposal')
        frozen = None
        for prev, cur in zip(hist, hist[1:]):
            if (prev.status, cur.status) not in _EXPERIMENT_MOVES:
                raise GovernanceError(f'{eid}: transition {prev.status} -> {cur.status} not allowed')
            if prev.updated_at and cur.updated_at and parse_ts(cur.updated_at) < parse_ts(prev.updated_at):
                raise GovernanceError(f'{eid}: timestamps go backwards')
            if cur.status == 'registered':
                frozen = cur.protocol_sha256
            elif cur.status == 'completed' and cur.protocol_sha256 != frozen:
                raise GovernanceError(f'{eid}: protocol changed after registration')


class ExperimentRegistry:
    """Lifecycle: proposed -> registered (protocol frozen) -> completed | rejected."""

    def __init__(self, path=Path('research/registry/experiments.jsonl')):
        self.log = _Log(path, 'experiment_id', ExperimentRecord.from_json, _check_experiment_history)

    def get(self, experiment_id):
        return self.log.get(experiment_id)

    def all(self):
        return self.log.latest()

    def propose(self, record, at=None):
        record.validate()
        if record.experiment_id in self.log.latest():
            raise GovernanceError(f'{record.experiment_id} exists')
        return self.log._write(replace(record, status='proposed', dataset_sha256='', protocol_sha256='',
                                       updated_at=_stamp(at)))

    def register(self, experiment_id, dataset_sha256, at=None):
        """Freeze the protocol before any result is seen."""
        rec = self.get(experiment_id)
        if rec.status != 'proposed':
            raise GovernanceError(f'Only proposed experiments can be registered ({rec.status})')
        if not _HEX64.fullmatch(dataset_sha256 or ''):
            raise GovernanceError('A frozen 64-hex dataset hash is required')
        rec = replace(rec, dataset_sha256=dataset_sha256, status='registered')
        return self.log._write(replace(rec, protocol_sha256=record_hash(rec.protocol()),
                                       updated_at=_stamp(at, rec.updated_at)))

    def complete(self, experiment_id, results, negative_result, git_revision, limitations, protocol=None, at=None,
                 evaluation_artifact=None):
        """Record results. ``evaluation_artifact`` (a path) binds the frozen per-event errors; required for
        any experiment later cited by a promotion gate."""
        rec = self.get(experiment_id)
        if rec.status != 'registered':
            raise GovernanceError('Results can only be recorded for registered experiments')
        if protocol is not None and record_hash(protocol.protocol()) != rec.protocol_sha256:
            raise GovernanceError('Protocol changed after registration; register a new experiment instead')
        if not isinstance(negative_result, bool) or not _nonempty(limitations):
            raise GovernanceError('State whether the result is negative (True/False) and record limitations')
        if not _nonempty(git_revision):
            raise GovernanceError('Record the git revision the results were produced from')
        bound = {}
        if evaluation_artifact is not None:
            digest = _artifacts.file_sha256(evaluation_artifact)
            try:
                body = _artifacts.load(evaluation_artifact, digest)
            except _artifacts.ArtifactError as exc:
                raise GovernanceError(str(exc)) from None
            check_artifact_header(body, rec)
            bound = {'path': str(evaluation_artifact), 'sha256': digest}
        return self.log._write(replace(rec, status='completed', results=results, negative_result=negative_result,
                                       git_revision=git_revision, limitations=limitations, evaluation_artifact=bound,
                                       updated_at=_stamp(at, rec.updated_at)))

    def reject(self, experiment_id, reason, at=None):
        rec = self.get(experiment_id)
        if rec.status in ('completed', 'rejected'):
            raise GovernanceError(f'{experiment_id} is already {rec.status}')
        if not _nonempty(reason):
            raise GovernanceError('A rejection needs a reason')
        return self.log._write(replace(rec, status='rejected', note=reason, updated_at=_stamp(at, rec.updated_at)))


# --------------------------------------------------------------------- models
@dataclass(frozen=True)
class PromotionGate:
    """Every check must pass and cite evidence.

    The comparison is not taken from the caller: the registry recomputes it from
    the experiment's registered evaluation artifact. ``comparison``, if given, must
    equal that recomputation (it lets a reviewer state what they reviewed).
    """
    experiment_id: str
    independent_temporal_holdout: bool
    calibration_checked: bool
    risk_review: bool
    compliance_review: bool
    evidence_refs: tuple = ()
    comparison: dict | None = None


@dataclass(frozen=True)
class HumanApproval:
    """Human approval. ``signature`` is an SSH signature (crowdquant.signing) by ``principal`` over
    ``ModelRegistry.approval_payload(...)``; required unless the registry was built with
    ``require_signed_approval=False`` (tests only), in which case the line records it as unauthenticated."""
    approver: str
    approved_at: str
    statement: str
    reference: str
    principal: str = ''
    signature: str = ''


@dataclass(frozen=True)
class ModelRecord:
    model_id: str
    family: str
    target: str
    evidence_class: str
    dataset_sha256: str
    experiment_ids: tuple
    git_revision: str
    model_card: str
    status: str = 'experimental'
    updated_at: str = ''
    note: str = ''
    promotion: dict = field(default_factory=dict)
    artifact_sha256: str = ''        # hash of the serialized model; binds evaluation errors to this version

    @classmethod
    def from_json(cls, d):
        return cls(**{**d, 'experiment_ids': tuple(d['experiment_ids'])})

    def validate(self):
        for name in ('model_id', 'family', 'target', 'dataset_sha256', 'model_card', 'git_revision'):
            if not _nonempty(getattr(self, name)):
                raise GovernanceError(f'{name} is required')
        check_evidence_class(self.evidence_class)
        if self.artifact_sha256 and not _HEX64.fullmatch(self.artifact_sha256):
            raise GovernanceError('artifact_sha256 must be 64 hex characters')
        if self.status not in MODEL_STATUSES:
            raise GovernanceError(f'status must be one of {MODEL_STATUSES}')
        if self.status == 'champion' and not ({'gate', 'approval'} <= set(self.promotion or {})):
            raise GovernanceError('a champion line must embed its gate and approval')
        if self.updated_at:
            parse_ts(self.updated_at, 'updated_at')
        return self


_MODEL_MOVES = {('experimental', 'candidate'), ('candidate', 'challenger'), ('challenger', 'retired'),
                ('candidate', 'retired'), ('experimental', 'retired'), ('champion', 'retired'),
                ('challenger', 'champion'), ('retired', 'champion')}


def _check_model_history(rows):
    hist, champions = {}, {}
    for r in rows:
        prev = hist.get(r.model_id)
        if prev is None:
            if r.status != 'experimental':
                raise GovernanceError(f'{r.model_id}: history must start as experimental')
        else:
            if (prev.status, r.status) not in _MODEL_MOVES:
                raise GovernanceError(f'{r.model_id}: transition {prev.status} -> {r.status} not allowed')
            if r.status == 'champion' and prev.status == 'retired' and 'rollback_of' not in r.promotion:
                raise GovernanceError(f'{r.model_id}: a retired model returns only through rollback()')
        hist[r.model_id] = r
        if r.status == 'champion':
            other = champions.get(r.target)
            if other and other != r.model_id and hist[other].status == 'champion':
                raise GovernanceError(f'two champions for {r.target}: {other} and {r.model_id}')
            champions[r.target] = r.model_id


class ModelRegistry:
    """experimental -> candidate -> challenger -> champion (gate + human approval) -> retired.

    ``experiments`` is required: promotion checks cannot run without it.
    """
    _ALLOWED = {('experimental', 'candidate'), ('candidate', 'challenger'), ('challenger', 'retired'),
                ('candidate', 'retired'), ('experimental', 'retired')}

    def __init__(self, path, experiments, allowed_signers=_signing.DEFAULT_ALLOWED_SIGNERS,
                 require_signed_approval=True, holdout_ledger=None):
        if not isinstance(experiments, ExperimentRegistry):
            raise GovernanceError('ModelRegistry requires an ExperimentRegistry')
        from .holdout import HoldoutLedger
        self.log = _Log(path, 'model_id', ModelRecord.from_json, _check_model_history)
        # The opening ledger sits next to the model registry (research/registry/ in the repository).
        self.holdout_ledger = HoldoutLedger(holdout_ledger or Path(path).parent / 'holdout_openings.jsonl',
                                            experiments)
        self.experiments = experiments
        self.allowed_signers = Path(allowed_signers)
        self.require_signed_approval = require_signed_approval

    def get(self, model_id):
        return self.log.get(model_id)

    def champion(self, target):
        found = [m for m in self.log.latest().values() if m.status == 'champion' and m.target == target]
        if len(found) > 1:
            raise GovernanceError(f'more than one champion for {target}')
        return found[0] if found else None

    def add(self, record, at=None):
        record.validate()
        if record.model_id in self.log.latest():
            raise GovernanceError(f'{record.model_id} exists; register a new version id')
        return self.log._write(replace(record, status='experimental', promotion={}, updated_at=_stamp(at)))

    def transition(self, model_id, new_status, note='', at=None):
        rec = self.get(model_id)
        if new_status == 'champion':
            raise GovernanceError('Use promote(); champions require a gate report and human approval')
        if rec.status == 'champion':
            raise GovernanceError('Use retire_champion() or promote() a replacement; a champion needs approval '
                                  'to leave')
        if (rec.status, new_status) not in self._ALLOWED:
            raise GovernanceError(f'Transition {rec.status} -> {new_status} not allowed')
        if new_status == 'candidate':
            completed = [e for e in rec.experiment_ids if self._experiment(e) and
                         self._experiment(e).status == 'completed']
            if not completed:
                raise GovernanceError('A candidate needs at least one completed registered experiment')
        return self.log._write(replace(rec, status=new_status, note=note, promotion={},
                                       updated_at=_stamp(at, rec.updated_at)))

    def _experiment(self, experiment_id):
        try:
            return self.experiments.get(experiment_id)
        except GovernanceError:
            return None

    def promotion_blockers(self, model_id, gate):
        rec = self.get(model_id)
        blockers = []
        if rec.status != 'challenger':
            blockers.append(f'model status is {rec.status}, not challenger')
        if rec.evidence_class not in EMPIRICAL_CLASSES:
            blockers.append(f'trained on {rec.evidence_class} data; only {sorted(EMPIRICAL_CLASSES)} are eligible')
        if gate is None:
            return blockers + ['no gate report']
        exp = self._experiment(gate.experiment_id)
        if gate.experiment_id not in rec.experiment_ids:
            blockers.append('gate experiment is not linked to the model')
        if exp is None:
            blockers.append('gate experiment is not in the experiment registry')
        else:
            if exp.status != 'completed':
                blockers.append('gate experiment is not completed')
            if exp.evidence_class not in EMPIRICAL_CLASSES:
                blockers.append(f'gate experiment used {exp.evidence_class} evidence')
            if exp.evidence_class != rec.evidence_class:
                blockers.append('gate experiment and model evidence classes differ')
            if exp.dataset_sha256 != rec.dataset_sha256:
                blockers.append('gate experiment dataset hash differs from the model dataset hash')
            if exp.negative_result is not False:
                blockers.append('gate experiment did not record a non-negative result')
        comparison, evidence = self._bound_comparison(rec, gate, exp, blockers)
        if comparison is not None:
            blockers += self._comparison_blockers(rec, comparison, exp)
            if gate.comparison is not None and \
                    canonical_json(gate.comparison) != canonical_json(comparison):
                blockers.append('supplied comparison does not match the recomputation from the registered artifact')
        for name in ('independent_temporal_holdout', 'calibration_checked', 'risk_review', 'compliance_review'):
            if getattr(gate, name) is not True:
                blockers.append(f'{name} not satisfied')
        if not gate.evidence_refs or not all(_nonempty(r) for r in gate.evidence_refs):
            blockers.append('gate cites no evidence')
        return blockers

    def _bound_comparison(self, rec, gate, exp, blockers):
        """Recompute the comparison from the experiment's registered artifact. Returns (comparison, evidence)."""
        if exp is None or exp.status != 'completed':
            return None, None
        if not exp.evaluation_artifact:
            blockers.append('gate experiment has no registered evaluation artifact')
            return None, None
        try:
            body = _artifacts.load(exp.evaluation_artifact['path'], exp.evaluation_artifact['sha256'])
            check_artifact_header(body, exp)
        except (_artifacts.ArtifactError, GovernanceError, OSError, ValueError) as exc:
            blockers.append(f'evaluation artifact rejected: {exc}')
            return None, None
        if not rec.artifact_sha256:
            blockers.append('model has no artifact_sha256')
        if rec.model_id not in body['challengers']:
            blockers.append('model is not a challenger in the evaluation artifact')
            return None, None
        blockers += self._holdout_blockers(body, exp)
        if body['challengers'][rec.model_id] != rec.artifact_sha256:
            blockers.append('evaluation artifact scored a different version of the model')
        current = self.champion(rec.target)
        champ = body['champion']
        if current is not None:
            if champ['model_id'] != current.model_id or champ['artifact_sha256'] != current.artifact_sha256:
                blockers.append(f'evaluation artifact champion is not the current champion {current.model_id}')
        elif champ['model_id'] != f'baseline:{exp.baseline}':
            blockers.append(f'with no champion the artifact must compare against baseline:{exp.baseline}')
        th = exp.thresholds
        try:
            results = compare_many(
                body['event_errors'][champ['model_id']],
                {m: body['event_errors'][m] for m in body['challengers']}, exp.evidence_class,
                clusters=body.get('clusters'), min_events=exp.min_independent_events,
                min_clusters=th.get('min_clusters', 10), margin=th.get('margin', 0.0),
                n_boot=th.get('n_boot', 2000), seed=exp.seed or 0, weighting=th.get('weighting', 'event'),
                family_size=max(th.get('family_size', 1), len(body['challengers'])))
        except (ValueError, KeyError, TypeError) as exc:
            blockers.append(f'comparison could not be recomputed: {exc}')
            return None, None
        evidence = {'evaluation_artifact_sha256': exp.evaluation_artifact['sha256'],
                    'model_artifact_sha256': rec.artifact_sha256, 'champion': champ}
        return results[rec.model_id], evidence

    def _holdout_blockers(self, body, exp):
        """Promotion evidence must be scored on exactly the events of a recorded holdout opening (#34)."""
        from .holdout import HoldoutError, event_sha256
        sha = body.get('holdout_opening_sha256')
        if not sha:
            return ['evaluation artifact is not bound to a recorded holdout opening']
        try:
            self.holdout_ledger.check()
            opening = self.holdout_ledger.find(sha)
        except (HoldoutError, GovernanceError) as exc:
            return [f'holdout ledger rejected: {exc}']
        if opening is None:
            return ['holdout opening cited by the evaluation artifact is not in the ledger']
        out = []
        if opening['experiment_id'] != exp.experiment_id or opening['dataset_sha256'] != exp.dataset_sha256:
            out.append('holdout opening belongs to a different experiment or dataset')
        scored = sorted({event_sha256(e) for e in body['event_errors'][body['champion']['model_id']]})
        if scored != opening['event_sha256s']:
            out.append('evaluation artifact events are not exactly the opened holdout events')
        if exp.updated_at and parse_ts(exp.updated_at) < parse_ts(opening['opened_at']):
            out.append('experiment was completed before its holdout was opened')
        return out

    @staticmethod
    def _comparison_blockers(rec, comparison, exp):
        if not isinstance(comparison, dict) or 'verdict' not in comparison:
            return ['gate does not embed a compare() result']
        out = []
        if comparison.get('verdict') != 'challenger_better':
            out.append(f"comparison verdict is {comparison.get('verdict')}")
        if comparison.get('evidence_class') != rec.evidence_class:
            out.append('comparison evidence class differs from the model')
        if comparison.get('method') != COMPARE_METHOD:
            out.append(f'comparison method must be {COMPARE_METHOD}')
        if exp is not None:
            if comparison.get('family_size', 0) < exp.thresholds.get('family_size', 1):
                out.append('comparison family_size below the registered number of challengers')
            if comparison.get('clusters', 0) < exp.thresholds.get('min_clusters', 10):
                out.append('comparison clusters below the registered minimum')
            if comparison.get('events', 0) < exp.min_independent_events:
                out.append('holdout events below the preregistered minimum')
            if comparison.get('min_events', 0) < exp.min_independent_events:
                out.append('comparison min_events below the preregistered minimum')
            if comparison.get('margin', -1) < exp.thresholds.get('margin', 0.0):
                out.append('comparison margin below the preregistered margin')
        ci = comparison.get('ci95') or [0, 0]
        if not (comparison.get('margin', 0) >= 0 and ci[1] < -comparison.get('margin', 0)):
            out.append('comparison interval does not support the verdict')
        return out

    @staticmethod
    def approval_payload(action, approval, **subject):
        """The exact content a human signs: action, subject (model, experiment, artifact hashes) and the
        approval fields, without the signature."""
        fields = asdict(approval) if approval is not None else {}
        return {'action': action, 'subject': subject,
                'approval': {k: v for k, v in fields.items() if k != 'signature'}}

    def _approval_blockers(self, approval, not_before, payload=None):
        if approval is None or not all(_nonempty(getattr(approval, n)) for n in
                                       ('approver', 'approved_at', 'statement', 'reference')):
            return ['recorded human approval missing']
        if self.require_signed_approval:
            try:
                _signing.verify(payload, approval.signature, approval.principal, self.allowed_signers,
                                at=approval.approved_at)
            except _signing.SignatureError as exc:
                return [f'approval signature rejected: {exc}']
        try:
            when = parse_ts(approval.approved_at, 'approved_at')
        except ValueError as exc:
            return [str(exc)]
        out = []
        if when > utc_now():
            out.append('approval is dated in the future')
        if not_before and when < parse_ts(not_before):
            out.append('approval predates the evidence it approves')
        return out

    def promotion_subject(self, model_id, gate):
        """What a promotion approval must name; pass to approval_payload('promote', approval, **subject)."""
        rec = self.get(model_id)
        exp = self._experiment(gate.experiment_id)
        return {'model_id': model_id, 'target': rec.target, 'model_artifact_sha256': rec.artifact_sha256,
                'experiment_id': gate.experiment_id,
                'evaluation_artifact_sha256': (exp.evaluation_artifact or {}).get('sha256', '') if exp else '',
                'holdout_opening_sha256': self._artifact_opening(exp),
                'gate_sha256': record_hash({k: v for k, v in asdict(gate).items() if k != 'comparison'})}

    @staticmethod
    def _artifact_opening(exp):
        ref = (exp.evaluation_artifact or {}) if exp else {}
        try:
            return _artifacts.load(ref['path'], ref['sha256']).get('holdout_opening_sha256') or ''
        except (KeyError, _artifacts.ArtifactError, OSError, ValueError):
            return ''

    def promote(self, model_id, gate, approval, at=None):
        blockers = self.promotion_blockers(model_id, gate)
        exp = self._experiment(gate.experiment_id) if gate else None
        rec = self.get(model_id)
        comparison, evidence = self._bound_comparison(rec, gate, exp, []) if gate else (None, None)
        subject = self.promotion_subject(model_id, gate) if gate else {}
        blockers += self._approval_blockers(approval, exp.updated_at if exp else '',
                                            self.approval_payload('promote', approval, **subject))
        if blockers:
            raise GovernanceError('Promotion blocked: ' + '; '.join(blockers))
        previous = self.champion(rec.target)
        stamp = _stamp(at, rec.updated_at)
        if previous:
            self.log._write(replace(previous, status='retired', note=f'replaced by {model_id}', promotion={},
                                    updated_at=stamp))
        return self.log._write(replace(rec, status='champion', updated_at=stamp,
                                       note=f'approved by {approval.approver}: {approval.reference}',
                                       promotion={'gate': json.loads(canonical_json(asdict(gate))),
                                                  'comparison': json.loads(canonical_json(comparison)),
                                                  'evidence': evidence, 'subject': subject,
                                                  'approval': asdict(approval), 'approval_action': 'promote',
                                                  'approval_subject': subject,
                                                  'approval_authenticated': self.require_signed_approval}))

    def retire_champion(self, model_id, approval, reason, at=None):
        rec = self.get(model_id)
        if rec.status != 'champion':
            raise GovernanceError(f'{model_id} is not a champion')
        subject = {'model_id': model_id, 'target': rec.target, 'reason': reason}
        blockers = self._approval_blockers(approval, '', self.approval_payload('retire', approval, **subject))
        if blockers or not _nonempty(reason):
            raise GovernanceError('Retiring a champion needs a reason and recorded approval: ' + '; '.join(blockers))
        return self.log._write(replace(rec, status='retired', note=reason, updated_at=_stamp(at, rec.updated_at),
                                       promotion=self._signed('retire', approval, subject)))

    def _signed(self, action, approval, subject):
        """What a registry line records so CI can re-verify the signature (integrity.verify_signed_lines)."""
        return {'approval': asdict(approval), 'approval_action': action, 'approval_subject': subject,
                'approval_authenticated': self.require_signed_approval}

    def rollback(self, target, to_model_id, approval, reason, at=None):
        """Restore a previously approved champion. Recorded as its own transition."""
        old = self.get(to_model_id)
        past = [r for r in self.log.history(to_model_id) if r.status == 'champion']
        if old.status != 'retired' or not past or old.target != target:
            raise GovernanceError(f'{to_model_id} was never a champion for {target} or is not retired')
        subject = {'model_id': to_model_id, 'target': target, 'reason': reason}
        blockers = self._approval_blockers(approval, '', self.approval_payload('rollback', approval, **subject))
        if blockers or not _nonempty(reason):
            raise GovernanceError('Rollback needs a reason and recorded approval: ' + '; '.join(blockers))
        stamp = _stamp(at, old.updated_at)
        current = self.champion(target)
        if current:
            self.log._write(replace(current, status='retired', note=f'rolled back to {to_model_id}: {reason}',
                                    promotion=self._signed('rollback', approval, subject), updated_at=stamp))
        return self.log._write(replace(old, status='champion', note=reason, updated_at=stamp,
                                       promotion={**past[-1].promotion, 'rollback_of': current.model_id
                                                  if current else '', **self._signed('rollback', approval, subject)}))


# ------------------------------------------------------ champion vs challenger
COMPARE_METHOD = 'cluster_bootstrap_t+tail_rule/1'
# Heavy-tail rule (issue #31, #34 item 3; research/validation/heavy_tail_study.json). Bootstrap-t under-covers
# when per-cluster differences have a heavy tail on the side the sample has not yet seen: with log-normal
# effects the false 'challenger_better' rate was ~3x its one-sided nominal level at 30-60 events. When the
# sample skewness of any challenger's cluster-level differences exceeds TAIL_SKEWNESS, the family is tested at
# alpha * TAIL_ALPHA_FACTOR and needs at least TAIL_MIN_EVENTS events.
TAIL_SKEWNESS = 1.0
TAIL_ALPHA_FACTOR = 0.2
TAIL_MIN_EVENTS = 60


def sample_skewness(values):
    """Adjusted Fisher-Pearson skewness G1; 0.0 for fewer than three values or zero variance."""
    v = list(values)
    n = len(v)
    if n < 3:
        return 0.0
    m = mean(v)
    m2 = sum((x - m) ** 2 for x in v) / n
    if m2 <= 0:
        return 0.0
    m3 = sum((x - m) ** 3 for x in v) / n
    return m3 / m2 ** 1.5 * (n * (n - 1)) ** 0.5 / (n - 2)


def compare_many(champion_errors, challengers, evidence_class, clusters=None, min_events=30, min_clusters=10,
                 margin=0.0, n_boot=2000, seed=0, weighting='event', family_size=None, alpha=0.05, tail_rule=True):
    """Compare several challengers against one champion on identical labels (issue #22).

    challengers: {name: {event: [absolute errors]}}. clusters: {event: cluster id}
    (ISO week, venue or DJ); default is one cluster per event. Intervals are
    simultaneous over the family (max-t), so picking the best of several
    challengers does not inflate the false-verdict rate. ``family_size`` counts
    every challenger ever evaluated on this holdout, including earlier ones; it
    must be at least the number compared now. ``tail_rule`` (default on, required by the
    promotion gate) applies the heavy-tail rule above. Returns a recommendation only.
    """
    check_evidence_class(evidence_class)
    if weighting not in ('event', 'label'):
        raise ValueError("weighting must be 'event' or 'label'")
    if not isinstance(n_boot, int) or n_boot < 1000:
        raise ValueError('n_boot must be an integer >= 1000')
    if margin < 0:
        raise ValueError('margin must be non-negative')
    if not challengers:
        raise ValueError('No challengers')
    family_size = family_size or len(challengers)
    if family_size < len(challengers):
        raise ValueError('family_size must count every challenger evaluated on this holdout')
    pairs = {name: paired_differences(champion_errors, errs) for name, errs in challengers.items()}
    counts = next(iter(pairs.values()))[1]
    events = sorted(counts)
    clusters = {e: e for e in events} if clusters is None else clusters
    missing = [e for e in events if e not in clusters]
    if missing:
        raise ValueError(f'No cluster for events {missing[:5]}')
    weights = {e: (counts[e] if weighting == 'label' else 1) for e in events}
    alpha_eff = alpha * len(challengers) / family_size
    ids = sorted({clusters[e] for e in events}, key=str)
    skew = {}
    for name in challengers:
        d = pairs[name][0]
        sums = {c: [0.0, 0.0] for c in ids}
        for e in events:
            sums[clusters[e]][0] += weights[e] * d[e]
            sums[clusters[e]][1] += weights[e]
        skew[name] = sample_skewness(a / w for a, w in sums.values())
    heavy_tail = tail_rule and any(abs(g) > TAIL_SKEWNESS for g in skew.values())
    if heavy_tail:
        alpha_eff *= TAIL_ALPHA_FACTOR
    boot = cluster_bootstrap_t([pairs[n][0] for n in challengers], weights, clusters, n_boot, alpha_eff, seed)
    n_clusters = boot['clusters']
    eligible = evidence_class in EMPIRICAL_CLASSES
    out = {}
    for name, res in zip(challengers, boot['results']):
        lo, hi = res['ci']
        if len(events) < min_events:
            verdict = 'insufficient_events'
        elif heavy_tail and len(events) < TAIL_MIN_EVENTS:
            verdict = 'insufficient_events_heavy_tail'
        elif n_clusters < min_clusters:
            verdict = 'insufficient_clusters'
        elif hi < -margin:
            verdict = 'challenger_better'
        elif lo > 0:
            verdict = 'challenger_worse'
        else:
            verdict = 'inconclusive'
        diffs = pairs[name][0]
        out[name] = {
            'method': COMPARE_METHOD if tail_rule else 'cluster_bootstrap_t', 'events': len(events),
            'clusters': n_clusters,
            'labels': sum(counts.values()), 'weighting': weighting, 'mae_difference': res['estimate'],
            'mae_difference_event_mean': mean(diffs.values()),
            'mae_difference_label_pooled': sum(diffs[e] * counts[e] for e in events) / sum(counts.values()),
            'se': res['se'], 'ci95': [lo, hi], 'alpha': alpha, 'family_size': family_size,
            'challengers_in_family': len(challengers), 'n_boot': n_boot, 'seed': seed,
            'degenerate_resamples': boot['degenerate_resamples'], 'margin': margin, 'min_events': min_events,
            'min_clusters': min_clusters, 'cluster_skewness': skew[name], 'heavy_tail_rule_applied': heavy_tail,
            'alpha_used': alpha_eff, 'verdict': verdict, 'evidence_class': evidence_class,
            'promotion_eligible_evidence': eligible,
            'note': ('Recommendation only; promotion requires ModelRegistry.promote with a gate report and '
                     'human approval.' if eligible else
                     f'{evidence_class} evidence cannot support promotion under any verdict.')}
    return out


def compare(champion_errors, challenger_errors, evidence_class, min_events=30, margin=0.0, n_boot=2000, seed=0,
            weighting='event', clusters=None, min_clusters=10, family_size=1, tail_rule=True):
    """Single challenger versus champion; see ``compare_many``."""
    return compare_many(champion_errors, {'challenger': challenger_errors}, evidence_class, clusters, min_events,
                        min_clusters, margin, n_boot, seed, weighting, family_size, tail_rule=tail_rule)['challenger']
