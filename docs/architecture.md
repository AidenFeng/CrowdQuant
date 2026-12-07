# Market data architecture (Phase 1)

Design decisions: [ADR-0004](../research/decisions/0004_phase1_data_architecture.md). Access constraints: [ADR-0003](../research/decisions/0003_phase0_1_feasibility_assessment.md).

```
 sources                     adapters (one interface)         local stores (data/, Git-ignored)
 ───────                     ────────────────────────         ─────────────────────────────────
 synthetic generator  ──►  SyntheticAdapter          ─┐
 field journal        ──►  ManualObservationAdapter  ─┤──►  SnapshotStore (append-only JSONL,
 own receipts / grant ──►  HistoricalImportAdapter   ─┤      one evidence class, hash-checked)
 (none approved)      ──►  AuthorizedLiveAdapter     ─┘      │
                           (refuses to run)                    ▼
 registries: Registry (venues, DJs, events, tiers) · CutoffRegistry · CostModel · ExternalFeatureStore
                                                               │
                                                               ▼
                         features.build_panel (point-in-time)  ·  replay.replay (event time)
                                                               │
                                                               ▼
               governance: ExperimentRegistry · ModelRegistry · compare() (research/registry/)
```

## Evidence classes

| Class | Meaning | Can support an empirical finding? |
|---|---|---|
| `synthetic` | Fictional, for software and method tests | Never |
| `platform_documentation` | Public platform text | States rules, not behavior |
| `manual_observation` | Researcher's firsthand observation | Exploratory only; unverified |
| `own_transaction_record` | Researcher's receipts | Yes, for those transactions |
| `authorized_import` | Historical data under a recorded grant | Yes |
| `authorized_live` | Live data under a recorded grant | Yes; no implementation exists |

Mixing classes in one store, adapter output or replay raises an error.

## Modules

| Module | Responsibility |
|---|---|
| `evidence.py` | Evidence classes, timestamps (explicit offsets required), hashing |
| `registry.py` | Venue (IANA time zone), DJ, Event (doors, status, provider, announced_at), TicketTier (face value, delivery method, transferability) |
| `cutoffs.py` | Cutoff evidence; exact or interval-censored; revisions; `effective_cutoff(as_of)` vs `ex_post_cutoff` |
| `orderbook.py` | `BookSnapshot` with states, levels, hidden quantities, price basis; `from_quote` bridge from V0 |
| `costs.py` | `FeeRecord` evidence, point-in-time `CostModel` (no defaults), labeled `CostScenario` |
| `adapters/` | `MarketDataAdapter` interface, `DataPermission`, four adapters |
| `store.py` | Append-only snapshot store and manifest |
| `fieldobs.py` | Field observation schema, journal and CLI |
| `features.py` | Feature registry and point-in-time panel |
| `replay.py` | Event-time replay, execution scenarios, correlated inventory risk |
| `governance.py` | Experiment and model registries, promotion gate, champion-challenger comparison |
| `lab.py` | EXP-0002 synthetic study runner |

## Adding a data source

1. Record permission evidence and a reviewer in `research/decisions/` (or confirm it is the researcher's own record).
2. Implement `MarketDataAdapter.snapshots()` yielding validated `BookSnapshot` objects of one evidence class, and `provenance()`.
3. Add tests with a small fixture that contains no licensed or personal data.
4. Never add network code to an adapter without a dedicated ADR and pull request review.
