"""EXP-0004 study: finite-horizon fair value and predictive price distributions.

    python3 research/studies/exp0004_fair_value.py
    bash docs/assets/diagrams/export_png.sh research/figures/exp-0004

Writes research/studies/exp0004_fair_value.json and the figures in
research/figures/exp-0004/. The protocol (seeds, horizons, metrics and thresholds) was
frozen in the registry before this script was written; see
research/experiments/EXP-0004.md. Analytical model on synthetic data; not market
evidence about any real electronic music ticket market.
"""
import json
import sys
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from crowdquant import charts                                                  # noqa: E402
from crowdquant.adapters import SyntheticAdapter                               # noqa: E402
from crowdquant.fairvalue import (INTERVALS, N_STEPS, REGIMES, ProcessParams, covered, fit,   # noqa: E402
                                  forecast_baseline, forecast_model, information_set, mean_pinball,
                                  panel_from_snapshots, pit_histogram, realized_sale, simulate_panel,
                                  simulate_policy_value, solve_plugin, solve_value, tau_of, to_snapshots,
                                  total_variation_from_uniform)
from crowdquant.lab import snapshot_hash                                       # noqa: E402
from crowdquant.stats import cluster_bootstrap_t                               # noqa: E402

PANEL_SEED, MC_SEED, BOOT_SEED = 4004, 4005, 4006
N_EVENTS, WARMUP = 60, 20
SECONDARY_EVENTS, SECONDARY_SEED, SECONDARY_WARMUP = 36, 42, 12
HORIZONS = (2, 8, 24)
FEE, RECOVERY, FEE_SENSITIVITY = 5.0, 0.0, 2.0
BENCHMARKS = (('sell at 12 h', 0), ('sell at 1 h', 44), ('sell at 15 min', 47))
REGISTERED_HASH = 'eed6141ad0c319a0275f635e7fd44cfbf649e048cfce30807b8c13b5c3f81cd0'
SECONDARY_HASH = '17ce1870bffd9d5c89c1e1006d6f26b2dc6e757a407fec854b62597041894dac'
OUT = ROOT / 'research/studies/exp0004_fair_value.json'
FIGS = ROOT / 'research/figures/exp-0004'
SOURCE = 'research/studies/exp0004_fair_value.json (EXP-0004)'


def r4(v):
    return None if v is None else round(v, 4)


def boot(diff_sets, events):
    out = cluster_bootstrap_t(diff_sets, {e: 1.0 for e in events}, {e: e for e in events}, n_boot=2000,
                              seed=BOOT_SEED)
    return [{'estimate': r4(x['estimate']), 'se': r4(x['se']), 'ci95': [r4(x['ci'][0]), r4(x['ci'][1])]}
            for x in out['results']]


def verdict(ci, positive_is_good=True):
    lo, hi = ci
    if lo > 0:
        return 'better' if positive_is_good else 'worse'
    if hi < 0:
        return 'worse' if positive_is_good else 'better'
    return 'inconclusive'


# ------------------------------------------------------------------ forecasts
def forecast_records(panel, eval_ids, regime_of):
    recs = []
    for e in panel:
        if e.event_id not in eval_ids:
            continue
        mids = e.mids
        fitted, n_done = None, None
        for k in range(N_STEPS):
            info = information_set(panel, e.event_id, k)
            if len(info.completed) != n_done:           # refit whenever the information set grows
                fitted, n_done = fit(info, horizons=HORIZONS), len(info.completed)
            for h in HORIZONS:
                if k + h > N_STEPS - 1:
                    continue
                y = mids[k + h]
                row = {'event': e.event_id, 'regime': regime_of[e.event_id], 'h': h, 'k': k}
                for name, f in (('M1', forecast_model(info, fitted, h)), ('B0', forecast_baseline(info, fitted, h))):
                    row[name] = {'pit': f.cdf(y), 'pinball': mean_pinball(f, y),
                                 **{f'cov{n}': covered(f, y, n) for n in INTERVALS}}
                recs.append(row)
    return recs


