# Backtesting and replay

Two layers coexist:

- **V0** (`backtest.py`): event-isolated consumer replay and one-ticket inventory stress used by EXP-0001. Unchanged for reproducibility.
- **V1 event-time replay** (`replay.py`): used by EXP-0002 and later experiments.

## V1 replay semantics

| Aspect | Rule |
|---|---|
| Ordering | All snapshots from all events in one global `available_at` order |
| Decision information | Current snapshot, point-in-time effective cutoff (buffered), own holdings and cash |
| Decision deadline | No new orders once the buffered effective cutoff has passed |
| Execution | Evaluated at the first same-tier snapshot at least `latency_minutes` later; needs a visible quote within the limit; fills with `take_fill_probability` (seeded) at that later price |
| Transaction costs | From a `CostModel` (evidence) or a labeled `CostScenario` (assumption); an unknown fee blocks the order |
| Capital | Budget; buyer all-in cost debited at fill; seller proceeds locked until doors (or cutoff) + `payout_delay_hours` |
| Inventory expiry | At the ex-post settlement cutoff, unsold inventory recovers `recovery_rate` of cost (default 0) |
| Consumer objective | Acquisition rate, mean all-in cost, utility = WTP - cost, minus missed-event loss |
| Inventory objective | Net P&L, sold, expired, expiry loss, sell-through, peak capital at risk, peak locked proceeds |
| Fill rate | Over orders that reached the simulated market; pre-trade rejections counted separately |
| Correlated risk | `correlated_inventory_risk`: one-factor Gaussian copula with market and group factors; marginals preserved |

Execution scenarios (`SCENARIOS`) bracket assumptions: optimistic (0.9, 0 min), central (0.7, 15 min), pessimistic (0.4, 30 min). None is estimated from data. Always report results for all scenarios.

## Known simplifications

Quote-taking only (no passive quoting, queue position, partial fills or offer expiry); limit price equals the decision-time quote; one working order per tier; recovery is a constant; ex-post cutoffs are used for settlement. Each is tracked as a GitHub issue.
