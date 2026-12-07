"""CPU versus GPU Monte Carlo benchmark with statistical validation (issue #30).

Two workloads taken from CrowdQuant research code paths:

* ``risk``: one-factor Gaussian copula inventory loss (as in replay's correlated
  inventory risk). 64 positions, factor correlation rho, default probability p.
  Statistics: mean loss (exact value known), P(loss > 25% of exposure) and CVaR95.
* ``bootstrap``: cluster bootstrap of a mean over G clusters (as in
  crowdquant.stats). Statistics: mean of bootstrap means and bootstrap variance,
  both with exact expectations.

Backends draw from different random streams, so results agree statistically, not
bitwise. Before any timing is reported, every backend must agree with the exact
values, and with the reference backend for CVaR95 and the tail probability, within
4 Monte Carlo standard errors (batch means over 32 batches). A backend that fails
is reported and not timed. Timings: one warm-up, then ``repeats`` runs; speedups
are ratios of median throughput against the reference with a bootstrap 95%
interval over runs.

Backends: ``stdlib`` (always), ``numpy``, ``torch-cpu``, ``torch-cuda``, ``torch-mps``
(each optional; ``uv sync --extra bench`` or ``--extra gpu``).

    python research/benchmarks/montecarlo.py --out research/benchmarks/results/mac-mini.json
"""
from math import sqrt
from random import Random
from statistics import NormalDist, mean, median, stdev
import argparse
import json
import platform
import sys
import time

N_POS, RHO, P_DEFAULT, BATCHES = 64, 0.3, 0.2, 32
EXPOSURE = [50.0 + 20.0 * (i % 5) for i in range(N_POS)]
THRESHOLD = NormalDist().inv_cdf(P_DEFAULT)
TAIL_LEVEL = 0.25 * sum(EXPOSURE)
G_CLUSTERS = 60
Z_MAX = 4.0


def cluster_values(seed=11):
    rng = Random(seed)
    return [rng.lognormvariate(0, 0.75) for _ in range(G_CLUSTERS)]


def exact():
    v = cluster_values()
    mu = mean(v)
    var0 = sum((x - mu) ** 2 for x in v) / len(v)
    return {'risk_mean_loss': P_DEFAULT * sum(EXPOSURE), 'bootstrap_mean': mu, 'bootstrap_variance': var0 / len(v)}


# ------------------------------------------------------------------ backends
class Stdlib:
    name, device = 'stdlib', 'cpu'

    def __init__(self, seed):
        self.rng = Random(seed)

    def risk(self, n):
        g, a, b = self.rng.gauss, sqrt(RHO), sqrt(1 - RHO)
        out = []
        for _ in range(n):
            m = a * g(0, 1)
            out.append(sum(e for e in EXPOSURE if m + b * g(0, 1) < THRESHOLD))
        return out

    def bootstrap(self, n):
        v, r = cluster_values(), self.rng.randrange
        return [sum(v[r(G_CLUSTERS)] for _ in range(G_CLUSTERS)) / G_CLUSTERS for _ in range(n)]

    def sync(self):
        pass

    @staticmethod
    def tolist(x):
        return x


class Numpy:
    name, device = 'numpy', 'cpu'

    def __init__(self, seed):
        import numpy as np
        self.np, self.rng = np, np.random.default_rng(seed)
        self.exposure = np.array(EXPOSURE)
        self.values = np.array(cluster_values())

    @staticmethod
    def _chunks(n, size):
        while n > 0:
            yield min(n, size)
            n -= size

    def risk(self, n):
        out = []
        for k in self._chunks(n, 1 << 16):
            z = sqrt(RHO) * self.rng.standard_normal((k, 1)) + sqrt(1 - RHO) * self.rng.standard_normal((k, N_POS))
            out.append((z < THRESHOLD) @ self.exposure)
        return self.np.concatenate(out)

    def bootstrap(self, n):
        out = []
        for k in self._chunks(n, 1 << 14):
            out.append(self.values[self.rng.integers(0, G_CLUSTERS, (k, G_CLUSTERS))].mean(axis=1))
        return self.np.concatenate(out)

    def sync(self):
        pass

    @staticmethod
    def tolist(x):
        return x.tolist()


