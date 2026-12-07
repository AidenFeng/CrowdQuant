# Autonomous development infrastructure

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/dev-infrastructure.dark.svg">
  <img alt="Development infrastructure: people and planners, GitHub, the Mac mini task runner and compute workers; the Windows GPU worker and approver key are proposed; the Claude Code executor and any NAS are disabled." src="assets/diagrams/dev-infrastructure.light.svg">
</picture>

A deliberately small setup: GitHub Issues and pull requests are the only coordination channel between the researcher, ChatGPT and Claude Code. One local runner process executes explicitly authorized tasks. There is no message broker, no shared database, no shared or network storage (no NAS is used, discovered or mounted), and no service that listens on a port.

## Roles

| Actor | Does | Never does |
|---|---|---|
| Researcher (human) | Authorizes task specs, signs approvals, reviews and merges pull requests, manages keys | — |
| ChatGPT | Reads `status/*.json`, issues and PRs; drafts issues and task specs; reviews | Authorize tasks, merge |
| Claude Code (interactive sessions) | Implements focused PRs on branches with tests and acceptance criteria | Merge, authorize, promote models |
| Task runner (`ops/taskrunner.py`) | Runs authorized allowlisted commands; posts claims and results | Authorize, write code, push to `main`, merge |

GitHub cannot tell the human from an agent using the same account, so labels, reviews and plain comments are not proof of human intent. That is why authorization defaults to an SSH signature (below).

## Task lifecycle

Machine-readable: `status/task_lifecycle.json`. States: `discovered → needs_authorization → authorized → claimed → running → done`, with `invalid`, `retry_wait`, `interrupted`, `failed` and `cancelled`. Illegal transitions raise. Labels mirror the state (`agent:needs-authorization`, `agent:claimed`, `agent:running`, `agent:done`, `agent:failed`).

1. **Specify.** Open an issue with the label `agent:task` and a fenced block:

   ````markdown
   ```task
   {"executor": "compare_simulation", "params": {"trials": 400},
    "paths": ["research/validation/"], "requires": ["cpu"],
    "budget": {"timeout_seconds": 1800, "max_attempts": 2}}
   ```
   ````

   Fields: `executor` (allowlisted in `ops/runner.toml`), `params` (typed: `int`, relative `path`, `str`, `choice:a|b`), `requires` (worker capabilities), `paths` (scope for conflict detection), `budget` (bounded by configuration), `base_ref`.
2. **Authorize.** The researcher comments `/authorize sha256:<spec hash>` (hash from `python -m ops spec-hash body.md`, or from the runner's "awaiting authorization" comment). In the default `signed` mode the comment also contains `principal: <name>` and an SSH signature, made with the approver key, over `python -m ops authorization-payload <issue> <hash>`. Any edit of the spec changes the hash and voids the authorization. `/revoke` withdraws it and cancels a running task at its next check.
3. **Claim.** The runner posts a claim comment with a lease, re-reads the issue, and backs off unless its claim is the earliest active one.
4. **Execute** in a fresh detached `git worktree` of `base_ref`, with a minimal environment, no shell, and budgets.
5. **Report.** A release comment with the outcome, exit code, CPU time and the log tail. Failures retry with backoff up to the attempt limit.

## Safety mechanisms

| Requirement | Mechanism |
|---|---|
| Explicit authorization | `/authorize` for the exact spec hash from an actor in `authorized_actors`; SSH-signed in `signed` mode against `config/allowed_signers`. Runner-posted comments are marked and can never authorize; `ops.github` refuses to post `/authorize` or `/revoke` |
| No overlapping agent work | One runner per state directory (`runner.lock`); per-task `O_EXCL` lock files with heartbeat; GitHub claim with lease (earliest active claim wins, so two machines cannot both run a task); path-scope conflicts; `max_concurrent` |
| Allowlisted execution | Executors are argv templates with typed whole-argument parameters; paths must be relative and inside the worktree; no shell; the Claude Code executor is `enabled = false` |
| Retry limits | `max_attempts` (configuration cap, optionally lower per task); backoff `retry_backoff_minutes × attempt` |
| Resource budgets | Wall-clock timeout (process group killed); `RLIMIT_CPU`; memory limit (best effort: not enforced by macOS; not available on Windows); output size; runs and CPU hours per rolling day |
| Crash recovery | Leases in SQLite and on GitHub. On start, tasks left claimed or running by a dead runner of this worker are marked `interrupted` (orphaned child processes killed) and requeued or failed by attempt count; other workers' tasks only after their lease expires |
| Audit | Every transition, start and end appended to a hash-chained `audit.jsonl` (`python -m ops audit` verifies) |

State lives in `~/.crowdquant/runner` (SQLite, logs, worktrees, audit). Nothing there is committed.

## Running on the Mac mini

```sh
python -m ops sync              # discover tasks and check authorization; runs nothing
python -m ops run-once          # recover, sync, run at most one authorized task
python -m ops run --interval 300
python -m ops status            # regenerate status/*.json (CI checks freshness)
```

To start it at login, use a user `launchd` agent that runs `python -m ops run`. This is not installed automatically.

## Optional Windows RTX 5090 worker

The same runner runs on the Windows workstation with `ops/runner.local.toml`:

```toml
[worker]
id = "win-rtx5090"
capabilities = ["cpu", "gpu"]
```

It claims only tasks whose `requires` include `gpu` (or any task whose requirements it meets), coordinating exclusively through GitHub claim comments; it never shares files with the Mac mini. Setup and the benchmark are covered by the compute worker PR (`docs/compute_worker.md`).

## Machine-readable status

| File | Content | Maintained |
|---|---|---|
| `status/project.json` | Phase, policies, registry heads, experiment counts, approvers, executors, test count | Generated; CI `--check` |
| `status/roadmap.json` | Phases, exit gates, issues and pull requests | By hand; validated by tests |
| `status/experiments.json` | Latest state of each registered experiment | Generated; CI `--check` |
| `status/task_lifecycle.json` | States, transitions, labels, authorization rules | Generated; CI `--check` |
| `status/tasks.json` | Runner task states | `python -m ops status --tasks-from-runner` |
