# Bounded Claude Code executor (design; disabled)

**Status: disabled** (`enabled = false` in `ops/runner.toml`). A test fails if the committed configuration enables it. This document is the design and the activation checklist. Activation needs a separate, explicit decision by the researcher.

## Purpose

The executor lets an authorized `agent:task` issue start one bounded, non-interactive Claude Code session on a fresh worktree at a pinned, reviewed commit. The session implements a focused change and commits it locally. A human reviews the result as a pull request. The executor never merges, never pushes on its own, and never touches `main`.

## Flow

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/autonomous-development-system.dark.svg">
  <img alt="Layered target architecture: ChatGPT research director, GitHub coordination, Mac mini with disabled Claude Code executor, three validation groups, immutable report, restricted draft PR publication, and optional RTX 5090 worker." src="assets/diagrams/autonomous-development-system.light.svg">
</picture>

This overview separates implemented validation controls from the disabled development executor and pending worker activation. It does not imply a direct Mac-to-GPU connection or a deployed credential proxy.


```text
issue (agent:task, signed /authorize of spec + commit + executor + policy)
   ▶ runner creates a standalone workspace repository at the pinned commit
   ▶ isolation self-test (canary file, runner file, loopback network)       fail closed: isolation_failed
   ▶ claude -p … inside the enforced sandbox (no runner files, no Keychain, no GitHub token)
   ▶ local commits in the workspace
   ▶ export as a Git bundle (in the sandbox) ▶ import with fsck into the runner repository
   ▶ every commit inspected: scope, forbidden paths, modes, binaries, sizes, cumulative limits
   ▶ validation on read-only checkouts made by the runner (sandbox, no network, fresh scratch per check):
        trusted controls from the reviewed revision · reviewed regression tests · candidate checks
   ▶ every checked tree re-hashed unchanged ▶ validation report bound to the candidate tree hash
   ▶ lease and revocation re-confirmed on GitHub
   ▶ runner builds one commit whose tree equals the report's tree, pushes agent/task-<issue>-<attempt>, draft PR
   ▶ human review and merge
```

## Runner-side isolation, validation and publication (implemented, `ops/devloop.py`)

Executors marked `development = true` (the Claude Code executor) take this path. It was redesigned after the independent review of PR #38, which found three activation blockers. Each blocker was reproduced by a test that failed on the earlier design (`tests/test_devloop_e2e.py`, `test_review_*`). A follow-up review found that validation inputs were writable by the candidate; section 4 describes the fix (`test_followup_*`).

### 1. Enforced isolation (review finding 3)

Untrusted code is the session, the export step and every validation command, since validation imports code the session wrote. It runs only inside an enforced operating-system sandbox, never as plain processes of the runner's user.

- **macOS `sandbox-exec`** with a profile generated per task (`dev_isolation = "seatbelt"`). It denies reading or writing:
  - the runner's home directory;
  - the state directory;
  - the runner's repository, including `.git/config` and hooks;
  - the trust-file directory;
  - `/Volumes`.

  It also denies the Keychain services and denies writes anywhere except the task's workspace directory. It denies all network access, except for the session itself when its executor sets `network = true`: the model API. Validation and export never have network access.
- **Canary self-test before every development task.** A sandboxed probe must fail to read a canary file, fail to write a runner file and fail to connect to a loopback listener. Otherwise the attempt fails closed with `isolation_failed` before the session starts.
- **Where it runs.** Windows, Linux, `dev_isolation = "none"` or an unavailable `sandbox-exec` all refuse development tasks. A test-only pass-through exists in code but cannot be set from `runner.toml`.
- **Standalone workspaces.** The runner creates repositories that share no Git metadata with its clone. After untrusted code has touched a workspace, the runner never runs Git inside it. The session gets `HOME` and `TMPDIR` inside the workspace, no Git configuration, no prompts and no tokens.

A separate macOS user for untrusted code remains recommended as a second layer (activation checklist), but the runner no longer relies on it or on where a token is stored.

### 2. Every commit, and only a runner-built commit is published (review finding 1)

