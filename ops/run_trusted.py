"""Run a module from the reviewed revision against the current directory as data (docs/claude_executor.md).

Usage, with ``python -I`` so that neither the current directory nor PYTHONPATH is on sys.path:

    python -I <trusted checkout>/ops/run_trusted.py crowdquant.integrity check --since <base>

Only the reviewed checkout this file lives in is importable; the candidate tree in the
current directory is read as files, never imported.
"""
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:] = [str(ROOT)] + [p for p in sys.path if p and Path(p).resolve() != ROOT / 'ops']
module, sys.argv = sys.argv[1], [sys.argv[1]] + sys.argv[2:]
runpy.run_module(module, run_name='__main__', alter_sys=True)
