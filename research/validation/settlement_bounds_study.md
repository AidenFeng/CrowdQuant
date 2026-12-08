# Settlement sensitivity to interval-censored cutoffs

Issue #14. Script: `settlement_bounds_study.py`. Results: `settlement_bounds_study.json`. Run on the Mac mini, 2026-12-07, base revision `f97fddd` plus this change, about 90 seconds on one process:

```sh
PYTHONPATH=. python3 research/validation/settlement_bounds_study.py > research/validation/settlement_bounds_study.json
PYTHONPATH=. python3 research/validation/settlement_bounds_study.py --closure-observation latent \
    > research/validation/settlement_bounds_study_latent.json
```

Revised after the independent model validation of PR #40 (decision-path invariance). The observed-closure results below were re-run and are byte-identical to the first version; the latent-closure run is new.

**Synthetic data only.** The quotes, cutoffs and censoring intervals are generated. These numbers describe the replay and the synthetic generator, not any real electronic music ticket market, and are not market evidence.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../docs/assets/diagrams/cutoff-sensitivity.dark.svg">
  <img alt="Recorded synthetic cutoff sensitivity: central execution mean P&L at earliest, latest and sampled cutoff times, and mean within-seed scenario ranges for three execution assumptions. Earliest is not a worst-case bound." src="../../docs/assets/diagrams/cutoff-sensitivity.light.svg">
</picture>

*Figure: a visualization of the existing recorded JSON, not a new simulation or independent replication. The plotted extrema are evaluated scenario ranges, not guaranteed P&L bounds.*

## Question

The replay settles expiry at the earliest bound of the ex-post cutoff by default. When the cutoff is only known to lie in an interval, how much do simulated outcomes move between the earliest and latest bounds as the interval widens?

## Design

- World: EXP-0002 generator, 36 events, data seed 42, one GA tier per event, quotes every 15 minutes from 12 hours to 15 minutes before the true cutoff. Cost: field-report $5/$5 (unverified assumption). All three execution scenarios.
- Censoring: each event keeps its announced, exact deadline (known 14 days ahead) for decisions. The ex-post evidence is replaced by an interval of width w that contains the true cutoff at a uniform random position (censor seed 14). The interval record supersedes the announcement once the closure is observed.
- **What is held fixed, and what is not.** The decision rule and the point-in-time decision information (the announced deadline) are the same in every run. The *action path* is not: it is endogenous to the settlement time. An earlier closure expires holdings earlier, so later decision inputs (holdings, cash) and, with an observed closure, the set of decision calls differ. An earlier draft said that "decisions are identical in every run and only settlement moves"; that was wrong, and is corrected here.
- **Closure-observation mechanism (assumption).** Main results use `closure_observation='observed'`: the platform's closure is public at the simulated settlement time, the tier closes for the policy and pending orders are cancelled. The sensitivity run uses `'latent'`: the closure is not announced, the policy keeps deciding on its point-in-time information until its own buffered deadline, and orders that reach the market after the latent closure are recorded as attempted and rejected (`missed_cutoff`). Neither mechanism is verified for the platform (Phase 0, issue #3).
- **Fill draws share one random stream** in every run (no common random numbers). Changing one tier's expiry changes which draws later orders see, so part of every difference below is path dependence, not settlement. EXP-0003 separates the two with order-keyed draws.
- Widths w: 0 (exact, control), 0.25, 0.5, 1, 2, 4 and 8 hours.
- Policies: `InventoryRoundTripPolicy` at the EXP-0002 budget of $150 and at $1,000 (more positions, so more exposure to the cutoff); `ConsumerWaitPolicy` (WTP $100).
- Per width, scenario and replay (fill) seed 0 to 9: `settlement_sensitivity` at the earliest bound, the latest bound and 10 sampled cutoffs, plus a reference run at the true cutoff.

