"""Heavy-tail false-verdict study for champion-challenger comparison (issues #22, #31, #34 item 3).

    uv run python research/validation/heavy_tail_study.py [--trials 2000] [--workers 8] \
        > research/validation/heavy_tail_study.json

The issue-#22 validation recorded an 8.0% two-sided false-verdict rate (400
trials, nominal 5%) for log-normal per-event effects at 30 events. This study
re-measures it with more trials and Wilson 95% intervals, splits it by direction,
varies the number of events and the tail weight, and evaluates the remedy
implemented in ``compare_many`` (``tail_rule``): when the sample skewness of the
cluster-level differences exceeds 1, test at alpha * 0.2 and require 60 events.
Power cells report how often a real improvement is still detected.

Synthetic errors only; this describes the statistic, not any market.
"""
import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from math import exp, sqrt
from random import Random
from crowdquant.governance import compare

sys.path.insert(0, 'research/validation')
sys.path.insert(0, '.')


def shift_fn(kind, sigma):
    if kind == 'lognormal_right':      # challenger occasionally much worse (mean zero)
        return lambda r: r.lognormvariate(0, sigma) - exp(sigma ** 2 / 2)
    if kind == 'lognormal_left':       # challenger occasionally much better (mean zero)
        return lambda r: exp(sigma ** 2 / 2) - r.lognormvariate(0, sigma)
    if kind == 'symmetric':
        return lambda r: r.gauss(0, 1)
    if kind == 'power_symmetric_0.5sd':
        return lambda r: r.gauss(-0.5, 1)
    if kind == 'power_skewed_0.5sd':          # exponential noise (skewness 2), true improvement 0.5 sd
        return lambda r: r.expovariate(1.0) - 1.5
    raise ValueError(kind)


def one_cell(args):
    kind, sigma, n_events, trials, seed, rule = args
    from compare_simulation import errors
    rng = Random(seed)
    f = shift_fn(kind, sigma)
    better = worse = blocked = 0
    for t in range(trials):
        champ, chall, clusters = errors(rng, n_events, f)
        r = compare(champ, chall, 'authorized_import', min_events=30, min_clusters=1, n_boot=1000, seed=t,
                    clusters=clusters, tail_rule=rule)
        better += r['verdict'] == 'challenger_better'
        worse += r['verdict'] == 'challenger_worse'
        blocked += r['verdict'].startswith('insufficient')
    return {'kind': kind, 'sigma': sigma, 'events': n_events, 'tail_rule': rule, 'trials': trials,
            'better': better / trials, 'better_wilson95': wilson(better, trials), 'worse': worse / trials,
            'any': (better + worse) / trials, 'any_wilson95': wilson(better + worse, trials),
            'blocked_insufficient_events': blocked / trials}


def wilson(k, n, z=1.959964):
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(c - h, 4), round(c + h, 4)]


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--trials', type=int, default=2000)
    p.add_argument('--workers', type=int, default=8)
    a = p.parse_args()
    cells = []
    kinds = (('symmetric', 0), ('lognormal_right', 1.0), ('lognormal_left', 1.0), ('lognormal_right', 1.5),
             ('power_symmetric_0.5sd', 0), ('power_skewed_0.5sd', 0))
    for rule in (False, True):
        for n in (30, 60, 90, 150):
            for kind, sigma in kinds:
                cells.append((kind, sigma, n, a.trials, 1000 + n, rule))   # same seeds with and without the rule
    with ProcessPoolExecutor(a.workers) as ex:
        rows = list(ex.map(one_cell, cells))
    json.dump({'trials_per_cell': a.trials, 'nominal_two_sided': 0.05, 'nominal_one_sided': 0.025,
               'reading': "null kinds: 'better' and 'worse' are false verdicts; power_* kinds: 'better' is power",
               'compare_settings': {'n_boot': 1000, 'min_events': 30, 'clusters': 'one per event'},
               'cells': rows}, sys.stdout, indent=1)
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()
