"""EXP-0005: consumer optimal stopping under execution uncertainty (synthetic and analytical only).

    python3 research/studies/exp0005_consumer_stopping.py            # registered run
    python3 research/studies/exp0005_consumer_stopping.py --smoke --output /tmp/x.json --figures /tmp/fig

Writes research/studies/exp0005_consumer_stopping.json and the figures in
research/figures/exp-0005/ (export PNGs with docs/assets/diagrams/export_png.sh).
The protocol (CONFIG, policies, metrics and decision rules) was frozen at
registration; see research/experiments/EXP-0005.md. ``--smoke`` uses disjoint seeds
and few events, for software checks only; its output is not a result.

Nothing here is evidence about a real electronic music ticket market.
"""
import argparse
import json
import sys
from math import sqrt
from pathlib import Path
from random import Random
from statistics import mean, stdev

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from crowdquant import charts  # noqa: E402
from crowdquant.charts import Figure, Panel, Series  # noqa: E402
from crowdquant.evidence import canonical_json, sha256_text  # noqa: E402
from crowdquant.stopping import (ar1_model, regime_mean_path, shock_nodes, simulate_event, simulate_path, solve,  # noqa: E402
                                 table_act, terminal_hazard, window_act, StoppingPolicy)

CONFIG = {
    'experiment': 'EXP-0005',
    'W': 100.0,
    'n_steps': 48, 'step_minutes': 15, 'buffer_steps': 1,
    'faces': [60, 70, 80, 90, 100],
    'regimes': ['declining', 'flat', 'rising'],
    'simulator': {'rho': 0.7, 'sigma': 5.0, 'lo': 5, 'hi': 300, 'shock_nodes': 13, 'shock_width': 3.0,
                  'half_spread': 3.75, 'buyer_fee': 5.0},
    'hazards': {'none': None, 'terminal': {'last_steps': 12, 'per_step': 0.04}},
    'setups': {'primary': {'latency': 1, 'hazard': 'terminal'},
               'q_only': {'latency': 0, 'hazard': 'none'},
               'latency_only': {'latency': 1, 'hazard': 'none'},
               'hazard_only': {'latency': 0, 'hazard': 'terminal'}},
    'q_grid': [0.2, 0.4, 0.6, 0.8, 1.0],
    'L_grid': [0.0, 25.0, 50.0, 100.0, 200.0],
    'L_central': 100.0,
    'tuning_seed': 0, 'eval_seeds': [1, 2, 3], 'events_per_seed_per_regime': 300,
    'heuristic_windows_hours': [0.5, 1.0, 2.0, 3.0, 4.0, 6.0, 8.0, 12.0],
    'heuristic_caps': ['W', 'W+L/2', 'W+L'],
    'boundary_face': 80,
    'replay': {'events': 36, 'dataset_seed': 42, 'latency_minutes': 15.0, 'replay_seeds': list(range(20)),
               'rho': 0.0, 'sigma': 2.13, 'cost': 'field-report $5/$5 (FO-001, unverified)'},
    'thresholds': {'material_gain_dollars': 5.0, 'acquisition_gap_pp': 5.0, 'earlier_minutes': 15.0,
                   'boundary_tolerance_dollars': 1.0},
}
SMOKE = {'tuning_seed': 900, 'eval_seeds': [901], 'events_per_seed_per_regime': 20,
         'replay': {**CONFIG['replay'], 'replay_seeds': [900, 901]}}
POLICIES = ('dp_true', 'dp_q1', 'dp_flat', 'heuristic_q1', 'heuristic_trueq', 'buy_now')
LABELS = {'dp_true': 'DP true q', 'dp_q1': 'DP at q=1', 'dp_flat': 'DP flat', 'heuristic_q1': 'Window q=1',
          'heuristic_trueq': 'Window true q', 'buy_now': 'Buy now'}
Z = 1.959963984540054


