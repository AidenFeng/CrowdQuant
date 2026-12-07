"""Point-in-time forecasting evaluation (issue #20). V0 ``research.evaluate`` is unchanged for EXP-0001.

Differences from V0, each motivated by the PR-19 validation (A-1, A-9, A-12):

* Quotes are validated. Cutoffs come from a ``CutoffRegistry``: features use the
  buffered effective cutoff known at the quote time; labels are kept only when the
  future quote precedes the ex-post cutoff of the quote's own tier. The quote's
  self-reported cutoff is never used to select labels.
* Horizon, tolerance, ridge penalty, embargo, fold count and a sealed final
  holdout are parameters, echoed in the output with a configuration hash.
* Training labels must end before the fold boundary minus the embargo (purge).
* Models: persistence, intercept-only drift and ridge, so a ridge claim is always
  made against a non-naive baseline. Per-event absolute errors feed ``compare()``.

Outputs describe forecasts of displayed all-in asks, never transaction prices.
"""
from dataclasses import dataclass, asdict
from datetime import timedelta
from math import log1p
from statistics import mean
import hashlib
from .cutoffs import CutoffEvidence, CutoffRegistry
from .evidence import canonical_json, record_hash
from .market import groups

MODELS = ('persistence', 'drift', 'ridge')


@dataclass(frozen=True)
class EvaluationConfig:
    horizon_minutes: int = 60
    tolerance_minutes: int = 15
    penalty: float = 0.1
    embargo_minutes: int = 0
    n_folds: int = 3
    min_train_events: int = 3
    holdout_events: int = 0          # newest events sealed for a final test; never used unless evaluate_holdout
    evaluate_holdout: bool = False
    decision_buffer_minutes: int = 15

    def validate(self):
        if self.horizon_minutes <= 0 or self.tolerance_minutes < 0 or self.embargo_minutes < 0:
            raise ValueError('horizon must be positive; tolerance and embargo non-negative')
        if self.penalty < 0 or self.n_folds < 1 or self.min_train_events < 1 or self.holdout_events < 0:
            raise ValueError('invalid penalty, fold count, minimum training events or holdout size')
        if self.evaluate_holdout and not self.holdout_events:
            raise ValueError('evaluate_holdout requires holdout_events > 0')
        return self

    def sha256(self):
        return record_hash(asdict(self))


def cutoffs_from_quotes(quotes):
    """Cutoff evidence stated in the quotes themselves, learned at ``cutoff_known_at``.

    A change of stated cutoff within a tier becomes a revision of the earlier record.
    """
    reg, last = CutoffRegistry(), {}
    for q in sorted(quotes, key=lambda q: q.time):
        stated = (q.cutoff, q.cutoff_known_at)
        prev = last.get(q.key)
        if prev and prev[0] == stated:
            continue
        eid = f'quote-{q.event_id}-{q.tier}-{len(reg.records)}'
        reg.add(CutoffEvidence(eid, q.event_id, 'platform_trading_close', q.cutoff_known_at, q.cutoff_source,
                               q.source, 'medium', value_at=q.cutoff,
                               tier_id=q.tier, supersedes=prev[1] if prev else None))
        last[q.key] = (stated, eid)
    return reg


def dataset_sha256(quotes):
    h = hashlib.sha256()
    for q in quotes:
        h.update(canonical_json(asdict(q)).encode())
    return h.hexdigest()


def _features(q, hours):
    return [1.0, q.imbalance, (q.ask - q.bid) / q.mid, log1p(max(0.0, hours)), q.mid / q.face_value - 1,
            q.imbalance / (1 + max(0.0, hours))]


def ridge(xs, ys, penalty):
    """Ridge regression by Gauss-Jordan elimination with partial pivoting. Intercept unpenalized."""
    dim = len(xs[0])
    a = [[0.0] * dim for _ in range(dim)]
    b = [0.0] * dim
    for x, y in zip(xs, ys):
        for i in range(dim):
            b[i] += x[i] * y
            for j in range(dim):
                a[i][j] += x[i] * x[j]
    for i in range(dim):
        a[i][i] += penalty if i else 1e-8
    for i in range(dim):
        p = max(range(i, dim), key=lambda j: abs(a[j][i]))
        a[i], a[p], b[i], b[p] = a[p], a[i], b[p], b[i]
        s = a[i][i]
        a[i] = [v / s for v in a[i]]
        b[i] /= s
        for j in range(dim):
            if j != i:
                f = a[j][i]
                a[j] = [v - f * w for v, w in zip(a[j], a[i])]
                b[j] -= f * b[i]
    return b


@dataclass(frozen=True)
class Example:
    event_id: str
    tier: str
    decided_at: object
    label_at: object
    x: tuple
    current: float          # all-in ask at decision time
    target: float           # all-in ask at the horizon

    @property
    def ret(self):
        return self.target / self.current - 1


def build_examples(quotes, cutoffs, config):
    """Labeled examples using point-in-time features and ex-post label validity."""
    out, dropped = [], {'no_cutoff_known': 0, 'past_decision_deadline': 0, 'no_future_quote': 0,
                        'label_after_cutoff': 0}
    h, tol = timedelta(minutes=config.horizon_minutes), timedelta(minutes=config.tolerance_minutes)
    for key, series in groups(quotes).items():
        post = cutoffs.ex_post_cutoff(key[0], tier_id=key[1])
        j = 0
        for i, q in enumerate(series):
            eff = cutoffs.effective_cutoff(key[0], q.time, buffer_minutes=config.decision_buffer_minutes,
                                           tier_id=key[1])
            if eff is None:
                dropped['no_cutoff_known'] += 1
                continue
            hours = (eff.effective - q.time).total_seconds() / 3600
            if hours <= 0:
                dropped['past_decision_deadline'] += 1
                continue
            j = max(j, i + 1)
            while j < len(series) and series[j].time < q.time + h:
                j += 1
            if j >= len(series) or series[j].time > q.time + h + tol:
                dropped['no_future_quote'] += 1
                continue
            f = series[j]
            if post is None or f.time >= post.earliest:
                dropped['label_after_cutoff'] += 1
                continue
            out.append(Example(q.event_id, q.tier, q.time, f.time, tuple(_features(q, hours)), q.ask + q.buy_fee,
                               f.ask + f.buy_fee))
    return out, dropped


