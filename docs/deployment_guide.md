# Development and deployment guide

[Home](../README.md) · [Research guide](research_guide.md) · [Detailed runner protocol](autonomy.md)

## 01 / Architecture and responsibilities

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/collaboration-overview.dark.svg">
  <img alt="Target collaboration loop, with Mac mini and RTX 5090 activation pending." src="assets/diagrams/collaboration-overview.light.svg">
</picture>

The high-level view is the intended collaboration model, not a live deployment diagram. The detailed view below describes the underlying infrastructure.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/dev-infrastructure.dark.svg">
  <img alt="Researcher and planning agents coordinate through GitHub, with a local Mac mini runner and optional GPU worker. The autonomous Claude Code executor is disabled." src="assets/diagrams/dev-infrastructure.light.svg">
</picture>

The target is a small, auditable research system, not a distributed trading platform. GitHub coordinates work. Mac mini is the intended primary runner, and Windows RTX 5090 provides optional compute. No NAS, network shares or shared database are used.

| Actor | Responsibility | Boundary |
| --- | --- | --- |
| Researcher | Set research direction, authorize tasks, review and approve changes | Owns approval keys; no delegated live-trading permission |
| ChatGPT | Review pushed code and evidence; propose research and tasks | No access to unpushed local work; no self-authorization or merge |
| Claude Code | Implement scoped changes in a development branch | Autonomous executor remains disabled |
| GitHub | Issues, PRs, review and CI history | Public comments are untrusted; identity alone is not signed approval |
| Mac mini | Local task orchestration and bounded offline work | Service not deployed; separate OS identity and trust controls required |
| RTX 5090 | Optional CUDA computation and benchmarks | Actual device run pending; no code-pushing or autonomous Claude execution |

## 02 / The task loop

1. A task author creates a scoped issue with an allowlisted executor, full commit SHA, parameters, capabilities, paths and resource limits.
2. The researcher signs the authorization payload covering the exact task, revision, executor and policy.
3. A runner verifies identity and signature, claims a lease and checks out the pinned revision in a local worktree.
4. The runner executes an allowlisted command, renews its lease and enforces available limits. Ambiguous claims or revision mismatches fail closed.
5. Results and audit records are returned for review; declared benchmark artifacts can be retrieved and hash-checked.
6. A future Claude implementation path needs post-run validation, restricted branch push and draft PR creation. These steps are not yet implemented in the documented revision.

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
| Post-session test and path validation, push and draft PR | Proposed | Not implemented |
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
| Offline smoke test | One explicitly authorized task completes; audit chain and artifact hash verify; no overlapping worker |
| GPU validation | CUDA check and benchmark on the actual RTX 5090; validated numerical agreement before timing |
| Autonomous development | Post-session validation and restricted PR publication implemented and independently reviewed; supervised run; separate approval to enable |
| Ongoing operation | Bounded task budgets, recovery, logging and a documented stop procedure; multi-worker leases tested before enabling concurrent workers |

Do not run real tasks until the relevant gates are met. The default is single-worker operation. The design does not treat a worktree or Bash allowlist as a complete security boundary.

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
- [Visual design](visual_design.md): reproducible diagrams and English-only documentation.

No operational setting, authorization, production model or trading permission is changed by this documentation.
