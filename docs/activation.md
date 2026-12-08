# Supervised runner activation (Mac mini, then RTX 5090)

This is the smallest procedure that takes the task runner from offline scaffolding to one supervised task on real issues. It does **not** activate the Claude Code executor, which stays `enabled = false` (`docs/claude_executor.md`). It does not collect market data, promote models or trade.

Every step marked **(human)** requires the researcher. Steps marked *(check)* are read-only commands that confirm the previous step. Stop at the first failed check and do not work around it.

## 0. Preconditions (human)

1. Merge the open stack in order, after review: #19 → #26 → #27 → #28 → #32 → #33 → #35 → #37 → #36 → #38 → #39. #37, the reader guides and figures, is already merged into #36 and above, so merging it first keeps every later diff to its own change.
2. Apply the `main` ruleset and enable secret scanning and push protection (`docs/security/public_readiness.md`). Without branch protection, `reviewed_ref = "origin/main"` does not guarantee review.
3. Create the approver SSH key and register it in `config/allowed_signers` in a PR of its own (`docs/approvals.md`).

## 1. Mac mini: identity and trust files

1. **(human)** Create a standard (non-admin) macOS user, for example `crowdquant-runner`. Do not sign it in to iCloud, and do not copy your SSH keys or password-manager data to it.
2. **(human)** Create the runner's GitHub credential, in this order of preference:
   - a separate machine account added as a collaborator; or
   - a fine-grained personal access token restricted to `AidenFeng/CrowdQuant`, with **Issues: read and write**, **Pull requests: read and write**, **Contents: read and write** (for `agent/task-*` branches only; the ruleset blocks `main`) and **Metadata: read**.

   As the runner user, run `gh auth login --with-token`. Store the token only in that user's account.
3. **(human)** As the runner user:
   ```sh
   git clone https://github.com/AidenFeng/CrowdQuant.git ~/CrowdQuant && cd ~/CrowdQuant
   mkdir -p ~/.crowdquant/trust && chmod 700 ~/.crowdquant
   cp config/allowed_signers ~/.crowdquant/trust/allowed_signers && chmod 644 ~/.crowdquant/trust/allowed_signers
   cp ops/runner.toml ops/runner.local.toml && chmod 600 ops/runner.local.toml
   ```
   In `ops/runner.local.toml`, set `runner_actors` to the machine account's login if you created one. Keep `authorization = "signed"`, `multi_worker = false` and `max_concurrent = 1`.
4. *(check)* `python3 -m ops preflight`. It changes nothing persistent. It checks the configuration, trust files, local state directory, tools, `reviewed_ref` and the authenticated GitHub login. It also runs the development-sandbox self-test in a temporary directory. Every line must be `OK`. These `WARN` lines are acceptable for a supervised first run, because the Claude Code executor stays disabled:
   - `separate runner identity`, when no machine account was created;
   - `worker-local config`;
   - `development network egress`: the disabled executor sets `network = true`, which is not domain-restricted until the model proxy exists;
   - `trusted validation controls`, until `reviewed_ref` contains `ops/run_trusted.py` (after PR #38 merges).

## 2. Mac mini: first supervised task

1. **(human)** Open an issue labelled `agent:task` with a harmless executor at a reviewed commit on `main`:
   ````markdown
   ```task
   {"executor": "integrity", "params": {}, "commit": "<full SHA on main>", "requires": ["cpu"],
    "paths": [], "budget": {"timeout_seconds": 600, "max_attempts": 1}}
   ```
   ````
2. *(check)* As the runner user, `python3 -m ops sync`. It runs nothing. The runner comments the authorization payload and labels the issue `agent:needs-authorization`.
3. **(human)** On your own account, with the approver key:
   - save the issue body;
   - run `python3 -m ops authorization-payload <issue> body.md --payload-only > payload.json`;
   - run `ssh-keygen -Y sign -f ~/.ssh/crowdquant_approver -n crowdquant-approval payload.json`;
   - comment `/authorize sha256:<digest>` with `principal: <name>` and the signature (`docs/autonomy.md`, step 2).
4. **(human, supervised)** As the runner user, in a terminal you watch: `python3 -m ops run-once`. Expect:
   - a claim comment;
   - a release comment with `succeeded`;
   - the label `agent:done`.
5. *(check)* Run `python3 -m ops audit` (the hash chain verifies) and `python3 -m ops tasks`.
6. **(human)** Repeat with `unittest`, then `compare_simulation` (`trials` around 400). Only after these three succeed, consider a background loop: `python3 -m ops run --interval 300`, as a user `launchd` agent you install yourself.

**Stop and deactivate** if any comment, label, audit entry or log differs from the above:
- stop the process;
- comment `/revoke` on the issue;
- leave the issue and the state directory as evidence.

## 3. RTX 5090 (optional, after the Mac mini has run supervised)

1. **(human)** On Windows, create a standard local user for the worker and follow the setup in `docs/compute_worker.md`. Use the same GitHub credential rules as step 1.2. The state directory goes on a local disk under that user's profile, never a network path.
2. **(human)** Stop the Mac mini runner while the Windows worker is being tried. Alternatively, keep `multi_worker = false` on both machines, so each refuses tasks the other has claimed.
3. *(check)* `python -m ops preflight` on Windows. Two extra `WARN` lines are expected:
   - CPU and memory limits do not apply there; only the timeout does.
   - `development isolation`: no enforced sandbox exists on Windows, so development tasks are refused there. This does not affect `cuda_check` or `benchmark`.

   The `development network egress` and `trusted validation controls` warnings from step 1.4 may also appear.
4. **(human, supervised)** Authorize and run, one at a time:
   - `cuda_check` with `"requires": ["gpu"]`;
   - then `benchmark` with `backends = "torch-cuda"` and `worker = "win-rtx5090"`.
5. *(check)* From any machine, run `python -m ops fetch-artifact <issue> --out research/benchmarks/results/win-rtx5090.json`. It must verify the posted SHA-256. Commit the file in a pull request for review.

## What stays disabled

- **Autonomous development (the Claude Code executor).** This is a separate decision and is not part of this procedure. It fails closed by construction:
  - session and validation code runs only in an enforced sandbox, demonstrated by a canary self-test before every task (`isolation_failed` otherwise);
  - `preflight` reports `FAIL` if a development executor is enabled without a passing self-test, with unrestricted network, or without trusted validation controls at `reviewed_ref`;
  - validation runs on read-only trees with trusted controls from the reviewed revision, and the published tree must equal the tree in the validation report;
  - Windows and Linux refuse development tasks.

  Neither an empty `HOME` nor where a token is stored is relied on. A separate OS user for untrusted code is recommended as an additional layer. Model credential delivery through a runner-side proxy, with sandbox egress only to the proxy port, is designed but not implemented (`docs/claude_executor.md` section 5). Prerequisites: `docs/claude_executor.md`.
- **Multiple workers at once** (`multi_worker = true`). Leave it off until single-worker operation on both machines has been observed.
- **Market data collection, model promotion and live trading.** Not authorized by this procedure.