class Torch:
    """float32 throughout (MPS has no float64); agreement checks cover the precision difference."""

    def __init__(self, seed, device):
        import torch
        self.t, self.device, self.name = torch, device, f'torch-{device}'
        self.gen = torch.Generator(device=device)
        self.gen.manual_seed(seed)
        self.exposure = torch.tensor(EXPOSURE, dtype=torch.float32, device=device)
        self.values = torch.tensor(cluster_values(), dtype=torch.float32, device=device)

    def risk(self, n, size=1 << 18):
        t, out = self.t, []
        while n > 0:
            k = min(n, size)
            m = t.randn((k, 1), generator=self.gen, device=self.device)
            e = t.randn((k, N_POS), generator=self.gen, device=self.device)
            out.append(((sqrt(RHO) * m + sqrt(1 - RHO) * e) < THRESHOLD).float() @ self.exposure)
            n -= k
        return t.cat(out)

    def bootstrap(self, n, size=1 << 16):
        t, out = self.t, []
        while n > 0:
            k = min(n, size)
            idx = t.randint(0, G_CLUSTERS, (k, G_CLUSTERS), generator=self.gen, device=self.device)
            out.append(self.values[idx].mean(dim=1))
            n -= k
        return t.cat(out)

    def sync(self):
        if self.device == 'cuda':
            self.t.cuda.synchronize()
        elif self.device == 'mps':
            self.t.mps.synchronize()

    @staticmethod
    def tolist(x):
        return x.cpu().double().tolist()           # move first: MPS has no float64


def make(name, seed):
    if name == 'stdlib':
        return Stdlib(seed)
    if name == 'numpy':
        return Numpy(seed)
    if name in ('torch-cpu', 'torch-cuda', 'torch-mps'):
        return Torch(seed, name.split('-', 1)[1])
    raise ValueError(f'unknown backend {name}')


def available():
    names = ['stdlib']
    try:
        import numpy  # noqa: F401
        names.append('numpy')
    except ImportError:
        pass
    try:
        import torch
        names.append('torch-cpu')
        if torch.cuda.is_available():
            names.append('torch-cuda')
        if getattr(torch.backends, 'mps', None) and torch.backends.mps.is_available():
            names.append('torch-mps')
    except ImportError:
        pass
    return names


# ---------------------------------------------------------------- statistics
def cvar95(xs):
    s = sorted(xs)
    tail = s[int(0.95 * len(s)):]
    return sum(tail) / len(tail)


def risk_stats(losses):
    return {'risk_mean_loss': mean(losses), 'risk_tail_probability': sum(x > TAIL_LEVEL for x in losses) / len(losses),
            'risk_cvar95': cvar95(losses)}


def boot_stats(means):
    mu = mean(means)
    return {'bootstrap_mean': mu, 'bootstrap_variance': sum((x - mu) ** 2 for x in means) / len(means)}


def batch_estimates(xs, fn):
    """Statistic on the full sample with a batch-means standard error."""
    k = len(xs) // BATCHES
    parts = [fn(xs[i * k:(i + 1) * k]) for i in range(BATCHES)]
    full = fn(xs)
    return {key: {'value': full[key], 'se': stdev(p[key] for p in parts) / sqrt(BATCHES)} for key in full}