def ci(xs):
    m = mean(xs)
    h = Z * stdev(xs) / sqrt(len(xs)) if len(xs) > 1 else 0.0
    return {'mean': round(m, 4), 'lo': round(m - h, 4), 'hi': round(m + h, 4), 'n': len(xs)}


class Study:
    def __init__(self, cfg):
        self.cfg = cfg
        s = cfg['simulator']
        self.nodes = shock_nodes(s['shock_nodes'], s['shock_width'])
        self.models, self.sols, self.paths = {}, {}, {}
        self.K = cfg['n_steps']

    # ---------------------------------------------------------------- models
    def hazard(self, name):
        h = self.cfg['hazards'][name]
        return None if h is None else terminal_hazard(self.K, h['last_steps'], h['per_step'])

    def model(self, regime, face, hazard):
        key = (regime, face, hazard)
        if key not in self.models:
            s = self.cfg['simulator']
            mp = regime_mean_path(face, regime, self.K, s['half_spread'], s['buyer_fee'])
            self.models[key] = ar1_model(mp, s['rho'], s['sigma'], self.hazard(hazard), s['lo'], s['hi'], self.nodes)
        return self.models[key]

    def sol(self, regime, face, hazard, latency, q, L):
        key = (regime, face, hazard, latency, q, L)
        if key not in self.sols:
            self.sols[key] = solve(self.model(regime, face, hazard), self.cfg['W'], L, q, latency,
                                   self.cfg['buffer_steps'])
        return self.sols[key]

    def events(self, seed, regime, hazard):
        """Seeded events; ask paths do not depend on the hazard setting (common random numbers)."""
        key = (seed, regime, hazard)
        if key not in self.paths:
            out = []
            for e in range(self.cfg['events_per_seed_per_regime']):
                tag = f'exp0005|{seed}|{regime}|{e}'
                face = self.cfg['faces'][Random(tag + '|face').randrange(len(self.cfg['faces']))]
                path = simulate_path(self.model(regime, face, hazard), tag + '|path', tag + '|fill')
                out.append((f'{seed}-{regime}-{e:04d}', face, path))
            self.paths[key] = out
        return self.paths[key]

    def run(self, events, act_for_face, q, L, latency):
        prices = next(iter(self.models.values())).prices
        return [simulate_event(p, prices, act_for_face(face), q, self.cfg['W'], L, latency, self.cfg['buffer_steps'])
                for _, face, p in events]

    def cap(self, name, L):
        W = self.cfg['W']
        return {'W': W, 'W+L/2': W + L / 2, 'W+L': W + L}[name]

    def tune_window(self, regime, hazard, latency, q, L):
        """Best (window, cap) by mean utility on the tuning seed, at fill probability q."""
        evs = self.events(self.cfg['tuning_seed'], regime, hazard)
        best = None
        for wnd in self.cfg['heuristic_windows_hours']:
            for cap in self.cfg['heuristic_caps']:
                act = window_act(wnd, self.cap(cap, L), self.K, self.cfg['step_minutes'],
                                 self.cfg['step_minutes'] * self.cfg['buffer_steps'])
                u = mean(r['utility'] for r in self.run(evs, lambda f: act, q, L, latency))
                if best is None or u > best[0] + 1e-12:
                    best = (u, wnd, cap)
        return {'window_hours': best[1], 'cap': best[2], 'tuning_mean_utility': round(best[0], 4)}

    def window(self, spec, L):
        return window_act(spec['window_hours'], self.cap(spec['cap'], L), self.K, self.cfg['step_minutes'],
                          self.cfg['step_minutes'] * self.cfg['buffer_steps'])

    # ---------------------------------------------------------------- analytical
    def analytical(self):
        out, checks = {}, {}
        tol = self.cfg['thresholds']['boundary_tolerance_dollars']
        neg = -1.0       # empty buy set, below the grid
        for sname, st in self.cfg['setups'].items():
            lat, hz = st['latency'], st['hazard']
            qv = {'comparisons': 0, 'violations': 0}
            lv = {'comparisons': 0, 'violations': 0}
            nonint = {'tables': 0, 'non_interval_steps': 0}
            for regime in self.cfg['regimes']:
                for face in self.cfg['faces']:
                    for L in self.cfg['L_grid']:
                        bs = []
                        for q in self.cfg['q_grid']:
                            s = self.sol(regime, face, hz, lat, q, L)
                            nonint['tables'] += 1
                            nonint['non_interval_steps'] += sum(not s.is_lower_interval(k)
                                                                for k in range(s.decision_last + 1))
                            bs.append([s.boundary(k) if s.boundary(k) is not None else neg
                                       for k in range(s.decision_last + 1)])
                        for lo_q, hi_q in zip(bs, bs[1:]):      # q increasing: boundary should not rise
                            for a, b in zip(lo_q, hi_q):
                                qv['comparisons'] += 1
                                qv['violations'] += b > a + tol
                    for q in self.cfg['q_grid']:
                        bl = [[(self.sol(regime, face, hz, lat, q, L).boundary(k) or neg)
                               for k in range(self.K - self.cfg['buffer_steps'])] for L in self.cfg['L_grid']]
                        for lo_l, hi_l in zip(bl, bl[1:]):      # L increasing: boundary should not fall
                            for a, b in zip(lo_l, hi_l):
                                lv['comparisons'] += 1
                                lv['violations'] += b < a - tol
            checks[sname] = {'boundary_increases_with_q': qv, 'boundary_decreases_with_L': lv,
                             'non_lower_interval': nonint}
            face = self.cfg['boundary_face']
            out[sname] = {
                regime: {str(L): {str(q): [self.sol(regime, face, hz, lat, q, L).boundary(k)
                                           for k in range(self.K - self.cfg['buffer_steps'])]
                                  for q in self.cfg['q_grid']} for L in self.cfg['L_grid']}
                for regime in self.cfg['regimes']}
        return {'boundary_face': self.cfg['boundary_face'],
                'hours_into_window': [k * self.cfg['step_minutes'] / 60
                                      for k in range(self.K - self.cfg['buffer_steps'])],
                'boundaries': out, 'monotonicity_checks': checks}

    # ---------------------------------------------------------------- simulation
    def cell(self, sname, regime, q, L, tuned_q1, tuned_true):
        st = self.cfg['setups'][sname]
        lat, hz = st['latency'], st['hazard']
        evs = [e for seed in self.cfg['eval_seeds'] for e in self.events(seed, regime, hz)]
        acts = {
            'dp_true': lambda f: table_act(self.sol(regime, f, hz, lat, q, L)),
            'dp_q1': lambda f: table_act(self.sol(regime, f, hz, lat, 1.0, L)),
            'dp_flat': lambda f: table_act(self.sol('flat', f, hz, lat, q, L)),
            'heuristic_q1': lambda f: self.window(tuned_q1, L),
            'heuristic_trueq': lambda f: self.window(tuned_true, L),
            'buy_now': lambda f: window_act(12.0, self.cfg['W'], self.K, self.cfg['step_minutes'],
                                            self.cfg['step_minutes'] * self.cfg['buffer_steps']),
        }
        runs = {p: self.run(evs, acts[p], q, L, lat) for p in POLICIES}
        out = {}
        seeds_of = [e[0].split('-')[0] for e in evs]
        for p, rs in runs.items():
            got = [r for r in rs if r['acquired']]
            u = [r['utility'] for r in rs]
            out[p] = {'utility': ci(u),
                      'acquisition_rate': round(len(got) / len(rs), 4),
                      'mean_all_in_cost': round(mean(r['cost'] for r in got), 4) if got else None,
                      'mean_minutes_to_cutoff_at_fill': round(mean((self.K - r['step']) * self.cfg['step_minutes']
                                                                   for r in got), 2) if got else None,
                      'mean_minutes_to_cutoff_at_first_attempt': round(mean(
                          (self.K - r['first_attempt_step']) * self.cfg['step_minutes'] for r in rs
                          if r['first_attempt_step'] is not None), 2) if any(r['attempts'] for r in rs) else None,
                      'mean_attempts': round(mean(r['attempts'] for r in rs), 3),
                      'seed_means': {s: round(mean(x['utility'] for x, sd in zip(rs, seeds_of) if sd == s), 4)
                                     for s in sorted(set(seeds_of))}}
            if p != 'dp_true':
                out[p]['minus_dp_true'] = ci([a['utility'] - b['utility'] for a, b in zip(rs, runs['dp_true'])])
        out['gain_dp_true_vs_heuristic_q1'] = ci([a['utility'] - b['utility']
                                                  for a, b in zip(runs['dp_true'], runs['heuristic_q1'])])
        out['gain_dp_q1_vs_heuristic_q1'] = ci([a['utility'] - b['utility']
                                                for a, b in zip(runs['dp_q1'], runs['heuristic_q1'])])
        out['gain_dp_true_vs_heuristic_trueq'] = ci([a['utility'] - b['utility']
                                                     for a, b in zip(runs['dp_true'], runs['heuristic_trueq'])])
        acq = ci([float(a['acquired']) - float(b['acquired']) for a, b in zip(runs['dp_true'], runs['heuristic_q1'])])
        out['acquisition_gap_dp_true_minus_heuristic_q1_pp'] = {k: (round(v * 100, 3) if k != 'n' else v)
                                                                for k, v in acq.items()}
        out['tuned_q1'], out['tuned_true_q'] = tuned_q1, tuned_true
        return out

    def simulation(self, log):
        cells = {}
        for sname, st in self.cfg['setups'].items():
            lat, hz = st['latency'], st['hazard']
            for regime in self.cfg['regimes']:
                for L in self.cfg['L_grid']:
                    t1 = self.tune_window(regime, hz, lat, 1.0, L)
                    for q in self.cfg['q_grid']:
                        tq = t1 if q == 1.0 else self.tune_window(regime, hz, lat, q, L)
                        cells[f'{sname}|{regime}|{q}|{L}'] = self.cell(sname, regime, q, L, t1, tq)
                log(f'{sname} {regime} done')
        return cells

    def misspecification(self):
        """Primary setup, central L: utility of DP solved at assumed q_hat minus DP at the true q."""
        st = self.cfg['setups']['primary']
        lat, hz, L = st['latency'], st['hazard'], self.cfg['L_central']
        out = {}
        for regime in self.cfg['regimes']:
            evs = [e for seed in self.cfg['eval_seeds'] for e in self.events(seed, regime, hz)]
            for q in self.cfg['q_grid']:
                base = self.run(evs, lambda f: table_act(self.sol(regime, f, hz, lat, q, L)), q, L, lat)
                for qh in self.cfg['q_grid']:
                    rs = self.run(evs, lambda f: table_act(self.sol(regime, f, hz, lat, qh, L)), q, L, lat)
                    out[f'{regime}|{q}|{qh}'] = ci([a['utility'] - b['utility'] for a, b in zip(rs, base)])
        return out

    # ---------------------------------------------------------------- replay
    def replay_study(self, log):
        from crowdquant.adapters import SyntheticAdapter
        from crowdquant.lab import COST_SCENARIOS, snapshot_hash
        from crowdquant.replay import ConsumerWaitPolicy, ExecutionScenario, replay
        from crowdquant.synthetic import synthetic_world
        rc = self.cfg['replay']
        adapter = SyntheticAdapter(rc['events'], rc['dataset_seed'])
        snaps = adapter.collect()
        registry, cutoffs = synthetic_world(adapter.quotes)
        cost = next(c for c in COST_SCENARIOS if c.label == rc['cost'])
        W, L = self.cfg['W'], self.cfg['L_central']
        s = self.cfg['simulator']
        events = sorted({x.event_id for x in snaps})
        face = {ev: registry.tiers[(ev, 'GA')].face_value for ev in events}
        regime = {ev: self.cfg['regimes'][int(ev.split('-')[1]) % 3] for ev in events}   # generator: i mod 3
        rmodels = {}

        def rmodel(reg, f):
            if (reg, f) not in rmodels:
                mp = regime_mean_path(f, reg, self.K, s['half_spread'], s['buyer_fee'])
                rmodels[(reg, f)] = ar1_model(mp, rc['rho'], rc['sigma'], None, s['lo'], s['hi'], self.nodes)
            return rmodels[(reg, f)]

        def tables(q, assume_flat=False):
            return {ev: solve(rmodel('flat' if assume_flat else regime[ev], face[ev]), W, L, q, 1,
                              self.cfg['buffer_steps']) for ev in events}

        def per_event(policy_factory, q):
            sc = ExecutionScenario(f'q={q}, 15 min', q, rc['latency_minutes'])
            util = {ev: [] for ev in events}
            acq = {ev: [] for ev in events}
            costs = []
            for seed in rc['replay_seeds']:
                r = replay(snaps, policy_factory(), cutoffs, cost, sc, registry, budget=10_000.0, seed=seed,
                           consumer_missed_event_loss=L, wtp=W)
                lots = {lot['event_id']: lot for lot in r.lots}
                for ev in events:
                    util[ev].append(W - lots[ev]['cost'] if ev in lots else -L)
                    acq[ev].append(ev in lots)
                costs += [lot['cost'] for lot in r.lots]
            return ({ev: mean(v) for ev, v in util.items()},
                    mean(mean(v) for v in acq.values()), mean(costs) if costs else None)

        grid = [(wnd, cap) for wnd in self.cfg['heuristic_windows_hours'] for cap in self.cfg['heuristic_caps']]
        best = None
        for wnd, cap in grid:          # tuned at q = 1 on the same dataset: favours the heuristic
            u, _, _ = per_event(lambda: ConsumerWaitPolicy(self.cap(cap, L), wnd), 1.0)
            m = mean(u.values())
            if best is None or m > best[0] + 1e-12:
                best = (m, wnd, cap)
        log('replay heuristic tuned')
        tuned = {'window_hours': best[1], 'cap': best[2], 'tuning_mean_utility': round(best[0], 4)}
        out = {'dataset_sha256': snapshot_hash(snaps), 'snapshots': len(snaps), 'events': len(events),
               'cost': cost.label, 'W': W, 'L': L, 'tuned_heuristic_at_q1': tuned, 'cells': {}}
        t1 = tables(1.0)
        for q in self.cfg['q_grid']:
            tq, tf = tables(q), tables(q, True)
            pols = {'dp_true': lambda: StoppingPolicy(tq), 'dp_q1': lambda: StoppingPolicy(t1),
                    'dp_flat': lambda: StoppingPolicy(tf),
                    'heuristic_q1': lambda: ConsumerWaitPolicy(self.cap(tuned['cap'], L), tuned['window_hours']),
                    'buy_now': lambda: ConsumerWaitPolicy(W, 12.0)}
            res = {p: per_event(f, q) for p, f in pols.items()}
            cell = {p: {'utility': ci(list(u.values())), 'acquisition_rate': round(a, 4),
                        'mean_all_in_cost': None if c is None else round(c, 4)} for p, (u, a, c) in res.items()}
            for p in pols:
                if p != 'dp_true':
                    cell[p]['minus_dp_true'] = ci([res[p][0][ev] - res['dp_true'][0][ev] for ev in events])
            cell['gain_dp_true_vs_heuristic_q1'] = ci([res['dp_true'][0][ev] - res['heuristic_q1'][0][ev]
                                                       for ev in events])
            out['cells'][str(q)] = cell
            log(f'replay q={q} done')
        return out


