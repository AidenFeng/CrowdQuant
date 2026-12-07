"""Event-disjoint expanding-window quote forecasting; no trade labels assumed."""
from datetime import timedelta
from math import log1p
from statistics import mean
from .market import groups


def features(q):
    return [1., q.imbalance, (q.ask-q.bid)/q.mid, log1p(q.hours), q.mid/q.face_value-1,
            q.imbalance/(1+q.hours)]


def examples(quotes, horizon_minutes=60, tolerance_minutes=15):
    out = []
    for series in groups(quotes).values():
        j = 0
        for i, q in enumerate(series):
            target = q.time + timedelta(minutes=horizon_minutes)
            j = max(j, i+1)
            while j < len(series) and series[j].time < target:
                j += 1
            if j < len(series) and series[j].time <= target + timedelta(minutes=tolerance_minutes):
                future = series[j]
                if future.time < q.expiry and future.cutoff == q.cutoff:
                    out.append((q, future, (future.ask+future.buy_fee)/(q.ask+q.buy_fee)-1))
    return out


def fit(rows, penalty=0.1):
    # Ridge regression via small, pivoted normal-equation system.
    dim = 6
    a = [[0.]*dim for _ in range(dim)]
    b = [0.]*dim
    for q, _, y in rows:
        x = features(q)
        for i in range(dim):
            b[i] += x[i]*y
            for j in range(dim):
                a[i][j] += x[i]*x[j]
    for i in range(dim):
        a[i][i] += penalty if i else 1e-8
    for i in range(dim):
        pivot = max(range(i, dim), key=lambda j: abs(a[j][i]))
        a[i], a[pivot] = a[pivot], a[i]
        b[i], b[pivot] = b[pivot], b[i]
        scale = a[i][i]
        a[i] = [v/scale for v in a[i]]
        b[i] /= scale
        for j in range(dim):
            if j != i:
                factor = a[j][i]
                a[j] = [v-factor*w for v,w in zip(a[j],a[i])]
                b[j] -= factor*b[i]
    return b


def prediction(q, weights):
    return max(0., (q.ask+q.buy_fee)*(1+sum(a*b for a,b in zip(features(q), weights))))


def evaluate(quotes, return_event_errors=False):
    """Expanding event-disjoint folds. return_event_errors adds per-event absolute errors
    (for event-clustered champion-challenger comparison); default output is unchanged."""
    rows = examples(quotes)
    event_times = {}
    for q in quotes:
        event_times[q.event_id] = min(q.time, event_times.get(q.event_id, q.time))
    ordered = sorted(event_times, key=event_times.get)
    if len(ordered) < 6:
        raise ValueError('At least six independent events required')
    folds = []
    errors = {'persistence': [], 'ridge': []}
    by_event = {'persistence': {}, 'ridge': {}}
    start = max(3, len(ordered)//2)
    step = max(1, (len(ordered)-start)//3)
    for offset in range(start, len(ordered), step):
        test_ids = set(ordered[offset:offset+step])
        prior = set(ordered[:offset])
        boundary = min(event_times[i] for i in test_ids)
        train = [r for r in rows if r[0].event_id in prior and r[1].time < boundary]
        test = [r for r in rows if r[0].event_id in test_ids]
        if not train or not test:
            continue
        weights = fit(train)
        base = [abs(q.ask+q.buy_fee-f.ask-f.buy_fee) for q,f,_ in test]
        model = [abs(prediction(q, weights)-f.ask-f.buy_fee) for q,f,_ in test]
        errors['persistence'].extend(base)
        errors['ridge'].extend(model)
        for (q, _, _), e_base, e_model in zip(test, base, model):
            by_event['persistence'].setdefault(q.event_id, []).append(e_base)
            by_event['ridge'].setdefault(q.event_id, []).append(e_model)
        folds.append({'train_events':len({q.event_id for q,_,_ in train}), 'test_events':len(test_ids),
                      'test_start':boundary.isoformat(),'n':len(test),'baseline_mae':mean(base),'ridge_mae':mean(model)})
    if not folds:
        raise ValueError('Insufficient non-overlapping labeled history')
    out = {'target':'Future displayed all-in ask, not transaction price','horizon_minutes':60,'folds':folds,
            'mae':{k:mean(v) for k,v in errors.items()}, 'promotion':'BLOCKED: research prototype; no verified execution or independent validation'}
    if return_event_errors:
        out['event_errors'] = by_event
    return out
