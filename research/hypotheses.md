# Hypothesis registry

Status of all hypotheses: proposed, not empirically validated. See charter and Research Note 001 for definitions and tests.

| ID | Hypothesis |
|---|---|
| H001 | Prices exhibit conditional time-to-event effects. |
| H002 | Book imbalance predicts short-horizon price direction. |
| H003 | Lower depth increases price sensitivity to order flow. |
| H004 | Artist-specific historical premiums persist. |
| H005 | Venues have incremental pricing effects. |
| H006 | Sellout status changes price lifecycles. |
| H007 | Competing events affect demand. |
| H008 | Liquidity regimes change near deadlines. |
| H009 | Similar artists exhibit demand substitution. |
| H010 | Optimized waiting outperforms immediate purchase under utility costs. |
| H011 | Time-to-cutoff improves prediction beyond time-to-event. |
| H012 | Terminal price dynamics are asymmetric and regime-dependent. |
| H013 | Weather and competing events add predictive information. |
| H014 | Consumer urgency changes willingness to pay near cutoff. |
| H015 | Imbalance and order arrival rates predict short-horizon prices. |
| H016 | Some candidate strategies retain positive net value after fees and expiry losses. |
| H017 | Inventory-aware liquidity provision outperforms fixed spreads under risk constraints. |
| H018 | Delayed inventory exit has conditional value only in particular regimes. |

## Legacy charter crosswalk

The imported charter retains its original short IDs (H01–H06); these are a separate legacy namespace and must not be equated by numeric suffix with H001–H018. H01 maps to H001/H012; H02 to H002/H015; H03 to H003; H04 to H004/H005; H05 is retained as H019; H06 maps to H010. The registry is canonical for new experiments.

| ID | Additional hypothesis |
|---|---|
| H019 | With verified outcome labels, limit-order fill risk is estimable; otherwise report scenario bounds. |

## Capital and settlement hypotheses (added 2026-12-07)

Motivated by EXP-0002, where payout lock-up rejected 124 to 296 simulated inventory orders at a $150 budget. That was a synthetic result, so these are proposed and untested.

| ID | Hypothesis | Proposed test and falsification criterion |
|---|---|---|
| H020 | **Capital efficiency.** Net value of inventory strategies per dollar-day of committed capital is negative or indistinguishable from zero once settlement lock-up and outstanding offer authorizations are counted, even where per-trade margins are positive. | Report net P&L divided by time-weighted committed capital (open inventory cost + locked proceeds + outstanding offer authorizations), by regime and budget, with event-clustered intervals. Falsified if the lower confidence bound of return on committed capital is positive under conservative execution and fee assumptions on authorized or own-transaction data. |
| H021 | **Settlement latency.** The delay between sale and usable proceeds (and between purchase and verified delivery) is event- and provider-dependent and materially changes feasible inventory turnover and expiry exposure. | Record sale, delivery and payout timestamps from own transaction records; estimate the distribution of payout and delivery delays by provider and time-to-event; rerun replay with the empirical delay distribution versus the 48-hour documented assumption. Falsified if delays are approximately constant across providers and events and turnover is insensitive to the observed range. |

## Finite-horizon fair value (added 2026-12-08)

Motivated by Research Note 001 (zero recovery at the effective cutoff) and the charter's M4 model family. Registered with EXP-0004 (analytical model on synthetic data); proposed and untested on market data.

| ID | Hypothesis | Proposed test and falsification criterion |
|---|---|---|
| H022 | **Sell when the finite-horizon value falls below the bid.** For a holder of one ticket, the finite-horizon continuation value (expected value of optimal later liquidation, with expiry recovery at the cutoff) falls below the current bid net of seller fee near the cutoff, and immediate sale is then optimal; a rule that sells when a point-in-time estimate of that continuation value is at or below the net bid does at least as well as fixed-time sale rules. | Compute the continuation value by backward induction from point-in-time estimates; compare realized net proceeds of the rule with selling immediately, at a fixed time before the cutoff and at the last snapshot, with event-clustered intervals. Falsified if the rule's realized net proceeds are below any fixed-time benchmark with the 95% interval excluding zero. On market data this requires verified fills and fees (H019); EXP-0004 tests it on synthetic data only. |
