# Engineering and research operating protocol

- All project files, user interface strings, comments, commit messages and research records must be in English. Use electronic music or EDM; do not spell out EDM.
- Preserve the distinction between field observation, testable hypothesis, synthetic experiment, empirical result and production decision. Never invent market facts or results.
- The unit of analysis is event, ticket tier, market and timestamp. Use verified point-in-time cutoff information and source provenance. Never use an ex-post deadline as a feature.
- Never treat a disappeared quote as a trade or quote availability as a confirmed fill. Preserve missingness and distinguish all-in price from seller net proceeds.
- Data permission, platform rules, limits and applicable legal requirements precede collection and execution. No anti-bot bypass, hidden endpoints, speculative live orders, false liquidity, artificial scarcity or purchase-limit evasion. Keep real order submission disabled pending explicit authorization and separate review.
- Keep secrets and raw data local; no personal information, session cookies, payment data or licensed raw data in commits. Never publish without approval.
- Before research: register hypothesis, target, dataset hash, split policy, metrics, fees, risk assumptions and baseline. Avoid tuning on holdout data, report event-clustered uncertainty and preserve negative findings.
- After research: write a dated experiment note with commands, git revision, results and limitations. Add tests. Never auto-promote a model based on one backtest. Require independent temporal holdout, calibration, risk and compliance checks, and recorded human approval.
- Use deterministic code for pricing and risk. Agents may propose hypotheses and experiments, not fabricate evidence or alter production controls. Document changes in `research/decisions/` and `CHANGELOG.md`.
- Run `python3 -m unittest discover -s tests -v` and the offline smoke test before claiming completion. Do not modify the original field journal to fit subsequent results.
