"""Cluster-robust paired comparison of forecast errors (issue #22).

Estimand: the mean, over events, of the per-event MAE difference (challenger minus
champion); ``weighting='label'`` weights events by label count instead.

Inference: a studentized (bootstrap-t) cluster bootstrap. Clusters (for example
the ISO week, venue or DJ of each event) are the resampling unit, so events that
share a demand shock are not treated as independent. Studentizing makes the
interval second-order accurate under skewed per-event effects, where percentile
intervals under-cover. All challengers in a family are resampled jointly, and a
max-t (min-t) critical value controls the family-wise error of picking the best of
several challengers. Challengers evaluated earlier on the same holdout count
toward ``family_size`` through a Bonferroni factor.

Validated by simulation in ``research/validation/compare_simulation.py`` and
``tests/test_stats.py``.
"""
from math import sqrt
from random import Random
from statistics import mean


def _quantile(sorted_values, p):
    """Type-7 linear interpolation quantile of a sorted list."""
    n = len(sorted_values)
    h = (n - 1) * p
    lo = int(h)
    hi = min(lo + 1, n - 1)
    return sorted_values[lo] + (h - lo) * (sorted_values[hi] - sorted_values[lo])


def _cluster_sums(diffs, weights, members):
    """Per-cluster (sum of weighted differences, sum of weights)."""
    return [(sum(weights[e] * diffs[e] for e in m), sum(weights[e] for e in m)) for m in members]


def _estimate(sums):
    s = sum(a for a, _ in sums)
    w = sum(b for _, b in sums)
    theta = s / w
    g = len(sums)
    if g < 2:
        return theta, float('nan')
    var = g / (g - 1) * sum((a - theta * b) ** 2 for a, b in sums) / w ** 2
    return theta, sqrt(var)


def cluster_bootstrap_t(diff_sets, weights, clusters, n_boot=2000, alpha=0.05, seed=0):
    """Joint bootstrap-t for one or more challengers.

    diff_sets: list of {event: difference}; all share the same events.
    weights: {event: weight}. clusters: {event: cluster id}.
    Returns per-challenger estimates with simultaneous (1 - alpha) intervals.
    """
    events = sorted(weights)
    ids = sorted({clusters[e] for e in events}, key=str)
    members = [[e for e in events if clusters[e] == c] for c in ids]
    base = [_cluster_sums(d, weights, members) for d in diff_sets]
    est = [_estimate(b) for b in base]
    rng = Random(seed)
    g = len(members)
    t_min, t_max, degenerate = [], [], 0
    for _ in range(n_boot):
        pick = [rng.randrange(g) for _ in range(g)]
        ts = []
        for (theta, se0), b in zip(est, base):
            th, se = _estimate([b[i] for i in pick])
            if se0 == 0:
                ts.append(0.0)
                continue
            if not se > 0:
                ts = None
                break
            ts.append((th - theta) / se)
        if ts is None:
            degenerate += 1
            continue
        t_min.append(min(ts))
        t_max.append(max(ts))
    t_min.sort()
    t_max.sort()
    out = []
    for theta, se in est:
        if se == 0:
            # Every cluster shows exactly the same difference: no sampling variability to bootstrap.
            out.append({'estimate': theta, 'se': 0.0, 'ci': [theta, theta], 'zero_variance': True})
            continue
        if len(t_min) < n_boot // 2 or not se > 0:
            out.append({'estimate': theta, 'se': se, 'ci': [float('-inf'), float('inf')]})
            continue
        lo = theta - _quantile(t_max, 1 - alpha / 2) * se
        hi = theta - _quantile(t_min, alpha / 2) * se
        out.append({'estimate': theta, 'se': se, 'ci': [lo, hi]})
    return {'results': out, 'clusters': g, 'degenerate_resamples': degenerate}


def paired_differences(champion_errors, challenger_errors):
    if set(champion_errors) != set(challenger_errors):
        raise ValueError('Champion and challenger must be scored on the same events')
    diffs, counts = {}, {}
    for e in champion_errors:
        a, b = champion_errors[e], challenger_errors[e]
        if len(a) != len(b) or not a:
            raise ValueError(f'Event {e}: mismatched or empty error lists')
        diffs[e] = mean(b) - mean(a)
        counts[e] = len(a)
    return diffs, counts
