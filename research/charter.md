# CrowdQuant Research

Financial Microstructure in Finite-Horizon Ticket Markets

Research Charter & Implementation Protocol | v0.1 | 2026-12-05

Status: Research design. No empirical dataset has been obtained, and automated collection or trading has not been deployed. Initial scope: the NYC secondary EDM ticket market, with CrowdVolt as the first research platform.

## 01 / Research Thesis

Research question: Which traditional financial market microstructure, asset pricing, and optimal execution principles remain valid in an illiquid, finite-horizon, consumption-driven secondary ticket market, and which require adaptation?

The unit of analysis is event × ticket tier × venue/market × time, not the DJ as an individual stock. Artist identity is a shared feature across events; ticket tiers, admission restrictions, and delivery methods determine substitutability.

Intended contributions: construct a reproducible event lifecycle panel; quantify the transferability and failure conditions of financial signals; and develop a personal ticket purchase decision system incorporating predictive uncertainty and execution risk. These are research objectives, not established findings.

## Parallel Workstreams

| Academic research | Production engineering |
| --- | --- |
| Literature review, theory, falsifiable hypotheses | Authorized data ingestion, versioned raw data |
| Factor research, statistical inference, out-of-sample validation | Feature store, forecasting, model registry, backtesting |
| Negative results, robustness, research paper and appendices | Read-only dashboard, simulated orders, controlled execution |

## Design Principles

Document data and market rules before modeling; separate forecasting from decision-making; simulate before considering platform-authorized live orders. Prioritize personal consumer utility and purchase costs, not ticket hoarding or circumvention of purchase limits.

# 02 / Theory & Transferability

| Financial concept | Transferable elements | Ticket-market adaptations |
| --- | --- | --- |
| Limit order book | Bid/ask, spread, depth, imbalance | Sellers may choose to accept bids; priority and matching rules are unverified. Do not assume a continuous double auction. |
| Futures / options expiry | Finite horizon, time remaining | Tickets are not financial derivatives and lack replicable cash flows. No direct no-arbitrage or Black-Scholes valuation. |
| Asset pricing | Cross-sectional factors, liquidity premiums | Consumer utility, face value, venue, ticket tier, and sellout status; no assumed standard risk premium. |
| Price impact / OFI | Order changes and short-term quote movements | Snapshots reveal net changes only. Separate cancellations from trades; do not infer causality from association. |
| Optimal execution | Waiting cost, fill probability, execution benchmarks | Missed-event utility loss, delivery and fee risks; trading may close before the event. |
| Portfolio optimization | Budgets, constraints, substitution, risk | Scheduling conflicts, personal preferences, and ticket quantities; not a mean-variance investment portfolio. |

## Three Distinct Price Concepts

Market fair value: a reference transaction price distribution conditional on market state; without trades, label it a quote-based reference instead. Executable cost: available purchase price including fees, quantity, and delivery constraints. Personal reservation price: the user's maximum willingness to pay, distinct from market fair value.

## Finite-Horizon Boundary Conditions

Let τ = T_cutoff − t, where T_cutoff is the last eligible trading or admission time. As τ decreases, supply may surge or scarcity may cause price spikes. Admission rights expire at the applicable cutoff, but observable quotes need not converge to zero beforehand.

## Economic Interpretation

Seller inventory decay, the buyer's option to wait, scarcity, heterogeneous willingness to pay, and search costs coexist. Interact time effects with supply-demand regimes rather than imposing a common monotonic decay curve on all events.

# 03 / Data & Identification

## Research Universe and Sampling

Initially target all relevant NYC events with authorized data access. If resources are limited, predefine a popular-venue subset by historical event frequency and data coverage, retaining a random or stratified comparison group. Record events with no quotes, sellouts, cancellations, rescheduling, and delisting; avoid selecting only popular or surviving listings. Venue coverage, sampling frequency, and API permissions remain unverified.

