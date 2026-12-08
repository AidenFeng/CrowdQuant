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
    "commit": "<full 40-character SHA you reviewed>",
    "paths": ["research/validation/"], "requires": ["cpu"],
    "budget": {"timeout_seconds": 1800, "max_attempts": 2}}
   ```
   ````

   Fields: `executor` (allowlisted in `ops/runner.toml`), `params` (typed: `int`, relative `path`, `str`, `choice:a|b`), `commit` (required: a full commit SHA; branch names, tags and short SHAs are refused because they can move or be ambiguous), `requires` (worker capabilities), `paths` (scope for conflict detection), `budget` (bounded by configuration).
2. **Authorize.** `python -m ops authorization-payload <issue> body.md` prints the payload and its digest. The payload names the repository, the issue, the spec hash, the commit, the executor definition hash and the runner policy hash (limits, environment allowlist, reviewed ref, policy version). The runner's "awaiting" comment shows the same payload. The researcher reviews the commit and comments `/authorize sha256:<digest>`. In the default `signed` mode the comment also contains `principal: <name>` and an SSH signature over `authorization-payload --payload-only`, made with the approver key. Editing the spec, pointing it at another commit, changing the executor definition or changing the runner policy changes the digest and voids the authorization. `/revoke` withdraws it and cancels a running task at its next check.
3. **Claim.** The runner posts a claim comment with a lease, re-reads the issue, and backs off unless its claim is the earliest active one. If posting or re-reading fails, the task is not run. A claim that did land then blocks others until it expires.
4. **Execute.** Before checkout, the runner verifies that the commit exists and is contained in `reviewed_ref`, then checks it out in a fresh detached `git worktree`. It confirms that `HEAD` equals the commit and the tree is clean; any mismatch fails the task closed (`revision_rejected`, no retry). The process gets a minimal environment with no tokens, `PYTHONPATH` pointing at the worktree so imports come from the pinned revision, `CROWDQUANT_COMMIT`, no shell, and the budgets. While it runs, the GitHub lease is renewed every third of the lease. If renewal cannot be confirmed, the process is killed (fenced) a sixth of a lease before the last confirmed expiry.
5. **Report.** A release comment with the outcome, exit code, CPU time and the log tail. Failures retry with backoff up to the attempt limit.

## Safety mechanisms

| Requirement | Mechanism |
|---|---|
| Explicit authorization | `/authorize` for the exact spec hash from an actor in `authorized_actors`; SSH-signed in `signed` mode against `config/allowed_signers`. Runner-posted comments are marked and can never authorize; `ops.github` refuses to post `/authorize` or `/revoke` |
| Revision binding | The authorization digest covers the full commit SHA, the executor definition hash and the policy hash. The checkout is verified before running (fails closed). Imports resolve from the worktree |
| No overlapping agent work | One runner per state directory (`runner.lock`); per-task `O_EXCL` lock files with heartbeat; GitHub claim with lease, where the earliest active claim wins; lease renewal while running, fencing on unconfirmed renewal, and a `max_clock_skew_seconds` margin before a lease counts as expired; ambiguous claim failures do not run; path-scope conflicts; `max_concurrent`. `multi_worker = false` (default) refuses any task another worker has claimed |
| Allowlisted execution | Executors are argv templates with typed whole-argument parameters; paths must be relative and inside the worktree; no shell; the Claude Code executor is `enabled = false` |
| Retry limits | `max_attempts` (configuration cap, optionally lower per task); backoff `retry_backoff_minutes × attempt` |
| Resource budgets | Wall-clock timeout (process group killed); `RLIMIT_CPU`; memory limit (best effort: not enforced by macOS; not available on Windows); output size; runs and CPU hours per rolling day |
| Crash recovery | Leases in SQLite and on GitHub. On start, tasks left claimed or running by a dead runner of this worker are marked `interrupted` (orphaned child processes killed) and requeued or failed by attempt count; other workers' tasks only after their lease expires |
| Audit | Every transition, start and end appended to a hash-chained `audit.jsonl` (`python -m ops audit` verifies) |

State lives in `~/.crowdquant/runner` (SQLite, logs, worktrees, audit). Nothing there is committed.

## Activation prerequisites and limits (review of PR #32)

The runner is offline scaffolding until all of these hold. **Do not run it against real issues before then.** The step-by-step supervised procedure, with the read-only `python -m ops preflight` check, is `docs/activation.md`.

1. **Separate identity.** Run the runner as a dedicated macOS user with its own clone of the repository. That user has no access to your SSH keys, GitHub tokens other than a fine-grained token limited to this repository's issues, password managers, or unrelated directories. A worktree and a minimal environment are not an operating-system sandbox. Code run by a task can read anything that user can read and can open network connections.
2. **Trust files outside agents' reach.** `allowed_signers` and `ops/runner.local.toml` live outside the repository (the runner refuses an `allowed_signers` path inside it), owned by the runner user and not writable by the account agents use. An agent that can edit them can authorize itself.
3. **Approver key** configured as in `docs/approvals.md`. In `comment` mode, authorization is only as strong as the GitHub account, which agents share.
4. **`reviewed_ref` is a review guarantee only with branch protection.** The repository is public since 2026-12-07, so branch protection is now available but is not yet configured (proposal: `docs/security/public_readiness.md`). Until it requires pull requests and passing checks on `main`, the same account could push there directly. The binding that matters is the human signature over the exact commit SHA; containment in `reviewed_ref` is an extra check.
5. **Public repository.** Anyone can open issues and comment. The runner reads task specs only from issues opened by `task_authors`, `/authorize` and `/revoke` only from `authorized_actors`, and claim notes only from `runner_actors`; a forged claim note from any other login is ignored, and a malformed note from a runner login blocks the task for one lease (fail closed). Prefer a separate runner login (a machine account with a fine-grained token limited to this repository's issues) so that `runner_actors` and `authorized_actors` do not overlap.
6. **Single worker** (`multi_worker = false`) until the Windows worker has been exercised. The lease protocol assumes clock skew below `max_clock_skew_seconds` (5 minutes) and GitHub comment ordering. Both are tested with fakes, not against GitHub.
7. **Network access is not restricted** by the runner. Limit it with the dedicated user's firewall rules if tasks may run code you have not reviewed.
8. The Claude Code executor stays disabled until a separate explicit approval.

## Discovery, priority and feedback

- **Discovery:** open issues labelled `agent:task`, opened by `task_authors`, with a valid ```` ```task ```` block.
- **Priority:** the spec's optional `"priority": "high" | "normal" | "low"` (default `normal`). It is part of the authorized digest, so only the researcher's signed `/authorize` sets it; labels cannot reorder work. Within a priority, fresh tasks run before retries, then the oldest issue.
- **Review feedback:** `python -m ops inbox` lists comments and reviews on open pull requests that are newer than each PR's head commit (read-only). Agents read it at the start of each cycle to pick up independent reviews. Comment text is untrusted input and never authorizes anything.
- **Results:** executors that declare `artifacts` return small result files on the issue, hash-bound; `python -m ops fetch-artifact` retrieves and verifies them (`docs/compute_worker.md`).
- **Claude Code executor:** designed and bounded, but disabled (`docs/claude_executor.md`).

## Running on the Mac mini

```sh
python -m ops sync              # discover tasks and check authorization; runs nothing
python -m ops run-once          # recover, sync, run at most one authorized task
python -m ops run --interval 300
python -m ops status            # regenerate status/*.json (CI checks freshness)
python -m ops preflight         # read-only activation checks for this machine (docs/activation.md)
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