Columns: mean over the 10 fill seeds. "Range" is the mean (and maximum) over fill seeds of max minus min across all 12 settlement runs of that seed. "Differ" is the share of fill seeds whose earliest and latest runs differ.

## Inventory policy, budget $1,000 (net P&L, $)

| w (h) | Execution | True cutoff | Earliest | Latest | Sampled mean | Range (max) | Differ | Expired true / earliest | Sold latest / earliest |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | all three | -815.9 / -821.0 / -921.7 | same | same | same | 0 | 0% | | |
| 0.5 | central | -821.0 | -822.9 | -821.0 | -821.3 | 6.8 (29.2) | 30% | 4.9 / 5.1 | 7.1 / 6.9 |
| 1 | central | -821.0 | -824.4 | -821.0 | -822.1 | 9.4 (33.7) | 50% | 4.9 / 5.3 | 7.1 / 6.7 |
| 1 | pessimistic | -921.7 | -929.9 | -921.7 | -923.4 | 8.9 (85.0) | 20% | 11 / 11.1 | 1.5 / 1.4 |
| 2 | optimistic | -815.9 | -816.9 | -815.9 | -815.9 | 1.1 (10.6) | 10% | 0 / 0.1 | 21.7 / 21.6 |
| 2 | central | -821.0 | -856.0 | -821.0 | -822.8 | 39.2 (76.3) | 100% | 4.9 / 6.9 | 7.1 / 5.1 |
| 2 | pessimistic | -921.7 | -924.8 | -921.7 | -926.3 | 46.6 (93.2) | 100% | 11 / 12 | 1.5 / 0 |
| 4 | optimistic | -815.9 | **-962.2** | -815.9 | -894.8 | 153.3 (195.5) | 100% | 0 / 7.1 | 21.7 / 10.5 |
| 4 | central | -821.0 | -903.1 | -821.0 | -842.4 | 88.0 (123.5) | 100% | 4.9 / 9.5 | 7.1 / 2.5 |
| 4 | pessimistic | -921.7 | -923.0 | -921.7 | -934.2 | 54.3 (107.7) | 100% | 11 / 12 | 1.5 / 0 |
| 8 | optimistic | -815.9 | -967.9 | -815.9 | -952.9 | 173.6 (196.2) | 100% | 0 / 9 | 21.7 / 7.1 |
| 8 | central | -821.0 | -854.8 | -821.0 | -852.1 | 104.7 (176.2) | 100% | 4.9 / 8.8 | 7.1 / 2.5 |
| 8 | pessimistic | -921.7 | **-772.1** | -921.7 | -920.9 | 199.8 (294.3) | 100% | 11 / 10 | 1.5 / 0 |

Rows not shown (w ≤ 1 for optimistic, w ≤ 0.5 for pessimistic, w = 0.25 for central) are identical across all settlement runs.

## Inventory policy, EXP-0002 budget $150 (net P&L, $)

At the EXP-0002 budget the policy opens only one to three positions before losses exhaust the budget. Up to w = 2 hours no run moves at all (all 9 scenario-width cells have zero range). At w = 4 hours only the optimistic cell moves (earliest -137.3 versus true -127.4, range 11.2; central range 0.4). At w = 8 hours the ranges are 10.4, 7.4 and 9.8 for optimistic, central and pessimistic, and for central and pessimistic the earliest bound gives a *better* P&L than the true cutoff (-136.8 versus -142.4; -131.0 versus -140.8).

## Consumer policy (acquisition rate)

Optimistic and central are unchanged at every width. Pessimistic: true 0.797; earliest 0.792, 0.786 and 0.769 at w = 2, 4 and 8 hours (in any one fill seed, at most two of 36 events lost at 2 and 4 hours, up to four at 8 hours).

## Findings

