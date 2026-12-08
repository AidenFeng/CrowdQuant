"""EXP-0003: common random numbers for settlement sensitivity (research/experiments/EXP-0003.md).

Synthetic only. Separates the direct effect of the settlement time from path dependence in
the shared fill-draw stream (validation finding B-10) by replaying every cell with
fill_draws='stream' (one seeded stream) and fill_draws='keyed' (one draw per order).

    PYTHONPATH=. python3 research/studies/exp0003_crn.py

writes research/studies/exp0003_crn.json and the figures in research/figures/exp-0003/.
"""
from datetime import timedelta
from pathlib import Path
from random import Random
from statistics import mean, pstdev
import argparse
import json
import sys

from crowdquant import charts
from crowdquant.adapters import SyntheticAdapter
from crowdquant.cutoffs import CutoffEvidence, CutoffRegistry
from crowdquant.evidence import parse_ts
from crowdquant.lab import COST_SCENARIOS, snapshot_hash
from crowdquant.replay import SCENARIOS, InventoryRoundTripPolicy, replay
from crowdquant.synthetic import synthetic_world

# Frozen protocol (registered before results; see EXP-0003.md).
PROTOCOL = {
    'events': 36, 'data_seed': 42, 'censor_seed': 14, 'censor_share_seed': 3, 'censored_share': 0.5,
    'widths_hours': [2.0, 4.0, 8.0], 'fill_seeds': list(range(30)), 'budgets': [1000.0, 10000.0],
    'scenarios': ['optimistic', 'central', 'pessimistic'], 'cost': 1, 'closure_observation': 'observed',
    'policy': 'InventoryRoundTripPolicy(face) defaults',
}
OUT = Path('research/studies/exp0003_crn.json')
FIGS = Path('research/figures/exp-0003')


def world():
    adapter = SyntheticAdapter(PROTOCOL['events'], PROTOCOL['data_seed'])
    snaps = adapter.collect()
    registry, exact = synthetic_world(adapter.quotes)
    return snaps, registry, exact


def censored_events(exact):
    """A seeded half of the events gets interval evidence; the rest keep exact cutoffs (controls)."""
    events = sorted({r.event_id for r in exact.records.values()})
    rng = Random(PROTOCOL['censor_share_seed'])
    return set(rng.sample(events, round(len(events) * PROTOCOL['censored_share'])))


def censored_registry(exact, width_hours, censored):
    rng = Random(PROTOCOL['censor_seed'])
    out = CutoffRegistry(list(exact.records.values()))
    w = timedelta(hours=width_hours)
    for r in sorted(exact.records.values(), key=lambda r: r.evidence_id):
        f = rng.random()                         # drawn for every record so positions do not depend on the split
        if r.event_id not in censored:
            continue
        true = parse_ts(r.value_at)
        lo, hi = true - f * w, true + (1 - f) * w
        out.add(CutoffEvidence(r.evidence_id + '-interval', r.event_id, r.kind, hi.isoformat(), 'synthetic study',
                               'synthetic', 'medium', last_open_at=lo.isoformat(), first_closed_at=hi.isoformat(),
                               tier_id=r.tier_id, supersedes=r.evidence_id))
    return out


def per_event(result):
    """Event -> (net P&L of its lots, sorted outcome tuple)."""
    out = {}
    for lot in result.lots:
        pnl, outcomes = out.get(lot['event_id'], (0.0, ()))
        out[lot['event_id']] = (pnl + (lot['pnl'] or 0.0), tuple(sorted(outcomes + (lot['outcome'],))))
    return out


def se(xs):
    return pstdev(xs) / (len(xs) - 1) ** 0.5 if len(xs) > 1 else 0.0


