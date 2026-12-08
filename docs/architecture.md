# Market data architecture (Phase 1)

Design decisions: [ADR-0004](../research/decisions/0004_phase1_data_architecture.md). Access constraints: [ADR-0003](../research/decisions/0003_phase0_1_feasibility_assessment.md).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/architecture.dark.svg">
  <img alt="CrowdQuant architecture: five lanes from sources to governance. Disabled by policy: CrowdVolt live data, the authorized live adapter and live execution. Proposed: external data providers and adapter." src="assets/diagrams/architecture.light.svg">
</picture>

Solid cards are implemented on this branch with tests. Dashed cards are **proposed** (amber) or **disabled by policy** (red): the CrowdVolt live feed and live adapter (no permission, ADR-0003), external data providers (terms review pending), and scheduling or live execution (not authorized).

## Data pipeline

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/data-pipeline.dark.svg">
  <img alt="Data pipeline: observe, validate, append, point-in-time panel, replay and evaluate, record; with the six evidence classes and whether each can support empirical findings." src="assets/diagrams/data-pipeline.light.svg">
</picture>

## Implemented versus proposed

| Component | Status |
|---|---|
| Synthetic, field journal, historical import adapters; snapshot store; registries; cutoff and cost registries; in-memory external as-of lookup; feature library; event-time replay; correlated risk; experiment and model registries | Implemented |
| External data adapter and providers (weather, DJ popularity, event listings) | Proposed (issue #12) |
| Authorized historical import of a granted dataset | Implemented path; no grant exists (issues #2, #11) |
| CrowdVolt live data and authorized live connector | Disabled by policy (ADR-0003, ADR-0004) |
| Scheduling and live execution | Disabled by policy; outside current research authorization |

## Evidence classes

| Class | Meaning | Can support an empirical finding? |
|---|---|---|
| `synthetic` | Fictional, for software and method tests | Never |
| `platform_documentation` | Public platform text | States rules, not behavior |
| `manual_observation` | Researcher's firsthand observation | Exploratory only; unverified |
| `own_transaction_record` | Researcher's receipts | Yes, for those transactions |
| `authorized_import` | Historical data under a recorded grant | Yes |
| `authorized_live` | Live data under a recorded grant | Yes; no implementation exists |

Mixing classes in one store, adapter output, external lookup, panel or replay raises an error, and synthetic cutoff, fee or external inputs are refused for non-synthetic data. The historical import adapter refuses records whose source marks them as synthetic or field-journal data. Registries, the snapshot store and the field journal are hash-chained (`chain.py`).

## Modules

| Module | Responsibility |
|---|---|
| `evidence.py` | Evidence classes, timestamps (explicit offsets required), hashing |
| `registry.py` | Venue (IANA time zone), DJ, Event (doors, status, provider, announced_at), TicketTier (face value, delivery method, transferability) |
| `cutoffs.py` | Cutoff evidence; exact or interval-censored; revisions; `effective_cutoff(as_of)` vs `ex_post_cutoff` |
| `orderbook.py` | `BookSnapshot` with states, levels, hidden quantities, price basis; `from_quote` bridge from V0 |
| `costs.py` | `FeeRecord` evidence, point-in-time `CostModel` (no defaults), labeled `CostScenario` |
| `adapters/` | `MarketDataAdapter` interface, `DataPermission`, four adapters |
| `chain.py` | Hash-chained append-only JSON Lines used by registries, the store and the journal |
| `evaluation.py` | Point-in-time forecasting evaluation V1 (V0 `research.py` frozen for EXP-0001) |
| `stats.py` | Cluster bootstrap-t for champion-challenger comparisons |
| `artifacts.py`, `signing.py`, `integrity.py` | Hash-bound evaluation artifacts, SSH-signed approvals, registry heads and append-only checks |
| `ops/` (outside the package) | Task runner and status generator; the only code that uses the network (`gh`). See `docs/autonomy.md` |
| `store.py` | Append-only snapshot store and manifest |
| `fieldobs.py` | Field observation schema, journal and CLI |
| `features.py` | Feature registry and point-in-time panel |
| `replay.py` | Event-time replay, execution scenarios, correlated inventory risk |
| `governance.py` | Experiment and model registries, promotion gate, champion-challenger comparison |
| `lab.py` | EXP-0002 synthetic study runner |

## Diagrams are part of the change

Any change to modules, adapters, stores, evidence rules or permission status updates `docs/assets/diagrams/build.py` and the generated assets in the same pull request ([visual design specification](visual_design.md), section 9).

## Adding a data source

1. Record permission evidence and a reviewer in `research/decisions/` (or confirm it is the researcher's own record).
2. Implement `MarketDataAdapter.snapshots()` yielding validated `BookSnapshot` objects of one evidence class, and `provenance()`.
3. Add tests with a small fixture that contains no licensed or personal data.
4. Never add network code to an adapter without a dedicated ADR and pull request review.
