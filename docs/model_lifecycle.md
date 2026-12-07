# Continuous research and model governance

Weekly cycle: ingest authorized completed-event data; validate and freeze the dataset; monitor missingness and distribution drift; run pre-registered baseline and challenger comparisons; report by time-to-cutoff, venue, artist and regime; investigate errors; propose hypotheses and model changes; record rejected candidates; hold promotion pending independent validation and human approval.

The v0 CLI reruns a fixed ridge challenger and persistence baseline on expanding event-disjoint windows. It does not generate new hypotheses, estimate verified fill probabilities, tune models, perform independent final holdout evaluation, or change a production model. The weekly report job writes an immutable timestamped report and JSON evidence to local artifacts. A scheduler is not installed.

Future gates: adequate coverage and sample sizes; event-clustered uncertainty; calibrated predictive intervals and fill probabilities; transaction-cost and expiry-aware utility; stability across artists and regimes; leakage and drift audit; documented compliance; shadow run; signed approval; rollback version. Exact thresholds must be fixed before evaluating independent holdout data. Do not select thresholds after seeing the holdout. Live order execution remains disabled.

The executable protocol (experiment registration, model registry, promotion gate, event-clustered comparison) is specified in [champion_challenger.md](champion_challenger.md).
