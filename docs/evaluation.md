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
| Sealed holdout | The newest `holdout_events` events are excluded from every fold; evaluated only with `evaluate_holdout=True` and a `HoldoutAccess` from `crowdquant.holdout.HoldoutLedger.open` (see below) |
| Models | `persistence`, `drift` (training mean return) and `ridge`; any ridge claim is made against both baselines |
| Output | Configuration and its hash, dataset hash, dropped-row counts, per-fold blocks, per-event absolute errors for `governance.compare()` |

CLI: `python -m crowdquant evaluate --input data/synthetic.csv --holdout-events 6`.

## Synthetic generators

`generate()` is unchanged (EXP-0001). `generate_regime_switching()` draws regimes at random, uses random-walk deviations and an autocorrelated spread, so a forecasting edge over persistence is not built in (validation finding A-1). On it, ridge MAE is 1.81 vs persistence 1.87 (seed 7, 36 events), against 3.11 vs 4.76 on `generate()`. Neither is evidence.

## Final-holdout access control (#34)

Opening the sealed holdout is an audited, one-time event, recorded in `research/registry/holdout_openings.jsonl` (append-only, hash-chained) **before** any holdout prediction is scored:

```python
access = HoldoutLedger(experiments=ExperimentRegistry()).open('EXP-0003', quotes, config, 'Researcher', 'final test')
result = evaluate(quotes, config=config, holdout_access=access)   # result['holdout']['opening_sha256']
```

- Only a `registered` experiment (protocol and dataset hash frozen) may open, with quotes matching its dataset hash and evidence class. Proposed, completed and rejected experiments cannot.
- Each experiment opens at most one holdout, and no event may appear in two openings, by any experiment. The ledger stores a salted hash per event, not raw event ids.
- An opening counts even if the run crashes or the result is unwanted; there is no "re-open".
- `evaluate()` refuses `evaluate_holdout=True` without an access that matches a ledger line for exactly these quotes and this configuration.
- CI runs `python -m crowdquant.holdout check`, which re-validates the chain, the one-opening rules and the experiment registry cross-references.

**Promotion is bound to the opening.** An evaluation artifact (`crowdquant.artifacts.build(..., holdout_opening_sha256=...)`) must cite the opening, and the promotion gate refuses evidence that is not scored on exactly the opened events of the same experiment and dataset, cites an opening missing from the ledger, or comes from a tampered ledger. The signed approval subject includes `holdout_opening_sha256`, so the researcher's signature covers which holdout opening the promotion rests on. Evaluations not built from quotes record their opening with `HoldoutLedger.record(...)`.

Limitation: the in-process check can be bypassed by editing code, and the ledger cannot see an evaluation that was never recorded. The enforceable rule is review: a holdout result is reportable only with its `opening_sha256`, and the committed ledger is checked in CI.
