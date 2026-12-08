# Public repository readiness

The repository became public on 2026-12-07. This record covers the audit done then, the settings it proposes, and the decisions that only the repository owner can make. Nothing here was changed on GitHub: no history was rewritten and no setting or permission was changed.

## Audit (2026-12-07)

**Scope.** All 38 commits on all 8 branches (295 distinct blobs, every version of every file), all 34 issues and their comments, and the comments and reviews on PRs #19, #26, #27, #28, #32 and #33.

**Method.** A pattern scan of every historical blob and of the GitHub text for: provider tokens (GitHub, Anthropic, OpenAI, AWS, Google, Slack), private keys, `password`/`secret`/`api_key` assignments, personal email domains, home-directory paths, private IP ranges, local hostnames, SSH public keys, and NAS or network-share references. Suspicious file names (`.env`, `.pem`, `.key`, SQLite, logs, `id_*`) were listed separately, along with blobs over 2 MB. Commit identities were also listed.

| Check | Result |
|---|---|
| Credentials, tokens, private keys | None found, in any revision or comment |
| Commit identities | GitHub no-reply address for all 37 commits by the owner; one commit by `research@example.invalid` |
| Personal data | No email addresses, home paths, IP addresses or hostnames. The only identifier is the public GitHub login in `ops/runner.toml` and clone URLs. `tests/test_fieldobs.py` holds deliberately fake PII (`jane@gmail`, `192.168.1.20`) to test redaction |
| Market or third-party data | None committed. The repository contains synthetic data, validation outputs and one benchmark result (`research/benchmarks/results/mac-mini.json`, hardware and library versions only) |
| Trust material | `config/allowed_signers` contains only comments (no keys). Runner trust files live outside the repository |
| NAS | Mentioned only as "not used" in docs, diagrams and tests |
| Files to remove from history | None |

**Finding caused by going public (fixed).** The task runner accepted lease claim notes from any commenter. On a public repository, anyone could post a forged claim to block a task, or in multi-worker mode take precedence over it. Fixed in PR #32 (`2a088a5`): claim notes count only from `runner_actors`, task specs only from issues by `task_authors`, and malformed notes fail closed. Authorization (`/authorize`, `/revoke`) was already restricted to `authorized_actors` and, in the default mode, to SSH signatures.

**Limits of the audit.** It used pattern matching, not a dedicated scanner such as gitleaks. Images were not inspected for embedded text (they are generated from `docs/assets/diagrams/build.py`). Earlier comment edits on GitHub keep their own history, which was not reviewed.

## Current GitHub settings (read-only check)

| Setting | Value | Assessment |
|---|---|---|
| Branch protection or rulesets on `main` | None | **Gap**: the account agents use can push to `main` directly |
| Secret scanning and push protection | Disabled | **Gap**: free for public repositories |
| Dependabot security updates | Disabled | Low impact: the package has no runtime dependencies |
| Actions allowed | All, SHA pinning not required | Pinned in this change (#17) |
| Default workflow token | `contents: read`; cannot approve PRs | Good |
| Forking | Allowed | Fine for a public research repository; fork PRs run CI with a read-only token and no secrets |
| Wiki, Pages | Off | Good |

## Proposed settings (owner decision)

1. **Ruleset for `main`**, as in `docs/security/main-ruleset.json`:
   - no deletion and no force-push;
   - changes only through pull requests, with review threads resolved;
   - required checks `test (3.11)` and `test (3.13)`, branch up to date;
   - no bypass actors.

   ```sh
   gh api -X POST repos/AidenFeng/CrowdQuant/rulesets --input docs/security/main-ruleset.json
   ```

   No approving review is required. GitHub does not let an account approve its own pull request, and agents share the owner's account, so a required approval would either block every merge or be met by the agent. The human control remains: only the owner merges. A second GitHub account for agents (below) would make a required review meaningful.
2. **Secret scanning and push protection**: Settings → Code security → enable both. Free on public repositories, with no effect on workflows.
3. **Separate machine identity for agents (recommended).** Create a machine account with a fine-grained token limited to this repository: issues and pull requests read/write, contents write on non-`main` branches only. With it:
   - `runner_actors` and the agents' commits are distinguishable from the owner;
   - the ruleset can require one approving review from the owner;
   - `authorized_actors` never overlaps with an agent login.
4. **Optional:** require signed commits on `main`, once the owner signs merges.

After step 1, `reviewed_ref = "origin/main"` in the runner becomes meaningful: a commit reached `main` only through a pull request with passing checks. It is still not proof of human review unless step 3 is also done.

## Minimum human actions, in order

| # | Action | Unblocks |
|---|---|---|
| 1 | Apply the `main` ruleset (one command above) | Meaningful `reviewed_ref`; CI as a merge gate |
| 2 | Enable secret scanning and push protection | Leak prevention on a public repository |
| 3 | Review and merge PRs #19, #26, #27, #28, #32, #33, #35, #37, #36, #38 and #39, in that order (`docs/activation.md`) | Everything below |
| 4 | Create the approver SSH key and add it to `config/allowed_signers` in a PR of its own (`docs/approvals.md`) | Signed approvals, signed task authorization |
| 5 | Create the runner's macOS user and trust files, then follow the supervised procedure (`docs/activation.md`) | Running the task runner |
| 6 | Decide on a machine account for agents | Required reviews, separated identities |
| 7 | Decide on the Claude Code executor (`docs/claude_executor.md`); it stays disabled until then | Autonomous implementation tasks |
