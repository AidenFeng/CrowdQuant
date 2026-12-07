# Heavy-tail false verdicts in champion-challenger comparison

Issues #22, #31 and #34 (item 3). Script: `heavy_tail_study.py`. Results: `heavy_tail_study.json` (2,000 trials per cell, `n_boot` 1000, one cluster per event, nominal 5% two-sided, so 2.5% per direction). Run on the Mac mini, 2026-12-07, about 7 minutes on 10 processes:

```sh
PYTHONPATH=. python3 research/validation/heavy_tail_study.py --trials 2000 --workers 10 > research/validation/heavy_tail_study.json
```

Synthetic per-event differences only. This describes the test statistic, not any market.

## Question

The #22 validation recorded an 8.0% two-sided false-verdict rate for log-normal per-event effects at 30 events (400 trials). Is it real, in which direction, and does it shrink with more events or a different rule?

## Findings without a remedy (`tail_rule=False`)

| Null scenario | Events | False "better" | False "worse" |
|---|---:|---:|---:|
| Symmetric | 30 | 2.9% | 2.7% |
| Log-normal σ=1, challenger occasionally much worse | 30 | **5.4%** (4.5–6.4) | 1.2% |
| same | 60 | **5.2%** (4.3–6.2) | 2.1% |
| same | 90 | 4.0% (3.2–4.9) | 2.1% |
| same | 150 | 4.4% (3.5–5.3) | 2.3% |
| Log-normal σ=1.5, same direction | 60 | **9.1%** | 1.1% |
| Log-normal σ=1, challenger occasionally much better | 30 | 1.2% | **5.3%** |

Brackets are Wilson 95% intervals. The excess is real and one-directional. The interval errs toward the side opposite the long tail: a sample that has not yet seen the rare large differences has a mean and standard error that are both too small, and the bootstrap cannot resample values it never saw. For promotion this is the dangerous direction: a challenger with rare large failures looks better than it is. More events help slowly; a fixed minimum of 45 events (the remedy proposed in #31) would not reach the nominal level.

## Remedy implemented (`tail_rule`, default and required by the gate)

When the sample skewness of any challenger's cluster-level differences exceeds 1, test at `alpha × 0.2` and require at least 60 events. Exploratory runs (1,000 trials) showed why a skewness trigger can work: even in the null samples that produced a false "better", the median sample skewness was 1.3 at 30 events and 1.8 or more at 60 events, and with a threshold of 1 no false "better" went unflagged from 60 events on.

| Scenario | Events | False "better" with rule | Refused as too small |
|---|---:|---:|---:|
| Log-normal σ=1 | 30 | 1.7% | 94% |
| Log-normal σ=1 | 60 | 2.1% (1.5–2.8) | 0% |
| Log-normal σ=1 | 90 | 1.4% | 0% |
| Log-normal σ=1 | 150 | 1.2% | 0% |
| Log-normal σ=1.5 | 60 | **3.9%** (3.1–4.8) | 0% |
| Log-normal σ=1.5 | 90 | **3.7%** (2.9–4.6) | 0% |
| Log-normal σ=1.5 | 150 | 2.5% | 0% |
| Symmetric | 30–150 | unchanged (2.4–2.9%) | 2% at 30 |

Power for a true 0.5 SD improvement:

| Noise | Events | Without rule | With rule |
|---|---:|---:|---:|
| Symmetric | 30 / 60 | 77% / 97% | 75% / 97% |
| Skewed (exponential) | 30 / 60 / 90 / 150 | 52% / 85% / 96% / 99.9% | 14% / 64% / 85% / 98.7% |

## Conclusions and limitations

- The #22 residual is fixed for moderate tails (σ=1) from 60 events.
- **Negative result:** for heavier tails (σ=1.5) the false "better" rate remains about 1.5 times nominal up to 90 events. No data-driven rule tested here removes it, because a sample can miss the tail entirely. Experiments expecting rare large errors (for example sell-outs or cancellations) should register at least 150 events or a positive margin.
- The rule costs power when real improvements come with skewed noise. That is the intended trade-off for a promotion decision; it is a recommendation input, not a replacement for the shadow run and human approval.
- Variance-stabilizing transforms were not adopted: per-event differences take both signs, and a transform would change the estimand (mean MAE difference) that the gate reports.
- One cluster per event. With clustered data, the rule applies to cluster-level means, and the effective sample size is the number of clusters.
- `compare_simulation.json` was produced before the rule (method `cluster_bootstrap_t`) and is kept unchanged as the historical record.