def summarize_forecasts(recs, regimes):
    out = {}
    for h in HORIZONS:
        rows = [r for r in recs if r['h'] == h]
        events = sorted({r['event'] for r in rows})
        cell = {'origins': len(rows), 'events': len(events)}
        for m in ('M1', 'B0'):
            hist = pit_histogram([r[m]['pit'] for r in rows])
            cell[m] = {f'coverage{n}': r4(100 * mean(r[m][f'cov{n}'] for r in rows)) for n in INTERVALS}
            cell[m]['pit_histogram'] = [r4(v) for v in hist]
            cell[m]['pit_tv'] = r4(total_variation_from_uniform(hist))
            cell[m]['mean_pinball'] = r4(mean(r[m]['pinball'] for r in rows))
            # event-level coverage spread: share of events whose own 80% coverage is within 70-90%
            per_event = [mean(r[m]['cov80'] for r in rows if r['event'] == e) for e in events]
            cell[m]['event_coverage80_min_max'] = [r4(100 * min(per_event)), r4(100 * max(per_event))]
        diffs = {e: mean(r['B0']['pinball'] - r['M1']['pinball'] for r in rows if r['event'] == e) for e in events}
        cell['pinball_B0_minus_M1'] = boot([diffs], events)[0]
        cell['C4_verdict_M1'] = verdict(cell['pinball_B0_minus_M1']['ci95'])
        m1 = cell['M1']
        cell['C1_pass'] = abs(m1['coverage80'] - 80) <= 5
        cell['C2_pass'] = abs(m1['coverage50'] - 50) <= 5 and abs(m1['coverage95'] - 95) <= 3
        cell['C3_pass'] = m1['pit_tv'] <= 0.05
        cell['by_regime'] = {}
        for g in regimes:
            sub = [r for r in rows if r['regime'] == g]
            if not sub:
                continue
            c = {m: {f'coverage{n}': r4(100 * mean(r[m][f'cov{n}'] for r in sub)) for n in INTERVALS}
                 for m in ('M1', 'B0')}
            for m in ('M1', 'B0'):
                c[m]['mean_pit'] = r4(mean(r[m]['pit'] for r in sub))
                c[m]['mean_pinball'] = r4(mean(r[m]['pinball'] for r in sub))
            c['C5_flag_M1'] = not 70 <= c['M1']['coverage80'] <= 90
            cell['by_regime'][g] = c
        out[str(h)] = cell
    return out


# ------------------------------------------------------------------ liquidation
def policy_study(panel, eval_ids, regime_of, fee, oracle=True, params=ProcessParams()):
    per_event, trace = {}, {}
    for e in panel:
        if e.event_id not in eval_ids:
            continue
        info = information_set(panel, e.event_id, 0)
        plug = solve_plugin(e.face, fit(info), fee=fee, recovery=RECOVERY)
        mids, bids = e.mids, e.bids
        res = {}
        if oracle:
            orc = solve_value(e.face, params, regime_of[e.event_id], fee=fee, recovery=RECOVERY)
            res['oracle'] = realized_sale(bids, fee, RECOVERY, lambda k: orc.sell_now(k, mids[k], bids[k]))
        res['plug-in'] = realized_sale(bids, fee, RECOVERY, lambda k: plug.sell_now(k, mids[k], bids[k]))
        for name, kb in BENCHMARKS:
            res[name] = realized_sale(bids, fee, RECOVERY, lambda k, kb=kb: k == kb)
        per_event[e.event_id] = res
        trace[e.event_id] = {
            'regime': regime_of[e.event_id],
            'net_bid': [b - fee for b in bids],
            'plugin_value': [plug.value(k, mids[k]) for k in range(N_STEPS)],
            'plugin_sell': [plug.sell_now(k, mids[k], bids[k]) for k in range(N_STEPS)],
        }
        if oracle:
            trace[e.event_id]['oracle_value'] = [orc.value(k, mids[k]) for k in range(N_STEPS)]
            trace[e.event_id]['oracle_sell'] = [orc.sell_now(k, mids[k], bids[k]) for k in range(N_STEPS)]
    events = sorted(per_event)
    names = list(next(iter(per_event.values())))
    summary = {'events': len(events), 'fee': fee, 'recovery': RECOVERY,
               'mean_proceeds': {n: r4(mean(per_event[e][n][0] for e in events)) for n in names},
               'mean_sale_tau_hours': {}, 'never_sold': {}}
    for n in names:
        ks = [per_event[e][n][1] for e in events if per_event[e][n][1] is not None]
        summary['mean_sale_tau_hours'][n] = r4(mean(tau_of(k) for k in ks)) if ks else None
        summary['never_sold'][n] = sum(per_event[e][n][1] is None for e in events)
    groups = sorted({regime_of[e] for e in events})
    summary['by_regime'] = {g: {n: r4(mean(per_event[e][n][0] for e in events if regime_of[e] == g)) for n in names}
                            for g in groups}
    diffs = [{e: per_event[e]['plug-in'][0] - per_event[e][b][0] for e in events} for b, _ in BENCHMARKS]
    joint = boot(diffs, events)
    summary['F2_plugin_minus_benchmark'] = {b: j for (b, _), j in zip(BENCHMARKS, joint)}
    los = [j['ci95'][0] for j in joint]
    his = [j['ci95'][1] for j in joint]
    summary['F2_verdict'] = 'supported' if all(v > 0 for v in los) else (
        'falsified' if any(v < 0 for v in his) else 'inconclusive')
    if oracle:
        summary['F3_oracle_minus_plugin'] = boot([{e: per_event[e]['oracle'][0] - per_event[e]['plug-in'][0]
                                                   for e in events}], events)[0]
        agree = {}
        for g in groups:
            pairs = [(trace[e]['oracle_sell'][k], trace[e]['plugin_sell'][k]) for e in events if regime_of[e] == g
                     for k in range(44, N_STEPS)]
            agree[g] = {'agreement': r4(mean(a == b for a, b in pairs)),
                        'oracle_sell_share': r4(mean(a for a, _ in pairs)),
                        'plugin_sell_share': r4(mean(b for _, b in pairs))}
        summary['F4_last_hour_agreement'] = agree
        # share of states where the oracle continuation value is below the net bid, by tau and regime
        summary['oracle_sell_region_by_tau'] = {
            g: [r4(mean(trace[e]['oracle_sell'][k] for e in events if regime_of[e] == g)) for k in range(N_STEPS)]
            for g in groups}
    return summary, per_event, trace


