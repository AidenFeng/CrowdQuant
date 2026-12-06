# CrowdQuant Research | Research Note 001
## Terminal Price Regimes and Inventory-Based Liquidity Provision

**Version:** 0.1 | **Date:** December 5, 2026 | **Status:** Research proposal; no empirical validation

**Parent document:** Research Charter v0.1. This note extends the research mandate from personal purchase optimization to the feasibility of inventory-based trading and liquidity provision in a finite-horizon secondary ticket market.

## 1. Research motivation and participant observation

The researcher regularly attends electronic music events and participates in the secondary ticket market as a consumer. These experiences provide an exploratory view of the decision process: monitoring available tickets, balancing the desire to attend against the cost of purchasing, waiting for better prices, and responding to a closing trading window while traveling to a venue.

The researcher reports substantial heterogeneity across DJs, venues, dates, weather conditions, and competing events. In some cases, tickets for well-known DJs became available for approximately $37 or even the low $20s shortly before the trading cutoff. In other cases, the researcher observed substantial visible purchase requests, increasing prices, and rapidly disappearing high-priced listings near the cutoff. Some events appeared to stop trading around 12:30 a.m., whereas other events appeared to have different deadlines.

These are retrospective, self-reported field observations, not verified trades, representative samples, or established causal effects. They motivate a prospective field log that records timestamps, event and ticket identifiers, visible quantities, quoted versus executed prices, weather and competition, the researcher's willingness to pay, travel status, and actual purchase decisions. Record non-purchases and contrary observations as well. Do not infer the intentions of other market participants from quotes alone.

## 2. Conceptual framework

A ticket is a perishable consumption entitlement, not a conventional financial option. Its resale value on a given venue may disappear when trading closes, although its admission utility can survive that deadline. A low price is not evidence of mispricing; it may represent rational compensation for inventory expiry and lack of buyers. Conversely, last-minute demand can raise prices as consumers lose the option to wait. These mechanisms resemble distressed liquidation and liquidity squeezes, but not literal option moneyness or short covering.

Define the remaining executable trading horizon as tau = T_eff - t, where T_eff is the earliest applicable verified resale, transfer, or fulfillment deadline after an operational safety buffer. Record door opening, set times, last admission, platform buy and sell cutoffs, provider transfer cutoff, and fulfillment deadlines separately. Preserve source, time zone, observation time, confidence, and revision history. Use explicit unknown values; never assume a universal midnight or 12:30 a.m. cutoff. If only last-open and first-closed observations are available, retain an interval-censored cutoff. Do not use retrospectively learned cutoffs as real-time features.

| Candidate regime | Observable signature | Research interpretation |
|---|---|---|
| Balanced | Moderate depth and relatively stable quotes | Baseline liquidity state |
| Terminal liquidation | Increasing supply or downward repricing, weak demand | Seller urgency and expiry exposure |
| Terminal demand squeeze | Rising executable bids, declining supply, rapid verified fills | Buyer urgency and scarcity |
| No liquidity | Empty book, stale quotes, or no verified demand | Potentially unrecoverable inventory |

The regimes are latent hypotheses; disappearance of a listing is not proof of a trade. Use time-conditioned transition probabilities, calibrated uncertainty, and an abstention state rather than forcing every event into one regime.

## 3. New hypotheses and tests

| ID | Hypothesis | Proposed test |
|---|---|---|
| H011 | Time-to-cutoff explains terminal price behavior beyond time-to-doors. | Compare nested out-of-sample models with verified deadlines. |
| H012 | Terminal price dynamics are asymmetric across demand and supply regimes. | Quantile regressions with time-by-imbalance interactions. |
| H013 | Weather and simultaneous substitute events explain incremental variation. | Matched event comparisons, forecast-vintage features, DJ and venue controls. |
| H014 | Consumer willingness to pay increases as waiting opportunities disappear in high-demand events. | Prospective diary and anonymized authorized bid histories; distinguish association from causation. |
| H015 | Book imbalance and quote arrival rates predict near-term executable prices. | Compare against last quote and time-only baselines at fixed horizons. |
| H016 | Inventory-based strategies retain positive net value after fees and failed liquidation. | Conservative event-driven simulation, held-out weeks and event-clustered uncertainty. |
| H017 | Inventory-aware quoting dominates fixed-spread quoting under expiry risk. | Compare equal-capital policies under multiple execution assumptions. |
| H018 | Delaying resale of owned inventory has conditional value only in selected regimes. | Compare immediate legitimate resale with delayed resale, incorporating unsold losses and capacity. |

## 4. Model transferability and research design

Use Sweeting (2012) as the perishable-goods economics baseline and Avellaneda and Stoikov (2008) as the inventory-aware market-making benchmark. The financial benchmark assumes a more continuous market, modeled order arrival rates, and an asset with a terminal mark. In tickets, arrival intensities can be strongly time- and event-dependent, inventory is integer-valued and nonfungible across ticket tiers, shorting may be infeasible, and unsold commercial inventory may have zero recoverable resale value. Settlement, ticket eligibility, and transfer delays must be modeled explicitly.

