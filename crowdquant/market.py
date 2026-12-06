"""Validated point-in-time quote records and local CSV ingestion."""
from dataclasses import dataclass, fields
from datetime import datetime
from pathlib import Path
import csv
import math


def timestamp(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.utcoffset() is None:
        raise ValueError('Explicit timezone offset required')
    return dt


@dataclass(frozen=True)
class Quote:
    event_id: str
    artist: str
    venue: str
    tier: str
    timestamp: str
    cutoff: str
    cutoff_known_at: str
    cutoff_source: str
    source: str
    bid: float
    ask: float
    bid_qty: int
    ask_qty: int
    face_value: float
    buy_fee: float
    sell_fee: float

    @property
    def key(self):
        return (self.event_id, self.tier)

    @property
    def time(self):
        return timestamp(self.timestamp)

    @property
    def expiry(self):
        return timestamp(self.cutoff)

    @property
    def hours(self):
        return (self.expiry - self.time).total_seconds() / 3600

    @property
    def mid(self):
        return (self.bid + self.ask) / 2

    @property
    def imbalance(self):
        return (self.bid_qty - self.ask_qty) / (self.bid_qty + self.ask_qty)

    def validate(self):
        if not all((self.event_id, self.artist, self.venue, self.tier, self.cutoff_source)):
            raise ValueError('Missing event identity or cutoff provenance')
        if self.source not in {'synthetic', 'authorized_import'}:
            raise ValueError('Unsupported source')
        if timestamp(self.cutoff_known_at) > self.time or self.hours <= 0:
            raise ValueError('Cutoff unknown at quote time or quote at/after cutoff')
        if not all(math.isfinite(x) for x in (self.bid, self.ask, self.face_value, self.buy_fee, self.sell_fee)):
            raise ValueError('Non-finite price')
        if not 0 < self.bid <= self.ask or self.face_value <= 0 or min(self.buy_fee, self.sell_fee) < 0:
            raise ValueError('Invalid price or fee')
        if min(self.bid_qty, self.ask_qty) <= 0:
            raise ValueError('V0 accepts only nonempty two-sided books')
        return self


def load_csv(path: Path):
    quotes = []
    with path.open(newline='', encoding='utf-8') as f:
        for row in csv.DictReader(f):
            for k in ('bid', 'ask', 'face_value', 'buy_fee', 'sell_fee'):
                row[k] = float(row[k])
            for k in ('bid_qty', 'ask_qty'):
                row[k] = int(row[k])
            quotes.append(Quote(**row).validate())
    if not quotes:
        raise ValueError('Empty dataset')
    if len({q.source for q in quotes}) != 1:
        raise ValueError('Never mix synthetic and authorized data')
    if len({(q.key, q.time) for q in quotes}) != len(quotes):
        raise ValueError('Duplicate quote keys')
    return sorted(quotes, key=lambda q: (q.time, q.key))


def save_csv(path: Path, quotes):
    path.parent.mkdir(parents=True, exist_ok=True)
    names = [f.name for f in fields(Quote)]
    with path.open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=names)
        writer.writeheader()
        for q in quotes:
            writer.writerow({name: getattr(q, name) for name in names})


def groups(quotes):
    result = {}
    for q in quotes:
        result.setdefault(q.key, []).append(q)
    for series in result.values():
        series.sort(key=lambda q: q.time)
    return result