| Data layer | Minimum fields / quality controls |
| --- | --- |
| Event & tier | event_id, tier_id, DJ/lineup, venue, local time zone, start/cutoff, face value, ticket restrictions |
| Quote snapshots | observed_at_utc, source_timestamp (if available), bid/ask levels, qty, currency, fee basis, availability |
| Trades / outcomes | trade_id, execution price, quantity, timestamp, cancellation/delivery status; label trades only with reliable evidence |
| External features | Primary-market sellout, public artist popularity, holidays, weather forecasts, competing events; store first-known timestamps |
| Provenance | Source, permission, collection timestamp, schema_version, missing/stale flags, raw record hash |

## Data Availability and Identification

L1: best bid/ask. L2: aggregated depth. L3: actual order/trade events. Verify authorized data granularity before choosing models. Without trades or order identifiers, do not interpret disappearing quotes as fills or claim to estimate true queue position or transaction volume. Restrict analysis to quote changes and scenario-based fill ranges.

Continuous collection is a target, not a current capability. Set frequency according to permissions, market updates, and rate limits. Do not impute missing values as zero or treat stale quotes as executable. Archive all events with raw records and point-in-time features.

## Platform Facts and Open Questions

CrowdVolt's help center describes the bid-ask mechanism, charges when sellers accept bids, and fee conventions. Public API availability, full depth, trade history, queue priority, and automation permissions remain open questions. Use authorized sources only; do not bypass CAPTCHAs, rate limits, or purchase limits. Avoid retaining unnecessary personal identifiers.

# 04 / Empirical Research Agenda

| ID / Hypothesis (untested) | Experiment and falsification criteria |
| --- | --- |
| H01: Time decay is regime-dependent | Regress log(ask/face value) on splines of τ, sellout status, and interactions; cluster by event. Test whether slopes differ across supply-demand regimes. |
| H02: Order imbalance predicts short-term prices | Test OBI and identifiable OFI against executable-price changes over 1/6/24 hours; compare with persistence and time-only models. |
| H03: Depth moderates price movements | Test OFI × inverse depth; stratify by liquidity, distinguish association from causality, and exclude unobservable trades. |
| H04: Artist and venue information transfers across events | Compare hierarchical models and categorical features with event-specific and market-wide baselines; hold out artists and venues. |
| H05: Limit-order fill risk is estimable | With reliable outcomes, use discrete-time hazard / competing risks models for fills, cancellations, and expiry. Otherwise use scenario simulations only. |
| H06: Dynamic decisions outperform simple rules | Compare immediate purchase, fixed-discount bids, time rules, and dynamic policies; include fees, missed purchases, and delivery risk. |

## Experimental Protocol (Proposed Preregistration)

Group by event and use chronological walk-forward splits. Train only on labels available at the time, purge overlapping prediction windows, and prevent event leakage into test sets. Reserve an untouched final test period and hold out artists/venues. Treat events, not individual snapshots, as the primary independent sampling units.

Metrics: price MAE, quantile pinball loss, interval coverage and width, directional accuracy. Evaluate fill Brier score, calibration, and timing error only with genuine outcomes. Decision metrics: all-in cost, acquisition rate, missed-event loss, and utility under identical preferences. Quantify uncertainty with event-block bootstrap and control multiple testing in factor discovery.

## Model Priorities

M0: current ask / historical lifecycle median; M1: hierarchical regression and time splines; M2: CatBoost/LightGBM quantile models; M3: validated fill-risk models; M4: dynamic programming or finite-horizon optimal stopping. Complexity must demonstrate incremental value over M0/M1.

# 05 / Decision & Continuous Learning

## Decision Engine: Finite-Horizon Optimal Stopping

State s includes τ, quotes, supply-demand conditions, predictive distributions, outstanding orders, willingness to pay, and budget. Actions include buying now, waiting, adjusting a limit bid, or abandoning the purchase. Maximize expected consumer utility: V(s) = max_a E[u(s,a) + V(s_next)]. At the cutoff, an unfilled purchase takes the explicitly specified outside-option utility (or missed-event loss).

