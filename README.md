# CrowdQuant Research

**Finite-Horizon Market Microstructure in Secondary Electronic Music Ticket Markets**

Version 0.1.0 | Research prototype | Initial universe: NYC | Initial platform: CrowdVolt

CrowdQuant investigates whether financial market microstructure, finite-horizon pricing, optimal execution and inventory risk models transfer to a consumption-driven ticket market. The consumer track seeks affordable admission; the trading lab tests liquidity provision and inventory hypotheses in simulation; the research track maintains reproducible experiments and controlled model evolution.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/diagrams/architecture.dark.svg">
  <img alt="CrowdQuant architecture: sources, adapters, stores and registries, research engine and governance. Live CrowdVolt data and live execution are disabled by policy; external data providers are proposed." src="docs/assets/diagrams/architecture.light.svg">
</picture>

Solid cards are implemented; dashed cards are proposed or disabled by policy. More diagrams: [data pipeline](docs/assets/diagrams/data-pipeline.light.svg), [research workflow](docs/assets/diagrams/research-workflow.light.svg), [model lifecycle](docs/assets/diagrams/model-lifecycle.light.svg). Design rules: [visual design specification](docs/visual_design.md).

## Quick start (macOS, Linux, Windows)

Python 3.11+ is required. The initial offline implementation uses only the standard library. From the repository root:

```bash
python3 -m unittest discover -s tests -v
python3 -m crowdquant demo
python3 -m crowdquant research --input data/synthetic.csv
python3 -m crowdquant.report --input artifacts/research_run.json
python3 -m crowdquant replay              # EXP-0002 synthetic event-time replay
python3 -m crowdquant.fieldobs summary    # local field observation journal
```

With [uv](https://docs.astral.sh/uv/), run `uv sync` once to create `.venv` on the pinned Python 3.12, then prefix the commands above with `uv run` (for example, `uv run python -m unittest discover -s tests -v`).

On Windows, replace `python3` with `py -3` if needed. Open `artifacts/dashboard.html` in a browser. The synthetic demo generates 36 fictional events and 1,728 quotes with deliberately constructed regimes. It is not empirical evidence.

## Research workflow

1. Read [research charter](research/charter.md), [terminal regimes](research/notes/001_terminal_regimes.md), and [roadmap](docs/roadmap.md).
2. Resolve [Phase 0](docs/market_feasibility.md) and document permission before collecting platform data. No undocumented endpoints or credentials are included.
3. Import permissioned, normalized CSV data using [the schema](docs/data_contract.md). Run the same CLI with that file; keep all raw data out of Git.
4. Define a hypothesis and freeze an experiment protocol before testing. Record all results, including negative results, under `research/experiments/`.
5. Compare models on chronological, event-disjoint validation windows. A candidate cannot promote itself or activate live execution.
6. Generate a local weekly report using `python3 -m crowdquant.weekly --input data/synthetic.csv` for a demo, or specify an authorized dataset. Schedule externally only after deployment and data permissions are established.

## GitHub and Claude Code

This starter can be used as a normal Git repository. If extracted from ZIP, initialize it first:

```bash
git init -b main
git add .
git commit -m "Initialize CrowdQuant research platform"
```

Create an empty private GitHub repository, then set its remote and push:

```bash
git remote add origin https://github.com/YOUR_USERNAME/CrowdQuant.git
git push -u origin main
```

If using the included Git bundle instead, clone it with `git clone CrowdQuant_v0.1.0.bundle CrowdQuant`, then set the remote with `git remote set-url origin YOUR_GITHUB_REPOSITORY_URL`.

Launch Claude Code from the repository root using `claude` (if installed). `CLAUDE.md` and `AGENTS.md` define persistent coding and research rules. Review diffs before committing. GitHub CI runs unit tests and the offline pipeline; it does not collect data or place orders.

## Repository map

- `crowdquant/`: V0 quote ingestion, synthetic generator, chronological model evaluation, quote replay, inventory stress, paper basket risk, report generation. Phase 1 (see [architecture](docs/architecture.md)): evidence classes, venue/DJ/event/tier registries, cutoff evidence registry, order book snapshots, transaction cost schema, data adapters and snapshot store, field observation journal, feature library, event-time replay, experiment and model registries.
- `research/`: charter, field journal, research notes, hypotheses, experiments, model cards, weekly reports, decisions and machine-readable registries (`research/registry/`).
- `docs/`: feasibility checklist, schema, architecture, feature library, backtesting, champion-challenger protocol, roadmap, model lifecycle and [visual design specification](docs/visual_design.md); generated diagrams in `docs/assets/diagrams/`.
- `config/`: proposed governance settings; not automatically enforced unless explicitly noted.
- `tests/`: regression tests; `.github/workflows/ci.yml`: CI configuration.
- `data/`, `artifacts/`: local data and generated outputs, excluded from Git by default.

## Current limitations

No live CrowdVolt connector (the authorized live adapter refuses to run), actual fill data, verified cutoffs or fees, weather or popularity data source, passive-quoting simulator, model deployment service, or live execution. V0 accepts only nonempty two-sided top-of-book snapshots with known cutoff provenance and explicit fees; it excludes empty books, so it cannot estimate unconditional availability, fill probabilities, or terminal liquidity disappearance. An authorized source must be verified before production research. Inventory results are one-ticket event-isolated scenarios, not a portfolio P&L or market-making backtest. The dashboard is a static offline report, not a live terminal. Weekly reporting is a callable local job, not a deployed scheduler. See the roadmap for next steps.
