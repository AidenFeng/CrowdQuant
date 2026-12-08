# Research methodology and evidence

[Home](../README.md) · [Illustrated research guide](research_guide.md) · [Architecture](architecture.md)

This guide describes the offline research methodology in the development stack. It distinguishes implemented methods from proposed extensions and recorded results from market evidence.

## 01 / Define the target before the model

| Target | Observable label | Current status |
| --- | --- | --- |
| Future all-in ask at a fixed horizon | A qualifying later quote before the ex-post cutoff, within the configured tolerance | Implemented V1 evaluation |
| Conditional executable cost | Quote plus supported buyer fees; fulfillment and availability separate | Offline representation; fill model is assumed |
| Actual fill probability | Verified order submission, acceptance, cancellation and execution outcomes | Proposed; labels unavailable |
| Price distribution and calibration | Future quotes or verified transactions, with the basis specified | Proposed extension beyond point forecasting |
| Inventory policy value | Cash flows, settlement, expiry and recovery under explicit scenario assumptions | Implemented simulation, not empirical P&L |

A forecast of the future ask is not a forecast of a transaction price. Quote availability is not a successful fill. Choose the target and evidence class before registering a protocol.

## 02 / Build the information set

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/data-pipeline.dark.svg">
  <img alt="Data acquisition and validation, append-only storage, point-in-time feature panel, evaluation and experiment record." src="assets/diagrams/data-pipeline.light.svg">
</picture>

At decision time t, use only information available by t. Distinguish:

- `observed_at`: when a source observation occurred;
- `available_at`: when that observation was available for use;
- cutoff evidence: what deadline was known then, including revisions and interval uncertainty;
- ex-post labels: later prices and settlement outcomes, which cannot be prediction inputs.

Maintain a unique event and tier identity; preserve evidence class and source references. Do not infer missing fees, cutoffs or quantities. Never mix synthetic data with empirical evidence in an evaluation.

The feature library includes point-in-time price and liquidity inputs. Lagged external drivers, artist popularity and competing-event covariates are research proposals until permission and point-in-time provenance exist. Further ingestion timing and feature lineage work remains open.

## 03 / Validate in event time

The V0 path is frozen for EXP-0001. Use the V1 evaluator for new point-forecast experiments. It compares persistence, drift and ridge under the same target and temporal splits.

| Stage | Rule |
| --- | --- |
| Training | Expanding chronological windows over earlier events. |
| Purge and embargo | Training labels end before the first test observation minus the embargo. |
| Test | Entire held-out event blocks; no random row splitting. |
| Final holdout | Newest events excluded from development folds. Register the experiment and record one opening before scoring. |
| Reporting | Configuration and dataset hashes, dropped-row counts, fold metrics and event-level errors. |