1. **Export and import.** Inside the sandbox, the session's commits are exported as a Git bundle. The export step refuses uncommitted files and the case of no commits. The runner copies the bundle (at most 50 MB), verifies it and imports it into its own repository with `transfer.fsckObjects`, under `refs/crowdquant/task-<issue>-<attempt>`.
2. **Per-commit inspection** in the runner's repository. Merge and root commits, and history that does not contain the pinned commit, are rejected. Every commit is checked on its own, renames as delete plus add, against:
   - **Authorized scope.** Every path must lie inside the spec's `paths`. Paths under `dev_forbidden_paths` are rejected even if listed (`validate_spec` refuses such specs too): `.github`, `ops`, `config`, `research/registry`, `.claude`, `.gitmodules`, `.gitattributes`, `CLAUDE.md`, `AGENTS.md`, `pyproject.toml`, `uv.lock`.
   - **Content.** Rejected: symlinks, submodules, files newly made executable, binaries other than diagram PNGs, and `/authorize` or `/revoke` in commit messages.
   - **Size.** Paths touched across all commits are capped at `dev_max_changed_files` (40). Cumulative changed lines across all commits are capped at `dev_max_diff_lines` (1,500). Every introduced file version is capped at `dev_max_blob_bytes` (1 MB).
3. **Validation** on read-only inputs, in three separately reported groups (section 4).
4. **Publication.** The runner builds one new commit from the candidate tree on top of the pinned commit, authored "CrowdQuant runner", and refuses to publish unless its tree equals the tree named in the validation report. The commit message carries `Validated-Tree:` and `Validation-Report: sha256:` trailers, and the pull request body includes the report. The session's intermediate commits and objects are never pushed. The runner pushes it to `agent/task-<issue>-<attempt>`:
   - only that name pattern is accepted;
   - the push is never forced;
   - it is idempotent: an existing branch at the same commit is reused, and one at a different commit is refused.

   It then opens a **draft** pull request against `dev_base_branch` (`main`), or reuses the existing one. The runner has no merge command.

### 3. One supervisor (review finding 2)