def study():
    snaps, registry, exact = world()
    face = {k: t.face_value for k, t in registry.tiers.items()}
    cost = COST_SCENARIOS[PROTOCOL['cost']]
    censored = censored_events(exact)
    controls = sorted({s.event_id for s in snaps} - censored)
    cells = []
    for width in PROTOCOL['widths_hours']:
        cuts = censored_registry(exact, width, censored)
        for budget in PROTOCOL['budgets']:
            for name in PROTOCOL['scenarios']:
                row = {'width_hours': width, 'budget': budget, 'execution': name}
                for draws in ('stream', 'keyed'):
                    diffs, changed_controls, changed_any = [], 0, 0
                    for s in PROTOCOL['fill_seeds']:
                        r = {b: replay(snaps, InventoryRoundTripPolicy(face), cuts, cost, SCENARIOS[name], registry,
                                       budget=budget, seed=s, settlement_bound=b, fill_draws=draws,
                                       closure_observation=PROTOCOL['closure_observation'])
                             for b in ('earliest', 'latest')}
                        diffs.append(r['earliest'].metrics['net_pnl'] - r['latest'].metrics['net_pnl'])
                        ev = {b: per_event(x) for b, x in r.items()}
                        ch = [e for e in controls if ev['earliest'].get(e) != ev['latest'].get(e)]
                        changed_controls += len(ch)
                        changed_any += bool(ch)
                    n = len(PROTOCOL['fill_seeds'])
                    row[draws] = {'mean_diff': round(mean(diffs), 4), 'sd_diff': round(pstdev(diffs), 4),
                                  'se_mean_diff': round(se(diffs), 4),
                                  'control_event_changes_per_seed': round(changed_controls / n, 4),
                                  'share_seeds_with_control_change': round(changed_any / n, 4),
                                  'diffs': [round(d, 4) for d in diffs]}
                k, st = row['keyed'], row['stream']
                row['sd_ratio_keyed_over_stream'] = (round(k['sd_diff'] / st['sd_diff'], 4) if st['sd_diff']
                                                     else None)
                row['path_dependence_in_mean'] = round(st['mean_diff'] - k['mean_diff'], 4)
                cells.append(row)
    return {'experiment': 'EXP-0003', 'evidence_class': 'synthetic', 'dataset_sha256': snapshot_hash(snaps),
            'protocol': PROTOCOL, 'censored_events': sorted(censored), 'control_events': controls,
            'cost': cost.label, 'cells': cells,
            'disclaimer': 'Synthetic simulation under labeled assumptions; not market evidence.'}


def figures(res):
    cells = res['cells']
    get = lambda w, b, e: next(c for c in cells if (c['width_hours'], c['budget'], c['execution']) == (w, b, e))
    cats = [f'{int(w)}h {e[:4]}' for w in PROTOCOL['widths_hours'] for e in PROTOCOL['scenarios']]
    sd = lambda draws, b: [get(w, b, e)[draws]['sd_diff'] for w in PROTOCOL['widths_hours']
                           for e in PROTOCOL['scenarios']]
    ctrl = lambda draws, b: [get(w, b, e)[draws]['control_event_changes_per_seed'] for w in PROTOCOL['widths_hours']
                             for e in PROTOCOL['scenarios']]
    widths = PROTOCOL['widths_hours']

    def mean_line(draws, label, style):
        m = [get(w, 1000.0, 'central')[draws]['mean_diff'] for w in widths]
        h = [2 * get(w, 1000.0, 'central')[draws]['se_mean_diff'] for w in widths]
        return charts.Series(label, widths, m, band=([a - b for a, b in zip(m, h)], [a + b for a, b in zip(m, h)]),
                             style=style)

    fig = charts.Figure(
        'exp-0003-crn', 'Common random numbers and settlement sensitivity',
        'EXP-0003 · earliest minus latest settlement · 36 synthetic events, half censored · 30 fill seeds',
        [charts.Panel('A / Control events changed', 'Exact-cutoff events whose outcome moved, per seed',
                      ylabel='events per seed', kind='bars', categories=cats, value_labels=False,
                      series=[charts.Series('shared stream', [], ctrl('stream', 10000.0), style=1),
                              charts.Series('keyed draws', [], ctrl('keyed', 10000.0), style=0)]),
         charts.Panel('B / Spread of the paired difference', 'SD over fill seeds of earliest minus latest, $',
                      ylabel='dollars', kind='bars', categories=cats,
                      series=[charts.Series('shared stream', [], sd('stream', 1000.0), style=1),
                              charts.Series('keyed draws', [], sd('keyed', 1000.0), style=0)]),
         charts.Panel('C / Mean paired difference', 'Central execution · $1,000 budget · band: ±2 SE over seeds',
                      'Censoring interval width (hours)', 'dollars',
                      series=[mean_line('stream', 'shared stream', 1), mean_line('keyed', 'keyed draws', 0)],
                      hlines=[(0, 'no effect')]),
         charts.Panel('D / Control events, binding budget', 'Same as A at $1,000: cash couples events',
                      ylabel='events per seed', kind='bars', categories=cats,
                      series=[charts.Series('shared stream', [], ctrl('stream', 1000.0), style=1),
                              charts.Series('keyed draws', [], ctrl('keyed', 1000.0), style=0)])],
        'synthetic', 'research/studies/exp0003_crn.json (EXP-0003, registered protocol)',
        notes=['A and D: 18 control events keep exact cutoffs; any change there is not a settlement effect on them.',
               'Bars are over 30 fill seeds; categories are interval width and execution scenario.'],
        panel_height=640)
    return charts.write(fig, FIGS)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--figures-only', action='store_true', help='Redraw figures from the recorded JSON')
    a = p.parse_args()
    if a.figures_only:
        res = json.loads(OUT.read_text())
    else:
        res = study()
        OUT.write_text(json.dumps(res, indent=1) + '\n')
    for path in figures(res):
        print('wrote', path, file=sys.stderr)


if __name__ == '__main__':
    main()