def validate(results, reference, z_max=Z_MAX):
    """Agreement with exact values and, for CVaR95 and the tail probability, with the reference backend."""
    ex, checks = exact(), []
    for name, est in results.items():
        for key in ('risk_mean_loss', 'bootstrap_mean', 'bootstrap_variance'):
            z = (est[key]['value'] - ex[key]) / est[key]['se']
            checks.append({'backend': name, 'statistic': key, 'against': 'exact', 'z': z, 'pass': abs(z) < z_max})
        if name != reference:
            for key in ('risk_cvar95', 'risk_tail_probability'):
                a, b = est[key], results[reference][key]
                z = (a['value'] - b['value']) / sqrt(a['se'] ** 2 + b['se'] ** 2)
                checks.append({'backend': name, 'statistic': key, 'against': reference, 'z': z,
                               'pass': abs(z) < z_max})
    return checks


def ratio_ci(fast, slow, n_boot=2000, seed=0):
    """Median-throughput ratio fast/slow with a percentile bootstrap interval over repeated runs."""
    rng = Random(seed)
    est = median(fast) / median(slow)
    draws = sorted(median(rng.choices(fast, k=len(fast))) / median(rng.choices(slow, k=len(slow)))
                   for _ in range(n_boot))
    return {'ratio': est, 'ci95': [draws[int(0.025 * n_boot)], draws[int(0.975 * n_boot) - 1]]}


# ------------------------------------------------------------ resource bounds
# Issue #34 item 6. Validation converts each backend's n results to a Python list (about 32 bytes per value)
# next to the n-value array; generation is chunked (at most 2^18 x 64 float32 values, about 200 MB with
# temporaries). Peak memory therefore grows about 48 bytes per simulation plus a fixed chunk allowance.
MAX_SIMS = 1 << 23
MAX_STDLIB_SIMS = 1 << 17
MAX_REPEATS = 15
CHUNK_ALLOWANCE_MB = 256


def estimated_peak_mb(sims, stdlib_sims):
    return CHUNK_ALLOWANCE_MB + 48 * max(sims, stdlib_sims) / 2 ** 20


def check_bounds(sims, stdlib_sims, repeats, max_memory_mb):
    """Raise ValueError unless the run stays inside the hard limits and the memory budget."""
    if not BATCHES * 1000 <= sims <= MAX_SIMS:
        raise ValueError(f'sims must be between {BATCHES * 1000} and {MAX_SIMS}')
    if not BATCHES * 1000 <= stdlib_sims <= MAX_STDLIB_SIMS:
        raise ValueError(f'stdlib sims must be between {BATCHES * 1000} and {MAX_STDLIB_SIMS}')
    if not 1 <= repeats <= MAX_REPEATS:
        raise ValueError(f'repeats must be between 1 and {MAX_REPEATS}')
    need = estimated_peak_mb(sims, stdlib_sims)
    if need > max_memory_mb:
        raise ValueError(f'estimated peak memory {need:.0f} MB exceeds the budget of {max_memory_mb} MB')
    return need


# ---------------------------------------------------------------------- run
def run(backends, sims, stdlib_sims, repeats, seed):
    estimates, timings, errors = {}, {}, {}
    for name in backends:
        n = stdlib_sims if name == 'stdlib' else sims
        try:
            b = make(name, seed)
            estimates[name] = {**batch_estimates(b.tolist(b.risk(n)), risk_stats),
                               **batch_estimates(b.tolist(b.bootstrap(n)), boot_stats)}
            estimates[name]['simulations'] = n
        except Exception as exc:                        # a backend that cannot run is reported, not fatal
            errors[name] = f'{type(exc).__name__}: {exc}'
    reference = 'numpy' if 'numpy' in estimates else 'stdlib'
    checks = validate({k: {s: v for s, v in e.items() if s != 'simulations'} for k, e in estimates.items()},
                      reference)
    passed = {name for name in estimates if all(c['pass'] for c in checks if c['backend'] == name)}
    for name in sorted(passed):
        n = estimates[name]['simulations']
        b = make(name, seed + 1)
        timings[name] = {}
        for workload in ('risk', 'bootstrap'):
            fn = getattr(b, workload)
            fn(min(n, 4096))                            # warm-up (kernel compilation, caches)
            b.sync()
            rates = []
            for _ in range(repeats):
                t0 = time.perf_counter()
                fn(n)
                b.sync()
                rates.append(n / (time.perf_counter() - t0))
            timings[name][workload] = {'simulations': n, 'per_second': rates, 'median_per_second': median(rates)}
    speedups = {name: {w: ratio_ci(timings[name][w]['per_second'], timings[reference][w]['per_second'])
                       for w in ('risk', 'bootstrap')}
                for name in timings if name != reference and reference in timings}
    return {'reference': reference, 'exact': exact(), 'estimates': estimates, 'checks': checks,
            'validated_backends': sorted(passed), 'failed_backends': sorted(set(estimates) - passed),
            'unavailable_or_errored': errors, 'timings': timings, 'speedup_vs_reference': speedups}


