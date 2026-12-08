# Backtesting and replay

Two layers coexist:

- **V0** (`backtest.py`): event-isolated consumer replay and one-ticket inventory stress used by EXP-0001. Unchanged for reproducibility.
- **V1 event-time replay** (`replay.py`): used by EXP-0002 and later experiments.

## V1 replay semantics

| Aspect | Rule |
|---|---|
| Ordering | All snapshots from all events in one global `available_at` order |
| Missing observations | Pending orders are not evaluated on `unknown` snapshots; a `closed` book resolves them as `market_closed`; optional `max_order_age_minutes` resolves stale orders as `expired_unfilled`; orders open at the tier's cutoff are logged as `cancelled_at_cutoff` |
| Decision information | Current snapshot, point-in-time effective cutoff for its tier (buffered), own holdings, and cash net of the limit notional of pending buys |
| Decision deadline | No new orders once the buffered effective cutoff has passed |
| Execution | Evaluated at the first same-tier snapshot at least `latency_minutes` later; needs a visible quote within the limit; fills with `take_fill_probability` (seeded) at that later price |
| Transaction costs | From a `CostModel` (evidence) or a labeled `CostScenario` (assumption); an unknown fee blocks the order |
| Capital | Budget; buyer all-in cost debited at fill; seller proceeds locked until max(sale time, event end) + `payout_delay_hours`. Event end is `ends_at`, else doors + `assumed_event_hours` (6), else the settlement cutoff; with no anchor, proceeds stay locked. `cash_identity_error` checks budget + net P&L = final cash + unreleased proceeds |
| Inventory expiry | At the tier's ex-post settlement cutoff (`settlement_bound`: earliest bound by default, latest, or `sampled`, a uniform draw within the bounds from `settlement_seed`, shared by the tiers of one event), unsold inventory recovers `recovery_rate` of cost (default 0), credited to cash. Inventory whose cutoff is never known closes at the end as `unsettled_unknown_cutoff` with zero recovery |
| Consumer objective | One ticket per event; acquisition rate over events (not tiers), mean all-in cost, utility = WTP - cost, minus missed-event loss |
| Inventory objective | Net P&L, sold, expired, unsettled, expiry loss, sell-through; peak capital at risk, peak locked proceeds and peak committed capital, sampled after every state change |
| Fill rate | Over orders that reached the simulated market; pre-trade rejections counted separately |
| Evidence | Snapshots of one class; synthetic cutoff or fee evidence is refused for non-synthetic snapshots; input classes are reported in `input_evidence` |
| Correlated risk | `correlated_inventory_risk`: two-factor (market and group) Gaussian copula; marginals preserved |

Execution scenarios (`SCENARIOS`) are labeled assumption sets: optimistic (0.9, 0 min), central (0.7, 15 min), pessimistic (0.4, 30 min). None is estimated from data, and they are **not** an ordering: fill draws are shared across orders in global time order, so outcomes need not be monotone in fill probability or latency (validation finding B-10). Report results for all scenarios and over several replay seeds.

## Settlement sensitivity to cutoff bounds

Interval-censored or conflicting cutoff evidence leaves the settlement time anywhere in [earliest, latest]. `settlement_sensitivity(snapshots, policy_factory, cutoffs, cost, scenarios, sampled_seeds=...)` replays each scenario at both bounds and at sampled cutoffs, and reports per scenario every run, the minimum, maximum and spread of each outcome over the runs made (scenario extrema, not identified worst-case bounds, since outcomes are not monotone in the settlement time) (net P&L, expiry loss, sold, expired, settled and unsettled lots; acquisition rate and utility for the consumer objective), whether the two bounds differ, and a summary of the cutoff intervals (exact, censored, conflicting, unknown, widths). The decision rule and the point-in-time decision information never depend on the settlement mode, but the action path does: an earlier settlement expires holdings earlier and changes later decision inputs. `closure_observation` states how the simulated closure reaches the policy: `'observed'` (default; the tier closes for the policy at the settlement time) or `'latent'` (the policy keeps deciding until its own deadline, and orders after the closure are recorded as attempted and rejected, `missed_cutoff`). `trace=True` records every decision call with its inputs. The default remains the earliest bound with an observed closure, and its output is unchanged. `fill_draws='keyed'` gives each order its own fill draw, keyed by seed, event, tier, side and decision time, instead of one shared stream (`'stream'`, the default). Settlement assumptions and execution scenarios then share common random numbers, so a change to one order no longer reshuffles the fills of unrelated orders (EXP-0003).

The earliest bound is a convention, not a worst case: an earlier deemed closure blocks sales but also later entries, so outcomes need not be monotone in the settlement time. On the synthetic generator, intervals up to 30 minutes barely move results, while 4-hour intervals move inventory net P&L by up to about $150 at a $1,000 budget ([study](../research/validation/settlement_bounds_study.md); synthetic, not market evidence). Report ranges across bounds whenever cutoff evidence is censored or conflicting.

Semantics revised after the PR #19 independent validation ([report](../research/validation/PR-19_validation.md)); EXP-0002 was produced by the earlier version and its net P&L is unchanged.

## Known simplifications

Quote-taking only (no passive quoting, queue position, partial fills, or offer authorizations held against a card); limit price equals the decision-time quote; one working order per tier; recovery is a constant; ex-post cutoffs are used for settlement (with ranges across interval bounds available); fill draws are not common random numbers across scenarios. Each is tracked as a GitHub issue.