1. **Nearly null up to 30 minutes.** With intervals up to 0.5 hours, the inventory P&L moves in one of 12 cells (two budgets, three scenarios, w = 0.25 and 0.5; central at $1,000 and w = 0.5), by $1.9 on average; the consumer policy never moves. The decision deadline (announced cutoff minus 15 minutes) and the liquidation window (last 2 hours) absorb narrow intervals.
2. **Large movements from 2 to 4 hours.** At w = 4 hours with a $1,000 budget, settling at the earliest bound instead of the true cutoff changes net P&L by $82 to $146 for optimistic and central execution (10% to 18% of the loss), because the deemed closure falls inside the liquidation window and turns planned sales into expiries (optimistic: 7.1 expired instead of 0).
3. **The latest bound reproduces the true cutoff in every cell.** This is a property of the generator, not of the method: quotes stop before the true cutoff, so any later settlement time cannot change anything. With real data, quotes after the true cutoff would be visible and the latest bound would not be exact.
4. **Negative result: the earliest bound is not a conservative bound on P&L, and the reported ranges are scenario extrema, not identified bounds.** An earlier deemed closure also blocks later entries. In the pessimistic $1,000 cell at w = 8 hours the earliest bound loses $150 *less* than the true cutoff, and with the $150 budget two of three cells at w = 8 hours do the same. Outcomes are not monotone in the settlement time, and sampled cutoffs can fall outside the earliest-latest interval of outcomes (pessimistic, w = 4: sampled mean -934.2 is below both bounds). The default earliest bound is a convention, not a worst case. A report should show the extrema across the bounds and sampled cutoffs actually run, and label them as such: an unsampled cutoff can produce an outcome outside them.
5. **Closure observation does not change any summary in this generator (null result).** With a latent closure, the inventory policy makes more decision calls and attempts orders after the closure (in one $1,000, w = 4 h, optimistic replay: 1,692 instead of 1,463 decision calls and 66 orders rejected as `missed_cutoff`). Yet every cell of `settlement_bounds_study_latent.json` equals the observed-closure cell. Rejected orders consume neither cash nor fill draws, and a ticket whose sale is rejected expires with the same zero recovery as one expired at an observed closure. With a positive recovery rate, or a policy that reacts to rejections, the two mechanisms could differ; neither is studied here.
6. Part of each movement is path dependence in the shared fill-draw stream (validation finding B-10): changing one tier's expiry changes the cash and the draws seen by later orders, so a single fill seed can move by more than the direct effect of that tier.

## Limitations

- One generator (exact cutoffs, quotes stopping 15 minutes before the cutoff, one tier per event), one cost scenario and one censoring layout (uniform position, one width for all events). Interval widths are illustrative, not estimates of real censoring.
- Ten fill seeds per cell; no confidence intervals are claimed. The consumer and $150 inventory results rest on few events or positions.
- Conflicting evidence (union of disagreeing bounds) is supported by `settlement_sensitivity` and covered by unit tests but not studied here.
- Decisions use the announced deadline. If only interval evidence exists, the point-in-time cutoff is unknown until the closure is observed, and the policies do not trade at all; that case is not studied.

## Independent reading note (review pending)

The same announced cutoff and policy rule do not imply identical realized decisions: settlement changes holdings, cash, pending orders and which policy calls occur. The [independent PR #40 review](https://github.com/AidenFeng/CrowdQuant/pull/40#issuecomment-7506478643) requests decision-trace tests and clarification of the closure-observation mechanism. The original study text and recorded results are retained; the figure does not resolve that finding. The earliest/latest and sampled runs provide scenario extrema only, and the uniform cutoff draw is not a calibrated probability model.

**Resolution (PR #40, commit 9a83fe6).** Decision-trace tests now assert the actual decision calls and orders. The closure-observation mechanism is explicit (`observed` by default; `latent` records attempted orders rejected after the closure), and the design and findings above were corrected accordingly. A latent-closure rerun leaves every summary unchanged (finding 5). The shared fill-draw stream remains, and EXP-0003 addresses it.
