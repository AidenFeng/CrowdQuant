"""EXP-0006: terminal regime classification and inventory exit risk (synthetic only).

    PYTHONPATH=. python3 research/studies/exp0006_terminal_regimes.py
    bash docs/assets/diagrams/export_png.sh research/figures/exp-0006

Writes research/studies/exp0006_terminal_regimes.json and the figures in
research/figures/exp-0006/. The protocol (CONFIG and SCENARIOS) was frozen in the
registry before the first full run (research/experiments/EXP-0006.md).
``--smoke`` runs a tiny pipeline check on a non-registered seed and writes nothing
under research/ unless paths are given.

Everything here is generated data under labeled assumptions. The regimes are
engineered, so classification skill on them is an upper bound and says nothing
about any real electronic music ticket market.
"""
import argparse
import heapq
import json
import sys
from pathlib import Path
from random import Random
from statistics import mean

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from crowdquant import charts                                              # noqa: E402
from crowdquant import regimes as rg                                       # noqa: E402
from crowdquant.lab import snapshot_hash                                   # noqa: E402
from crowdquant.orderbook import from_quote                                # noqa: E402
from crowdquant.replay import correlated_inventory_risk                    # noqa: E402
from crowdquant.synthetic import generate, regime_labels                   # noqa: E402

WEAK = {'regime_scale': 0.5, 'depth_scale': 0.5, 'noise_scale': 2.0, 'regime_seed': 4242}
CONFIG = {
    'n_events': 360, 'seed': 42, 'train_fraction': 0.6,
    'horizons': [10.0, 8.0, 6.0, 4.0, 3.0, 2.0, 1.0, 0.5], 'primary_horizon': 4.0,
    'lambdas': [0.0, 0.5, 2.0], 'primary_lambda': 0.5, 'alpha': 0.95,
    'l2': 1.0, 'iterations': 3000, 'learning_rate': 0.5,
    'train_sims': 20, 'test_sims': 100, 'sale_base': 0.25, 'seller_fee': 5.0, 'buyer_fee': 5.0,
    'bootstrap': 1000, 'train_fill_seed': 6001, 'test_fill_seed': 6002, 'bootstrap_seed': 6003,
    'book_correlation': [0.1, 0.2], 'book_sims': 20000, 'book_seed': 11,
}
# Scenario: generator options for the training and the test events.
SCENARIOS = {
    'S0_engineered': {'train': {}, 'test': {}},
    'S1_weak': {'train': WEAK, 'test': WEAK},
    'S2_shift': {'train': {}, 'test': WEAK},
}
SCENARIO_LABELS = {'S0_engineered': 'S0 engineered', 'S1_weak': 'S1 weak', 'S2_shift': 'S2 shift'}
FIXED = ['exit_now', 'hold_to_2h', 'hold_to_1h']
RULES = FIXED + ['blind', 'aware', 'oracle']
RULE_LABELS = {'exit_now': 'Exit now', 'hold_to_2h': 'Hold to 2 h', 'hold_to_1h': 'Hold to 1 h',
               'blind': 'Blind planner', 'aware': 'Regime-aware', 'oracle': 'Oracle regime'}


def r6(x):
    return None if x is None else round(x, 6)


def dataset(cfg, opts):
    quotes = generate(cfg['n_events'], cfg['seed'], **opts)
    labels = regime_labels(cfg['n_events'], opts.get('regime_seed'))
    return quotes, labels, snapshot_hash([from_quote(q) for q in quotes])


def split(cfg):
    """Chronological, event-disjoint: event index order equals cutoff order in the generator."""
    ids = [f'SYN-{i:03}' for i in range(cfg['n_events'])]
    k = int(cfg['train_fraction'] * len(ids))
    return ids[:k], ids[k:]


def ci(values):
    s = sorted(values)
    return [r6(rg.percentile(s, 0.025)), r6(rg.percentile(s, 0.975))]


