# Changelog

## Unreleased

- Add a uv-managed local environment pinned to Python 3.12 (`.python-version`, `uv.lock`). The package still has no third-party dependencies and still supports Python 3.11+; CI is unchanged.
- Reproduced EXP-0001 on Python 3.12.16 with identical results (7 tests passed; persistence MAE $4.69; ridge MAE $3.03; input SHA-256 `5c02d97d…7d5725`).
- Phase 0: record public desk review of CrowdVolt help-center pages and robots.txt (ADR-0002); update feasibility status. Automated collection remains not permitted; Terms of Service and Privacy Policy still to be read.

## 0.1.0 — 2026-12-05

Initial offline research charter, terminal regime note, field journal, quote schema, synthetic fixture, event-disjoint forecast comparison, hypothetical quote replay, inventory stress, paper basket validation, local reports, and GitHub CI. No live data, confirmed fills, scheduled jobs or production models.