Start with a hierarchical quantile model for executable price, a calibrated regime classifier, and competing-risk survival models for sale, cancellation, and expiry. If only quote snapshots are available, report quote-based bounds rather than labeling cancellations as executions. A later extension can use a finite-horizon Markov decision process with cash, owned and deliverable inventory, outstanding commitments, remaining time, fee schedule, and latent regime probabilities as state variables. Restrict actions to permitted, genuine orders and no-action alternatives. No short sales, artificial scarcity, deceptive orders, self-trades, or bypassing platform restrictions.

## 5. Inventory economics and simulation

For one ticket, define acquisition cost C as the actual all-in buyer payment, and S as the net seller payout. Round-trip profit is S - C if sold; otherwise the loss is C minus any verified recoverable value. Do not double-count buyer fees when displayed prices already include them. CrowdVolt documents separate buyer and seller fees; the researcher's $5 observation is not a verified universal fee schedule.

For a simplified zero-recovery illustration, expected profit = p * S - C, and break-even resale probability = C / S. Example: $60 listing acquisition plus assumed $5 buyer fee gives C = $65; a $90 resale listing less assumed $5 seller fee gives S = $85. The break-even sale probability is 76.47%; at 80% it yields only $3 expected profit before other costs; at 70% it loses $5. This is a hypothetical example, not a trading recommendation or measured edge. Include refunds, reversals, taxes, settlement delays, license costs, and correlated inventory loss in extended tests.

Research policy families: immediate purchase for personal use (separate objective), fixed-spread inventory provision, directional inventory trading, and inventory-aware dynamic liquidation. Evaluate all in paper trading first, with executable quotes, realistic fill bounds, conservative latency, no look-ahead, inventory constraints, and zero recovery at effective expiry unless independently justified. Report net P&L, capital at risk, sell-through, expired inventory, worst-week loss, drawdown, tail loss, fill calibration, and performance by regime. A high win rate is not sufficient. Estimate uncertainty by event/week clusters rather than treating every quote as independent.

## 6. Implementation and governance

Phase 0: verify event-specific deadlines, price display conventions, ticket ownership and relisting eligibility, authorized data access, matching semantics, and transaction records. CrowdVolt states that eligible held tickets can be relisted, but that does not establish approval for bulk commercial trading or automated execution.

Phase 1: build an immutable timestamped market dataset and prospective field diary. Cover all accessible eligible events in the chosen universe, including illiquid and unsuccessful events. Record missing data, quote age, ticket tier and delivery state. Start with lawful, authorized collection.

Phase 2: conduct walk-forward, event-grouped research. Hold out future weeks and DJs/venues where feasible. Freeze the test set; compare simple baselines and challengers, document negative results and correct for repeated testing. Recalibrate weekly as new completed events become available. Retain feature definitions, data versions, code commits, model cards, and rollback records.

Phase 3: paper-trade inventory policies and stress test correlated liquidation, no buyers, fee changes, cancellations, cutoff errors, stale data, and delivery failures. A policy must survive conservative assumptions before any consideration of commercial deployment.

Live commercial activity is outside the current research authorization. New York reseller licensing and ticket-purchasing software rules, platform permissions, original ticket terms, and any applicable employment or immigration authorization must be reviewed before implementation. No live automated trading is enabled or assumed by this note.

## References

- Sweeting, A. (2012). Dynamic Pricing Behavior in Perishable Goods Markets: Evidence from Secondary Markets for Major League Baseball Tickets. *Journal of Political Economy*, 120(6), 1133–1172. https://doi.org/10.1086/669254
- Avellaneda, M., & Stoikov, S. (2008). High-frequency trading in a limit order book. *Quantitative Finance*, 8(3), 217–224. https://doi.org/10.1080/14697680701381228
- CrowdVolt Help Center. How do fees work? https://www.crowdvolt.com/help_center/general/fees-work-how
- CrowdVolt Help Center. Buying held tickets. https://www.crowdvolt.com/help_center/general/buying-held-tickets
- CrowdVolt. Ticket resale and transfer options. https://www.crowdvolt.com/blog/how-to-sell-dice-tickets
- New York Arts and Cultural Affairs Law, Sections 25.03, 25.13 and 25.24. https://www.nysenate.gov/legislation/laws/ACA/25.03 ; https://www.nysenate.gov/legislation/laws/ACA/25.13 ; https://www.nysenate.gov/legislation/laws/ACA/25.24

**Decision log:** The research scope is expanded to include terminal regime modeling and inventory-based trading feasibility. The field observations are qualitative; the proposed model families, regime definitions, and simulation assumptions are provisional. Actual event-level cutoff data, fee schedules, authorized market access and commercial trading eligibility remain unresolved. No live data collection, backtesting, or execution has been performed.
