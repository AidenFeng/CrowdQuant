"""Synthetic replay study (EXP-0002): execution, cost and correlation sensitivity.

python -m crowdquant replay [--events 36] [--output artifacts/replay_run.json]

Everything here runs on fictional data with labeled assumptions. It tests the
software and shows how sensitive simulated results are to assumptions; it does
not estimate any property of a real electronic music ticket market.
"""
from datetime import timedelta
from .adapters import SyntheticAdapter
from .costs import CostScenario
from .evidence import canonical_json, sha256_text
from .replay import SCENARIOS, ConsumerWaitPolicy, InventoryRoundTripPolicy, correlated_inventory_risk, replay
from .synthetic import synthetic_world

# Labeled cost assumptions. Neither is a verified fee schedule (ADR-0003 section 4).
COST_SCENARIOS = (CostScenario('help-center example $2/$2', 2.0, 2.0),
                  CostScenario('field-report $5/$5 (FO-001, unverified)', 5.0, 5.0))
CORRELATIONS = ((0.0, 0.0), (0.1, 0.2), (0.2, 0.4))


def snapshot_hash(snaps):
    return sha256_text(canonical_json([s.to_json() for s in snaps]))


def run(n_events=36, seed=42, budget=150.0, exit_probability=0.75, n_sims=20000):
    adapter = SyntheticAdapter(n_events, seed)
    snaps = adapter.collect()
    registry, cutoffs = synthetic_world(adapter.quotes)
    face = {k: t.face_value for k, t in registry.tiers.items()}
    grid = []
    for cost in COST_SCENARIOS:
        for scenario in SCENARIOS.values():
            inv = replay(snaps, InventoryRoundTripPolicy(face), cutoffs, cost, scenario, registry, budget=budget)
            con = replay(snaps, ConsumerWaitPolicy(willingness_to_pay=100.0), cutoffs, cost, scenario, registry,
                         budget=10_000.0, wtp=100.0)
            grid.append({'cost': cost.label, 'execution': scenario.label,
                         'inventory': {k: inv.metrics[k] for k in ('positions', 'sold', 'expired', 'net_pnl',
                                                                   'expiry_loss', 'sell_through', 'fees_paid',
                                                                   'simulated_fill_rate', 'pre_trade_rejections',
                                                                   'distinct_pre_trade_rejections', 'unsettled',
                                                                   'peak_capital_at_risk', 'peak_locked_proceeds',
                                                                   'peak_committed_capital', 'final_cash',
                                                                   'cash_identity_error')},
                         'consumer': {k: con.metrics[k] for k in ('acquisition_rate', 'mean_all_in_cost',
                                                                  'total_consumer_utility')}})
    # Correlated inventory book: one position per event at the first eligible ask, exit at an assumed
    # probability; grouped by ISO week so that events in the same week share a demand shock.
    cost = COST_SCENARIOS[1]
    positions = []
    first = {}
    for s in snaps:
        first.setdefault(s.key, s)
    for key, s in first.items():
        eff = cutoffs.ex_post_cutoff(key[0], tier_id=key[1])
        exit_snap = next((x for x in snaps if x.key == key and x.best_bid is not None
                          and timedelta(0) < eff.earliest - x.time <= timedelta(hours=1)), None)
        if exit_snap is None or s.best_ask is None:
            continue
        positions.append({'cost': s.best_ask + cost.fee('buyer', s.best_ask),
                          'exit_proceeds': max(0.0, exit_snap.best_bid - cost.fee('seller', exit_snap.best_bid)),
                          'p_exit': exit_probability, 'group': '%d-W%02d' % eff.earliest.isocalendar()[:2]})
    correlated = [correlated_inventory_risk(positions, rm, rg, n_sims=n_sims) for rm, rg in CORRELATIONS]
    return {'experiment': 'EXP-0002', 'evidence_class': 'synthetic', 'dataset_sha256': snapshot_hash(snaps),
            'snapshots': len(snaps), 'events': len({s.event_id for s in snaps}), 'budget': budget,
            'provenance': adapter.provenance().description, 'grid': grid,
            'correlated_cost_label': cost.label, 'correlated': correlated,
            'disclaimer': 'Synthetic simulation under labeled assumptions; not market evidence.'}
