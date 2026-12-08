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

## Consumer execution hypothesis (added 2026-12-08, EXP-0005)

Proposed and untested on market data. EXP-0005 tests it only in an analytical model and a synthetic simulation.

| ID | Hypothesis | Proposed test and falsification criterion |
|---|---|---|
| H023 | **Execution uncertainty and consumer timing.** When fills are uncertain (fill probability below one, latency, liquidity that can disappear near the cutoff), the optimal reservation price is higher and buying earlier is optimal; a "buy within X hours" rule tuned to perfect fills under-acquires near the cutoff. | Solve the finite-horizon stopping problem by dynamic programming and compare it with the window rule on common random numbers (EXP-0005). Falsified in the model if the reservation boundary rises with q in more than 5% of comparisons, or if the tuned window rule acquires at least 5 points less often than the optimal policy (CI excluding zero) in fewer than 7 of 27 preregistered cells. Empirically, falsified if own-transaction records of attempted purchases (H019) show fill rates near one up to the cutoff, or no gain from earlier, higher reservation prices. |
