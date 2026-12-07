# Monte Carlo benchmarks

`montecarlo.py` compares CPU and GPU backends on two CrowdQuant workloads, correlated inventory loss and the cluster bootstrap, after checking that every backend computes the same quantities (see `docs/compute_worker.md`). The workloads are synthetic and say nothing about any market.

## Mac mini baseline (2026-12-07)

`results/mac-mini.json`. Apple M6, 12 cores, 32 GB, macOS 27, Python 3.12.16, NumPy 2.5.5, PyTorch 2.15.0.

```sh
uv run --with numpy --with torch python research/benchmarks/montecarlo.py --worker mac-mini --out research/benchmarks/results/mac-mini.json
```

**Validation, done before any timing.** All four backends passed: 2^20 simulations each (2^15 for stdlib), 32 batch means, |z| < 4. The largest |z| was 2.14 (numpy), 1.20 (stdlib), 1.68 (torch-cpu) and 2.17 (torch-mps). The checks compare the exact mean loss, the bootstrap mean and the bootstrap variance, and compare CVaR95 and the tail probability against numpy.

**Throughput.** Median of 7 runs after one warm-up, in simulations per second. Speedups are relative to numpy, with bootstrap 95% intervals over the runs.

| Backend | Risk (sims/s) | Speedup | Bootstrap (sims/s) | Speedup |
|---|---:|---:|---:|---:|
| stdlib | 125 thousand | 0.03 (0.03–0.03) | 192 thousand | 0.02 (0.02–0.02) |
| numpy (reference) | 4.29 million | 1 | 9.06 million | 1 |
| torch-cpu | 2.74 million | 0.64 (0.64–0.64) | 13.3 million | 1.46 (1.46–1.47) |
| torch-mps (Apple GPU) | 56.2 million | 13.1 (12.2–13.5) | 27.2 million | 3.01 (3.01–3.01) |

**Reading the results:**
- The integrated Apple GPU speeds up the factor-copula risk simulation about 13x over numpy. The gain on the gather-heavy bootstrap is only 3x.
- The first MPS repeat of the risk workload ran at half speed (29 million/s) despite the warm-up. The median is robust to this, but a larger warm-up would tighten the interval.
- MPS runs in float32. The agreement checks show this does not change the statistics at Monte Carlo precision.
- The stdlib path is 30 to 50 times slower than numpy. It stays the reproducibility reference for the research package, which has no dependencies.

## Windows RTX 5090 (pending)

There is no result yet. It needs an authorized `benchmark` task on the worker (issue #30, `docs/compute_worker.md`). Until it runs, the Windows worker stays "Proposed" in the diagrams.
