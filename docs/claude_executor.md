# Bounded Claude Code executor (design; disabled)

**Status: disabled** (`enabled = false` in `ops/runner.toml`). A test fails if the committed configuration enables it. This document is the design and the activation checklist. Activation needs a separate, explicit decision by the researcher.

## Purpose

The executor lets an authorized `agent:task` issue start one bounded, non-interactive Claude Code session on a fresh worktree at a pinned, reviewed commit. The session implements a focused change and commits it locally. A human reviews the result as a pull request. The executor never merges, never pushes on its own, and never touches `main`.

## Flow

```text
issue (task_authors) ──/authorize sha256 (signed)──▶ runner claims lease
   ▶ worktree at pinned commit
   ▶ claude -p … (sandboxed, no network for commands, no GitHub token)
   ▶ local commits in the worktree
   ▶ runner checks: history, scope, forbidden paths, size, validation commands   (ops/devloop.py)
   ▶ runner pushes agent/task-<issue>-<attempt> (no force, never main) and opens a draft PR
   ▶ human review and merge
```

## Runner-side validation and publication (implemented, `ops/devloop.py`)

Executors marked `development = true` (the Claude Code executor) go through these steps after the session exits with status 0. Each step fails closed: a failure is reported on the issue, counts as an attempt (`validation_failed`), and nothing is pushed.

1. **History.** Only commits on top of the pinned commit. Rejected: uncommitted or untracked files, no commits, merge commits, and history that no longer contains the pinned commit.
2. **Authorized scope.** Development specs must list `paths`; every changed file must lie inside them. A spec cannot authorize forbidden paths (`validate_spec`). Changes under `dev_forbidden_paths` are rejected even if listed: `.github`, `ops`, `config`, `research/registry`, `.claude`, `.gitmodules`, `.gitattributes`, `CLAUDE.md`, `AGENTS.md`, `pyproject.toml`, `uv.lock`.
3. **Content.** Rejected:
   - symbolic links and submodules;
   - files newly made executable;
   - binary files other than diagram PNGs;
   - more than `dev_max_changed_files` (40) files or `dev_max_diff_lines` (1,500) changed lines;
   - `/authorize` or `/revoke` in commit messages.
4. **Validation commands** (`dev_validation`, by default):
   - the test suite;
   - `crowdquant.integrity check`;
   - `crowdquant.holdout check`;
   - the diagram freshness check;
   - the status freshness check.

   They run in the worktree with the task environment and a timeout.
5. **Publication.** The runner pushes the validated head to `agent/task-<issue>-<attempt>` from its own clone. The push is refused for any other name, never forced, and idempotent: an existing branch at the same commit is reused, and one at a different commit is refused. The runner then opens a **draft** pull request against `dev_base_branch` (`main`) with the validation table, or reuses an existing one for that branch. The runner has no merge command.

**Session environment.** Development sessions and their validation run with:
- an empty per-task `HOME` (no `~/.ssh`, `~/.config/gh` or `~/.gitconfig`);
- `GIT_CONFIG_GLOBAL=/dev/null` and `GIT_CONFIG_NOSYSTEM=1` (no credential helper);
- no prompts;
- a placeholder author identity;
- only the environment allowlist (no tokens).

The runner's push uses the runner's own environment, after the session has exited.

**Duplicates and retries.** An identical development spec on another issue that is active or done is refused as a duplicate. `validation_failed` and `publish_failed` count as attempts, bounded by `max_attempts`; specs for development tasks should set `max_attempts` to 1.

**Residual risk.**
- Validation runs code written by the session, outside the Claude Code sandbox.
- With one operating-system user, that code could in principle reach credentials stored in the user's login Keychain.

The activation procedure therefore requires one of the following:
- a runner user whose GitHub credential is a fine-grained token stored outside the Keychain and readable only during the push step; or
- separate OS users for executing sessions and for publishing (preferred).

