# Implementation roadmap

## Phase 0 — Market structure and data feasibility (in progress)

Status 2026-12-07: public desk review recorded in ADR-0002 and ADR-0003; exit gate not met (Terms of Service unread, no data permission, no published cutoff or fee schedule).

Deliverables: documented event and ticket taxonomy; verified platform fee, order, relisting, deadline and delivery rules; permissioned data-access decision; example event-level cutoff evidence; mapping from source fields to normalized schema. Exit gate: data collection and permitted uses established; unresolved questions explicitly recorded. Do not infer access permission from visibility.

## Phase 1 — Market data and observation

Status 2026-12-07: offline infrastructure implemented (ADR-0004): registries, cutoff evidence, snapshot schema with empty/one-sided states, cost schema, adapters, append-only store, field journal, feature library, event-time replay, experiment and model registries. Authorized adapter and data collection remain blocked on Phase 0.

Implement authorized adapter; append-only raw snapshots; event discovery; normalized event/tier metadata, timestamped cutoffs, complete depth and empty-book states; quality metrics, deduplication and stale-feed detection. Store raw data locally (initially partitioned Parquet or SQLite; consider DuckDB for research). Establish an observable sampling plan across popular venues, artists and non-extreme events. Reconcile known transaction records separately.

## Phase 2 — Baselines and empirical microstructure

Test H001–H021, starting with H011, H002, H003 and H012. Compare time-to-doors and cutoff. Build event-disjoint forward splits, artist/venue partial pooling, quote and transaction targets separately, imbalance and quote-flow features, quantile forecasts and calibration. Track missing data and selection bias. Use event-level clustered bootstrap intervals and multiple-testing controls. Do not treat synthetic results as evidence.

## Phase 3 — Consumer execution

Implement optimal stopping, affordability benchmarks, deadline confidence and user willingness to pay; model quote availability and confirmed fill risk separately. Add manual paper baskets, shared budget, time conflicts, ticket tier constraints, uncertainty and abstention. Compare total cost and missed-event utility, not only prices conditional on purchase.

## Phase 4 — Inventory and liquidity lab

Implement event-driven paper matching with explicitly documented assumptions; compare passive liquidity, directional inventory and liquidation strategies under costs and terminal write-offs. Estimate resale probability only if supported by verified labels; use conservative scenario bounds otherwise. Add pooled capital, inventory cap, risk profiles, concentration, correlated stress and CVaR. No live execution in this phase.

## Phase 5 — Continuous research

Automate data QA, post-event labeling, daily evaluation, weekly candidate retraining and reports. Introduce immutable datasets, run manifests, model cards and versioned registry. Champion/challenger evaluation must use independent temporal holdouts; require an approval gate, shadow evaluation and rollback before release. Automated research may propose code changes on branches, not merge or deploy itself.

## Phase 6 — Product and controlled execution

Read-only dashboard, event discovery, depth/forecast visualization, paper orders, notifications. Evaluate any real trading capability separately after platform, legal, employment and account authorization requirements are satisfied. No assumption of commercial-scale resale permission. Explicit user approval, budget, rate limits and kill switch are prerequisites, not implemented features.

## Initial v0 acceptance

- Reproducible offline data generation and validation.
- Event-disjoint quote forecast comparison with a persistence baseline.
- Consumer quote replay and one-ticket inventory stress.
- Paper basket budget checks.
- Research and coding-agent documentation, GitHub CI and report generation.
