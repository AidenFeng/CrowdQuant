# Champion-challenger evaluation protocol

Implementation: `crowdquant/governance.py`. Registries: `research/registry/`.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/research-workflow.dark.svg">
  <img alt="Research workflow: observe and read, hypothesis registry, propose, register and freeze, run, complete or reject, then notes feed new hypotheses." src="assets/diagrams/research-workflow.light.svg">
</picture>

## Experiment lifecycle

1. **Propose** an `ExperimentRecord`: canonical hypothesis ids (H001 style), evidence class, split policy, baseline, primary metric, thresholds, minimum independent events, seed.
2. **Register** before seeing results. This freezes the 64-hex dataset hash and the protocol hash. The registry recomputes the protocol hash on every read and at completion, so a changed protocol cannot be completed; register a new experiment instead. The log is hash-chained; edited, deleted or reordered lines and invalid lifecycles fail on read. Removing the newest lines is detectable only against Git history.
3. **Complete** with results, an explicit `negative_result` flag, the git revision and limitations, or **reject** with a reason. Write the narrative note in `research/experiments/`.

## Model lifecycle

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/model-lifecycle.dark.svg">
  <img alt="Model lifecycle: experimental, candidate, challenger, champion, retired; champion only through the promotion gate with human approval; synthetic and manual-observation models never eligible." src="assets/diagrams/model-lifecycle.light.svg">
</picture>

`experimental -> candidate -> challenger -> champion -> retired`

- `candidate` requires at least one completed, registered experiment linked to the model.
- `champion` is reachable only through `ModelRegistry.promote(model, gate, approval)`. There is no automatic path.
- `ModelRegistry` requires an `ExperimentRegistry`.
- The previous champion is retired with a note naming its replacement. Retiring a champion otherwise needs `retire_champion()` with approval, and `rollback()` restores a previously approved champion as a recorded transition.
- The champion line embeds the full gate (including the `compare()` output) and approval. At most one champion per target.

## Promotion gate (all required)

| Check | Requirement |
|---|---|
| Training evidence | `own_transaction_record`, `authorized_import` or `authorized_live`. Synthetic and manual observation data are never eligible. |
| Status | Model is a challenger |
| Experiment | Gate cites a completed experiment linked to the model, with an empirical evidence class equal to the model's, the same dataset hash, and `negative_result` False |
| Comparison | The gate embeds the `compare()` output: verdict `challenger_better`, same evidence class, events, `min_events` and margin at least the registered values, interval consistent with the verdict |
| Independent temporal holdout, calibration, risk, compliance | Each attested `True` |
| Evidence | Gate cites non-empty document references |
| Human approval | Approver, statement and reference non-empty; dated after the experiment completed and not in the future. Attested, not authenticated: review of the committed line is the human control |

## Comparison statistic

`compare(champion_errors, challenger_errors, evidence_class, min_events, margin, weighting='event')` takes absolute errors per event on identical labels and resamples events, not snapshots. Each event has equal weight by default (`weighting='label'` gives the label-pooled estimate; both are reported). The 95% interval is the union of a percentile bootstrap (`n_boot` at least 1,000) and a small-sample t interval on per-event differences. In a null simulation with 30 events the false-verdict rate is about 5% for symmetric effects and about 9% for strongly skewed effects (validation finding A-4). Verdicts:

- `challenger_better`: upper bound below `-margin`.
- `challenger_worse`: lower bound above 0.
- `inconclusive`: otherwise.
- `insufficient_events`: fewer events than the minimum.

Margin and minimum events are fixed at registration, never after viewing the holdout. The function only recommends.

## Cadence (proposed, not scheduled)

Weekly: rerun registered challengers on newly completed events; record results whether favorable or not. A challenger that wins on synthetic or manual data is noted and not promoted. Scheduling is a separate decision after Phase 1 data exists.
