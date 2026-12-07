# Champion-challenger evaluation protocol

Implementation: `crowdquant/governance.py`. Registries: `research/registry/`.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/research-workflow.dark.svg">
  <img alt="Research workflow: observe and read, hypothesis registry, propose, register and freeze, run, complete or reject, then notes feed new hypotheses." src="assets/diagrams/research-workflow.light.svg">
</picture>

## Experiment lifecycle

1. **Propose** an `ExperimentRecord`: canonical hypothesis ids (H001 style), evidence class, split policy, baseline, primary metric, thresholds, minimum independent events, seed.
2. **Register** before seeing results. This freezes the dataset hash and the protocol hash. A changed protocol cannot be completed; register a new experiment instead.
3. **Complete** with results, an explicit `negative_result` flag, the git revision and limitations, or **reject** with a reason. Write the narrative note in `research/experiments/`.

## Model lifecycle

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/model-lifecycle.dark.svg">
  <img alt="Model lifecycle: experimental, candidate, challenger, champion, retired; champion only through the promotion gate with human approval; synthetic and manual-observation models never eligible." src="assets/diagrams/model-lifecycle.light.svg">
</picture>

`experimental -> candidate -> challenger -> champion -> retired`

- `candidate` requires at least one completed, registered experiment linked to the model.
- `champion` is reachable only through `ModelRegistry.promote(model, gate, approval)`. There is no automatic path.
- The previous champion is retired with a note naming its replacement, so rollback is a recorded transition.

## Promotion gate (all required)

| Check | Requirement |
|---|---|
| Training evidence | `own_transaction_record`, `authorized_import` or `authorized_live`. Synthetic and manual observation data are never eligible. |
| Status | Model is a challenger |
| Experiment | Gate cites a completed experiment linked to the model |
| Independent temporal holdout | Used, with at least the preregistered minimum number of events |
| Comparison | `compare()` verdict is `challenger_better` |
| Calibration, risk, compliance | Each reviewed |
| Evidence | Gate cites documents |
| Human approval | Approver, timestamp, statement and reference recorded |

## Comparison statistic

`compare(champion_errors, challenger_errors, evidence_class, min_events, margin)` takes absolute errors per event on identical labels and bootstraps events, not snapshots. It reports the pooled MAE difference (challenger minus champion) with a 95% interval. Verdicts:

- `challenger_better`: upper bound below `-margin`.
- `challenger_worse`: lower bound above 0.
- `inconclusive`: otherwise.
- `insufficient_events`: fewer events than the minimum.

Margin and minimum events are fixed at registration, never after viewing the holdout. The function only recommends.

## Cadence (proposed, not scheduled)

Weekly: rerun registered challengers on newly completed events; record results whether favorable or not. A challenger that wins on synthetic or manual data is noted and not promoted. Scheduling is a separate decision after Phase 1 data exists.