def pooled_cvar(per_event, idx, alpha):
    vals = [v for i in idx for v in per_event[i]]
    k = max(1, int(round((1 - alpha) * len(vals))))
    return mean(heapq.nlargest(k, vals))


def run_scenario(cfg, name, spec, data):
    train_q, train_lab, _ = data[name]['train']
    test_q, test_lab, _ = data[name]['test']
    train_ids, test_ids = split(cfg)
    tr_paths = {k: v for k, v in rg.event_paths(train_q).items() if k in set(train_ids)}
    te_paths = {k: v for k, v in rg.event_paths(test_q).items() if k in set(test_ids)}
    y_tr = [train_lab[e] for e in sorted(tr_paths)]
    base = rg.base_rates(y_tr)
    test_sorted = sorted(te_paths)
    uniforms = {e: [rg.fill_uniforms(cfg['test_fill_seed'], e, s, len(te_paths[e].hours))
                    for s in range(cfg['test_sims'])] for e in test_sorted}
    out = {'train_events': len(tr_paths), 'test_events': len(te_paths), 'base_rates': [r6(b) for b in base],
           'test_regime_counts': {rg.REGIME_NAMES[r]: sum(1 for e in test_sorted if test_lab[e] == r)
                                  for r in rg.REGIMES}, 'horizons': {}}
    brng = Random(f"{cfg['bootstrap_seed']}:{name}")
    boot_idx = [[brng.randrange(len(test_sorted)) for _ in test_sorted] for _ in range(cfg['bootstrap'])]
    for h in cfg['horizons']:
        clf = rg.MultinomialLogit(cfg['l2'], cfg['iterations'], cfg['learning_rate'])
        clf.fit([rg.features(tr_paths[e], h) for e in sorted(tr_paths)], y_tr)
        probs = {e: clf.predict_proba(rg.features(te_paths[e], h)) for e in test_sorted}
        ys = [test_lab[e] for e in test_sorted]
        P = [probs[e] for e in test_sorted]
        ll_m = [rg.log_loss(p, y) for p, y in zip(P, ys)]
        ll_b = [rg.log_loss(base, y) for y in ys]
        br_m = [rg.brier(p, y) for p, y in zip(P, ys)]
        br_b = [rg.brier(base, y) for y in ys]
        hit = [1.0 if rg.REGIMES[max(range(3), key=lambda i: p[i])] == y else 0.0 for p, y in zip(P, ys)]
        n = len(ys)
        cls = {'log_loss': r6(mean(ll_m)), 'log_loss_base': r6(mean(ll_b)), 'brier': r6(mean(br_m)),
               'brier_base': r6(mean(br_b)), 'accuracy': r6(mean(hit)),
               'brier_skill': r6(1 - mean(br_m) / mean(br_b)), 'ece': r6(rg.expected_calibration_error(P, ys)),
               'reliability': [{k: r6(v) if isinstance(v, float) else v for k, v in row.items()}
                               for row in rg.reliability(P, ys)],
               'coefficients_standardized': {rg.REGIME_NAMES[c]: [r6(w) for w in row]
                                             for c, row in zip(rg.REGIMES, clf.W)}}
        d_ll = [m - b for m, b in zip(ll_m, ll_b)]
        d_br = [m - b for m, b in zip(br_m, br_b)]
        cls['delta_log_loss'] = r6(mean(d_ll))
        cls['delta_log_loss_ci'] = ci([mean(d_ll[i] for i in idx) for idx in boot_idx])
        cls['delta_brier'] = r6(mean(d_br))
        cls['delta_brier_ci'] = ci([mean(d_br[i] for i in idx) for idx in boot_idx])
        cls['accuracy_ci'] = ci([mean(hit[i] for i in idx) for idx in boot_idx])
        cls['log_loss_ci'] = ci([mean(ll_m[i] for i in idx) for idx in boot_idx])

        clm = rg.ConditionalLossModel.fit(tr_paths, train_lab, h, cfg['train_sims'], cfg['train_fill_seed'],
                                          cfg['seller_fee'], cfg['sale_base'])
        # Realized outcomes per event and action, common random numbers across rules.
        outcome = {}
        for e in test_sorted:
            p = te_paths[e]
            outcome[e] = {}
            for a in FIXED:
                res = [rg.simulate_exit(p, h, a, u, cfg['seller_fee'], cfg['sale_base']) for u in uniforms[e]]
                outcome[e][a] = res
        marks = {e: rg.mark(te_paths[e], h, cfg['seller_fee']) for e in test_sorted}
        cost = {e: te_paths[e].ask[0] + cfg['buyer_fee'] for e in test_sorted}
        decision = {}
        for lam in cfg['lambdas']:
            blind = rg.choose_action(clm, base, h, lam, cfg['alpha'])
            decision[lam] = {e: {'blind': blind, 'aware': rg.choose_action(clm, probs[e], h, lam, cfg['alpha']),
                                 'oracle': rg.choose_action(clm, rg.one_hot(test_lab[e]), h, lam, cfg['alpha'])}
                             for e in test_sorted}

        def rule_action(lam, e, rule):
            return rule if rule in FIXED else decision[lam][e][rule]

        def per_event(lam, rule):
            loss, exp_, car, pnl = [], [], [], []
            for e in test_sorted:
                res = outcome[e][rule_action(lam, e, rule)]
                loss.append([x[0] for x in res])
                exp_.append(mean(1.0 if x[1] else 0.0 for x in res))
                car.append(mean(marks[e] * x[2] for x in res))
                pnl.append(mean(marks[e] - x[0] - cost[e] for x in res))
            return loss, exp_, car, pnl

        risk = {}
        for lam in cfg['lambdas']:
            primary = lam == cfg['primary_lambda']
            ev = {rule: per_event(lam, rule) for rule in RULES}
            rows = {}
            for rule in RULES:
                loss, exp_, car, pnl = ev[rule]
                idx_all = range(len(test_sorted))
                row = {'cvar95': r6(pooled_cvar(loss, idx_all, cfg['alpha'])),
                       'mean_loss': r6(mean(v for l in loss for v in l)), 'expiry_rate': r6(mean(exp_)),
                       'capital_at_risk_dollar_hours': r6(mean(car)), 'pnl_vs_cost_basis': r6(mean(pnl)),
                       'by_regime': {}}
                for r in rg.REGIMES:
                    sel = [i for i, e in enumerate(test_sorted) if test_lab[e] == r]
                    if sel:
                        row['by_regime'][rg.REGIME_NAMES[r]] = {
                            'cvar95': r6(pooled_cvar(loss, sel, cfg['alpha'])),
                            'mean_loss': r6(mean(v for i in sel for v in loss[i])),
                            'expiry_rate': r6(mean(exp_[i] for i in sel))}
                if rule in ('blind', 'aware', 'oracle'):
                    acts = [decision[lam][e][rule] for e in test_sorted]
                    row['action_counts'] = {a: acts.count(a) for a in sorted(set(acts))}
                rows[rule] = row
            if primary or h == cfg['primary_horizon']:
                boots = {rule: [] for rule in RULES}
                bexp = {rule: [] for rule in RULES}
                for idx in boot_idx:
                    for rule in RULES:
                        boots[rule].append(pooled_cvar(ev[rule][0], idx, cfg['alpha']))
                        bexp[rule].append(mean(ev[rule][1][i] for i in idx))
                for rule in RULES:
                    rows[rule]['cvar95_ci'] = ci(boots[rule])
                    rows[rule]['expiry_rate_ci'] = ci(bexp[rule])
                gaps = {}
                for a, b in (('aware', 'blind'), ('oracle', 'blind'), ('aware', 'exit_now'), ('blind', 'exit_now')):
                    d = [x - y for x, y in zip(boots[a], boots[b])]
                    de = [x - y for x, y in zip(bexp[a], bexp[b])]
                    dm = [mean(v for i in idx for v in ev[a][0][i]) - mean(v for i in idx for v in ev[b][0][i])
                          for idx in boot_idx[:200]]
                    gaps[f'{a}_minus_{b}'] = {
                        'cvar95': r6(rows[a]['cvar95'] - rows[b]['cvar95']), 'cvar95_ci': ci(d),
                        'expiry_rate': r6(rows[a]['expiry_rate'] - rows[b]['expiry_rate']), 'expiry_rate_ci': ci(de),
                        'mean_loss': r6(rows[a]['mean_loss'] - rows[b]['mean_loss']), 'mean_loss_ci_200': ci(dm)}
                rows['gaps'] = gaps
            risk[str(lam)] = rows
        # Ex-ante decomposition at this horizon, averaged over test events (relative to the mark).
        decomp = {}
        for a in rg.feasible_actions(h):
            ds = [clm.decompose(a, probs[e], cfg['alpha']) for e in test_sorted]
            decomp[a] = {'p_expire': r6(mean(d['p_expire'] for d in ds)),
                         'cvar_mixture': r6(mean(d['cvar_mixture'] for d in ds)),
                         'cvar_weighted_average': r6(mean(d['cvar_weighted_average'] for d in ds)),
                         'regime_uncertainty_premium': r6(mean(d['regime_uncertainty_premium'] for d in ds)),
                         'conditional': {k: {kk: r6(vv) for kk, vv in v.items() if kk != 'weight'}
                                         for k, v in ds[0]['by_regime'].items()}}
        entry = {'classification': cls, 'risk': risk, 'ex_ante_decomposition_relative': decomp,
                 'mean_mark': r6(mean(marks.values()))}
        if h == cfg['primary_horizon']:
            entry['book'] = book(cfg, test_sorted, te_paths, outcome, marks,
                                 {rule: (lambda e, rule=rule: rule_action(cfg['primary_lambda'], e, rule))
                                  for rule in ('exit_now', 'blind', 'aware')}, data[name]['test'][0])
        out['horizons'][str(h)] = entry
    return out