The holdout ledger rejects repeated registered openings and event reuse between openings. It is an audit control, not a proof that unrecorded evaluations never happened. The promotion gate binds evidence to the opening: the evaluation artifact must cite one recorded opening for the same experiment and dataset, and must be scored on exactly the opened events. The signed approval names that opening (PR #36, pending review). Never tune a protocol on the final holdout.

See [forecasting evaluation](evaluation.md) for exact configuration and access semantics.

## 04 / Measure uncertainty, not just average performance

The primary comparison operates on event-level paired errors. A favorable average may be driven by a few favorable events, shared weekly shocks or model selection. The implementation supports cluster bootstrap-t and max-t simultaneous intervals across a registered challenger family. Cluster choice must follow the study design; it is not a cure for every overlapping source of dependence.

The heavy-tail rule is more conservative when sample skewness indicates risk, but it does not eliminate false promotion signals under extreme tails. Pre-register thresholds, independent event requirements, margin and challenger family; treat insufficient evidence as inconclusive.

The following results are **synthetic method diagnostics**, reported in the [heavy-tail study](../research/validation/heavy_tail_study.md), not market estimates. At 60 simulated events:

| Null error distribution | False better, original | False better, tail rule |
| --- | ---: | ---: |
| Log-normal sigma = 1 | 5.2% | 2.1% |
| Log-normal sigma = 1.5 | 9.1% | 3.9% |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/inference-diagnostics.dark.svg">
  <img alt="Synthetic 60-event false favorable verdict rates decrease from 5.2 to 2.1 percent for moderate tails and from 9.1 to 3.9 percent for heavier tails; power falls from 85 to 64 percent under skewed noise." src="assets/diagrams/inference-diagnostics.light.svg">
</picture>

The nominal one-sided rate is 2.5%. For a genuine 0.5 standard-deviation improvement under skewed noise, reported power falls from 85% to 64% at 60 events. A more conservative rule trades power for protection against a false favorable verdict; the remaining extreme-tail excess is a negative result, not a resolved issue.

## 05 / Separate forecasting from decisions

The consumer asks whether buying now beats waiting after accounting for personal reservation price, fees and the risk of missing the event. The inventory lab asks whether a paper policy survives trading cutoffs, uncertain fills, costs and correlated demand.

The V1 replay processes events in a shared availability-time sequence. New orders stop at the buffered known cutoff; simulated fills use a later eligible snapshot, latency, a limit and a seeded probability. Pending buy commitments, settled cash, inventory and locked sale proceeds are distinct. Unsold inventory may expire or remain unsettled when cutoff evidence is missing.

| Risk | Current treatment | Limitation |
| --- | --- | --- |
| Fill and latency | Labeled scenario assumptions | Not calibrated from order outcomes |
| Fees | Evidence or explicit cost scenario; missing fee blocks order | Fee schedule remains unresolved |
| Expiry | Settlement bound (earliest, latest or sampled within censored bounds) and recovery scenario; ranges across bounds via `settlement_sensitivity` | Unverified cutoff may leave inventory unsettled; the earliest bound is not a worst case |
| Payout | Sale proceeds held until modeled release | Actual payout delays and card holds need evidence |
| Portfolio dependence | Factor-copula stress | Correlation scenarios are not calibrated market estimates |

Quote-taking replay is not a passive market-making simulator. Queue position, partial fills, matching and verified cancellation behavior remain unresolved. See [backtesting](backtesting.md).

### Cutoff uncertainty: settlement sensitivity

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/cutoff-sensitivity.dark.svg">
  <img alt="Recorded synthetic cutoff sensitivity: central execution mean P&L at earliest, latest and sampled cutoff times, and mean within-seed scenario ranges for three execution assumptions. Earliest is not a worst-case bound." src="assets/diagrams/cutoff-sensitivity.light.svg">
</picture>

The recorded synthetic study varies interval width, settlement mode and execution scenario. It uses 36 generated events, 10 fill seeds and 10 sampled settlement seeds per cell. Earliest settlement is not necessarily the most adverse P&L outcome: expiry can remove both future sales and future entries. The plotted ranges are extrema of the evaluated scenarios, not confidence intervals or identified worst-case bounds. Uniform draws inside the interval are modeling assumptions, not calibrated probabilities.

Point-in-time decision information and policy rules can remain fixed while realized holdings, cash, fills and subsequent actions change. The independent [PR #40 review](https://github.com/AidenFeng/CrowdQuant/pull/40#issuecomment-7506478643) flagged the stronger decision-invariance claim. It was corrected in PR #40 with decision-trace tests and an explicit closure-observation mechanism; a latent-closure rerun changes no summary. Shared fill-draw effects remain open and are the subject of EXP-0003 (common random numbers).

See the [study and limitations](../research/validation/settlement_bounds_study.md).

## 06 / What the recorded experiments actually show

| Record | Evidence | Interpretation |
| --- | --- | --- |
| EXP-0001 | Fictional events | The original generator favored ridge; the ablation documented in PR #19 validation removes the apparent advantage. No empirical alpha claim. |
| EXP-0002 | Synthetic replay | Inventory scenario losses and correlated tail sensitivity demonstrate why fees, settlement and expiry matter; no strategy profitability claim. |
| Heavy-tail study | Simulated paired errors | Conservative inference reduces but does not remove extreme-tail false verdicts. |
| Cutoff sensitivity study | Synthetic replay with censored deadlines | Earlier settlement is not always adverse; scenario ranges are conditional on generator and assumptions. |
| EXP-0003 | Synthetic replay, common random numbers | The shared fill stream changed outcomes of events whose cutoff did not move; order-keyed draws remove this. Settlement effects survive, and the 'earliest is not worst-case' result strengthens. |
| Mac mini benchmark | Synthetic computation and measured local timing | Hardware throughput for benchmark workloads only, not market performance. |
| RTX 5090 benchmark | Proposed real-device run | CUDA and benchmark code exist; actual GPU result not yet recorded. |

Read the [PR #19 validation](../research/validation/PR-19_validation.md) and [heavy-tail study](../research/validation/heavy_tail_study.md) before interpreting historical results. Records preserve negative findings and corrections. This guide summarizes those reports; it is not a new replication.

## 07 / The decision gate

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/model-lifecycle.dark.svg">
  <img alt="Model lifecycle and gate: experiment evidence, comparison and human approval before a champion; synthetic evidence ineligible." src="assets/diagrams/model-lifecycle.light.svg">
</picture>

A registered challenger must be evaluated on appropriate empirical evidence, with a content-addressed evaluation artifact bound to one recorded final-holdout opening, validated risk and calibration, compliance and signed human approval. Do not treat passing unit tests or synthetic comparisons as promotion evidence.

The first empirical study is blocked by permission, data coverage, cutoff and cost provenance, and independent validation. The first production decision has additional controls. See [champion-challenger](champion_challenger.md), [approvals](approvals.md) and [roadmap](roadmap.md).

## Research terminal

`python -m crowdquant.terminal` regenerates `docs/terminal/index.html`, an offline page for exploring the synthetic world event by event: price paths, simulated lots, settlement sensitivity under keyed fill draws, correlated inventory risk scenarios, the experiment registry and research figures. Open it directly in a browser; it makes no network requests. It is a diagnostic view of synthetic data and labelled as such. Regenerate it after any change to the experiment registry or research figures (CI checks that it is current).
