# Forecasting evaluation

Two evaluation paths coexist.

| Path | Module | Use |
|---|---|---|
| V0 | `crowdquant/research.py` | Frozen. Reproduces EXP-0001 exactly (`tests/test_evaluation.py::test_v0_and_exp0001_unchanged`). Do not use for new claims. |
| V1 | `crowdquant/evaluation.py` | All new forecasting experiments (issue #20). |

## V1 protocol

| Aspect | Rule |
|---|---|
| Input validation | Every quote is validated; one evidence class per run |
| Features | Use the buffered effective cutoff known at the quote time (`CutoffRegistry.effective_cutoff`); rows with no known cutoff or past the decision deadline are dropped and counted |
| Labels | Future all-in ask at `horizon_minutes` (within `tolerance_minutes`), kept only if it precedes the tier's ex-post cutoff. The quote's self-reported cutoff is never used to select labels |
| Folds | Events ordered by first quote; `n_folds` equal test blocks after at least `min_train_events`; expanding window |
| Purge and embargo | A training label must end before the fold's first test quote minus `embargo_minutes` |
| Sealed holdout | The newest `holdout_events` events are excluded from every fold; evaluated only with `evaluate_holdout=True`, which should happen once, after registration |
| Models | `persistence`, `drift` (training mean return) and `ridge`; any ridge claim is made against both baselines |
| Output | Configuration and its hash, dataset hash, dropped-row counts, per-fold blocks, per-event absolute errors for `governance.compare()` |

CLI: `python -m crowdquant evaluate --input data/synthetic.csv --holdout-events 6`.

## Synthetic generators

`generate()` is unchanged (EXP-0001). `generate_regime_switching()` draws regimes at random, uses random-walk deviations and an autocorrelated spread, so a forecasting edge over persistence is not built in (validation finding A-1). On it, ridge MAE is 1.81 vs persistence 1.87 (seed 7, 36 events), against 3.11 vs 4.76 on `generate()`. Neither is evidence.