def book(cfg, test_sorted, paths, outcome, marks, rule_fns, quotes):
    """Correlated one-ticket book via replay.correlated_inventory_risk (public API)."""
    cutoff = {q.event_id: q.expiry for q in quotes}
    out = {}
    for rule, fn in rule_fns.items():
        positions = []
        for e in test_sorted:
            res = outcome[e][fn(e)]
            sold = [marks[e] - x[0] for x in res if not x[1]]
            positions.append({'cost': marks[e], 'exit_proceeds': mean(sold) if sold else 0.0,
                              'p_exit': len(sold) / len(res), 'group': '%d-W%02d' % cutoff[e].isocalendar()[:2]})
        rm, rgp = cfg['book_correlation']
        out[rule] = {k: r6(v) if isinstance(v, float) else v for k, v in correlated_inventory_risk(
            positions, rm, rgp, n_sims=cfg['book_sims'], seed=cfg['book_seed']).items()}
    return out


def price_bands(cfg, quotes, labels):
    paths = rg.event_paths(quotes)
    out = {}
    for r in rg.REGIMES:
        ids = [e for e in sorted(paths) if labels[e] == r]
        hours = paths[ids[0]].hours
        rows = []
        for k, hh in enumerate(hours):
            v = sorted(paths[e].mid[k] / paths[e].face for e in ids)
            rows.append({'hours': r6(hh), 'mean': r6(mean(v)), 'p10': r6(rg.percentile(v, 0.1)),
                         'p90': r6(rg.percentile(v, 0.9))})
        out[rg.REGIME_NAMES[r]] = rows
    return out


