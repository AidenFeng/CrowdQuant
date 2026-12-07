# Changelog

## Unreleased

- Point-in-time forecasting evaluation `crowdquant/evaluation.py` (#20): validated inputs, registry cutoffs for features and ex-post label validity, purge and embargo, sealed final holdout, persistence, drift and ridge models, echoed configuration hash; `python -m crowdquant evaluate`. `generate_regime_switching()` adds a generator without a built-in edge. V0 and EXP-0001 unchanged.
- Add a uv-managed local environment pinned to Python 3.12 (`.python-version`, `uv.lock`). The package still has no third-party dependencies and still supports Python 3.11+; CI is unchanged.
- Reproduced EXP-0001 on Python 3.12.16 with identical results (7 tests passed; persistence MAE $4.69; ridge MAE $3.03; input SHA-256 `5c02d97d…7d5725`).
- Phase 0: record public desk review of CrowdVolt help-center pages and robots.txt (ADR-0002); update feasibility status. Automated collection remains not permitted; Terms of Service and Privacy Policy still to be read.
- Phase 0.1: feasibility assessment from ten further help-center articles (ADR-0003). Exit gate not met; Phase 1 proceeds offline only.
- Phase 1 infrastructure (ADR-0004): evidence classes; venue, DJ, event and tier registries; cutoff evidence registry with point-in-time and interval-censored cutoffs; order book snapshots preserving empty, one-sided, closed and unknown states; transaction cost schema without defaults; synthetic, manual observation, historical import and (disabled) authorized live adapters; append-only snapshot store; structured field observation journal and CLI; point-in-time feature library (18 features); event-time replay with execution scenarios, fees, expiry and payout lock-up; correlated inventory risk; experiment and model registries with a human-approved promotion gate and event-clustered champion-challenger comparison.
- EXP-0002 (synthetic, preregistered): simulated inventory net P&L negative in all six assumption cells; payout lock-up and execution assumptions dominate; correlation raises CVaR95 by 19-34% at unchanged mean. Negative results recorded.
- `research.evaluate` gains an opt-in per-event error output; default output and EXP-0001 results unchanged.
- Visual design standard (`docs/visual_design.md`) and generated card-based SVG diagrams (architecture, data pipeline, research workflow, model lifecycle) in light, dark and adaptive variants with PNG exports; replaces the ASCII architecture sketch. Diagram updates are part of the Definition of Done and checked in CI.
- Independent validation of PR #19 (`research/validation/PR-19_validation.md`): 5 Critical and 16 High findings, all fixed or corrected on the branch. Registries, the snapshot store and the field journal are hash-chained (`crowdquant/chain.py`); the protocol freeze is always enforced; promotion requires an empirical, completed, non-negative experiment on the same dataset, a gate embedding the `compare()` output, and a fully recorded approval; rollback and approved retirement added; evidence relabeling, permission gaps and class mixing in panels and replay closed; cutoff revisions are point-in-time safe and tier-aware; features reading unversioned registry fields are off by default; replay accounting, settlement, missing-data and capital metrics corrected. Open items in #20 to #25.
- **Correction to EXP-0002:** payout lock-up does not bind at the $150 budget; realized losses exhaust it (erratum appended to `research/experiments/EXP-0002.md`; registered results unchanged). EXP-0001 addendum quantifies the generator-built ridge advantage.
- Hypotheses H020 (capital efficiency) and H021 (settlement latency) added.

## 0.1.0 — 2026-12-05

Initial offline research charter, terminal regime note, field journal, quote schema, synthetic fixture, event-disjoint forecast comparison, hypothetical quote replay, inventory stress, paper basket validation, local reports, and GitHub CI. No live data, confirmed fills, scheduled jobs or production models.
