"""Settlement sensitivity to interval-censored cutoffs on the synthetic generator (issue #14).

    PYTHONPATH=. python3 research/validation/settlement_bounds_study.py \
        > research/validation/settlement_bounds_study.json

The EXP-0002 synthetic world has exact cutoffs. Here each event keeps its
announced (exact, point-in-time) deadline for decisions, but the ex-post
evidence is replaced by an interval of width w hours that contains the
generator's true cutoff at a uniformly drawn position (seeded): the market was
seen open at last_open_at and closed at first_closed_at, and that record
supersedes the announcement once the closure is observed. Decisions are
therefore identical across settlement modes; only settlement moves.

For each width, execution scenario and replay (fill) seed, the replay runs at
the earliest bound, the latest bound and sampled cutoffs, and at the true
cutoff for reference. Synthetic data only; this describes the replay and the
generator, not any real electronic music ticket market.
"""
import argparse
import json
import sys
from datetime import timedelta
from random import Random
from statistics import mean
from crowdquant.adapters import SyntheticAdapter
from crowdquant.cutoffs import CutoffEvidence, CutoffRegistry
from crowdquant.evidence import parse_ts
from crowdquant.lab import COST_SCENARIOS
from crowdquant.replay import SCENARIOS, ConsumerWaitPolicy, InventoryRoundTripPolicy, replay, settlement_sensitivity
from crowdquant.synthetic import synthetic_world

WIDTHS_HOURS = (0.0, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0)


def censored_registry(exact, width_hours, seed):
    """Keep each announced record; add a superseding interval of the given width around the true cutoff."""
    rng = Random(seed)
    records = list(exact.records.values())
    out = CutoffRegistry(records)
    if width_hours == 0:
        return out
    w = timedelta(hours=width_hours)
    for r in sorted(records, key=lambda r: r.evidence_id):
        true = parse_ts(r.value_at)
        f = rng.random()                                # position of the true cutoff within the interval
        lo, hi = true - f * w, true + (1 - f) * w
        out.add(CutoffEvidence(r.evidence_id + '-interval', r.event_id, r.kind, hi.isoformat(), 'synthetic study',
                               'synthetic', 'medium', last_open_at=lo.isoformat(), first_closed_at=hi.isoformat(),
                               tier_id=r.tier_id, supersedes=r.evidence_id))
    return out


def summarize(values):
    return {'mean': round(mean(values), 4), 'min': round(min(values), 4), 'max': round(max(values), 4)}


def study(n_events=36, data_seed=42, replay_seeds=10, sampled_seeds=10, budget=150.0, censor_seed=14,
          closure_observation='observed'):
    adapter = SyntheticAdapter(n_events, data_seed)
    snaps = adapter.collect()
    registry, exact = synthetic_world(adapter.quotes)
    face = {k: t.face_value for k, t in registry.tiers.items()}
    cost = COST_SCENARIOS[1]
    policies = {
        'inventory': (lambda: InventoryRoundTripPolicy(face), {'budget': budget}, 'net_pnl'),
        'inventory_budget_1000': (lambda: InventoryRoundTripPolicy(face), {'budget': 1000.0}, 'net_pnl'),
        'consumer': (lambda: ConsumerWaitPolicy(willingness_to_pay=100.0),
                     {'budget': 10_000.0, 'wtp': 100.0}, 'acquisition_rate'),
    }
    cells = []
    for width in WIDTHS_HOURS:
        cuts = censored_registry(exact, width, censor_seed)
        for name, scenario in SCENARIOS.items():
            for pol, (factory, kw, key) in policies.items():
                per_seed = []
                for s in range(replay_seeds):
                    truth = replay(snaps, factory(), exact, cost, scenario, registry, seed=s,
                                   closure_observation=closure_observation, **kw).metrics
                    rep = settlement_sensitivity(snaps, factory, cuts, cost, [scenario],
                                                 sampled_seeds=range(sampled_seeds), registry=registry, seed=s,
                                                 closure_observation=closure_observation, **kw)
                    runs = rep['scenarios'][0]['runs']
                    row = {'truth': truth[key], 'earliest': runs[0][key], 'latest': runs[1][key],
                           'sampled': [r[key] for r in runs[2:]], 'differ': rep['scenarios'][0]['bounds_differ']}
                    if pol.startswith('inventory'):
                        row.update(truth_expired=truth['expired'], earliest_expired=runs[0]['expired'],
                                   latest_expired=runs[1]['expired'], earliest_sold=runs[0]['sold'],
                                   latest_sold=runs[1]['sold'])
                    per_seed.append(row)
                cell = {'width_hours': width, 'execution': name, 'policy': pol, 'metric': key,
                        'truth': summarize([r['truth'] for r in per_seed]),
                        'earliest': summarize([r['earliest'] for r in per_seed]),
                        'latest': summarize([r['latest'] for r in per_seed]),
                        'sampled_mean': summarize([mean(r['sampled']) for r in per_seed]),
                        'spread_latest_minus_earliest': summarize([r['latest'] - r['earliest'] for r in per_seed]),
                        'within_seed_range_all_runs': summarize([max(r['sampled'] + [r['earliest'], r['latest']])
                                                                 - min(r['sampled'] + [r['earliest'], r['latest']])
                                                                 for r in per_seed]),
                        'share_of_seeds_where_bounds_differ': sum(r['differ'] for r in per_seed) / len(per_seed)}
                if pol.startswith('inventory'):
                    for k in ('truth_expired', 'earliest_expired', 'latest_expired', 'earliest_sold', 'latest_sold'):
                        cell[k] = round(mean(r[k] for r in per_seed), 2)
                cells.append(cell)
    return {'study': 'settlement_bounds (issue #14)', 'evidence_class': 'synthetic', 'events': n_events,
            'data_seed': data_seed, 'censor_seed': censor_seed, 'replay_seeds': list(range(replay_seeds)),
            'sampled_settlement_seeds': list(range(sampled_seeds)), 'cost': cost.label,
            'inventory_budget': budget, 'inventory_budget_1000_variant': 1000.0,
            'widths_hours': list(WIDTHS_HOURS), 'closure_observation': closure_observation,
            'design': ('Announced exact cutoff kept as point-in-time decision information; ex-post evidence is an '
                       'interval of the given width containing the true cutoff at a uniform seeded position. The '
                       'decision rule and information are the same in every run; the action path is endogenous '
                       '(observed closure: the tier closes for the policy at the settlement time; latent closure: '
                       'orders after it are attempted and rejected). Fill draws share one stream (no common random '
                       'numbers), so part of each difference is path dependence. Summaries are over replay (fill) '
                       'seeds; sampled_mean averages the sampled-settlement runs within each seed; ranges are '
                       'scenario extrema, not worst-case bounds.'),
            'cells': cells,
            'disclaimer': 'Synthetic simulation under labeled assumptions; not market evidence.'}


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--replay-seeds', type=int, default=10)
    p.add_argument('--sampled-seeds', type=int, default=10)
    p.add_argument('--closure-observation', choices=['observed', 'latent'], default='observed')
    a = p.parse_args()
    json.dump(study(replay_seeds=a.replay_seeds, sampled_seeds=a.sampled_seeds,
                    closure_observation=a.closure_observation), sys.stdout, indent=1)
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()