Basket constraints include event preferences, fees, acquired tickets, worst-case spend across all outstanding orders, and card authorization holds. Prevent scheduling conflicts, duplicate purchases, and excess quantity. Live actions default to manual confirmation; automated execution is conditional on platform permission and user authorization, with budget, quantity, expiry, and circuit-breaker controls.

## Continuous Research Loop

| Proposed cadence / trigger | System actions and audit outputs |
| --- | --- |
| Continuous / permitted frequency | Append raw market data, monitor quality and outages, update features and predictions. |
| After each event | Finalize observable labels, archive the lifecycle, analyze errors and trade/cancellation evidence. |
| Weekly | Retrain candidate models, monitor regime-specific drift, run out-of-sample tests, and generate a research report. |
| Monthly / drift trigger | Reassess features, model families, and training windows; propose reproducible experiments without rewriting production rules. |
| Model promotion | Champion/challenger comparison against prespecified metrics, sample size, robustness and risk gates; approve before switching and roll back on failure. |

Initially automate only data updates and candidate parameter training. A research agent proposes structural changes for isolated validation. Preregister performance thresholds and minimum independent event counts after the data audit, avoiding arbitrary or retrospective tuning. Production versions must be fixed and reproducible. Agents cannot independently change trading permissions, budgets, or risk controls.

## Agent Responsibilities and Boundaries

The research agent reviews literature, proposes hypotheses, invokes research tools, and maintains logs. The deterministic training pipeline fits and scores models and produces evidence. The model registry manages versions and rollback. Record code commit, data version, parameters, sample period, metrics, and promotion approval for every new model.

# 06 / Implementation & Research Record

## Milestones and Acceptance Gates

| Phase | Deliverables and exit criteria |
| --- | --- |
| P0 / Feasibility | Market rules, permissions, real-page and field audit; identify observable L1/L2/L3 data. |
| P1 / Data | Event registry, authorized ingestion, immutable raw storage, missingness and latency monitoring, replayability. |
| P2 / Research | Lifecycle EDA, preregistered H01–H04, baselines and out-of-sample evaluation; retain negative results. |
| P3 / Decision | Forecast intervals, simulated orders, fees and risk, basket recommendations; disclose limited trade evidence. |
| P4 / Evolution | Scheduled training, model registry, weekly reports, champion/challenger and rollback; approval before deployment. |

## Proposed Git Research Assets

research/charter.md · literature.md · hypotheses/ · experiments/ · weekly_reports/ · model_cards/ · decisions/; src/ingestion/ · features/ · models/ · backtest/ · execution/; data/manifest/ and tests/. Do not commit raw data or credentials to a public repository.

## Experiment Record Template

Experiment ID | Date | Hypothesis | Data version/time range | Independent event count | Baseline | Features and model | Split design | Results and confidence intervals | Failures/biases | Decision | Commit/model_id | Next steps.

## Decision Log · v0.1

D001: Prioritize consumer purchase utility. D002: Maintain parallel academic and engineering workstreams. D003: Verify data and permissions before training; distinguish quotes from trades. D004: Evaluate candidate models weekly, with separate authorization for deployment and live trades. These are initial proposals pending user confirmation.

## Core Literature and Platform Sources

Sweeting (2012), JPE. Dynamic Pricing Behavior in Perishable Goods Markets. https://doi.org/10.1086/669254

Cont, Kukanov & Stoikov (2014), Journal of Financial Econometrics. The Price Impact of Order Book Events. https://doi.org/10.1093/jjfinec/nbt003

Gould & Bonart (2015), preprint. Queue Imbalance as a One-Tick-Ahead Price Predictor. https://arxiv.org/abs/1512.03492

Lo, MacKinlay & Zhang (2002), JFE. Econometric Models of Limit-Order Executions. https://www.nber.org/papers/w6257

Leslie & Sorensen (2014), REStud. Resale and Rent-Seeking. https://doi.org/10.1093/restud/rdt033

CrowdVolt Help Center (accessed 2026-12-05): https://www.crowdvolt.com/help_center — bid-ask mechanism, fees, and offer authorization.
