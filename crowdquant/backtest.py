"""Quote replay with explicit hypothetical fills and expiry write-offs."""
from .market import groups
from statistics import mean


def consumer_replay(quotes, budget=150., wait_hours=1.):
    results = []
    for key, series in groups(quotes).items():
        immediate = next((q for q in series if q.ask+q.buy_fee <= budget), None)
        delayed = next((q for q in series if q.hours <= wait_hours and q.ask+q.buy_fee <= budget), None)
        results.append({'event':key[0],'tier':key[1], 'first_affordable':None if immediate is None else immediate.ask+immediate.buy_fee,
                        'wait':None if delayed is None else delayed.ask+delayed.buy_fee})
    return {'assumption':'Hypothetical immediate quote-taking; no verified fills. First eligible snapshot only.',
            'events':len(results),'policies':{k:{'quote_availability_rate':sum(r[k] is not None for r in results)/len(results),
            'mean_cost_if_available':mean([r[k] for r in results if r[k] is not None]) if any(r[k] is not None for r in results) else None}
            for k in ('first_affordable','wait')},'rows':results}


def inventory_stress(quotes, capital_limit=150., max_inventory=1, exit_probability=.75):
    """One-ticket, event-isolated scenario, not a portfolio or market-making backtest."""
    if max_inventory != 1 or not 0 <= exit_probability <= 1 or capital_limit < 0:
        raise ValueError('V0 supports one ticket and a valid scenario probability')
    rows = []
    for key, series in groups(quotes).items():
        entry = series[0]
        cost = entry.ask+entry.buy_fee
        if cost > capital_limit:
            continue
        # Predetermined exit window, never selects the ex-post highest bid.
        exit_q = next((q for q in series[1:] if q.hours <= 1 and q.cutoff == entry.cutoff), None)
        net = max(0., exit_q.bid-exit_q.sell_fee) if exit_q else 0.
        rows.append({'event':key[0],'tier':key[1],'entry_cost':cost,'conditional_exit_proceeds':net,
                     'scenario_expected_pnl':exit_probability*net-cost,'expiry_loss':-cost})
    return {'assumption':'Independent event scenarios; not executable fills, no pooled capital or inferred fill probability.',
            'exit_probability_assumption':exit_probability,'rows':rows,
            'scenario_total_pnl':sum(r['scenario_expected_pnl'] for r in rows),
            'total_expiry_loss':sum(r['expiry_loss'] for r in rows)}
