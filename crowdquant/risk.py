"""Paper basket validation; outstanding commitments count at full notional."""
from dataclasses import dataclass
from decimal import Decimal

@dataclass(frozen=True)
class PaperOrder:
    event_id: str
    tier: str
    quantity: int
    limit: Decimal
    fee: Decimal


def validate_basket(orders, budget: Decimal, max_per_event=1, committed=Decimal('0')):
    if not budget.is_finite() or not committed.is_finite() or budget < 0 or committed < 0 or max_per_event < 1:
        raise ValueError('Invalid limits')
    counts = {}
    total = committed
    for o in orders:
        if o.quantity < 1 or not o.limit.is_finite() or not o.fee.is_finite() or o.limit <= 0 or o.fee < 0:
            raise ValueError('Invalid order')
        counts[o.event_id] = counts.get(o.event_id, 0)+o.quantity
        total += o.quantity*(o.limit+o.fee)
        if counts[o.event_id] > max_per_event:
            raise ValueError('Per-event ticket limit exceeded')
    if total > budget:
        raise ValueError('Budget exceeded, including outstanding commitments')
    return total