The session, export and validation steps run under one supervisor (`_Supervision` in `ops/taskrunner.py`), which provides:
- one wall-clock deadline (the task's `timeout_seconds`);
- one aggregate CPU budget (each process gets the remainder as its CPU limit, and the total is checked between and during steps);
- one output limit;
- lease heartbeats, renewal, revocation and rival-claim checks, and fencing.

Stopping kills the whole process group, including children a validation command started. Immediately before pushing, the runner re-reads the issue, checks for `/revoke` and rival claims, renews its lease and checks the margin. Any failure to confirm means `lease_lost` and nothing is published. Reported CPU time covers every step.

### 4. Immutable validation inputs (follow-up review)

The follow-up review found that every validation command ran in one writable checkout: the first candidate-controlled test could rewrite later checks or their inputs, so a passing sequence did not show that all checks ran against the published bytes. A test that changes a later check's input now reproduces this (`test_followup_candidate_test_cannot_alter_later_checks_or_the_harness`); it fails when inputs are writable.

- **Runner-made, read-only trees.** After inspection, the runner checks out from its own repository:
  - the **candidate** tree (the inspected head);
  - the **trusted** tree (the pinned, reviewed commit);
  - the **regression** tree, a runner-built commit of the candidate tree with `tests/` replaced by the reviewed revision's `tests/` (temporary index, no workspace involved).

  The sandbox profile for each check makes these trees readable and not writable. The only writable path is a fresh scratch directory per check, which holds `HOME` and `TMPDIR`; `PYTHONDONTWRITEBYTECODE` is set. Metadata of the ancestors of these paths is readable (path resolution needs it), but not their listings or contents.
- **Three groups, reported separately:**

  | Group | Config | What runs | Evidence value |
  |---|---|---|---|
  | Trusted controls | `dev_controls` | `crowdquant.integrity check --since <pinned commit>` and `crowdquant.holdout check`, imported from the trusted tree with `python -I ops/run_trusted.py`, reading the candidate tree as data | Independent of the candidate: candidate code is not executed |
  | Independent regression | `dev_regression` | The reviewed `tests/` against the candidate's code | Candidate code runs, but cannot change the tests or the harness; a signed spec may set `allow_regression_changes = true` for intended behaviour changes, which are then labelled "allowed by spec" |
  | Candidate checks | `dev_candidate_checks` | The candidate's own tests, diagram and status freshness | Required to pass, reported as candidate-authored, not as independent evidence |

- **Bound to the bytes.** After every check, the runner re-hashes all three checkouts in Python against the commits in its own repository (no Git inside a checkout). Any changed, added or removed file rejects the attempt. The validation report (`crowdquant.validation/1`) records the trusted revision, candidate head, candidate tree hash, regression commit and every check with its group and exit code. Its SHA-256 is written to the audit log (`dev_validated`), the state directory (`reports/`), the commit trailers and the pull request.
- **Fails closed when the trusted revision lacks the control.** The control runner `ops/run_trusted.py` must exist at the pinned commit, so the first development task must be pinned to a commit that already contains this change.

Residual: the regression group executes candidate code with read access to the candidate and reviewed trees; it can fail or pass its own process, but cannot alter what another check reads or what is published. Trusted controls do not execute candidate code, but they parse candidate files.

### 5. Model credential delivery and restricted egress (design, not implemented)

The session cannot authenticate today: the sandbox denies the runner's home and Keychain, and the environment allowlist passes no API key. The design for activation:

1. **No key inside the sandbox.** A runner-side local proxy holds a dedicated, spending-limited model API key (separate workspace or project, monthly cap, no other scopes), stored readable only by the runner's user. The sandboxed session gets `ANTHROPIC_BASE_URL=http://localhost:<port>` and a per-task random token that the proxy accepts for that task only and revokes at the end.
2. **Egress restricted at the operating-system level.** The session profile denies all network access except outbound TCP to that local port (`Isolation.profile(..., network=<port>)`, implemented and tested). The proxy forwards only to the model API host, only the messages endpoint, and enforces a per-task token and cost budget independent of the client-side `--max-budget-usd`.
3. **Dedicated low-privilege identity.** The session runs as a separate macOS user with no access to the runner's home, in addition to the sandbox.
4. **Validation and export** never receive the proxy port or the token.

Validated now with harmless fixtures (`tests/test_isolation_macos.py`): with a proxy port, a loopback listener on that port is reachable and a second listener is not; without network, both are blocked. **Not implemented:** the proxy itself, the per-task token, the executor configuration that selects proxy mode instead of `network = true`, and the dedicated user. Until they exist, `network = true` remains not domain-restricted and the executor stays disabled.

**Duplicates and retries.** An identical development spec on another issue that is active or done is refused as a duplicate. `validation_failed` and `publish_failed` count as attempts, bounded by `max_attempts`; specs for development tasks should set `max_attempts` to 1.

**Residual risks.**
- The session has network access (the model API), limited by Claude Code's own sandbox for its commands, but not by domain at the process level until the proxy design (section 5) is implemented.
- The Seatbelt profile starts from `allow default` and denies selected paths, services and the network. It is not a complete host-isolation proof; the canary self-test only shows that the listed boundaries hold.
- CPU limits are per process plus an aggregate check, so a validation command that starts many processes can exceed the budget by up to one heartbeat interval.
- `sandbox-exec` is deprecated by Apple but functional on this macOS release. The self-test is what makes its failure safe.

**Tests.** `tests/test_devloop_e2e.py` (31 tests) runs the whole loop against a temporary bare repository and `FakeGitHub` with a mock session. On macOS it uses the real sandbox.

- Original coverage:
  - success, published as a runner-built commit whose parent is the pinned commit, with session objects absent from the remote;
  - a credential-free environment;
  - failed validation;
  - forbidden and out-of-scope paths;
  - no commits, uncommitted files, symlinks, control text, oversized diffs and rewritten history;
  - an interrupted session;
  - duplicates and the retry limit;
  - restricted and idempotent pushes, and PR reuse.
- Finding 1:
  - a forbidden file added and removed in intermediate commits;
  - cumulative line churn;
  - a 2 MB intermediate file version;
  - a rename out of `ops/`;
  - an intermediate symlink.
- Finding 2:
  - `/revoke` during validation;
  - a rival claim during validation;
  - a GitHub outage at confirmation;
  - the aggregate wall-clock budget, with the killed validation's child process verified dead;
  - the aggregate CPU budget.
- Finding 3:
  - canary probes from the session and from validation cannot read the trust file, the runner's `.git/config` or the state directory, cannot write the runner's Git configuration or hooks, and cannot reach a loopback listener;
  - `dev_isolation = "none"` and a sandbox that does not hold both fail closed before the session runs;
  - the pass-through cannot be configured;
  - an opt-in Keychain canary (`CROWDQUANT_KEYCHAIN_TEST=1`).
- Follow-up review (immutable validation):
  - a candidate test that rewrites a later check's input, the later check and the sibling trusted tree is blocked, writes only its scratch directory, and the failing later check is reported;
  - a candidate edit of the control script does not change the trusted control's verdict;
  - the report's tree equals the published tree, and its hash appears in the commit trailers and the pull request;
  - re-hashing detects changed, added and removed files;
  - reviewed regression tests catch a behaviour change unless the signed spec allows it.

`tests/test_isolation_macos.py` checks the Seatbelt profile directly: read-only trees, writable scratch, denied secrets and listings, sqlite under a denied ancestor, no network, and proxy-port-only egress. CI runs these tests and the end-to-end suite on `macos-latest` with `CROWDQUANT_REQUIRE_SEATBELT=1`, so an unusable sandbox fails instead of skipping, and with the temporary-keychain canary enabled. The first run on the GitHub-hosted macOS runner passed, which reproduces the isolation results independently of the author's machine. The Ubuntu jobs skip them.

The repository's own test suite also passes inside the validation sandbox with read-only trees; fixtures that need sockets skip there.

## Controls

| Risk | Control | Where |
|---|---|---|
| Unauthorized work | Same as every executor: issue by `task_authors`, SSH-signed `/authorize` of the exact spec, commit, executor and policy digest | `ops/taskrunner.py` |
| Unreviewed code or instructions | Worktree at a pinned commit contained in `main`; settings file read from that commit | runner, `--settings ops/claude/settings.json` |
| Project hooks, MCP servers, plugins loaded from the worktree | `--bare` skips hooks, skills, plugins, MCP auto-discovery, auto memory and CLAUDE.md; `--strict-mcp-config` with no config loads no MCP server | argv |
| Interactive escalation | `--permission-mode dontAsk` and `denyInsteadOfPrompting`: anything not allowed is denied; bypass mode disabled | argv, settings |
| Credential access | Enforced runner sandbox: no reads of the runner's home, state, repository, trust files or `/Volumes`, no Keychain services, canary self-test per task (fail closed). Also Claude Code deny rules for `~/.ssh`, `~/.crowdquant`, `~/.config/gh`, `~/.claude`, `~/.aws` and the Keychains, and no tokens in the environment | `ops/devloop.py`, settings, runner |
| Pushing, GitHub actions, remote changes | Deny `git push`, `git remote`, `git config`, `gh`, `curl`, `wget`, `ssh`; command network blocked by the sandbox (no allowed domains); no GitHub token in the environment | settings |
| Editing trust and policy files | Edits denied under `.github/`, `ops/`, `config/`, `research/registry/`, `.claude/`; registry changes remain CI-checked and signature-bound | settings, CI |
| Unbounded cost or loops | `--max-turns` 1 to 40, `--max-budget-usd` 1 to 10 (client-side estimate), runner timeout and CPU limits, `max_runs_per_day`, one task at a time; task budgets should set `max_attempts` to 1 | argv, runner |
| Overlapping work | One lease per issue (runner leases, single worker); one standalone workspace per task; branch per task; duplicate specs refused | runner |
| Lease loss or revocation during validation | One supervisor over session, export and validation; synchronous confirmation before push | `ops/taskrunner.py` |
| Out-of-scope content in intermediate commits | Every commit inspected; only a runner-built commit of the validated tree is pushed | `ops/devloop.py` |
| Candidate alters validation inputs or the harness | Read-only runner-made trees, fresh scratch per check, trusted controls from the reviewed revision, reviewed regression tests, re-hash after validation, report bound to the published tree | `ops/devloop.py`, `ops/taskrunner.py` |
| Model key exposure, open egress | Design: runner-side proxy with a spending-limited key and per-task token; sandbox egress only to the proxy port (profile implemented and tested, proxy not implemented) | section 5 |
| Persistence of transcripts with secrets | `--no-session-persistence` | argv |

**Limits of these controls** (from the Claude Code documentation, checked 2026-12-07):
- The sandbox covers Bash commands and their child processes only. Read and Edit follow the permission rules.
- Bash permission patterns are not a security boundary against a determined command; the sandbox is.
- Sandboxing is supported on macOS (Seatbelt), Linux and WSL2, not on native Windows. The executor must not be enabled on the Windows worker.
- `--max-budget-usd` is an estimate made by the client.
- Settings keys should be re-checked against the settings reference at activation; the test only checks that the restrictive entries are present.

The enforced runner sandbox, demonstrated by the per-task self-test, is the boundary for untrusted code; a dedicated operating-system user adds a second layer. Everything else narrows what an honest-but-mistaken session can do.

## Activation checklist (human)

1. Merge the runner PRs and apply the `main` ruleset (`docs/security/public_readiness.md`).
2. Review the runner-side isolation, validation and publication (`ops/devloop.py`, PR #38, including the response to its independent review). Confirm `python -m ops preflight` reports the isolation self-test as passing on the Mac mini.
3. Create the dedicated macOS user (`docs/autonomy.md`, activation prerequisites). Optionally install `/Library/Application Support/ClaudeCode/managed-settings.json` with the same deny rules, so they apply regardless of the settings file at the pinned commit.
4. Approve the credential and egress design (section 5), create the dedicated spending-limited model API key, and review the proxy once it is implemented. Until then the executor cannot authenticate and its network is not domain-restricted, which is one more reason it stays disabled.
5. Run one supervised task with `max_turns` 10 and `max_budget_usd` 2. Review the audit log, the session JSON and the diff.
6. Only then set `enabled = true`, in a pull request of its own that the researcher approves.