# -------------------------------------------------------------------- decisions
def evaluate(cfg, analytical, cells, misspec):
    th = cfg['thresholds']
    others = [p for p in POLICIES if p != 'dp_true']
    beat = [(k, p) for k, c in cells.items() for p in others if c[p]['minus_dp_true']['lo'] > 0]
    n_cmp = len(cells) * len(others)
    m1 = {'cells_times_policies': n_cmp, 'significantly_beats_dp_true': len(beat), 'examples': beat[:10],
          'passed': len(beat) <= 0.05 * n_cmp}
    pq = analytical['monotonicity_checks']['primary']['boundary_increases_with_q']
    share = pq['violations'] / pq['comparisons']
    h1 = {'violation_share_primary': round(share, 5),
          'verdict': 'supported' if share <= 0.01 else 'falsified' if share > 0.05 else 'inconclusive',
          'by_setup': {s: v['boundary_increases_with_q'] for s, v in analytical['monotonicity_checks'].items()}}
    L = cfg['L_central']
    rows, earlier = {}, 0
    for regime in cfg['regimes']:
        dp = lambda q: cells[f'primary|{regime}|{q}|{L}']['dp_true']
        a, b = (dp(q)['mean_minutes_to_cutoff_at_first_attempt'] for q in (0.4, 1.0))
        diff = None if a is None or b is None else round(a - b, 2)
        rows[regime] = {'first_attempt_q_0.4': a, 'first_attempt_q_1.0': b, 'earlier_by_minutes': diff,
                        'secondary_fill_time_q_0.4': dp(0.4)['mean_minutes_to_cutoff_at_fill'],
                        'secondary_fill_time_q_1.0': dp(1.0)['mean_minutes_to_cutoff_at_fill']}
        earlier += diff is not None and diff >= th['earlier_minutes']
    h2 = {'by_regime': rows, 'regimes_earlier': earlier, 'verdict': 'supported' if earlier >= 2 else 'falsified'}
    hits, detail = 0, {}
    for regime in cfg['regimes']:
        for q in (0.2, 0.4, 0.6):
            for Lx in (50.0, 100.0, 200.0):
                g = cells[f'primary|{regime}|{q}|{Lx}']['acquisition_gap_dp_true_minus_heuristic_q1_pp']
                ok = g['mean'] >= th['acquisition_gap_pp'] and g['lo'] > 0
                hits += ok
                detail[f'{regime}|{q}|{Lx}'] = {**g, 'meets': ok}
    h3 = {'cells': 27, 'cells_meeting': hits,
          'verdict': 'supported' if hits >= 14 else 'falsified' if hits < 7 else 'inconclusive', 'detail': detail}
    prim = {}
    for setup in cfg['setups']:
        ks = [k for k in cells if k.startswith(setup + '|')]
        g = [cells[k]['gain_dp_true_vs_heuristic_q1'] for k in ks]
        gq = [cells[k]['gain_dp_q1_vs_heuristic_q1'] for k in ks]
        prim[setup] = {'cells': len(ks),
                       'material': sum(x['mean'] >= th['material_gain_dollars'] and x['lo'] > 0 for x in g),
                       'ci_includes_zero': sum(x['lo'] <= 0 <= x['hi'] for x in g),
                       'misspecified_dp_q1_material': sum(x['mean'] >= th['material_gain_dollars'] and x['lo'] > 0
                                                          for x in gq),
                       'misspecified_dp_q1_gain_erased': sum(x['hi'] < th['material_gain_dollars'] for x in gq),
                       'misspecified_dp_q1_worse_than_heuristic': sum(x['hi'] < 0 for x in gq)}
    worst = min(misspec.items(), key=lambda kv: kv[1]['mean'])
    return {'M1_dp_optimality_check': m1, 'H023_1_boundary_vs_q': h1, 'H023_2_earlier_buying': h2,
            'H023_3_heuristic_under_acquires': h3, 'primary_gain_summary': prim,
            'misspecification_worst_cell': {'cell': worst[0], **worst[1]}}


