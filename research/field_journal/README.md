# Field journal

Firsthand observations of the electronic music secondary ticket market by the researcher. Two layers:

1. **Raw structured journal** (local, Git-ignored): `data/field_observations.jsonl`, managed by `python -m crowdquant.fieldobs`. Append-only and hash-chained: edits, deletions and reordering are detected on read. `summary` prints a `head_sha256`; record it (for example in a dated note) to detect later truncation. The CLI refuses journal paths inside the repository outside `data/`.
2. **Curated entries** (committed): de-identified narrative notes in this folder, such as `FO-001.md`.

Existing entries are never edited to fit later results. Corrections are new entries with `corrects` set to the earlier id.

## Workflow

```bash
uv run python -m crowdquant.fieldobs template > /path/outside/repo/obs.json   # fill in
uv run python -m crowdquant.fieldobs add /path/outside/repo/obs.json          # validate + append
uv run python -m crowdquant.fieldobs summary
```

A file can hold one observation or a list. Every item is validated before any is written.

## What to record (prospectively, every selected event)

Record uneventful markets and non-purchases too; selective recording biases the panel.

| Field | Guidance |
|---|---|
| `observation_type` | `quote`, `cutoff`, `own_offer`, `own_purchase`, `own_sale`, `non_purchase`, `market_condition` |
| `time_precision` | `exact` (screenshot or clock), `approximate` (within ~15 min), `recollection` (from memory) |
| `mode` | `prospective` (recorded near the time) or `retrospective` |
| `evidence_class` | `manual_observation`; `own_transaction_record` only for your own orders with a receipt |
| `book_state`, `best_bid`, `best_ask`, quantities | As displayed; leave quantities empty if not shown |
| `price_basis` | Event pages show all-in buyer prices (`all_in_buyer`, ADR-0002) |
| Cutoff | `stated_cutoff_at` if a deadline was displayed; otherwise `last_open_at` and `first_closed_at` |
| Decision context | `willingness_to_pay`, `action`, `outcome`, `price_paid_all_in`, `fee_shown` |
| Context | `weather_note`, `competing_events_note`, `travel_status` |

## Rules

- Observe only as an ordinary user in a normal browser. No scripts, scrapers, browser automation or saved page dumps (ADR-0003 section 6).
- No personal identifiers: no names, emails, phone numbers, order or account numbers, card details, or other attendees' information. Validation scans every text field, including DJ names and ids, and rejects common patterns (emails, handles, phone numbers, long digit runs, order or ticket references, card details, IP and street addresses). It is a backstop: names cannot be detected, some harmless strings are rejected on purpose, and the researcher reviews every entry before curation.
- Treat a disappearing listing as disappearance, not a sale.
- Recollections stay in the journal but are excluded from market panels.
