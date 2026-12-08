# CrowdQuant Research

**A quantitative research laboratory for finite-horizon secondary electronic music ticket markets.**

New York City · CrowdVolt (initial research venue) · Offline research prototype

CrowdQuant asks a simple question: can financial microstructure and optimal execution methods help explain and navigate a market in which the right to resell a ticket expires, liquidity can vanish, and admission has personal consumption value?

> **Research status:** offline software and synthetic experiments. No authorized live market feed, verified market-wide transaction dataset, production model, or live order execution. The documentation describes the development stack; inclusion in a diagram does not imply deployment.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/diagrams/architecture.dark.svg">
  <img alt="Five-lane architecture from evidence sources through adapters, registries, offline research and governance. Live collection and execution disabled." src="docs/assets/diagrams/architecture.light.svg">
</picture>

## Explore the project

| Start here | What you will learn |
| --- | --- |
| [Illustrated research guide](docs/research_guide.md) | Why the market is interesting, what is being modeled, and how evidence becomes a research conclusion. |
| [Research methodology and evidence](docs/research_methodology.md) | Point-in-time datasets, price forecasts, inference, replay, uncertainty and recorded negative results. |
| [System architecture](docs/architecture.md) | Schemas, modules, evidence classes and permission boundaries. |
| [Autonomous development and deployment](docs/deployment_guide.md) | GitHub coordination, Mac mini, optional RTX 5090 and the gates before activation. |
| [Research charter](research/charter.md) | Formal research questions and intended contributions. |
| [Roadmap](docs/roadmap.md) | Research and engineering deliverables in dependency order. |

## What we investigate

| Research track | Question | Decision or output |
| --- | --- | --- |
| Market microstructure | Do spreads, depth, quote changes and time remaining predict future liquidity? | Conditional quote distributions and regime hypotheses. |
| Consumer execution | When should a consumer buy, wait or abstain? | All-in cost, acquisition probability, missed-event utility. |
| Inventory and liquidity | How do expiry, fees, settlement and correlated demand affect a hypothetical inventory policy? | Paper replay, cash utilization, downside and scenario bounds. |
| Continuous research | Does a challenger improve reliably on a frozen baseline? | Reproducible experiments, uncertainty and an independent approval gate. |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/diagrams/terminal-regimes.dark.svg">
  <img alt="Conceptual quote trajectories illustrating terminal liquidation and a demand squeeze, not observed market prices." src="docs/assets/diagrams/terminal-regimes.light.svg">
</picture>

Ticket prices are not replicable financial derivative prices. An executable purchase cost, a quote-based market reference and personal willingness to pay are different quantities. A vanished quote is not evidence of a fill.

## From observation to evidence

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/diagrams/research-workflow.dark.svg">
  <img alt="Research workflow: hypotheses, registered protocol, execution, completed or rejected experiments and feedback." src="docs/assets/diagrams/research-workflow.light.svg">
</picture>

A hypothesis is not an empirical finding. Synthetic tests validate code and methods; registered empirical studies require permissioned evidence, point-in-time construction, event-disjoint temporal splits, uncertainty estimates and a recorded evaluation artifact. Negative results are retained.

[Read the methodology →](docs/research_methodology.md)

## Run the offline prototype

Python 3.11+ is required; the core research package uses the standard library. Run from the repository root:

```bash
python3 -m unittest discover -s tests -v
python3 -m crowdquant demo
python3 -m crowdquant research --input data/synthetic.csv
python3 -m crowdquant.report --input artifacts/research_run.json
python3 -m crowdquant evaluate --input data/synthetic.csv --holdout-events 6
python3 -m crowdquant replay
python3 -m crowdquant.weekly --input data/synthetic.csv
```

The demo creates fictional observations. Open the local `artifacts/dashboard.html` after generating the report. It is a static research report, not a live trading terminal. On Windows use `py -3` where needed. With [uv](https://docs.astral.sh/uv/), run `uv sync` and prefix commands with `uv run`.

Do not substitute real platform data without recorded permission. Keep raw data, credentials and personal records out of Git.

## Development architecture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/diagrams/autonomous-development-system.dark.svg">
  <img alt="Layered target architecture: ChatGPT research director, GitHub coordination, Mac mini with disabled Claude Code executor, three validation groups, immutable report, restricted draft PR publication, and optional RTX 5090 worker." src="docs/assets/diagrams/autonomous-development-system.light.svg">
</picture>

The Mac mini is the intended primary runner; the RTX 5090 is an optional worker coordinated through GitHub, not a direct connection to the Mac. The runner-side validation and draft publication code exists in the development stack; the Claude Code executor and GPU deployment remain inactive. The model credential proxy is designed, not implemented.

[Deployment guide](docs/deployment_guide.md) · [Compact collaboration overview](docs/assets/diagrams/collaboration-overview.svg) · [Detailed infrastructure](docs/assets/diagrams/dev-infrastructure.svg)

## Repository map

| Path | Responsibility |
| --- | --- |
| `crowdquant/` | Evidence, registries, point-in-time features, evaluation, replay, risk and governance. |
| `research/` | Charter, hypotheses, experiments, validation, decision records and benchmark results. |
| `docs/` | Technical contracts, research guides and reproducible architecture diagrams. |
| `ops/` | GitHub-backed signed task runner, task state and status tooling. |
| `status/` | Machine-readable project, roadmap, experiment and task status. |
| `config/` | Research and governance policies. |
| `tests/`, `.github/workflows/` | Regression tests and CI. |
| `data/`, `artifacts/` | Local inputs and generated outputs; excluded from Git by default. |

## Evidence and limitations

- [PR #19 validation report](research/validation/PR-19_validation.md): independent-review findings and corrections to the initial offline experiments.
- [Heavy-tail study](research/validation/heavy_tail_study.md): synthetic inference diagnostics, including residual false verdicts and power costs.
- [Cutoff sensitivity study](research/validation/settlement_bounds_study.md): synthetic execution and inventory outcomes under interval-censored trading deadlines; scenario extrema are not guaranteed risk bounds.
- [Data feasibility](docs/market_feasibility.md): unresolved data permissions, cutoff and fee evidence.
- [Backtesting](docs/backtesting.md): simulated fills, expiry and payout assumptions; not a verified order-matching model.
- [Model governance](docs/champion_challenger.md): evidence binding and approval gates; no champion is deployed.

Solid diagram cards denote implemented components in the documented branch; dashed cards indicate proposed or disabled capabilities. See the [visual design specification](docs/visual_design.md) and [machine-readable status](status/project.json). A green CI result validates the tested code paths, not market profitability or production readiness.

Contributors and agents must follow [AGENTS.md](AGENTS.md) and [CLAUDE.md](CLAUDE.md). All changes go through review; data collection, execution and promotion require explicit separate authorization.