**Tests.** `tests/test_devloop_e2e.py` runs the whole loop against a temporary bare repository and `FakeGitHub` with a mock session, covering:
- success and the credential-free environment;
- failed validation;
- forbidden and out-of-scope paths;
- no commits, uncommitted files, symlinks, control text, oversized diffs and rewritten history;
- an interrupted session;
- duplicates and the retry limit;
- restricted and idempotent pushes, and PR reuse after a crash.

## Controls

| Risk | Control | Where |
|---|---|---|
| Unauthorized work | Same as every executor: issue by `task_authors`, SSH-signed `/authorize` of the exact spec, commit, executor and policy digest | `ops/taskrunner.py` |
| Unreviewed code or instructions | Worktree at a pinned commit contained in `main`; settings file read from that commit | runner, `--settings ops/claude/settings.json` |
| Project hooks, MCP servers, plugins loaded from the worktree | `--bare` skips hooks, skills, plugins, MCP auto-discovery, auto memory and CLAUDE.md; `--strict-mcp-config` with no config loads no MCP server | argv |
| Interactive escalation | `--permission-mode dontAsk` and `denyInsteadOfPrompting`: anything not allowed is denied; bypass mode disabled | argv, settings |
| Credential access | Deny rules for `~/.ssh`, `~/.crowdquant`, `~/.config/gh`, `~/.claude`, `~/.aws` and the Keychains; the same paths in the sandbox `denyRead`; the runner passes no tokens in the environment; a dedicated macOS user holds no credentials except the model API key | settings, runner, OS user |
| Pushing, GitHub actions, remote changes | Deny `git push`, `git remote`, `git config`, `gh`, `curl`, `wget`, `ssh`; command network blocked by the sandbox (no allowed domains); no GitHub token in the environment | settings |
| Editing trust and policy files | Edits denied under `.github/`, `ops/`, `config/`, `research/registry/`, `.claude/`; registry changes remain CI-checked and signature-bound | settings, CI |
| Unbounded cost or loops | `--max-turns` 1 to 40, `--max-budget-usd` 1 to 10 (client-side estimate), runner timeout and CPU limits, `max_runs_per_day`, one task at a time; task budgets should set `max_attempts` to 1 | argv, runner |
| Overlapping work | One lease per issue (runner leases, single worker); one worktree per task; branch per task | runner |
| Persistence of transcripts with secrets | `--no-session-persistence` | argv |

**Limits of these controls** (from the Claude Code documentation, checked 2026-12-07):
- The sandbox covers Bash commands and their child processes only. Read and Edit follow the permission rules.
- Bash permission patterns are not a security boundary against a determined command; the sandbox is.
- Sandboxing is supported on macOS (Seatbelt), Linux and WSL2, not on native Windows. The executor must not be enabled on the Windows worker.
- `--max-budget-usd` is an estimate made by the client.
- Settings keys should be re-checked against the settings reference at activation; the test only checks that the restrictive entries are present.

The dedicated operating-system user is the real boundary. Everything else narrows what an honest-but-mistaken session can do.

## Activation checklist (human)

1. Merge the runner PRs and apply the `main` ruleset (`docs/security/public_readiness.md`).
2. Review the runner-side validation and publication (`ops/devloop.py`, PR #37). The GitHub token must stay with the runner, outside the sandbox and the session's environment.
3. Create the dedicated macOS user (`docs/autonomy.md`, activation prerequisites). Optionally install `/Library/Application Support/ClaudeCode/managed-settings.json` with the same deny rules, so they apply regardless of the settings file at the pinned commit.
4. Provide the model credential to that user only, for example through an `apiKeyHelper` that reads a file owned by the runner user. `--bare` does not read OAuth or Keychain credentials. Set a spending limit on the API key.
5. Run one supervised task with `max_turns` 10 and `max_budget_usd` 2. Review the audit log, the session JSON and the diff.
6. Only then set `enabled = true`, in a pull request of its own that the researcher approves.
