# ADR-0004 — Phase 1 provider-agnostic data architecture

Date: 2026-12-07. Status: implemented on branch `dev/phase0.1-phase1-infrastructure`; pending researcher review. Reviewer: unassigned.

## Context

ADR-0003 found no permitted automated data source and no published trading cutoff or fee schedule. Phase 1 infrastructure must still be ready for permissioned data without assuming its shape, and it must accept the researcher's own observations now.

## Decisions

1. **Standard library only** (continuing ADR-0001). JSON Lines for append-only stores, `zoneinfo` for venue time zones, `tomllib` not yet needed. Revisit Parquet, SQLite or DuckDB when an authorized dataset's size is known.
2. **Evidence class on every record** (`crowdquant/evidence.py`): synthetic, platform_documentation, manual_observation, own_transaction_record, authorized_import, authorized_live. Only the last three can support empirical findings; only those can make a model promotion-eligible. Stores, adapters and replay refuse to mix classes.
3. **One adapter interface** (`crowdquant/adapters/`): synthetic, manual observation (field journal), historical import (own records, or authorized import gated by a recorded `DataPermission`), and authorized live. The live adapter validates a `live_read` grant and then refuses to run. It contains no network code. A connector requires a separate ADR, permission evidence, legal review and pull request review.
4. **Snapshots preserve missingness** (`crowdquant/orderbook.py`): empty, one-sided, closed and unknown books; multiple levels; hidden quantities; separate observed_at and available_at; explicit price basis. Crossed books are flagged, not rejected, because matching semantics are unverified.
5. **Cutoffs are evidence, not rules** (`crowdquant/cutoffs.py`): per event, kind, source, confidence; exact or interval-censored; append-only revisions via `supersedes`; point-in-time `effective_cutoff(as_of)` for decisions and features; `ex_post_cutoff` for labels and settlement only.
6. **Fees are evidence, not defaults** (`crowdquant/costs.py`): a missing fee is `None` and blocks a simulated order. Simulations pass a labeled `CostScenario`.
7. **Registries** for venues, DJs, events and ticket tiers with referential integrity (`crowdquant/registry.py`), and for experiments and models (`crowdquant/governance.py`, `research/registry/`).
8. **Features are point-in-time functions** with declared hypotheses and `None` for missing inputs (`crowdquant/features.py`).
9. **Replay is global event time** with labeled execution scenarios, payout lock-up and zero-recovery expiry (`crowdquant/replay.py`). Consumer and inventory objectives are reported separately.
10. **V0 remains unchanged** so EXP-0001 stays reproducible. `market.Quote` converts to `BookSnapshot` via `orderbook.from_quote`.

## Rejected alternatives

- *Third-party dataframe or database libraries now:* adds dependencies before the data shape is known.
- *Universal cutoff rule with per-event overrides:* no evidence supports a universal rule; it would leak an assumption into features.
- *Default $5 fee:* unverified (FO-001, ADR-0003).
- *Stub live connector with network code disabled by a flag:* a single configuration change could enable unauthorized collection. Not writing the code is the stronger control.

## Consequences

Phase 1 can ingest the researcher's field observations and own receipts immediately. A permissioned dataset can be added by writing one adapter. Empirical work remains blocked on ADR-0003 open questions.
