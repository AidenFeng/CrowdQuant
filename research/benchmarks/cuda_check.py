"""CUDA environment validation for the optional Windows RTX 5090 worker (issue #30).

Run before any GPU benchmark or GPU research job. Reports the software and
device versions and checks, at small fixed sizes (under 100 MB of GPU memory):

* ``matmul``: float32 matrix product on the device agrees with a float64 CPU
  product (relative Frobenius error below 1e-4, or 1e-2 with TF32 enabled).
* ``reduction``: a float64 sum on the device agrees with the CPU sum to 1e-12.
* ``rng_reproducible``: the same seed gives identical device random numbers.
* ``transfer``: host-device-host round trip is bit-exact.

Exit status 0 only if a CUDA device was found and every check passed. Without
PyTorch or CUDA the script still writes a JSON report explaining what is
missing, so the result can be reviewed from the issue.

    python research/benchmarks/cuda_check.py --out research/benchmarks/results/cuda-check.json
"""
import argparse
import json
import platform
import sys

N = 1024          # matrix size: 3 x 4 MB in float32
SEED = 20261207


def report():
    out = {'kind': 'crowdquant.benchmark.cuda_check/1', 'python': sys.version.split()[0],
           'platform': platform.platform(), 'checks': {}, 'ok': False}
    try:
        import torch
    except ImportError:
        out['error'] = 'PyTorch is not installed (uv sync --extra gpu on the worker)'
        return out
    out['torch'] = torch.__version__
    out['torch_cuda_build'] = torch.version.cuda
    if not torch.cuda.is_available():
        out['error'] = 'torch.cuda.is_available() is False: CPU-only build, missing driver, or no device'
        return out
    dev = torch.device('cuda:0')
    props = torch.cuda.get_device_properties(dev)
    out['device'] = {'name': props.name, 'capability': f'{props.major}.{props.minor}',
                     'total_memory_mb': props.total_memory // 2 ** 20, 'multiprocessors': props.multi_processor_count,
                     'count': torch.cuda.device_count()}
    out['cudnn'] = torch.backends.cudnn.version()
    out['tf32_matmul'] = bool(torch.backends.cuda.matmul.allow_tf32)
    arch = f'sm_{props.major}{props.minor}'
    out['arch_in_build'] = arch in torch.cuda.get_arch_list()
    checks = out['checks']

    g = torch.Generator().manual_seed(SEED)
    a = torch.randn(N, N, generator=g, dtype=torch.float64)
    b = torch.randn(N, N, generator=g, dtype=torch.float64)
    ref = a @ b
    got = (a.float().to(dev) @ b.float().to(dev)).double().cpu()
    rel = float(torch.linalg.norm(got - ref) / torch.linalg.norm(ref))
    tol = 1e-2 if out['tf32_matmul'] else 1e-4
    checks['matmul'] = {'relative_error': rel, 'tolerance': tol, 'pass': rel < tol}

    x = torch.randn(1 << 20, generator=g, dtype=torch.float64)
    diff = abs(float(x.to(dev).sum().cpu()) - float(x.sum()))
    checks['reduction'] = {'abs_difference': diff, 'tolerance': 1e-12 * (1 << 20), 'pass': diff < 1e-12 * (1 << 20)}

    draws = []
    for _ in range(2):
        gd = torch.Generator(device=dev).manual_seed(SEED)
        draws.append(torch.randn(1 << 16, generator=gd, device=dev).cpu())
    checks['rng_reproducible'] = {'pass': bool(torch.equal(draws[0], draws[1]))}

    checks['transfer'] = {'pass': bool(torch.equal(x, x.to(dev).cpu()))}
    torch.cuda.synchronize()
    out['peak_memory_mb'] = round(torch.cuda.max_memory_allocated(dev) / 2 ** 20, 1)
    out['ok'] = out['arch_in_build'] and all(c['pass'] for c in checks.values())
    if not out['arch_in_build']:
        out['error'] = f'this PyTorch build has no kernels for {arch}; install a build that lists it'
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description='Validate the CUDA environment (no network, small fixed sizes)')
    p.add_argument('--out')
    a = p.parse_args(argv)
    out = report()
    text = json.dumps(out, indent=1, sort_keys=True) + '\n'
    if a.out:
        import os
        os.makedirs(os.path.dirname(a.out) or '.', exist_ok=True)
        with open(a.out, 'w', encoding='utf-8') as f:
            f.write(text)
    sys.stdout.write(text)
    return 0 if out['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
