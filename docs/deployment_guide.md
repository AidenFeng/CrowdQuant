# Development and deployment guide

[Home](../README.md) · [Research guide](research_guide.md) · [Detailed runner protocol](autonomy.md)

## 01 / Architecture and responsibilities

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/autonomous-development-system.dark.svg">
  <img alt="Layered target architecture: ChatGPT research director, GitHub coordination, Mac mini with disabled Claude Code executor, three validation groups, immutable report, restricted draft PR publication, and optional RTX 5090 worker." src="assets/diagrams/autonomous-development-system.light.svg">
</picture>

The figure describes the intended architecture and the runner-side code in the development stack, not an activated service. [Compact overview](assets/diagrams/collaboration-overview.svg) and [detailed infrastructure](assets/diagrams/dev-infrastructure.svg) provide complementary views. The GPU worker is an optional GitHub-coordinated worker, not a direct connection to the Mac.

The target is a small, auditable research system, not a distributed trading platform. GitHub coordinates work. Mac mini is the intended primary runner, and Windows RTX 5090 provides optional compute. No NAS, network shares or shared database are used.

| Actor | Responsibility | Boundary |
| --- | --- | --- |
| Researcher | Set research direction, authorize tasks, review and approve changes | Owns approval keys; no delegated live-trading permission |
| ChatGPT | Review pushed code and evidence; propose research and tasks | No access to unpushed local work; no self-authorization or merge |
| Claude Code | Implement scoped changes in a development branch | Autonomous executor remains disabled; if enabled, sessions run in an enforced sandbox and never hold GitHub credentials |
| GitHub | Issues, PRs, review and CI history | Public comments are untrusted; identity alone is not signed approval |
| Mac mini | Local task orchestration and bounded offline work | Service not deployed; separate OS identity and trust controls required |
| RTX 5090 | Optional CUDA computation and benchmarks | Actual device run pending; no code-pushing or autonomous Claude execution |

## 02 / The task loop

