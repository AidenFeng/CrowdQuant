# Independent validation of PR #19

| Item | Value |
|---|---|
| Pull request | #19, `dev/phase0.1-phase1-infrastructure` (Phase 0.1 feasibility, Phase 1 offline infrastructure, EXP-0002, visual design) |
| Reviewed revision | `0ab5929` |
| Date | 2026-12-07 (New York) |
| Role | Model validation and research engineering review, independent of the implementation |
| Outcome | **Not ready to merge at `0ab5929`.** Every Critical and High finding is fixed or corrected on the branch (commits below); open items are tracked in #20 to #25. **This report does not merge the pull request or approve any model.** Merging is the researcher's decision. |

## 1. Method

The code was written by the same agent that coordinated this review, so the review was designed so that the author's reading could not anchor it:

1. Four reviewers with no access to the author's conclusions each received the code, the project rules and one scope: (A) point-in-time correctness, leakage, validation and EXP-0001; (B) execution, costs, cash, settlement, correlated risk and EXP-0002; (C) registry integrity, promotion safeguards, evidence separation, permissions and privacy; (D) diagrams against `docs/visual_design.md` and the implemented-versus-proposed distinction. Reviewers worked read-only and had to reproduce every finding by running code.
2. The coordinating agent reran the reproduction scripts for every Critical and High finding before accepting it. All reproduced. One Medium finding (A-6) was raised to High after the rerun showed it breaks point-in-time invariance.
3. Fixes were written with adversarial tests. Those tests were then run against the original code at `0ab5929`: 45 of the 69 tests in the affected modules fail there (62 failing cases including subtests), and all pass after the fixes. So the tests detect the defects rather than merely pass.
4. Severity: **Critical** = invalidates a recorded result, or allows unvalidated promotion or evidence contamination. **High** = materially biases results or breaks a stated guarantee. **Medium** = correctness gap with limited current impact. **Low** = clarity, robustness or polish.

Reproduction scripts for every finding were written in a scratch area outside the repository. The ones needed to reproduce recorded numbers are committed: `research/validation/pr19_sensitivity.py` (output `pr19_sensitivity.json`) and `research/validation/exp0001_generator_ablation.py`. Every other finding is reproduced by a named test in `tests/` that fails at `0ab5929`.

## 2. Summary

| Severity | Found | Fixed on branch | Partly fixed (residual tracked) | Open (tracked) |
|---|---:|---:|---:|---:|
| Critical | 5 | 5 | 0 | 0 |
| High | 16 | 15 | 1 | 0 |
| Medium | 22 | 18 | 2 | 2 |
| Low | 19 | 8 | 6 | 5 |

