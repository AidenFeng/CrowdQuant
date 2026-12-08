# Optional compute worker (Windows RTX 5090)

The Windows workstation can run research compute tasks that benefit from a GPU (issue #30). It is optional: every CrowdQuant result must reproduce on the stdlib-only CPU path, and nothing depends on the worker being online.

## Principles

- **GitHub only.** The worker runs the same task runner (`docs/autonomy.md`) with capability `gpu`. It learns about tasks from issues and reports in issue comments. It shares no files with the Mac mini: no NAS, network drive, SMB share or synced folder is used, discovered or mounted.
- **Explicit authorization.** It runs only tasks authorized for their exact spec hash, like the Mac mini.
- **Allowlisted work.** The `benchmark` executor and the existing research executors. No Claude Code executor.
- **Results are reviewed.** Result files declared by the executor (`artifacts`) are copied out of the worktree, kept under `state_dir/artifacts/`, and posted on the issue with their SHA-256. A human (or a PR from an interactive session) commits them; the worker never pushes.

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

Then `python -m ops preflight`, `python -m ops sync` and `python -m ops run-once`, following the supervised procedure in `docs/activation.md`. Leave it unscheduled until the first benchmark has been reviewed. The activation prerequisites in `docs/autonomy.md` apply: a dedicated Windows user, trust files outside the repository, and single-worker operation (stop the Mac mini runner, or keep `multi_worker = false` on both, which makes each refuse tasks the other has claimed).

**Retrieving results (#34 item 7).** After a successful run the runner copies each declared result file (for `benchmark`: `out`) to `state_dir/artifacts/task-<n>/attempt-<k>/` and posts it on the issue as a base64 block with its size and SHA-256. Fetch and verify it from any machine with:

```sh
python -m ops fetch-artifact <issue> --path research/benchmarks/results/win-rtx5090.json --out research/benchmarks/results/win-rtx5090.json
```

Only comments from `runner_actors` are read, and the content must match the posted hash. A result file that is missing, larger than 40,000 bytes, not UTF-8, or a link leaving the worktree fails the attempt (`artifact_error`). Commit the fetched file in a pull request.

Platform notes: resource limits other than the wall-clock timeout are POSIX-only and are not enforced on Windows; the lock files use heartbeats rather than process probes, because `os.kill` terminates processes on Windows.

## Benchmark

`research/benchmarks/montecarlo.py` times two workloads taken from CrowdQuant code paths: correlated inventory loss (one-factor Gaussian copula, 64 positions) and the cluster bootstrap. Backends: `stdlib`, `numpy`, `torch-cpu`, `torch-cuda`, `torch-mps`, each optional.

Resource bounds (#34 item 6): `sims` at most 2^23, stdlib simulations at most 2^17, `repeats` 1 to 15, enforced both by the executor definition (`int:32000..8388608`, `int:1..15`) and by the script, which also refuses a run whose estimated peak memory (about 48 bytes per simulation plus 256 MB for chunks) exceeds `--max-memory-mb` (default 2048). The estimate is recorded in the result. Memory limits are not enforced by the operating system on macOS or Windows, so these bounds are the control there.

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