def figures(res, outdir):
    src = 'research/studies/exp0006_terminal_regimes.json'
    cfg = res['config']
    hs = cfg['horizons']
    ph, lam = str(cfg['primary_horizon']), str(cfg['primary_lambda'])
    S = res['scenarios']
    panels = []
    for key, title in (('S0_engineered', 'S0 engineered regimes'), ('S1_weak', 'S1 weak signal')):
        series = []
        for i, name in enumerate(('declining', 'flat', 'rising')):
            rows = res['price_paths'][key][name]
            series.append(charts.Series(name.capitalize(), [-r['hours'] for r in rows], [r['mean'] for r in rows],
                                        band=([r['p10'] for r in rows], [r['p90'] for r in rows]), markers=False))
        panels.append(charts.Panel(title, 'Mean mid / face; band: 10th-90th percentile across events',
                                   'Hours relative to cutoff', 'Mid / face value', series=series,
                                   hlines=[(1.0, 'face value')]))
    figs = [charts.Figure('price-paths', 'EXP-0006 price paths by terminal regime',
                          f"{cfg['n_events']} generated events per scenario, seed {cfg['seed']}",
                          panels, 'synthetic', src,
                          notes=['Regimes are engineered by the generator; real regimes are unobserved.'])]
    x = [-h for h in hs]
    s0 = S['S0_engineered']['horizons']
    ll = [s0[str(h)]['classification'] for h in hs]
    p1 = charts.Panel('Posterior log loss, S0', 'Test events; band: 95% event-bootstrap interval',
                      'Hours relative to cutoff', 'Log loss', series=[
                          charts.Series('Regime posterior', x, [c['log_loss'] for c in ll],
                                        band=([c['log_loss_ci'][0] for c in ll], [c['log_loss_ci'][1] for c in ll])),
                          charts.Series('Base rate', x, [c['log_loss_base'] for c in ll])],
                      ylim=(0, 1.2))
    p2 = charts.Panel('Accuracy by scenario', 'Share of test events whose top regime is correct',
                      'Hours relative to cutoff', 'Accuracy', series=[
                          charts.Series(SCENARIO_LABELS[k], x,
                                        [S[k]['horizons'][str(h)]['classification']['accuracy'] for h in hs])
                          for k in S], hlines=[(1 / 3, 'chance 1/3')], ylim=(0, 1))
    figs.append(charts.Figure('posterior-skill', 'EXP-0006 regime posterior skill against time to cutoff',
                              'Multinomial logit per horizon, point-in-time features, event-disjoint test',
                              [p1, p2], 'synthetic', src,
                              notes=['Accuracy on engineered regimes is an upper bound, not a market estimate.']))
    r0 = s0[ph]['risk'][lam]
    cats = ['Declining', 'Flat', 'Rising', 'All']

    def vals(rule, key):
        row = r0[rule]
        return [row['by_regime'][c.lower()][key] for c in cats[:3]] + [row[key]]
    rules = ['exit_now', 'hold_to_2h', 'hold_to_1h', 'aware']
    p3 = charts.Panel(f'CVaR95 of exit loss at {ph} h', 'Dollars relative to the net bid at the horizon',
                      '', 'CVaR95 ($)', kind='bars', categories=cats,
                      series=[charts.Series(RULE_LABELS[r], cats, vals(r, 'cvar95')) for r in rules])
    p4 = charts.Panel(f'Expiry rate at {ph} h', 'Share of simulated exits unsold at the cutoff',
                      '', 'Expiry rate', kind='bars', categories=cats,
                      series=[charts.Series(RULE_LABELS[r], cats, vals(r, 'expiry_rate')) for r in rules])
    figs.append(charts.Figure('exit-risk-by-rule', 'EXP-0006 exit risk by holding rule and regime',
                              f'S0 test events, decision at {ph} h before cutoff, lambda {lam}, zero recovery',
                              [p3, p4], 'synthetic', src,
                              notes=['Blind, regime-aware and oracle planners all exit now at this horizon, so their bars are equal.',
                                     'Fill probability per snapshot is an assumption scaled by bid depth.']))
    skill = [charts.Series(SCENARIO_LABELS[k], x, [S[k]['horizons'][str(h)]['classification']['log_loss_base'] -
                                                   S[k]['horizons'][str(h)]['classification']['log_loss']
                                                   for h in hs]) for k in S]
    gap = []
    for k in S:
        g = [S[k]['horizons'][str(h)]['risk'][lam]['gaps']['aware_minus_blind'] for h in hs]
        gap.append(charts.Series(SCENARIO_LABELS[k], x, [v['cvar95'] for v in g],
                                 band=([v['cvar95_ci'][0] for v in g], [v['cvar95_ci'][1] for v in g])))
    p5 = charts.Panel('Log-loss skill over base rate', 'Base-rate minus posterior log loss; dotted line: no skill',
                      'Hours relative to cutoff', 'Nats', series=skill, hlines=[(0, '')])
    p6 = charts.Panel('CVaR95 gap, aware minus blind', 'Band: 95% event-bootstrap interval; below 0 favors aware',
                      'Hours relative to cutoff', 'Dollars', series=gap, hlines=[(0, '')])
    figs.append(charts.Figure('misspecification', 'EXP-0006 degradation under a misspecified generator',
                              'S1: weaker drift and depth signal, doubled noise, random regimes; S2: trained on S0',
                              [p5, p6], 'synthetic', src))
    paths = []
    for f in figs:
        paths += charts.write(f, outdir)
    return paths


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--smoke', action='store_true', help='tiny pipeline check on a non-registered seed')
    ap.add_argument('--output', default=None)
    ap.add_argument('--figures', default=None)
    ap.add_argument('--figures-only', action='store_true', help='redraw figures from the recorded results file')
    args = ap.parse_args(argv)
    if args.figures_only:
        res = json.loads(Path(args.output or ROOT / 'research/studies/exp0006_terminal_regimes.json').read_text())
        for p in figures(res, args.figures or str(ROOT / 'research/figures/exp-0006')):
            print(p, file=sys.stderr)
        return res
    cfg = dict(CONFIG)
    if args.smoke:
        cfg.update(n_events=30, seed=999, bootstrap=20, test_sims=5, train_sims=3, iterations=300, book_sims=200)
        output, figdir = args.output, args.figures
    else:
        output = args.output or str(ROOT / 'research/studies/exp0006_terminal_regimes.json')
        figdir = args.figures or str(ROOT / 'research/figures/exp-0006')
    data, hashes = {}, {}
    cache = {}
    for name, spec in SCENARIOS.items():
        data[name] = {}
        for part in ('train', 'test'):
            key = json.dumps(spec[part], sort_keys=True)
            if key not in cache:
                cache[key] = dataset(cfg, spec[part])
            data[name][part] = cache[key]
        hashes[name] = {'train': data[name]['train'][2], 'test': data[name]['test'][2]}
    res = {'experiment': 'EXP-0006', 'evidence_class': 'synthetic', 'config': cfg,
           'scenarios_spec': SCENARIOS, 'dataset_sha256': hashes,
           'disclaimer': 'Synthetic simulation with engineered regimes under labeled assumptions; not market evidence.',
           'price_paths': {k: price_bands(cfg, *cache[json.dumps(v, sort_keys=True)][:2])
                           for k, v in (('S0_engineered', {}), ('S1_weak', WEAK))},
           'scenarios': {}}
    for name, spec in SCENARIOS.items():
        res['scenarios'][name] = run_scenario(cfg, name, spec, data)
        print(f'{name} done', file=sys.stderr)
    text = json.dumps(res, indent=1, sort_keys=True) + '\n'
    if output:
        Path(output).write_text(text)
    if figdir:
        for p in figures(res, figdir):
            print(p, file=sys.stderr)
    return res


if __name__ == '__main__':
    main()