1. A task author creates a scoped issue with an allowlisted executor, full commit SHA, parameters, capabilities, paths and resource limits.
2. The researcher signs the authorization payload covering the exact task, revision, executor and policy.
3. A runner verifies identity and signature, claims a lease and checks out the pinned revision in a local worktree.
4. The runner executes an allowlisted command, renews its lease and enforces available limits. Ambiguous claims or revision mismatches fail closed.
5. Results and audit records are returned for review; declared benchmark artifacts can be retrieved and hash-checked.
6. For development tasks (the disabled Claude Code executor), the runner validates and publishes; the session never does (PR #38, pending review):
   - Untrusted code runs only in an enforced macOS sandbox, proven by a canary self-test before each task.
   - Every session commit is inspected for scope, forbidden paths, content and size.
   - Validation runs on read-only checkouts made by the runner, with a fresh scratch directory per check. Trusted controls come from the reviewed revision and the reviewed tests run against the candidate's code; candidate-authored checks are reported separately. Every tree is re-hashed unchanged afterwards, and the validation report is bound to the candidate tree hash.
   - The lease and revocation state are re-confirmed.
   - The runner pushes one commit whose tree equals the report's tree and opens a draft PR. It never merges.

### Validation evidence and trust boundaries

| Validation group | Input and authority | Interpretation |
| --- | --- | --- |
| Trusted controls | Reviewed revision; candidate files read as data | Independent integrity and holdout checks under the pinned controls |
| Reviewed regression tests | Reviewed tests against candidate code | Regression evidence; permitted behavior changes must be explicitly authorized and reported |
| Candidate-authored tests | Candidate tree | Useful implementation evidence, not independent validation |

The runner creates read-only checkouts, supplies a separate writable scratch directory per check, re-hashes the inputs and binds the validation report to the published tree. Passing the checks does not establish full host isolation, guarantee correctness or authorize deployment. macOS-specific CI provides evidence for the tested isolation cases, not every host configuration.

### Model API access (proposed)

The model credential must remain outside the untrusted session. The proposed runner-side proxy would hold the spending-limited key, issue a per-task token and restrict session egress to its local port; validation and export would remain offline. Local-port sandbox rules have been tested with harmless fixtures, but the proxy, token lifecycle, dedicated execution identity and live authentication are not implemented. The executor stays disabled pending separate approval. See [executor design](claude_executor.md) section 5.

See [autonomy](autonomy.md) for the task state machine and [Claude executor](claude_executor.md) for the disabled executor design. A signed task is not a model approval or a grant of market data access.

## 03 / Capability and deployment matrix

| Capability | Code status | Operational status |
| --- | --- | --- |
| Unit tests, integrity checks, offline evaluation | Implemented | Callable offline |
| GitHub task inbox and priority | Implemented | Runner service not activated |
| Signed task authorization and leases | Implemented | No configured approver; real remote lease trial pending |
| Benchmark and artifact transfer | Implemented | Actual Windows worker trial pending |
| CUDA device check | Implemented | Actual RTX 5090 run pending |
| Sandboxed Claude Code execution | Disabled configuration and design | Not authorized or deployed |
| Sandboxed post-session validation, restricted push and draft PR | Implemented (PR #38, pending review) | Not activated; executor disabled |
| Model credential proxy and restricted session egress | Proxy and task tokens proposed; local-port rule tested | Not implemented or authorized |
| Live market collection or trading | Disabled | Not authorized |

The matrix describes the documented development stack, not a live status monitor. Inspect [status/project.json](../status/project.json), the latest PRs and deployment logs for actual operational evidence.

## 04 / Human-controlled activation

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/activation-roadmap.dark.svg">
  <img alt="Six proposed activation gates: repository readiness, reviewed baseline, trust and isolation, supervised offline run, GPU validation and autonomous research loop." src="assets/diagrams/activation-roadmap.light.svg">
</picture>

| Gate | Acceptance evidence |
| --- | --- |
| Repository protection | Main ruleset verified on GitHub; required CI; secret scanning and push protection enabled; human approval boundaries reviewed |
| Reviewed baseline | Stacked development changes reviewed and merged by the owner in dependency order; CI rechecked after retargeting |
| Trust setup | Dedicated OS identity, isolated credentials, external signer and policy files; human approver key configured |
| Offline smoke test | `python -m ops preflight` passes; one explicitly authorized task completes under supervision ([activation procedure](activation.md)); audit chain and artifact hash verify; no overlapping worker |
| GPU validation | CUDA check and benchmark on the actual RTX 5090; validated numerical agreement before timing |
| Autonomous development | Isolation self-test passes on the runner; post-session validation and restricted publication independently re-reviewed; model credential proxy (designed in `docs/claude_executor.md` section 5) implemented and reviewed; supervised run; separate approval to enable |
| Ongoing operation | Bounded task budgets, recovery, logging and a documented stop procedure; multi-worker leases tested before enabling concurrent workers |

Do not run real tasks until the relevant gates are met. The default is single-worker operation. The design does not treat a worktree, an empty `HOME` or a Bash allowlist as a security boundary. For untrusted code, the boundary is the enforced sandbox, which must be demonstrated before each task.

## 05 / Choose compute by evidence

CPU execution is the reference path. The Mac mini benchmark reports local MPS throughput on synthetic Monte Carlo and bootstrap workloads; it does not establish an advantage on every research task.

Use the Windows worker only when the task benefits from CUDA and the numerical checks pass. Retrieve the declared result artifact, verify its hash, and record hardware, backend, seed, workload and timing configuration. Compare like-for-like workloads, not unrelated timing results.

[Compute worker setup](compute_worker.md) · [Benchmark methodology](../research/benchmarks/README.md)

## 06 / Where to look when something stops

| Symptom | Check first |
| --- | --- |
| No new PRs or commits | Is the interactive session idle? Is an authorized runner actually deployed? GitHub cannot reveal local unpushed work. |
| Tasks wait for authorization | Check the signed task digest, current reviewed revision and external signer configuration. Do not weaken signed mode. |
| Task claim or renewal fails | Review lease and audit state; keep single-worker mode. Do not retry an ambiguous claim blindly. |
| Results exist only on a worker | Retrieve declared artifacts using the documented hash-verification path. Never rely on shared storage. |
| CI passes but no model can promote | Check data permission, evidence class, holdout provenance, registered thresholds and signed human decision. |

## Detailed references

- [Public repository readiness](security/public_readiness.md): proposed settings and audit limitations.
- [Main ruleset proposal](security/main-ruleset.json): owner must review before applying.
- [Authenticated approvals](approvals.md): key ownership and signature semantics.
- [Autonomous infrastructure](autonomy.md): setup, lease, limits and audit behavior.
- [Claude executor design](claude_executor.md): disabled controls and activation prerequisites.
- [Supervised activation](activation.md): minimal human procedure for the Mac mini and RTX 5090, with the read-only preflight.
- [Visual design](visual_design.md): reproducible diagrams and English-only documentation.

No operational setting, authorization, production model or trading permission is changed by this documentation.
