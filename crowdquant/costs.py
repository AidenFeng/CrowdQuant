"""Transaction cost schema.

No fee schedule is published (ADR-0003 section 4), so costs are evidence
records, not rules. A lookup that finds no applicable record returns None;
it never substitutes a default. Simulations must pass an explicit, labeled
CostScenario instead.
"""
from dataclasses import dataclass
from .evidence import check_evidence_class, check_nonnegative, optional_ts, parse_ts

SIDES = ('buyer', 'seller')


@dataclass(frozen=True)
class FeeRecord:
    """A fee observed for one side of one transaction or quote.

    fixed + percent * price, where price is the before-fee listing or offer
    price. Scope: event_id/tier_id narrow applicability; both None means the
    record states a platform-wide rule (only valid with platform_documentation).
    """
    record_id: str
    side: str
    observed_at: str
    evidence_class: str
    source: str
    fixed: float = 0.0
    percent: float = 0.0
    event_id: str | None = None
    tier_id: str | None = None
    reference_price: float | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    taxes_included: str = 'unknown'   # 'yes' | 'no' | 'unknown'

    def validate(self):
        if not self.record_id or not self.source:
            raise ValueError('record_id and source are required')
        if self.side not in SIDES:
            raise ValueError(f'side must be one of {SIDES}')
        check_evidence_class(self.evidence_class)
        parse_ts(self.observed_at, 'observed_at')
        check_nonnegative(self.fixed, 'fixed')
        check_nonnegative(self.percent, 'percent')
        if self.percent >= 1:
            raise ValueError('percent is a fraction, e.g. 0.1 for 10%')
        start, end = optional_ts(self.valid_from, 'valid_from'), optional_ts(self.valid_to, 'valid_to')
        if start and end and end <= start:
            raise ValueError('valid_to must follow valid_from')
        if self.event_id is None and self.evidence_class != 'platform_documentation':
            raise ValueError('A platform-wide fee rule requires platform_documentation evidence')
        if self.taxes_included not in ('yes', 'no', 'unknown'):
            raise ValueError('taxes_included must be yes, no or unknown')
        return self

    def fee(self, price):
        return self.fixed + self.percent * price

    def applies(self, side, event_id, tier_id, as_of):
        t = parse_ts(as_of)
        if side != self.side or parse_ts(self.observed_at) > t:
            return False
        if self.event_id is not None and self.event_id != event_id:
            return False
        if self.tier_id is not None and self.tier_id != tier_id:
            return False
        if self.valid_from and t < parse_ts(self.valid_from):
            return False
        return not (self.valid_to and t >= parse_ts(self.valid_to))


class CostModel:
    """Point-in-time fee lookup. Most specific record wins; ties go to the latest observation."""

    def __init__(self, records=()):
        self.records = [r.validate() for r in records]

    def fee(self, side, price, event_id, tier_id, as_of):
        found = [r for r in self.records if r.applies(side, event_id, tier_id, as_of)]
        if not found:
            return None
        best = max(found, key=lambda r: ((r.event_id is not None) + (r.tier_id is not None),
                                         parse_ts(r.observed_at)))
        return best.fee(price)


@dataclass(frozen=True)
class CostScenario:
    """Explicit simulation assumption. Not evidence; always reported by label."""
    label: str
    buyer_fixed: float
    seller_fixed: float
    buyer_percent: float = 0.0
    seller_percent: float = 0.0
    payout_delay_hours: float = 48.0   # proceeds locked after the event (ADR-0003 section 4)

    def __post_init__(self):
        for name in ('buyer_fixed', 'seller_fixed', 'buyer_percent', 'seller_percent', 'payout_delay_hours'):
            check_nonnegative(getattr(self, name), name)
        if not self.label:
            raise ValueError('Cost scenarios must be labeled')

    def fee(self, side, price, *_):
        if side == 'buyer':
            return self.buyer_fixed + self.buyer_percent * price
        return self.seller_fixed + self.seller_percent * price


def all_in_buy(price, buyer_fee):
    return None if buyer_fee is None else price + buyer_fee


def seller_net(price, seller_fee):
    return None if seller_fee is None else price - seller_fee