# -------------------------------------------------------------------- figures
def figures(cfg, res, outdir):
    src = 'research/studies/exp0005_consumer_stopping.json'
    an, cells = res['analytical'], res['simulation']
    x = an['hours_into_window']
    L = cfg['L_central']
    key = str(L)
    hz = cfg['hazards']['terminal']
    hz_start = (cfg['n_steps'] - hz['last_steps']) * cfg['step_minutes'] / 60
    panels = []
    for regime in cfg['regimes']:
        b = an['boundaries']['primary'][regime][key]
        panels.append(Panel(f'{regime.capitalize()} regime', f'Primary setup, L = ${L:.0f}, face ${an["boundary_face"]}',
                            'Hours into the 12-hour window (cutoff at 12)', 'Reservation price b(t), $',
                            series=[Series(f'q = {q}', x, b[str(q)], markers=False) for q in cfg['q_grid']],
                            vlines=[(hz_start, 'hazard')], hlines=[(cfg['W'], 'W')]))
    flat = an['boundaries']
    panels.append(Panel('Frictions one at a time', f'Flat regime, q = 0.6, L = ${L:.0f}',
                        'Hours into the 12-hour window (cutoff at 12)', 'Reservation price b(t), $',
                        series=[Series(name.replace('_', ' '), x, flat[name]['flat'][key]['0.6'], markers=False)
                                for name in cfg['setups']], hlines=[(cfg['W'], 'W')]))
    charts.write(Figure('boundary', 'EXP-0005 · Reservation boundary b(t) by fill probability',
                        'Buy if all-in ask <= b(t). Primary setup: 15-minute latency and terminal liquidity hazard.',
                        panels, 'analytical', src,
                        notes=['Dynamic-programming solution of the stated model; not a forecast of any market.',
                               'Lower fill probability raises the boundary: waiting is worth less when fills are uncertain.']),
                 outdir)

    def heat(get, title, sub, zlabel, name, evidence='synthetic', notes=()):
        ps, allv = [], []
        rows = [str(q) for q in cfg['q_grid']]
        cols = [f'{l:.0f}' for l in cfg['L_grid']]
        zs = {}
        for regime in cfg['regimes'] + ['mean']:
            z = []
            for q in cfg['q_grid']:
                row = []
                for l in cfg['L_grid']:
                    if regime == 'mean':
                        row.append(mean(get(r, q, l) for r in cfg['regimes']))
                    else:
                        row.append(get(regime, q, l))
                z.append(row)
            zs[regime] = z
            allv += [v for r in z for v in r]
        lim = (min(allv), max(allv))
        for regime, z in zs.items():
            ps.append(Panel(regime.capitalize() if regime != 'mean' else 'Mean of regimes',
                            sub, 'Missed-event loss L, $', 'Fill probability q', kind='heatmap',
                            z=[[round(v, 2) for v in r] for r in z], rows=rows, cols=cols, zlabel=zlabel, ylim=lim))
        charts.write(Figure(name, title, 'Stronger shading: larger value. Same scale in all panels.', ps, evidence,
                            src, notes=list(notes)), outdir)

    heat(lambda r, q, l: cells[f'primary|{r}|{q}|{l}']['gain_dp_true_vs_heuristic_q1']['mean'],
         'EXP-0005 · Expected-utility gain of DP over the tuned window rule',
         'DP (true q) minus window rule tuned at q = 1, $ per event', '$', 'gain_heatmap',
         notes=['Paired over the same simulated events and fill draws; 95% intervals are in the results file.'])

    pols = (('dp_true', 0), ('heuristic_q1', 1), ('dp_q1', 3), ('buy_now', 2))     # four distinct gray tokens
    ps = []
    for q in (0.4, 1.0):
        for metric, lab, scale in (('acquisition_rate', 'Acquisition rate, %', 100), ('mean_all_in_cost',
                                                                                     'Mean all-in cost, $', 1)):
            ps.append(Panel(f'{lab}, q = {q}', f'Primary setup, L = ${L:.0f}', '', lab, kind='bars',
                            categories=[r.capitalize() for r in cfg['regimes']], value_labels=True,
                            series=[Series(LABELS[p], [], [(cells[f'primary|{r}|{q}|{L}'][p][metric] or 0) * scale
                                                         for r in cfg['regimes']], style=si) for p, si in pols]))
    charts.write(Figure('policies', 'EXP-0005 · Acquisition and cost by policy and regime',
                        'Primary setup (15-minute latency, terminal liquidity hazard), W = $100, L = $100',
                        ps, 'synthetic', src, notes=['Mean all-in cost is over acquired tickets only. DP assuming the flat regime: see the tables.']), outdir)

    ms = res['misspecification']
    ps = []
    for regime in cfg['regimes']:
        ps.append(Panel(regime.capitalize(), f'Primary setup, L = ${L:.0f}', 'Assumed q', 'True q', kind='heatmap',
                        z=[[-ms[f'{regime}|{q}|{qh}']['mean'] for qh in cfg['q_grid']] for q in cfg['q_grid']],
                        rows=[str(q) for q in cfg['q_grid']], cols=[str(q) for q in cfg['q_grid']],
                        zlabel='$', ylim=(min(-v['mean'] for v in ms.values()), max(-v['mean'] for v in ms.values()))))
    rp = res['replay']['cells']
    qs = cfg['q_grid']
    ps.append(Panel('Replay check on the EXP-0002 dataset', 'DP (true q) minus tuned window rule, 95% CI over 36 events',
                    'Fill probability q', 'Gain, $ per event',
                    series=[Series('gain', qs, [rp[str(q)]['gain_dp_true_vs_heuristic_q1']['mean'] for q in qs],
                                   band=([rp[str(q)]['gain_dp_true_vs_heuristic_q1']['lo'] for q in qs],
                                         [rp[str(q)]['gain_dp_true_vs_heuristic_q1']['hi'] for q in qs]))],
                    hlines=[(0, 'no gain')]))
    charts.write(Figure('misspecification', 'EXP-0005 · Cost of a misspecified fill probability',
                        'Regret of DP solved at an assumed q versus DP at the true q (stronger shading: larger loss); replay check',
                        ps, 'synthetic', src,
                        notes=['Regret = utility of DP at the true q minus DP at the assumed q, $ per event; small negative values are noise.',
                               'Band: 95% confidence interval over events (replay seeds averaged per event).']), outdir)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--smoke', action='store_true', help='disjoint seeds, few events: software check only')
    ap.add_argument('--output', type=Path, default=ROOT / 'research/studies/exp0005_consumer_stopping.json')
    ap.add_argument('--figures', type=Path, default=ROOT / 'research/figures/exp-0005')
    ap.add_argument('--skip-replay', action='store_true')
    args = ap.parse_args()
    cfg = {**CONFIG, **SMOKE} if args.smoke else CONFIG
    log = lambda m: print(m, file=sys.stderr, flush=True)
    st = Study(cfg)
    analytical = st.analytical()
    log('analytical done')
    cells = st.simulation(log)
    misspec = st.misspecification()
    log('misspecification done')
    rep = None if args.skip_replay else st.replay_study(log)
    res = {'experiment': 'EXP-0005', 'evidence_class': 'synthetic', 'smoke': args.smoke,
           'config': cfg, 'config_sha256': sha256_text(canonical_json(cfg)),
           'analytical': analytical, 'simulation': cells, 'misspecification': misspec, 'replay': rep,
           'evaluation': evaluate(cfg, analytical, cells, misspec),
           'disclaimer': 'Analytical model and synthetic simulation under stated assumptions; not market evidence.'}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(res, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    if rep is not None:
        figures(cfg, res, args.figures)
    log(f'wrote {args.output}')


if __name__ == '__main__':
    main()
