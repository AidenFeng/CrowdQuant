# Optional compute worker (Windows RTX 5090)

The Windows workstation can run research compute tasks that benefit from a GPU (issue #30). It is optional: every CrowdQuant result must reproduce on the stdlib-only CPU path, and nothing depends on the worker being online.

## Principles

- **GitHub only.** The worker runs the same task runner (`docs/autonomy.md`) with capability `gpu`. It learns about tasks from issues and reports in issue comments. It shares no files with the Mac mini: no NAS, network drive, SMB share or synced folder is used, discovered or mounted.
- **Explicit authorization.** It runs only tasks authorized for their exact spec hash, like the Mac mini.
- **Allowlisted work.** The `benchmark` executor and the existing research executors. No Claude Code executor.
- **Results are reviewed.** Result files are written inside the task worktree and summarized in the issue. A human (or a PR from an interactive session) commits them; the worker never pushes.

## Setup (PowerShell, once)

```powershell
winget install --id Python.Python.3.12 -e
winget install --id GitHub.cli -e
winget install --id Git.Git -e
gh auth login                      # interactive; use a fine-grained token limited to this repository if possible
git clone https://github.com/AidenFeng/CrowdQuant.git $HOME\CrowdQuant
cd $HOME\CrowdQuant
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install numpy
pip install torch --index-url https://download.pytorch.org/whl/cu128   # CUDA build matching the installed driver
python -c "import torch; print(torch.cuda.is_available(), torch.cuda.get_device_name(0))"
```

Create `ops\runner.local.toml` (git-ignored) from `ops\runner.toml` and change:

```toml
state_dir = "~/.crowdquant/runner"   # local disk under the user profile; never a network path
[worker]
id = "win-rtx5090"
capabilities = ["cpu", "gpu"]
```

Then `python -m ops sync` and `python -m ops run-once`. Leave it unscheduled until the first benchmark has been reviewed. The activation prerequisites in `docs/autonomy.md` apply: a dedicated Windows user, trust files outside the repository, and single-worker operation (stop the Mac mini runner, or keep `multi_worker = false` on both, which makes each refuse tasks the other has claimed).

The result file is written inside the task worktree and is not uploaded. Only the log tail reaches the issue. Copy the JSON out of `~/.crowdquant/runner/worktrees/task-<n>/` before the next run of that task replaces the worktree.

Platform notes: resource limits other than the wall-clock timeout are POSIX-only and are not enforced on Windows; the lock files use heartbeats rather than process probes, because `os.kill` terminates processes on Windows.

## Benchmark

`research/benchmarks/montecarlo.py` times two workloads taken from CrowdQuant code paths: correlated inventory loss (one-factor Gaussian copula, 64 positions) and the cluster bootstrap. Backends: `stdlib`, `numpy`, `torch-cpu`, `torch-cuda`, `torch-mps`, each optional.

Validation before timing: each backend must match the exact mean loss, bootstrap mean and bootstrap variance, and match the reference backend (`numpy`) on CVaR95 and the tail probability, within 4 Monte Carlo standard errors from 32 batch means. A backend that fails is reported and not timed; the script exits non-zero. Timing uses one warm-up and repeated runs; speedups are ratios of median throughput with a bootstrap 95% interval over runs.

Run on the Windows worker through an authorized task, for example:

````markdown
```task
{"executor": "benchmark", "commit": "<full SHA of the reviewed revision>",
 "params": {"backends": "auto", "sims": 4194304, "repeats": 7,
 "worker": "win-rtx5090", "out": "research/benchmarks/results/win-rtx5090.json"}, "requires": ["gpu"],
 "paths": ["research/benchmarks/results/"], "budget": {"timeout_seconds": 1800, "max_attempts": 1}}
```
````

Interpretation: throughput on these synthetic workloads says nothing about markets. Use the GPU only for jobs where the measured speedup interval excludes 1 at the job's size, and keep the CPU result as the reference for any reported number.
