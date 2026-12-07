"""Experiment registry, model registry and champion-challenger evaluation.

Registries are append-only JSON Lines files committed under research/registry/.
Each line is a new version of a record; the latest line per id is its state.
Nothing here can promote a model automatically: promotion requires a passing
gate report and a recorded human approval, and models trained on synthetic or
unverified manual data are never eligible (docs/champion_challenger.md).
"""
from dataclasses import dataclass, asdict, field, replace
from pathlib import Path
from random import Random
from statistics import mean
import json
import re
from ._compat import utc_now
from .evidence import EMPIRICAL_CLASSES, check_evidence_class, parse_ts, record_hash

EXPERIMENT_STATUSES = ('proposed', 'registered', 'completed', 'rejected')
MODEL_STATUSES = ('experimental', 'candidate', 'challenger', 'champion', 'retired')
_PROTOCOL_FIELDS = ('hypothesis_ids', 'evidence_class', 'dataset_sha256', 'split_policy', 'baseline',
                    'primary_metric', 'thresholds', 'min_independent_events', 'seed')


class GovernanceError(ValueError):
    pass


class _Log:
    def __init__(self, path, key, factory):
        self.path, self.key, self.factory = Path(path), key, factory

    def history(self, item_id=None):
        if not self.path.exists():
            return []
        rows = [self.factory(json.loads(line)) for line in self.path.read_text(encoding='utf-8').splitlines()
                if line.strip()]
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

    def append(self, record):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open('a', encoding='utf-8') as f:
            f.write(json.dumps(asdict(record), sort_keys=True) + '\n')
        return record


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
            if not getattr(self, name):
                raise GovernanceError(f'{name} is required')
        if not isinstance(self.min_independent_events, int) or self.min_independent_events < 1:
            raise GovernanceError('min_independent_events must be a positive integer')
        return self


class ExperimentRegistry:
    """Lifecycle: proposed -> registered (protocol frozen) -> completed | rejected."""

    def __init__(self, path=Path('research/registry/experiments.jsonl')):
        self.log = _Log(path, 'experiment_id', ExperimentRecord.from_json)

    def get(self, experiment_id):
        return self.log.get(experiment_id)

    def all(self):
        return self.log.latest()

    def propose(self, record, at=None):
        record.validate()
        if record.experiment_id in self.log.latest():
            raise GovernanceError(f'{record.experiment_id} exists')
        return self.log.append(replace(record, status='proposed', updated_at=(at or utc_now()).isoformat()))

    def register(self, experiment_id, dataset_sha256, at=None):
        """Freeze the protocol before any result is seen."""
        rec = self.get(experiment_id)
        if rec.status != 'proposed':
            raise GovernanceError(f'Only proposed experiments can be registered ({rec.status})')
        if not dataset_sha256:
            raise GovernanceError('A frozen dataset hash is required')
        rec = replace(rec, dataset_sha256=dataset_sha256, status='registered')
        return self.log.append(replace(rec, protocol_sha256=record_hash(rec.protocol()),
                                       updated_at=(at or utc_now()).isoformat()))

    def complete(self, experiment_id, results, negative_result, git_revision, limitations, protocol=None, at=None):
        rec = self.get(experiment_id)
        if rec.status != 'registered':
            raise GovernanceError('Results can only be recorded for registered experiments')
        if protocol is not None and record_hash(protocol.protocol()) != rec.protocol_sha256:
            raise GovernanceError('Protocol changed after registration; register a new experiment instead')
        if negative_result is None or not limitations:
            raise GovernanceError('State whether the result is negative and record limitations')
        return self.log.append(replace(rec, status='completed', results=results, negative_result=negative_result,
                                       git_revision=git_revision, limitations=limitations,
                                       updated_at=(at or utc_now()).isoformat()))

    def reject(self, experiment_id, reason, at=None):
        rec = self.get(experiment_id)
        if rec.status in ('completed', 'rejected'):
            raise GovernanceError(f'{experiment_id} is already {rec.status}')
        return self.log.append(replace(rec, status='rejected', note=reason, updated_at=(at or utc_now()).isoformat()))


# --------------------------------------------------------------------- models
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

    @classmethod
    def from_json(cls, d):
        return cls(**{**d, 'experiment_ids': tuple(d['experiment_ids'])})

    def validate(self):
        for name in ('model_id', 'family', 'target', 'dataset_sha256', 'model_card'):
            if not getattr(self, name):
                raise GovernanceError(f'{name} is required')
        check_evidence_class(self.evidence_class)
        if self.status not in MODEL_STATUSES:
            raise GovernanceError(f'status must be one of {MODEL_STATUSES}')
        return self


@dataclass(frozen=True)
class PromotionGate:
    """Every check must pass and cite evidence. Thresholds are fixed in the registered experiment."""
    experiment_id: str
    independent_temporal_holdout: bool
    holdout_events: int
    comparison_verdict: str
    calibration_checked: bool
    risk_review: bool
    compliance_review: bool
    evidence_refs: tuple = ()


@dataclass(frozen=True)
class HumanApproval:
    approver: str
    approved_at: str
    statement: str
    reference: str


