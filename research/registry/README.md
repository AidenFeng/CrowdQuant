# Machine-readable research registries

Append-only JSON Lines files maintained by `crowdquant.governance`. Each line is a new version of a record; the latest line per id is its current state. Do not edit or delete lines; corrections are new lines.

- `experiments.jsonl`: experiment lifecycle (proposed, registered, completed, rejected). Registration freezes the protocol hash and dataset hash before results are seen.
- `holdout_openings.jsonl`: one line per final-holdout opening (`crowdquant.holdout`). Created on first use. An experiment opens at most one holdout and no event is opened twice; see `docs/evaluation.md`.
- `models.jsonl`: model lifecycle (experimental, candidate, challenger, champion, retired). Created on first use. Promotion to champion requires a gate report and recorded human approval; see `docs/champion_challenger.md`.
- `HEADS.json`: committed head digest and line count of each registry. Update with `python -m crowdquant.integrity update` in the same commit as an intended append; CI fails otherwise.

EXP-0001 predates the registry. It is documented only in `research/experiments/EXP-0001.md` and was not back-filled, because its protocol was not frozen with this mechanism.

Narrative experiment notes remain in `research/experiments/` and are the human-readable record of commands, results and limitations.
