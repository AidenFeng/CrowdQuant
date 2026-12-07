"""Simulation validation of champion-challenger comparison (issue #22).

    uv run python research/validation/compare_simulation.py [--trials 400] > research/validation/compare_simulation.json

Null scenarios (true mean difference zero) report the two-sided false-verdict
rate (target <= 7% at nominal 5%). The power scenario reports detection of a real
improvement. Synthetic errors only; describes the statistic, not any market.
"""
import argparse
import json
import sys
from random import Random
from crowdquant.governance import compare, compare_many


def errors(rng, n_events, shift_fn, labels=(5, 80), week_size=None, week_sd=0.0):
    champ, chall, clusters = {}, {}, {}
    week_shock = {}
    for i in range(n_events):
        e = f'e{i:03d}'
        week = i // week_size if week_size else i
        clusters[e] = f'w{week}'
        if week not in week_shock:
            week_shock[week] = rng.gauss(0, week_sd) if week_sd else 0.0
        n = rng.randint(*labels)
        shift = shift_fn(rng) + week_shock[week]
        champ[e] = [2.0] * n
        chall[e] = [2.0 + shift + rng.gauss(0, 0.2) for _ in range(n)]
    return champ, chall, clusters


def rate(trials, n_events, shift_fn, use_clusters=True, seed=1, count=('challenger_better', 'challenger_worse'),
         **kw):
    rng, hits = Random(seed), 0
    for t in range(trials):
        champ, chall, clusters = errors(rng, n_events, shift_fn, **kw)
        r = compare(champ, chall, 'authorized_import', min_events=1, min_clusters=1, n_boot=1000, seed=t,
                    clusters=clusters if use_clusters else None)
        hits += r['verdict'] in count
    return round(hits / trials, 4)


def selection(trials, k, n_events, family, seed=2):
    """Best of k null challengers: share of trials with any false 'challenger_better'."""
    rng, hits = Random(seed), 0
    skew = lambda r: r.expovariate(1.0) - 1.0
    for t in range(trials):
        champ = None
        chall = {}
        base = Random(rng.random())
        for j in range(k):
            c, x, _ = errors(Random(base.random()), n_events, skew)
            champ = champ or c
            chall[f'm{j}'] = {e: x[e][:len(champ[e])] + [2.0] * (len(champ[e]) - len(x[e])) for e in champ}
        if family:
            res = compare_many(champ, chall, 'authorized_import', min_events=1, min_clusters=1, n_boot=1000, seed=t)
        else:
            res = {n: compare(champ, v, 'authorized_import', min_events=1, min_clusters=1, n_boot=1000, seed=t)
                   for n, v in chall.items()}
        hits += any(r['verdict'] == 'challenger_better' for r in res.values())
    return round(hits / trials, 4)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--trials', type=int, default=400)
    a = p.parse_args()
    n = a.trials
    skew = lambda r: r.expovariate(1.0) - 1.0          # mean zero, skewness 2
    heavy = lambda r: r.lognormvariate(0, 1) - 1.6487212707   # mean zero, heavy right tail
    sym = lambda r: r.gauss(0, 1)
    out = {'trials': n, 'nominal_two_sided': 0.05, 'null_false_verdict_rate': {
        'symmetric_30_events': rate(n, 30, sym),
        'skewed_30_events': rate(n, 30, skew),
        'lognormal_30_events': rate(n, 30, heavy),
        'skewed_15_events': rate(n, 15, skew),
        'skewed_60_events': rate(n, 60, skew),
        'week_shock_60_events_cluster_resampling': rate(n, 60, sym, week_size=4, week_sd=1.0),
        'week_shock_60_events_event_resampling': rate(n, 60, sym, use_clusters=False, week_size=4, week_sd=1.0),
    }, 'repeated_selection_best_of_5_any_false_better': {
        'separate_compare_each': selection(n // 2, 5, 30, family=False),
        'compare_many_family': selection(n // 2, 5, 30, family=True),
    }, 'power_challenger_better_true_improvement_0.5sd_30_events':
        rate(n, 30, lambda r: r.gauss(-0.5, 1), count=('challenger_better',))}
    json.dump(out, sys.stdout, indent=1)
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()