def method_check(params):
    out = {}
    for g in REGIMES:
        grid = solve_value(80.0, params, g, fee=FEE, recovery=RECOVERY)
        v0 = grid.value(0, 80.0)
        m, se = simulate_policy_value(grid, 80.0, params, g, n_paths=4000, seed=MC_SEED)
        out[g] = {'value_dp': r4(v0), 'mc_mean': r4(m), 'mc_se': r4(se), 'net_bid_now': r4(grid.sell_value(0, 80.0)),
                  'pass': abs(m - v0) <= max(3 * se, 0.01 * v0)}
    return out


# ------------------------------------------------------------------ figures
def x_axis():
    return [-tau_of(k) for k in range(N_STEPS)]


def fan_figure(panel, eval_ids, regime_of):
    picks = []
    for g in REGIMES:
        picks.append(next(e for e in panel if e.event_id in eval_ids and regime_of[e.event_id] == g))
    origin = 24
    panels, xs = [], x_axis()
    specs = [(e, 'M1') for e in picks] + [(picks[2], 'B0')]
    fans = {}
    for e, model in specs:
        info = information_set(panel, e.event_id, origin)
        fitted = fit(info, horizons=range(1, N_STEPS - origin))
        fx, med, lo80, hi80, lo50, hi50 = [xs[origin]], [e.mids[origin]], [e.mids[origin]], [e.mids[origin]], \
            [e.mids[origin]], [e.mids[origin]]
        for h in range(1, N_STEPS - origin):
            f = (forecast_model if model == 'M1' else forecast_baseline)(info, fitted, h)
            fx.append(xs[origin + h])
            med.append(f.quantiles[0.5])
            lo80.append(f.quantiles[0.1])
            hi80.append(f.quantiles[0.9])
            lo50.append(f.quantiles[0.25])
            hi50.append(f.quantiles[0.75])
        fans[f'{e.event_id}:{model}'] = {'x': fx, 'median': med, 'q10': lo80, 'q90': hi80, 'q25': lo50, 'q75': hi50}
        name = 'Model M1' if model == 'M1' else 'Baseline B0'
        panels.append(charts.Panel(
            f'{regime_of[e.event_id].capitalize()} event {e.event_id}, {name}',
            f'Face ${e.face:.0f}; forecast origin 6 h before cutoff',
            'Hours relative to the trading cutoff', 'Mid quote ($)',
            series=[charts.Series('Realized mid', xs, list(e.mids), style=0, markers=False),
                    charts.Series('Median, 80%', fx, med, band=(lo80, hi80), style=1, markers=False),
                    charts.Series('50% band', fx, med, band=(lo50, hi50), style=2, markers=False)],
            vlines=[(xs[origin], 'origin')]))
    fig = charts.Figure(
        'exp0004-fan', 'EXP-0004: predictive quantiles versus realized paths',
        'Point-in-time 50% and 80% predictive bands from one origin, one evaluated event per true regime',
        panels, 'synthetic', SOURCE,
        notes=['Bands are model predictive quantiles, not confidence intervals. The regime is latent to M1 and B0.'])
    charts.write(fig, FIGS)
    return fans