class ModelRegistry:
    """experimental -> candidate -> challenger -> champion (gate + human approval) -> retired."""
    _ALLOWED = {('experimental', 'candidate'), ('candidate', 'challenger'), ('challenger', 'retired'),
                ('candidate', 'retired'), ('experimental', 'retired'), ('champion', 'retired')}

    def __init__(self, path=Path('research/registry/models.jsonl'), experiments=None):
        self.log = _Log(path, 'model_id', ModelRecord.from_json)
        self.experiments = experiments

    def get(self, model_id):
        return self.log.get(model_id)

    def champion(self, target):
        found = [m for m in self.log.latest().values() if m.status == 'champion' and m.target == target]
        return found[0] if found else None

    def add(self, record, at=None):
        record.validate()
        if record.model_id in self.log.latest():
            raise GovernanceError(f'{record.model_id} exists; register a new version id')
        return self.log.append(replace(record, status='experimental', updated_at=(at or utc_now()).isoformat()))

    def transition(self, model_id, new_status, note='', at=None):
        rec = self.get(model_id)
        if new_status == 'champion':
            raise GovernanceError('Use promote(); champions require a gate report and human approval')
        if (rec.status, new_status) not in self._ALLOWED:
            raise GovernanceError(f'Transition {rec.status} -> {new_status} not allowed')
        if new_status == 'candidate':
            completed = [e for e in rec.experiment_ids
                         if self.experiments and self.experiments.get(e).status == 'completed']
            if not completed:
                raise GovernanceError('A candidate needs at least one completed registered experiment')
        return self.log.append(replace(rec, status=new_status, note=note, updated_at=(at or utc_now()).isoformat()))

    def promotion_blockers(self, model_id, gate):
        rec = self.get(model_id)
        blockers = []
        if rec.status != 'challenger':
            blockers.append(f'model status is {rec.status}, not challenger')
        if rec.evidence_class not in EMPIRICAL_CLASSES:
            blockers.append(f'trained on {rec.evidence_class} data; only {sorted(EMPIRICAL_CLASSES)} are eligible')
        if gate is None:
            return blockers + ['no gate report']
        if gate.experiment_id not in rec.experiment_ids:
            blockers.append('gate experiment is not linked to the model')
        elif self.experiments:
            exp = self.experiments.get(gate.experiment_id)
            if exp.status != 'completed':
                blockers.append('gate experiment is not completed')
            elif gate.holdout_events < exp.min_independent_events:
                blockers.append('holdout events below the preregistered minimum')
        for name in ('independent_temporal_holdout', 'calibration_checked', 'risk_review', 'compliance_review'):
            if not getattr(gate, name):
                blockers.append(f'{name} not satisfied')
        if gate.comparison_verdict != 'challenger_better':
            blockers.append(f'comparison verdict is {gate.comparison_verdict}')
        if not gate.evidence_refs:
            blockers.append('gate cites no evidence')
        return blockers

    def promote(self, model_id, gate, approval, at=None):
        blockers = self.promotion_blockers(model_id, gate)
        if approval is None or not (approval.approver and approval.statement and approval.reference):
            blockers.append('recorded human approval missing')
        else:
            parse_ts(approval.approved_at, 'approved_at')
        if blockers:
            raise GovernanceError('Promotion blocked: ' + '; '.join(blockers))
        rec = self.get(model_id)
        stamp = (at or utc_now()).isoformat()
        previous = self.champion(rec.target)
        if previous:
            self.log.append(replace(previous, status='retired', note=f'replaced by {model_id}', updated_at=stamp))
        return self.log.append(replace(rec, status='champion', updated_at=stamp,
                                       note=f'approved by {approval.approver}: {approval.reference}'))


# ------------------------------------------------------ champion vs challenger
def compare(champion_errors, challenger_errors, evidence_class, min_events=30, margin=0.0, n_boot=2000, seed=0):
    """Event-clustered bootstrap of the MAE difference (challenger minus champion).

    Inputs map event_id -> list of absolute errors on the same test labels.
    Events, not snapshots, are resampled. Returns a recommendation only.
    """
    check_evidence_class(evidence_class)
    events = sorted(set(champion_errors) & set(challenger_errors))
    if set(champion_errors) != set(challenger_errors):
        raise ValueError('Champion and challenger must be scored on the same events')
    for e in events:
        if len(champion_errors[e]) != len(challenger_errors[e]) or not champion_errors[e]:
            raise ValueError(f'Event {e}: mismatched or empty error lists')
    diffs = {e: mean(challenger_errors[e]) - mean(champion_errors[e]) for e in events}
    weights = {e: len(champion_errors[e]) for e in events}

    def pooled(sample):
        w = sum(weights[e] for e in sample)
        return sum(diffs[e] * weights[e] for e in sample) / w

    point = pooled(events)
    rng = Random(seed)
    boots = sorted(pooled([rng.choice(events) for _ in events]) for _ in range(n_boot))
    lo, hi = boots[int(0.025 * n_boot)], boots[int(0.975 * n_boot) - 1]
    if len(events) < min_events:
        verdict = 'insufficient_events'
    elif hi < -margin:
        verdict = 'challenger_better'
    elif lo > 0:
        verdict = 'challenger_worse'
    else:
        verdict = 'inconclusive'
    eligible = evidence_class in EMPIRICAL_CLASSES
    return {'events': len(events), 'labels': sum(weights.values()), 'mae_difference': point,
            'ci95': [lo, hi], 'margin': margin, 'min_events': min_events, 'verdict': verdict,
            'evidence_class': evidence_class, 'promotion_eligible_evidence': eligible,
            'note': ('Recommendation only; promotion requires ModelRegistry.promote with a gate report and '
                     'human approval.' if eligible else
                     f'{evidence_class} evidence cannot support promotion under any verdict.')}