def _fit_predict(train, test, penalty):
    w = ridge([e.x for e in train], [e.ret for e in train], penalty)
    drift = mean(e.ret for e in train)
    preds = {'persistence': [e.current for e in test],
             'drift': [e.current * (1 + drift) for e in test],
             'ridge': [max(0.0, e.current * (1 + sum(a * b for a, b in zip(e.x, w)))) for e in test]}
    return {m: [abs(p - e.target) for p, e in zip(preds[m], test)] for m in MODELS}


def _score(train, test, penalty, by_event, block):
    errors = _fit_predict(train, test, penalty)
    for m in MODELS:
        for e, err in zip(test, errors[m]):
            by_event[m].setdefault(e.event_id, []).append(err)
    block.update(n=len(test), **{f'{m}_mae': mean(errors[m]) for m in MODELS})
    return errors


def _event_order(quotes):
    first = {}
    for q in quotes:
        first[q.event_id] = min(q.time, first.get(q.event_id, q.time))
    return first, sorted(first, key=lambda e: (first[e], e))


def holdout_event_ids(quotes, config):
    """The newest ``config.holdout_events`` events, by first quote time: the sealed holdout."""
    _, ordered = _event_order(quotes)
    return ordered[len(ordered) - config.holdout_events:] if config.holdout_events else []


def evaluate(quotes, cutoffs=None, config=None, holdout_access=None):
    """Event-disjoint expanding-window evaluation with purge, embargo and a sealed holdout.

    ``evaluate_holdout=True`` needs ``holdout_access`` from ``holdout.HoldoutLedger.open``,
    recorded for exactly these quotes and this configuration (issue #34).
    """
    config = (config or EvaluationConfig()).validate()
    quotes = [q.validate() for q in quotes]
    classes = {q.source for q in quotes}
    if len(classes) != 1:
        raise ValueError('Evaluation requires one evidence class')
    cutoffs = cutoffs if cutoffs is not None else cutoffs_from_quotes(quotes)
    examples, dropped = build_examples(quotes, cutoffs, config)
    first, ordered = _event_order(quotes)
    holdout = ordered[len(ordered) - config.holdout_events:] if config.holdout_events else []
    dev = ordered[:len(ordered) - config.holdout_events] if config.holdout_events else ordered
    if config.evaluate_holdout:
        from .holdout import HoldoutError
        if holdout_access is None:
            raise HoldoutError('evaluate_holdout requires a recorded opening (holdout.HoldoutLedger.open)')
        holdout_access.verify(record_hash(holdout), dataset_sha256(quotes), config.sha256())
    test_pool = len(dev) - config.min_train_events
    if test_pool < config.n_folds:
        raise ValueError('Not enough events for the requested folds and minimum training events')
    size = test_pool // config.n_folds
    starts = [config.min_train_events + test_pool - (config.n_folds - k) * size for k in range(config.n_folds)]
    embargo = timedelta(minutes=config.embargo_minutes)
    by_event = {m: {} for m in MODELS}
    totals = {m: [] for m in MODELS}
    folds = []

    def split(prior_ids, test_ids):
        boundary = min(first[e] for e in test_ids)
        train = [e for e in examples if e.event_id in prior_ids and e.label_at < boundary - embargo]
        test = [e for e in examples if e.event_id in test_ids]
        return boundary, train, test

    for k, start in enumerate(starts):
        test_ids = set(dev[start:start + size])
        boundary, train, test = split(set(dev[:start]), test_ids)
        if not train or not test:
            raise ValueError(f'Fold {k}: empty training or test set after purge')
        block = {'fold': k, 'train_events': len({e.event_id for e in train}), 'test_events': len(test_ids),
                 'test_start': boundary.isoformat(), 'train_label_end_max': max(e.label_at for e in train).isoformat()}
        errs = _score(train, test, config.penalty, by_event, block)
        for m in MODELS:
            totals[m].extend(errs[m])
        folds.append(block)
    result = {
        'target': 'Future displayed all-in ask, not transaction price',
        'evidence_class': classes.pop(), 'config': asdict(config), 'config_sha256': config.sha256(),
        'dataset_sha256': dataset_sha256(quotes), 'events': len(ordered), 'development_events': len(dev),
        'examples': len(examples), 'dropped': dropped, 'folds': folds,
        'mae': {m: mean(v) for m, v in totals.items()}, 'event_errors': by_event,
        'holdout': {'events': len(holdout), 'event_ids_sha256': record_hash(holdout), 'evaluated': False},
        'promotion': 'Not a promotion decision. Use governance.compare() on event_errors under a registered '
                     'experiment.'}
    if config.evaluate_holdout:
        boundary, train, test = split(set(dev), set(holdout))
        block = {'train_events': len({e.event_id for e in train}), 'test_start': boundary.isoformat()}
        hold_by_event = {m: {} for m in MODELS}
        _score(train, test, config.penalty, hold_by_event, block)
        result['holdout'].update(evaluated=True, result=block, event_errors=hold_by_event,
                                 experiment_id=holdout_access.experiment_id,
                                 opening_sha256=holdout_access.opening_sha256)
    return result