def calibration_figure(summary):
    hs = [str(h) for h in HORIZONS]
    cats = ['30 min', '2 h', '6 h']
    cov = charts.Panel('80% interval coverage by horizon', 'Nominal 80%; preregistered band 75 to 85%',
                       'Forecast horizon', 'Coverage (%)', 'bars', categories=cats,
                       series=[charts.Series(m, cats, [summary[h][m]['coverage80'] for h in hs], style=st)
                               for m, st in (('M1', 0), ('B0', 3))],
                       ylim=(0, 100), value_labels=True)
    centers = [i / 10 + 0.05 for i in range(10)]
    pit = charts.Panel('M1 PIT histogram by horizon', 'Share of forecasts per PIT decile; uniform is 0.10',
                       'PIT (bin center)', 'Share of forecasts',
                       series=[charts.Series(c, centers, summary[h]['M1']['pit_histogram'], style=st)
                               for h, c, st in zip(hs, cats, (0, 1, 2))],
                       hlines=[(0.1, 'uniform')], xlim=(0, 1), ylim=(0, 0.2))
    reg = charts.Panel('M1 80% coverage by true regime', 'Regime is ground truth, unseen by the model; nominal 80%',
                       'Forecast horizon', 'Coverage (%)', 'bars', categories=cats,
                       series=[charts.Series(g, cats, [summary[h]['by_regime'][g]['M1']['coverage80'] for h in hs],
                                             style=st) for g, st in zip(REGIMES, (0, 1, 3))],
                       ylim=(0, 100), value_labels=True)
    pin = charts.Panel('Mean pinball loss by horizon', 'Dollars, averaged over nine quantile levels',
                       'Forecast horizon', 'Pinball loss ($)', 'bars', categories=cats,
                       series=[charts.Series(m, cats, [summary[h][m]['mean_pinball'] for h in hs], style=st)
                               for m, st in (('M1', 0), ('B0', 3))], value_labels=True)
    fig = charts.Figure('exp0004-calibration', 'EXP-0004: calibration of point-in-time predictive distributions',
                        'M1 (tau-dependent log-normal) versus B0 (persistence with empirical spread)',
                        [cov, pit, reg, pin], 'synthetic', SOURCE,
                        notes=['Origins within an event overlap; inference uses events as the unit (see the note).'])
    charts.write(fig, FIGS)


def value_figure(trace, policies):
    xs = x_axis()
    panels = []
    for g in REGIMES:
        ev = [t for t in trace.values() if t['regime'] == g]
        avg = lambda key: [mean(t[key][k] for t in ev) for k in range(N_STEPS)]     # noqa: E731
        panels.append(charts.Panel(
            f'{g.capitalize()} regime ({len(ev)} events)', 'Means over evaluated events at realized states',
            'Hours relative to the trading cutoff', 'Dollars',
            series=[charts.Series('Oracle value', xs, avg('oracle_value'), style=0, markers=False),
                    charts.Series('Plug-in value', xs, avg('plugin_value'), style=1, markers=False),
                    charts.Series('Net bid', xs, avg('net_bid'), style=2, markers=False)]))
    names = ['oracle', 'plug-in', 'sell at 12 h', 'sell at 1 h', 'sell at 15 min']
    cats = ['Oracle', 'Plug-in', '12 h', '1 h', '15 min']
    panels.append(charts.Panel('Realized net proceeds by policy', 'Mean per event, $5 fee, zero recovery',
                               'Policy', 'Dollars', 'bars', categories=cats,
                               series=[charts.Series(g, cats, [policies['by_regime'][g][n] for n in names], style=st)
                                       for g, st in zip(REGIMES, (0, 1, 3))], value_labels=True))
    fig = charts.Figure('exp0004-fair-value', 'EXP-0004: finite-horizon fair value versus the net bid',
                        'Backward-induction value of holding one ticket, by true regime and time to cutoff',
                        panels[:4], 'synthetic', SOURCE,
                        notes=['Fair value is at least the net bid; where the lines meet, immediate sale is optimal.',
                               'Oracle uses the true regime and parameters; plug-in uses completed events only.'])
    charts.write(fig, FIGS)


