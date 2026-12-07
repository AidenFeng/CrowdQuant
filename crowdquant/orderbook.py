"""Order book snapshot schema (Phase 1).

Unlike the V0 Quote, a snapshot can represent empty, one-sided, closed and
unknown books, multiple price levels and unknown displayed quantities. Missing
states are preserved, never dropped (docs/data_contract.md).
"""
from dataclasses import dataclass, asdict
from .evidence import check_evidence_class, check_price, parse_ts, record_hash

BOOK_STATES = {
    'two_sided': 'At least one bid and one ask visible.',
    'bid_only': 'Offers visible, no listings.',
    'ask_only': 'Listings visible, no offers.',
    'empty': 'Market open, nothing visible.',
    'closed': 'Trading closed for this tier at observation time.',
    'unknown': 'Observation attempted but state could not be determined.',
}
PRICE_BASES = ('before_fees', 'all_in_buyer', 'unknown')


@dataclass(frozen=True)
class Level:
    price: float
    quantity: int | None = None   # None: displayed quantity unknown

    def validate(self):
        check_price(self.price, 'level price')
        if self.quantity is not None and (isinstance(self.quantity, bool) or not isinstance(self.quantity, int)
                                          or self.quantity <= 0):
            raise ValueError('Level quantity must be a positive integer or None')
        return self


@dataclass(frozen=True)
class BookSnapshot:
    event_id: str
    tier_id: str
    observed_at: str
    available_at: str
    source: str
    evidence_class: str
    state: str
    bids: tuple = ()
    asks: tuple = ()
    price_basis: str = 'unknown'
    currency: str = 'USD'
    raw_ref: str = ''

    @property
    def key(self):
        return (self.event_id, self.tier_id)

    @property
    def time(self):
        return parse_ts(self.available_at)

    def validate(self):
        if not self.event_id or not self.tier_id or not self.source:
            raise ValueError('event_id, tier_id and source are required')
        check_evidence_class(self.evidence_class)
        if parse_ts(self.available_at, 'available_at') < parse_ts(self.observed_at, 'observed_at'):
            raise ValueError('available_at cannot precede observed_at')
        if self.state not in BOOK_STATES:
            raise ValueError(f'Unknown book state {self.state!r}')
        if self.price_basis not in PRICE_BASES:
            raise ValueError(f'price_basis must be one of {PRICE_BASES}')
        if self.currency != 'USD':
            raise ValueError('V1 supports USD only')
        for lv in self.bids + self.asks:
            lv.validate()
        bids, asks = [lv.price for lv in self.bids], [lv.price for lv in self.asks]
        if bids != sorted(bids, reverse=True) or asks != sorted(asks):
            raise ValueError('Bids must be descending and asks ascending')
        expected = {'two_sided': (True, True), 'bid_only': (True, False), 'ask_only': (False, True),
                    'empty': (False, False), 'closed': (False, False), 'unknown': (False, False)}[self.state]
        if (bool(self.bids), bool(self.asks)) != expected:
            raise ValueError(f'State {self.state!r} inconsistent with visible levels')
        return self

    @property
    def best_bid(self):
        return self.bids[0].price if self.bids else None

    @property
    def best_ask(self):
        return self.asks[0].price if self.asks else None

    @property
    def crossed(self):
        """Crossed books are stored, not rejected: matching semantics are unverified (ADR-0003)."""
        return self.best_bid is not None and self.best_ask is not None and self.best_bid >= self.best_ask

    @property
    def mid(self):
        if self.best_bid is None or self.best_ask is None or self.crossed:
            return None
        return (self.best_bid + self.best_ask) / 2

    @property
    def spread(self):
        return None if self.mid is None else self.best_ask - self.best_bid

    def depth(self, side, levels=None):
        """Total displayed quantity, or None if any counted level hides its quantity."""
        book = (self.bids if side == 'bid' else self.asks)[:levels]
        if any(lv.quantity is None for lv in book):
            return None
        return sum(lv.quantity for lv in book)

    def imbalance(self, levels=1):
        b, a = self.depth('bid', levels), self.depth('ask', levels)
        if b is None or a is None or b + a == 0:
            return None
        return (b - a) / (b + a)

    def to_json(self):
        d = asdict(self)
        d['bids'] = [asdict(lv) for lv in self.bids]
        d['asks'] = [asdict(lv) for lv in self.asks]
        return d

    @classmethod
    def from_json(cls, d):
        return cls(**{**d, 'bids': tuple(Level(**lv) for lv in d.get('bids', ())),
                      'asks': tuple(Level(**lv) for lv in d.get('asks', ()))})

    @property
    def content_hash(self):
        return record_hash(self.to_json())


def from_quote(q):
    """Convert a validated V0 Quote into a two-sided, before-fee snapshot."""
    evidence = {'synthetic': 'synthetic', 'authorized_import': 'authorized_import'}[q.source]
    return BookSnapshot(q.event_id, q.tier, q.timestamp, q.timestamp, q.source, evidence, 'two_sided',
                        (Level(q.bid, q.bid_qty),), (Level(q.ask, q.ask_qty),), 'before_fees').validate()
