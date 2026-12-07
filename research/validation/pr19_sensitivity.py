"""Reproduce the sensitivity tables in research/validation/PR-19_validation.md.

    uv run python research/validation/pr19_sensitivity.py > research/validation/pr19_sensitivity.json

Synthetic data only. Outputs describe the software and the generator, not any
real electronic music ticket market.
"""
from dataclasses import replace
import json
import sys
from statistics import mean
from crowdquant.adapters import SyntheticAdapter
from crowdquant.costs import CostScenario
from crowdquant.governance import compare
from crowdquant.lab import COST_SCENARIOS
from crowdquant.replay import SCENARIOS, InventoryRoundTripPolicy, replay
from crowdquant.research import evaluate
from crowdquant.synthetic import generate, synthetic_world


def exp0001():
    out = {'by_seed': [], 'by_events': []}
    for seed in range(20):
        r = evaluate(generate(36, seed), return_event_errors=True)
        c = compare(r['event_errors']['persistence'], r['event_errors']['ridge'], 'synthetic', min_events=1)
        out['by_seed'].append({'seed': seed, 'persistence_mae': r['mae']['persistence'], 'ridge_mae': r['mae']['ridge'],
                               'diff_event_mean': c['mae_difference'], 'ci95': c['ci95'], 'events': c['events']})
    for n in (6, 12, 24, 36, 72):
        r = evaluate(generate(n, 42), return_event_errors=True)
        c = compare(r['event_errors']['persistence'], r['event_errors']['ridge'], 'synthetic', min_events=30)
        out['by_events'].append({'events_generated': n, 'test_events': c['events'],
                                 'relative_change': r['mae']['ridge'] / r['mae']['persistence'] - 1,
                                 'ci95': c['ci95'], 'verdict_at_min_events_30': c['verdict']})
    diffs = [row['diff_event_mean'] for row in out['by_seed']]
    out['seed_summary'] = {'min': min(diffs), 'mean': mean(diffs), 'max': max(diffs),
                           'ci_excludes_zero': sum(row['ci95'][1] < 0 for row in out['by_seed'])}
    return out


def exp0002():
    adapter = SyntheticAdapter(36, 42)
    snaps = adapter.collect()
    registry, cutoffs = synthetic_world(adapter.quotes)
    face = {k: t.face_value for k, t in registry.tiers.items()}
    base = COST_SCENARIOS[1]
    rows = []
    for budget in (150, 300, 1000):
        for delay in (0, 48, 96):
            cost = CostScenario(base.label, base.buyer_fixed, base.seller_fixed, payout_delay_hours=delay)
            for name, scen in SCENARIOS.items():
                m = replay(snaps, InventoryRoundTripPolicy(face), cutoffs, cost, scen, registry, budget=budget).metrics
                rows.append({'budget': budget, 'payout_delay_hours': delay, 'execution': name,
                             'net_pnl': round(m['net_pnl'], 2), 'positions': m['positions'],
                             'insufficient_cash': m['order_status'].get('insufficient_cash', 0),
                             'peak_locked_proceeds': round(m['peak_locked_proceeds'], 2),
                             'peak_committed_capital': round(m['peak_committed_capital'], 2)})
    seeds = {}
    for name, scen in SCENARIOS.items():
        pnl = [replay(snaps, InventoryRoundTripPolicy(face), cutoffs, base, scen, registry, budget=150,
                      seed=s).metrics['net_pnl'] for s in range(20)]
        seeds[name] = {'min': round(min(pnl), 2), 'mean': round(mean(pnl), 2), 'max': round(max(pnl), 2)}
    return {'cost': base.label, 'budget_delay_grid': rows, 'replay_seeds_0_19_budget_150': seeds}


if __name__ == '__main__':
    json.dump({'EXP-0001': exp0001(), 'EXP-0002': exp0002(),
               'note': 'Synthetic data; produced by research/validation/pr19_sensitivity.py'}, sys.stdout, indent=1)
    sys.stdout.write('\n')