Fixed items may carry a stated residual (for example, approvals are attested, not authenticated). Two suspected items that were not reproduced are tracked: ingestion timestamps for backfilled evidence (#21) and shared demand shocks across events in the same week, venue or DJ (#22).

Fix commits: `3730554` (governance), `e558e45` (evidence, permissions, store, journal), `ef221e7` (cutoffs, features), `9028900` (replay), `1cfd2be` (H020, H021), `9db714e` (diagrams), `7714bf2` (docs), and this report's commit (EXP errata and reproduction scripts).

**What did not change.** EXP-0001 and EXP-0002 reproduce exactly from their recorded revisions, and their registry lines are untouched. On the revised replay engine, EXP-0002 net P&L is identical in all six cells. No data was collected, no network code exists, no live connector or order path exists, and no model is registered or promoted.

**What did change in the research record.** EXP-0002 negative result 2 ("payout lock-up binds before price risk does") is false as stated and is corrected by an erratum (B-1). EXP-0001 gains an addendum quantifying how much of the ridge advantage the synthetic generator builds in (A-1).

## 3. Critical findings

### B-1. EXP-0002 negative result 2 is false: payout lock-up does not bind
- **Where:** `research/experiments/EXP-0002.md` (negative result 2); mechanism in `crowdquant/replay.py` (cash debit and lock-up).
- **Problem:** At the $150 budget, a payout delay of 0, 48 or 96 hours gives identical positions, P&L and insufficient-cash counts in every execution scenario. Three losing round trips exhaust the budget. Net P&L near −$150 in every cell is bounded by the budget. The "124 to 296 rejections" are the same intent retried at every snapshot (10 to 20 distinct).
- **Reproduce:** `uv run python research/validation/pr19_sensitivity.py`, table `EXP-0002.budget_delay_grid`. Also reproduced at `2d80817` in a separate worktree: the output is byte-identical to `0ab5929`.
- **Fix (done):**
  - An erratum is appended to EXP-0002.md. The original text and the registry lines are preserved.
  - Replay reports `distinct_pre_trade_rejections` and `peak_committed_capital`.
  - H020 and H021 make capital efficiency and settlement latency testable claims.
- **Acceptance:** No claim that lock-up binds remains unless a run shows it. The delay sweep is reproducible from the repository. **Met.**

### C-1. The protocol freeze was not enforced
- **Where:** `crowdquant/governance.py` (`complete`, `_Log`).
- **Problem:**
  - `complete()` compared the stored hash only against a protocol the caller passed. It never recomputed the record's own protocol.
  - An appended "registered" line with new thresholds and the old hash was accepted.
  - An appended "proposed" line allowed re-registration with new thresholds.
- **Reproduce:** `tests/test_governance.py::test_tampered_thresholds_are_detected_without_protocol_argument` and `test_reproposal_after_registration_is_rejected`.
- **Fix (done, `3730554`):**
  - `validate()` recomputes `protocol_sha256` for every registered or completed line.
  - History replay rejects backward transitions.
  - Completion must match the hash frozen at registration.
- **Acceptance:** Both scenarios raise `GovernanceError`, and EXP-0002 still loads (`test_committed_registry_is_valid`). **Met.**

### C-2. A synthetic, negative or mismatched experiment could carry a model to champion
- **Where:** `governance.py` (`promotion_blockers`).
- **Problem:** The gate checked only the model's self-declared class. It did not check:
  - the experiment's evidence class;
  - the dataset hash;
  - `negative_result`;
  - whether the comparison met the registered thresholds.
- **Reproduce:** `test_gate_experiment_must_be_empirical_matching_and_positive` and `test_comparison_must_meet_registered_thresholds`.
- **Fix (done):**
  - New blockers: experiment class must be empirical and equal to the model's; dataset hash must match; the result must not be negative.
  - The gate now embeds the `compare()` output and is checked against the registered `min_independent_events` and margin. A forged verdict whose interval does not support it is blocked.
- **Acceptance:** Each blocker is tested individually. **Met.**

### C-3. Synthetic or manual data could be relabeled as empirical through the historical import adapter
- **Where:** `crowdquant/adapters/sources.py` (`HistoricalImportAdapter`).
- **Problem:** Any of these was accepted:
  - field-journal snapshots labeled `own_transaction_record` (no permission was needed);
  - synthetic snapshots labeled `authorized_import`;
  - CSV quotes relabeled as own records.
- **Reproduce:** `tests/test_adapters.py::AdversarialEvidenceTests`.
- **Fix (done, `e558e45`):**
  - Sources marked synthetic, field-journal or manual are refused.
  - CSV is accepted only for `authorized_import`.
  - `own_transaction_record` requires an `attestation` reference to the researcher's receipts.
  - The provenance records the attestation and the input hash.
- **Acceptance:** All three scenarios raise. **Met.**
- **Residual:** an attestation is a statement, not proof. See section 8.

### C-4. Registries were not tamper-evident; a direct write could create one or two champions
- **Where:** `governance.py` (`_Log`, `champion`).
- **Problem:** Lines were not validated on read and were not chained. Edits, deletions and reordering went undetected, a negative result could be flipped, and `champion()` silently returned the first of two champions.
- **Reproduce:** `test_edit_delete_reorder_are_detected`, `test_invalid_record_and_backdating_rejected`, `test_direct_champion_write_and_two_champions_detected`.
- **Fix (done):**
  - `crowdquant/chain.py` hash-chains every new line over all earlier bytes, so the existing EXP-0002 lines are covered without being edited.
  - Records are validated on read, and the lifecycle is replayed.
  - A champion line must embed its gate and approval, and there is at most one champion per target.
- **Acceptance:** Edited, deleted, reordered or invalid lines, orphan champions and two champions all raise. **Met.**
- **Residual:** removing the newest lines is detectable only against Git history (#24).

## 4. High findings

| ID | Finding | Where | Reproduce (test at `0ab5929` fails) | Fix | Status |
|---|---|---|---|---|---|
| C-5 / D-1 | Promotion checks were skipped when `ModelRegistry` had no experiment registry (the default). The lifecycle diagram showed those checks as enforced. | `governance.py` | `test_experiment_registry_is_required` | `experiments` is required; diagram checklist lists only enforced checks | Fixed `3730554`, `9db714e` |
| C-6 | Approval and gate were trivially satisfiable (whitespace approver, approval dated 1990 or in the future); only `approver: reference` was persisted; the verdict was a free string; `compare()` accepted a negative margin and `n_boot=0` | `governance.py` | `test_approval_must_be_meaningful_and_dated`, `test_invalid_parameters_rejected` | Non-empty fields; approval dated after the experiment completed and not in the future; full gate and approval stored in the champion line; `margin >= 0` and `n_boot >= 1000` | Fixed. Residual: approval is attested, not authenticated (#24) |
| C-7 | No rollback path; a champion could be retired without approval | `governance.py` | `test_champion_retirement_and_rollback_are_approved_and_recorded` | `retire_champion()` and `rollback()` with reason and approval | Fixed |
| C-8 | Features and replay mixed evidence classes: synthetic external observations entered an `authorized_import` panel; synthetic cutoffs and fees entered an authorized replay labeled `authorized_import` | `features.py`, `replay.py` | `test_synthetic_inputs_refused_in_empirical_panel`, `test_synthetic_inputs_refused_for_empirical_snapshots` | Synthetic inputs refused for non-synthetic data; external lookup holds one class; replay reports `input_evidence` | Fixed `ef221e7`, `9028900` |
| C-9 | Permission gaps: `provider=None` accepted any grant; whitespace or self review; non-research uses; expiry not rechecked at read | `adapters/base.py`, `sources.py` | `test_permission_loopholes_closed`, `test_permission_rechecked_when_reading` | Provider required; reviewer must differ from grantor; `research` use required; grant rechecked in `snapshots()` | Fixed `e558e45` |
| C-10 | A failed batch indexed valid records that were never written (silent loss on retry) and locked the store's class | `store.py` | `test_failed_batch_leaves_no_trace` | Batch staged and committed only after the write | Fixed |
| C-12 | PII filter missed handles, many phone formats, alphanumeric order ids, dotted card numbers, card expiry, obfuscated emails, IP and street addresses, and skipped `djs`, `event_id` and `tier_id` | `fieldobs.py` | `test_identifier_formats_rejected`, `test_every_text_field_is_scanned` | Broader patterns with a Luhn check; every text field scanned; ids format-restricted | Fixed. Residual: personal names cannot be detected; documented as a backstop with manual review |
| C-14 | Journal edit plus rehash, deletion, reordering, duplicate ids and forward corrections went undetected | `fieldobs.py` | `test_journal_tampering_detected` | Hash chain; unique ids; corrections must point backward; `head()` digest | Fixed. Residual: truncation needs a recorded head (#24) |
| A-1 | The EXP-0001 ridge advantage is mostly built into the generator: the target follows a regime that two features read directly, and noise mean-reverts | `synthetic.py`, `EXP-0001.md` | `uv run python research/validation/exp0001_generator_ablation.py`: with no trend and random-walk noise, ridge 1.721 vs persistence 1.713 | Addendum quantifies it; generator option and stronger baselines in #20 | Partly fixed (record corrected; code in #20) |
| A-2 | The no-lookahead test truncated only snapshots and could not detect use of an ex-post cutoff; the synthetic world never exercised revisions or intervals | `tests/test_features.py`, `synthetic.py` | A leaky feature using `ex_post_cutoff` passed every feature test | New test truncates every input, uses a fixture with a mid-window revision, interval evidence and tier evidence, and includes a leaky negative control that must fail | Fixed `ef221e7` |
| A-3 | `time_to_doors_hours` and `competing_events_same_night` read unversioned registry fields (a later cancellation or postponement rewrote earlier values) and were on by default | `features.py`, `registry.py` | `test_unversioned_registry_features_are_excluded_by_default` | Excluded from `default_features()`; explicit opt-in required | Fixed. Residual: event versioning (#9) |
| A-6 | Cutoff revisions could concern another event or tier, or be known before the record they replace (1,635 point-in-time violations in 9,000 randomized checks); a kind filter revived superseded records | `cutoffs.py` | `CutoffAdversarialTests` (randomized invariance test and three targeted cases) | Same event and tier, learned no earlier; revisions applied before the kind filter | Fixed `ef221e7` |
| B-2 | Peak capital at risk and peak locked proceeds were sampled only on decision snapshots (0 reported after a filled buy with latency) | `replay.py` | `test_peaks_include_latent_fills_and_sales` | Sampled after every state change; new `peak_committed_capital` | Fixed `9028900` |
| B-3 | Recovered value at expiry was never credited to cash (cash identity broken when `recovery_rate > 0`) | `replay.py` | `test_recovery_is_credited_to_cash`, randomized `test_cash_identity_holds_under_random_scenarios` | Credited; `cash_identity_error` reported | Fixed |
| B-4 | Inventory with no known cutoff never settled and was dropped from net P&L | `replay.py` | `test_unknown_cutoff_inventory_is_never_dropped` | Closed at the end as `unsettled_unknown_cutoff`, zero recovery, counted | Fixed |
| D-2 | The data-pipeline diagram marked `authorized_live` as unable to support findings, contradicting the code and the prose | `build.py` | Open the old `data-pipeline.light.png` | Green marker, "Can support; not implemented" | Fixed `9db714e` |

## 5. Medium findings

| ID | Finding | Fix or tracking | Status |
|---|---|---|---|
| A-4 | `compare()` gave false verdicts too often with few events (12% at 30 events with skewed effects) | Equal event weights; verdict needs bootstrap and t intervals to agree. Measured after the fix, under the null: 5.8% (symmetric) and 9.0% (skewed) at 30 events | Partly fixed; #22 |
| A-5 | One large event dominated label-weighted MAE | `weighting='event'` by default; both estimates reported; `test_one_large_event_does_not_dominate_by_default` | Fixed |
| A-7 | Event-level cutoff queries mixed tier-specific deadlines; replay and lab omitted the tier | Event-level queries use event-level evidence; callers pass `tier_id` | Fixed |
| A-8 | Panels ordered by `available_at`; a delayed observation could be older than its own history | Documented in `docs/feature_library.md` | Open (#21) |
| A-9 | V0 labels used the quote's stated cutoff and no buffer; `evaluate()` never validated quotes | V0 left unchanged so EXP-0001 stays reproducible | Open (#20) |
| B-5 | Settlement ignored tier-specific cutoffs | Settlement per (event, tier); `test_tier_cutoffs_settle_separately` | Fixed |
| B-6 | Pending orders vanished at expiry | Logged as `cancelled_at_cutoff` | Fixed |
| B-7 | Unknown or closed books consumed pending orders as market non-fills | Unknown snapshots carry orders forward; closed books resolve as `market_closed` | Fixed |
| B-8 | No order time-to-live; a 15-minute order could fill 10 hours later | `max_order_age_minutes` (default off, labeled) | Fixed |
| B-9 | Consumer metrics counted tiers, not events, and allowed two tickets per event | One ticket per event; event-level rates | Fixed |
| B-10 | Execution scenarios are non-monotone; "pessimistic" is not worst | Relabeled as assumption sets in docs and the erratum; common random numbers in #23 | Partly fixed |
| B-11 | Payout anchored at doors, not event end; crash with no registry and no cutoff | Anchor on `ends_at`, else doors + assumed duration, else cutoff; no anchor keeps proceeds locked | Fixed |
| C-11 | Store reopened with mixed classes; edit plus rehash undetected | Class checked on read; hash chain | Fixed |
| C-15 | Weak lifecycle field validation (empty git revision, string `negative_result`, backdating) | Strict types and monotonic timestamps | Fixed |
| D-3 | Dashboard shown implemented in one diagram and proposed in another; no tests | Smoke test `tests/test_reports.py`; the proposed card is now "Registry summary" (#15) | Fixed |
| D-4 | Solid connector into a proposed card | Dashed | Fixed |
| D-5 | Gate connector dashed and pointing at empty space | Solid, ends on the Challenger-to-Champion transition | Fixed |
| D-6 | Lifecycle diagram said EXP-0002 trained a model | Text corrected | Fixed |
| D-7 | Pipeline diagram implied an executed six-step chain | Subtitle states EXP-0002 goes straight from adapter to replay | Fixed |
| D-8 | "External feature store" was an in-memory lookup that mixed classes | Renamed "External as-of lookup"; one class enforced | Fixed |
| D-9 | Lane arrows looked like card-to-card links | Moved to header height | Fixed |
| D-10 | Three diagrams lacked the "as of" date | Added | Fixed |

## 6. Low findings

| ID | Finding | Status |
|---|---|---|
| A-10 | Exact value inside a consistent interval flagged censored; conflict rule ignores confidence | Censoring fixed; confidence-weighted rule not adopted (documented as the current rule) |
| A-11 | External vintages with equal `available_at` were order-dependent; `effective_at` unvalidated | Fixed |
| A-12 | Horizon and tolerance hard-coded; tolerance never exercised; no embargo or reserved holdout | Open (#20) |
| A-13 | EXP-0001 record lacked revision, dataset hash and interval | Fixed in the addendum |
| B-12 | Settlement at the earliest bound undocumented | `settlement_bound` option and docs; reporting both ways is #23 |
| B-13 | Pending commitments not reserved | Policy view reserves pending-buy notional; card authorizations in #23 |
| B-14 | Rejection counts inflated by retries | `distinct_pre_trade_rejections` |
| B-15 | Copula docstring said "one-factor" | Fixed |
| C-13 | PII false positives on some harmless strings | Luhn check removes card-like false positives; long digit runs and phone-shaped groups are still rejected on purpose (documented) |
| C-16 | `config/governance.toml` implied enforcement | Header corrected: nothing reads it |
| S-1 (C) | Journal CLI accepted repository paths outside `data/` | Refused |
| D-11 | Status colors reused for evidence strength | Open (#25) |
| D-12 | Workflow card text claimed unenforced fields and clean commits | Fixed |
| D-13 | Lifecycle simplified (retire from any state, rollback wording, label placement) | Partly fixed: wording and rollback; label placement in #25 |
| D-14 | Primitive drift (radii, swatches, chip size, icon meanings) | Partly fixed: replay icon; rest in #25 |
| D-15, D-16, D-18 | Layout balance; embeds and alt text; font-dependent text fit | Open (#25); architecture alt text fixed |
| D-17 | Human-approval wording overstated enforcement | Fixed ("attested") |

## 7. Reproducibility and sensitivity

**EXP-0001.**
- Reproduces exactly at `b009f7c`: persistence MAE 4.695, ridge MAE 3.029, CSV SHA-256 `5c02d97d…5725`.
- Across generator seeds 0 to 19, ridge minus persistence (equal event weights) ranges from −1.75 to −1.53, with mean −1.65, and the 95% interval excludes zero for all 20 seeds.
- The result is stable because the generator makes it so (A-1).
- With 18 test events, `compare()` returns `insufficient_events` under the 30-event minimum.
- It also depends strongly on the horizon: −7% at 15 minutes and −50% at 240 minutes (reviewer A sweep). This is not a tradable signal.

**EXP-0002.**
- Reproduces byte-for-byte at `2d80817`.
- On the revised engine, net P&L is unchanged in all six cells, and the cash identity holds to the cent.

Mean P&L over replay seeds 0 to 19 at $150 ($5/$5 costs):

| Execution | Min | Mean | Max |
|---|---:|---:|---:|
| Optimistic | −132.86 | −126.61 | −121.68 |
| Central | −147.21 | −142.81 | −133.62 |
| Pessimistic | −148.30 | −137.68 | −121.92 |

By budget ($5/$5 costs, 48-hour payout delay):

| Budget | Optimistic | Central | Pessimistic |
|---:|---:|---:|---:|
| $150 | −126.23 | −143.79 | −148.30 |
| $300 | −282.01 | −275.46 | −293.83 |
| $1,000 | −822.47 | −779.45 | −904.28 |

The sign of Q1 holds everywhere; at $150 the size of the loss is set by the budget. Payout delay changes results only at $300 under optimistic execution (−$282.01 at 48 hours, −$278.25 at 96 hours). Q2 (correlation raises CVaR95 by 19% to 34% at an unchanged mean) reproduces, and the copula preserves marginals within simulation error.

## 8. Evidence separation after the fixes

| Class | Can enter | Guarded by |
|---|---|---|
| `synthetic` | Synthetic panels, replays and experiments only | Refused by import adapter, empirical panels, empirical replays and the promotion gate |
| `platform_documentation` | Fee and cutoff evidence (rules) | Cannot be a snapshot class from adapters; not eligible for promotion |
| `manual_observation` | Journal-derived snapshots and cutoff evidence | Refused by import adapter; not eligible for promotion |
| `own_transaction_record` | Journal own-order entries; attested JSONL import | Attestation required; market books with journal or synthetic sources refused |
| `authorized_import` | Import under an active, reviewed, research-use grant for a named provider | Grant rechecked at read; no grant exists today (#2, #11) |
| `authorized_live` | Nothing: the adapter refuses to run | No network code anywhere in the package (verified by search) |

Remaining trust assumptions:
- An attestation or a human approval is recorded, not proven.
- A grant document is referenced, not verified.
- A researcher with write access can still forge a fully consistent chain by rewriting the whole file. That is visible in Git history, which is why the registries are committed.

## 9. Implemented versus proposed: accuracy after the fixes

The diagrams and prose now agree on every status:
- The authorized live adapter, CrowdVolt live data and live execution are disabled by policy.
- External providers and the external adapter are proposed.
- The registry summary in the weekly report is proposed (#15).
- Every implemented card has tests, including a new smoke test for the dashboard and weekly report.
- The gate checklist lists only checks that the code enforces, and marks attested items as such.
- All four subtitles carry the as-of date.

## 10. Checked and found correct

- **Folds:** event-disjoint and chronological; the purge rule works when events overlap.
- **Point-in-time cutoffs:** the effective cutoff was invariant under unrelated additions; interval evidence stays invisible until closure is observed.
- **Replay decisions:** they use only point-in-time cutoffs and fees, there is at most one working order per tier, cash never went negative, and fees are charged on both sides.
- **Copula:** marginals and pairwise variances match theory; VaR and CVaR indexing is consistent.
- **Security of the package:** no network-capable imports; the live adapter refuses to run even with a valid grant.
- **Diagrams:** design tokens, typography, margins, radii and accessibility metadata match the specification; the adaptive SVGs switch themes; the committed PNGs matched a fresh export.
- **Terminology:** all content is in English and follows the rule.

## 11. Recommendation to the researcher

1. Review the fix commits listed in section 2 and this report. The diff is larger than PR #19's original review notes suggested; the highest-risk areas are `governance.py`, `replay.py` and `cutoffs.py`.
2. Read the EXP-0002 erratum and the EXP-0001 addendum. The original records are preserved.
3. Decide whether #20 to #25 must land before merging. None of them is needed for safety: no live path exists and no model is registered. #20 and #22 should land before any forecasting claim.
4. If you agree, merge PR #19 yourself. Nothing in this review merges it or registers, promotes or approves any model.
