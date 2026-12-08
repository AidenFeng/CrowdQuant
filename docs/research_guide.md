# Illustrated research guide

[Home](../README.md) · [Methodology](research_methodology.md) · [Deployment](deployment_guide.md)

## 01 / The market as a finite-horizon system

CrowdQuant studies the secondary ticket market for electronic music events, initially in NYC. A ticket is a perishable entitlement to attend a particular event, not a stock in an artist or a financial option. Its resale opportunity may disappear before its consumption value does.

The research unit is an event, ticket tier, market and observation time. An artist may appear in many events; a venue, tier, delivery rule or cutoff can change the economics. No universal midnight or 12:30 a.m. deadline is assumed.

| State | What can be observed | What remains uncertain |
| --- | --- | --- |
| Open market | Visible bid and ask, depth, quote updates | Hidden orders, matching priority, actual fills |
| Approaching cutoff | Time remaining under cutoff evidence, changes in displayed liquidity | Future cutoff revisions, fulfillment risk |
| Trading closed | Evidence of closure or an interval containing it | Final transactions between observations |
| After event | Own receipts and permissioned settlement records, when available | Unobserved transactions and market-wide realized P&L |

Let the remaining executable horizon be **τ = T_eff(t) − t**, where T_eff(t) is the buffered effective trading deadline supported by information available at decision time t. Later cutoff evidence may refine labels and settlement, never retroactively alter the information that was available to a decision.

## 02 / What can transfer from finance?

| Financial research concept | Useful analogue | Necessary adaptation |
| --- | --- | --- |
| Limit order book | Spread, imbalance, visible depth | Do not assume exchange matching rules or interpret quote removal as a trade. |
| Derivative expiry | Time remaining, terminal risk | No replicating portfolio or no-arbitrage option price; admission utility and transfer restrictions matter. |
| Factor models | Venue, artist, time, liquidity and demand covariates | Separate event-level effects from common shocks; control availability times. |
| Optimal stopping | Buy now versus wait | Missed attendance, fees, delivery and personal reservation price enter the objective. |
| Execution and inventory | Capital, slippage, liquidation and risk | Settlement delay, zero-recovery scenarios and capacity limits must be explicit. |

Two competing terminal hypotheses motivate the research. Supply may be repriced downward as sellers face expiry; buyer urgency and declining availability may instead produce a demand squeeze. Neither pattern is established by the researcher's exploratory observations.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/terminal-regimes.dark.svg">
  <img alt="Two illustrative trajectories approaching the cutoff: declining quotes in a liquidation hypothesis and rising quotes in a demand squeeze hypothesis. Neither is measured market data." src="assets/diagrams/terminal-regimes.light.svg">
</picture>

The [terminal regimes note](../research/notes/001_terminal_regimes.md) records both, including limitations.

## 03 / Research strategy hypotheses

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/strategy-hypotheses.dark.svg">
  <img alt="Conceptual diagrams of passive market making, directional inventory trading, distressed ticket purchase and terminal inventory optimization; no real trades or price observations." src="assets/diagrams/strategy-hypotheses.light.svg">
</picture>

These four strategies are distinct hypotheses, not recommendations or implemented live trading strategies. Passive market making requires verified queue and fill mechanics; directional inventory requires explicit costs and expiry constraints; distressed purchase is a consumer decision; terminal inventory optimization is a simulated risk-control problem.

## 04 / Three prices, three decisions

| Quantity | Definition | Role |
| --- | --- | --- |
| Quote-based reference | Conditional distribution of future observable market prices | Forecast research; not a verified transaction value. |
| Executable all-in purchase cost | Ask plus supported buyer charges, conditional on availability and fulfillment | Consumer decision; price is not a guarantee of execution. |
| Reservation price | Maximum personal willingness to pay for admission | Consumer utility; varies by person, time and alternatives. |

A low quote is not automatically a mispricing. A high quoted spread is not an achievable profit. Seller net proceeds, buyer costs and released cash must be tracked independently.

## 05 / How a market observation becomes a dataset

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/data-pipeline.dark.svg">
  <img alt="Observe, validate, append, construct a point-in-time panel, replay and evaluate, and record. Evidence classes are separated." src="assets/diagrams/data-pipeline.light.svg">
</picture>

**Read the diagram from left to right.** Raw observations remain distinct from derived features and future labels. Provenance, evidence class and availability time are recorded before evaluation. Missing, empty, closed and one-sided books have different meanings; they cannot be silently replaced with two-sided prices.

Current adapters support fictional data, field observations and a permission-gated historical import path. Live data access is disabled. See [data architecture](architecture.md), [schema](data_contract.md) and [feasibility](market_feasibility.md).

## 06 / The scientific loop

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/research-workflow.dark.svg">
  <img alt="Research observations and literature feed hypotheses, then a registered protocol, experiment execution, recorded outcome and new questions." src="assets/diagrams/research-workflow.light.svg">
</picture>

A scientific claim begins with a falsifiable hypothesis, not a profitable-looking chart. Before running a study, freeze the dataset hash, target, time split, metrics, baseline, risk assumptions and decision thresholds. Retain failures and rejected candidates. Separate exploratory development from the final holdout.

The [methodology guide](research_methodology.md) explains the evaluation and replay protocols, including why the first synthetic forecasting and inventory results do not establish an edge.

## 07 / From research model to controlled decision

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/model-lifecycle.dark.svg">
  <img alt="Experimental, candidate, challenger, champion and retired model states; evidence and signed approval gate promotion." src="assets/diagrams/model-lifecycle.light.svg">
</picture>

The model registry is not a deployment service. Synthetic evidence is ineligible for empirical promotion. A favorable comparison is insufficient: the registered evaluation artifact, uncertainty, calibration, risk, compliance and independent human approval must all be considered. The gate also requires the evaluation to be scored on exactly the events of one recorded final-holdout opening (PR #36, pending review); this does not prove that no unrecorded evaluation happened.

No production champion or live order path is authorized.

## 08 / Research and engineering advance in parallel

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/parallel-workstreams.dark.svg">
  <img alt="Academic research and production engineering converge at registered experiments, reproducible evidence and human-reviewed changes." src="assets/diagrams/parallel-workstreams.light.svg">
</picture>

Research work: permission and feasibility, prospective observations, hypotheses, baselines, controlled tests and negative results.

Engineering work: schemas, replay, validation, deterministic reports, signed task orchestration and compute benchmarks.

The two tracks meet at versioned datasets, reproducible experiments and reviewed changes. The engineering system can be ready for offline use long before a market hypothesis has been established.

Continue with the [methodology](research_methodology.md), [roadmap](roadmap.md) or [deployment guide](deployment_guide.md).