# ------------------------------------------------------------------ main
def main():
    params = ProcessParams()
    panel = simulate_panel(N_EVENTS, PANEL_SEED, params)
    snaps = to_snapshots(panel)
    data_hash = snapshot_hash(snaps)
    if data_hash != REGISTERED_HASH:
        raise SystemExit(f'dataset hash {data_hash} does not match the registered {REGISTERED_HASH}')
    regime_of = {e.event_id: e.regime for e in panel}
    # the study reads observable quotes back from the snapshots; ground truth is joined only for scoring
    observed = panel_from_snapshots(snaps, {e.event_id: e.cutoff for e in panel}, {e.event_id: e.face for e in panel})
    eval_ids = {e.event_id for e in observed[WARMUP:]}

    recs = forecast_records(observed, eval_ids, regime_of)
    forecasts = summarize_forecasts(recs, REGIMES)
    f1 = method_check(params)
    policies, per_event, trace = policy_study(observed, eval_ids, regime_of, FEE, params=params)
    policies_fee2, _, _ = policy_study(observed, eval_ids, regime_of, FEE_SENSITIVITY, params=params)

    adapter = SyntheticAdapter(SECONDARY_EVENTS, SECONDARY_SEED)
    snaps2 = adapter.collect()
    hash2 = snapshot_hash(snaps2)
    if hash2 != SECONDARY_HASH:
        raise SystemExit('secondary dataset hash mismatch')
    cut2, face2, reg2 = {}, {}, {}
    for q in adapter.quotes:
        cut2[q.event_id], face2[q.event_id] = q.expiry, q.face_value
        reg2[q.event_id] = ('declining', 'flat', 'rising')[int(q.event_id[-3:]) % 3]
    panel2 = panel_from_snapshots(snaps2, cut2, face2)
    eval2 = {e.event_id for e in panel2[SECONDARY_WARMUP:]}
    forecasts2 = summarize_forecasts(forecast_records(panel2, eval2, reg2), ('declining', 'flat', 'rising'))
    policies2, _, _ = policy_study(panel2, eval2, reg2, FEE, oracle=False)

    fans = fan_figure(observed, eval_ids, regime_of)
    calibration_figure(forecasts)
    value_figure(trace, policies)

    result = {
        'experiment': 'EXP-0004', 'evidence_class': 'synthetic',
        'disclaimer': 'Analytical model on synthetic data with known ground truth; not market evidence.',
        'dataset_sha256': data_hash, 'snapshots': len(snaps), 'events': len(panel), 'evaluated_events': len(eval_ids),
        'seeds': {'panel': PANEL_SEED, 'monte_carlo': MC_SEED, 'bootstrap': BOOT_SEED},
        'params': {k: v for k, v in params.__dict__.items()},
        'horizons_steps': list(HORIZONS), 'step_hours': 0.25,
        'regime_counts_evaluated': {g: sum(regime_of[e] == g for e in eval_ids) for g in REGIMES},
        'forecasts': forecasts,
        'F1_method_check': f1,
        'policies': {k: v for k, v in policies.items()},
        'policies_fee_2': {k: v for k, v in policies_fee2.items() if k != 'oracle_sell_region_by_tau'},
        'per_event_proceeds': {e: {n: [r4(v[0]), v[1]] for n, v in res.items()} for e, res in per_event.items()},
        'secondary': {'dataset_sha256': hash2, 'generator': f'SyntheticAdapter({SECONDARY_EVENTS}, seed {SECONDARY_SEED})',
                      'evaluated_events': len(eval2), 'forecasts': forecasts2, 'policies': policies2},
        'fan_chart_series': {k: {kk: [r4(x) for x in vv] for kk, vv in v.items()} for k, v in fans.items()},
    }
    OUT.write_text(json.dumps(result, indent=1, sort_keys=True) + '\n')
    print(f'wrote {OUT.relative_to(ROOT)} and figures in {FIGS.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
