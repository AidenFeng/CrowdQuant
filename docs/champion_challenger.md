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

`compare(champion_errors, challenger_errors, evidence_class, min_events, margin, clusters=None, min_clusters=10, family_size=1)` and `compare_many(champion_errors, {name: errors}, ...)` take absolute errors per event on identical labels (issue #22, `crowdquant/stats.py`).

- **Estimand:** mean over events of the per-event MAE difference (challenger minus champion); `weighting='label'` gives the label-pooled estimate, and both are reported.
- **Dependence:** `clusters` maps each event to a resampling cluster (ISO week, venue or DJ). Clusters, not events or snapshots, are resampled. With fewer than `min_clusters` clusters the verdict is `insufficient_clusters`.
- **Skew and small samples:** a studentized (bootstrap-t) cluster bootstrap with a cluster-robust standard error, `n_boot >= 1000`.
- **Repeated model selection:** `compare_many` resamples all challengers jointly and uses max-t critical values, so the interval is simultaneous over the family. `family_size` counts every challenger ever evaluated on the same holdout (a Bonferroni factor covers earlier ones). An experiment can register `thresholds.family_size` and `thresholds.min_clusters`; the promotion gate enforces both and requires `method == 'cluster_bootstrap_t+tail_rule/1'`.
- **Heavy tails (#31, #34):** if the sample skewness of any challenger's cluster-level differences exceeds 1, the family is tested at `alpha × 0.2` and needs at least 60 events (`insufficient_events_heavy_tail` otherwise). Output fields `cluster_skewness`, `heavy_tail_rule_applied` and `alpha_used` record it. `tail_rule=False` reproduces the earlier method for research only; the gate refuses it.

Validation before the heavy-tail rule (`research/validation/compare_simulation.py` and `.json`, 400 trials, method `cluster_bootstrap_t`, nominal 5% two-sided): null false-verdict rate 3.5% (symmetric, 30 events), 3.0% (skewed, 30), 6.0% (skewed, 15), 8.0% (log-normal heavy tail, 30; residual), 4.5% with shared weekly shocks and cluster resampling versus 23.5% with event resampling. Best of five null challengers: 18.5% false wins with separate comparisons, 2.5% with `compare_many`. Power for a 0.5 SD improvement at 30 events: 79%.

Heavy-tail study (`research/validation/heavy_tail_study.md`, 2,000 trials per cell): the residual is one-directional. With log-normal (σ = 1) per-event differences whose long tail makes the challenger occasionally much worse, the false `challenger_better` rate was 5.4% at 30 events and 5.2% at 60, against a one-sided nominal 2.5%. With the rule it is 2.1% at 60, 1.4% at 90 and 1.2% at 150; at 30 events 94% of such comparisons are refused as too small. **Residual:** for a heavier tail (σ = 1.5) it is still 3.9% at 60 and 3.7% at 90 events, reaching 2.5% only at 150. **Cost:** power for a real 0.5 SD improvement with skewed noise falls from 85% to 64% at 60 events, and 81% of 30-event comparisons are refused; symmetric cases are unaffected.

Verdicts:

- `challenger_better`: upper bound below `-margin`.
- `challenger_worse`: lower bound above 0.
- `inconclusive`: otherwise.
- `insufficient_events`: fewer events than the minimum.

Margin and minimum events are fixed at registration, never after viewing the holdout. The function only recommends.

## Cadence (proposed, not scheduled)

Weekly: rerun registered challengers on newly completed events; record results whether favorable or not. A challenger that wins on synthetic or manual data is noted and not promoted. Scheduling is a separate decision after Phase 1 data exists.
