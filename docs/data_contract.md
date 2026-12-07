# V0 normalized quote CSV contract

Required header (one row per nonempty two-sided snapshot):

```csv
event_id,artist,venue,tier,timestamp,cutoff,cutoff_known_at,cutoff_source,source,bid,ask,bid_qty,ask_qty,face_value,buy_fee,sell_fee
```

Use timezone-aware ISO 8601 timestamps, UTC recommended. `cutoff` is the known effective trading deadline after a documented safety buffer. `cutoff_known_at` must be no later than `timestamp`. `cutoff_source` is a traceable reference, not a guessed rule. Use source `authorized_import` only when permission has been verified, or `synthetic` for simulation; a label does not itself establish permission. One source class per dataset. Use a consistent currency (USD in V0), price basis (before fees), and unit (per ticket). Fees are per-side per-ticket amounts explicitly normalized from source; do not default missing fees to $5. `face_value` is positive; quantities are positive integers. Unknown, empty-book and one-sided states cannot be represented in V0; preserve them separately in raw storage for Phase 1. Do not silently discard them in empirical analysis. Crossed books, invalid prices, duplicate event/tier/time and missing provenance are rejected. Cutoff revisions invalidate affected labels in the baseline. No transaction or queue-priority claims are supported.

Phase 1 snapshot schema (implemented, `crowdquant/orderbook.py`): one JSON record per observation with `event_id`, `tier_id`, `observed_at`, `available_at`, `source`, `evidence_class`, `state` (`two_sided`, `bid_only`, `ask_only`, `empty`, `closed`, `unknown`), `bids` and `asks` as ordered price levels with optional quantity, `price_basis` (`before_fees`, `all_in_buyer`, `unknown`), `currency` and `raw_ref`. Crossed books are flagged, not rejected. Cutoffs, fees and event metadata are separate registries (see [architecture](architecture.md)).

Phase 1 target tables: `events`, `ticket_tiers`, `cutoff_versions`, `quote_snapshots`, `book_levels`, `order_events`, `verified_trades`, `external_features`, `field_observations`, `data_quality`. Separate observed_at, available_at and effective_at timestamps. Preserve origin, permission, revision and immutable raw input hash.
