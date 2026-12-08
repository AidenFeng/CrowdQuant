"""Development operations for CrowdQuant: local task runner and machine-readable status.

Kept outside the ``crowdquant`` research package so that the package keeps its
no-network guarantee. Only ``ops.github`` talks to the network, through the
GitHub CLI (``gh``). See docs/autonomy.md.
"""