def environment():
    env = {'python': sys.version.split()[0], 'platform': platform.platform(), 'machine': platform.machine(),
           'processor': platform.processor()}
    try:
        import numpy
        env['numpy'] = numpy.__version__
    except ImportError:
        pass
    try:
        import torch
        env['torch'] = torch.__version__
        if torch.cuda.is_available():
            env['cuda_device'] = torch.cuda.get_device_name(0)
            env['cuda'] = torch.version.cuda
        env['mps'] = bool(getattr(torch.backends, 'mps', None) and torch.backends.mps.is_available())
    except ImportError:
        pass
    return env


def main(argv=None):
    p = argparse.ArgumentParser(description='CPU versus GPU Monte Carlo benchmark with statistical validation')
    p.add_argument('--backends', default='auto', help="comma list or 'auto' for every available backend")
    p.add_argument('--sims', type=int, default=1 << 20)
    p.add_argument('--stdlib-sims', type=int, default=1 << 15)
    p.add_argument('--repeats', type=int, default=7)
    p.add_argument('--seed', type=int, default=1)
    p.add_argument('--worker', default='unnamed-worker')
    p.add_argument('--out')
    p.add_argument('--max-memory-mb', type=int, default=2048, help='refuse runs whose estimated peak exceeds this')
    a = p.parse_args(argv)
    backends = available() if a.backends == 'auto' else a.backends.split(',')
    try:
        peak = check_bounds(a.sims, a.stdlib_sims, a.repeats, a.max_memory_mb)
    except ValueError as exc:
        p.error(str(exc))
    result = {'kind': 'crowdquant.benchmark.montecarlo/1', 'worker': a.worker, 'environment': environment(),
              'config': {'backends': backends, 'sims': a.sims, 'stdlib_sims': a.stdlib_sims, 'repeats': a.repeats,
                         'seed': a.seed, 'positions': N_POS, 'rho': RHO, 'p_default': P_DEFAULT,
                         'clusters': G_CLUSTERS, 'batches': BATCHES, 'z_max': Z_MAX,
                         'estimated_peak_mb': round(peak), 'max_memory_mb': a.max_memory_mb},
              **run(backends, a.sims, a.stdlib_sims, a.repeats, a.seed)}
    if a.out:
        import os
        os.makedirs(os.path.dirname(a.out) or '.', exist_ok=True)
        with open(a.out, 'w', encoding='utf-8') as f:
            f.write(json.dumps(result, indent=1, sort_keys=True) + '\n')
    summary = {n: {w: round(t[w]['median_per_second']) for w in t} for n, t in result['timings'].items()}
    print(json.dumps({'validated': result['validated_backends'], 'failed': result['failed_backends'],
                      'errors': result['unavailable_or_errored'], 'median_sims_per_second': summary,
                      'speedup_vs_reference': {n: {w: [round(v['ratio'], 2), [round(x, 2) for x in v['ci95']]]
                                                   for w, v in s.items()}
                                               for n, s in result['speedup_vs_reference'].items()}}, indent=1))
    return 0 if not result['failed_backends'] else 1


if __name__ == '__main__':
    sys.exit(main())
