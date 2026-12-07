"""Venue, DJ, event and ticket tier registries with referential integrity.

The registry describes what an event is. It contains no prices and no
cutoffs; deadlines live in the cutoff evidence registry (cutoffs.py) because
they are versioned, point-in-time facts.
"""
from dataclasses import dataclass, asdict, field
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import json
from .evidence import check_evidence_class, optional_ts, parse_ts, check_price

EVENT_STATUSES = ('scheduled', 'postponed', 'cancelled', 'completed')
DELIVERY_METHODS = ('held_qr', 'provider_transfer', 'physical', 'unknown')
TRANSFERABILITY = ('unknown', 'transferable', 'restricted', 'not_transferable')


def _require(*pairs):
    for name, value in pairs:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f'{name} is required')


@dataclass(frozen=True)
class Venue:
    venue_id: str
    name: str
    city: str
    timezone: str
    capacity: int | None = None
    source: str = ''

    def validate(self):
        _require(('venue_id', self.venue_id), ('name', self.name), ('city', self.city))
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError, TypeError):
            raise ValueError(f'Unknown IANA timezone: {self.timezone!r}') from None
        if self.capacity is not None and (not isinstance(self.capacity, int) or self.capacity <= 0):
            raise ValueError('capacity must be a positive integer when known')
        return self


@dataclass(frozen=True)
class DJ:
    """An electronic music performer. Identity is shared across events."""
    dj_id: str
    name: str
    aliases: tuple = ()
    genres: tuple = ()

    def validate(self):
        _require(('dj_id', self.dj_id), ('name', self.name))
        return self


@dataclass(frozen=True)
class Event:
    event_id: str
    name: str
    venue_id: str
    dj_ids: tuple
    doors_at: str
    evidence_class: str
    source: str
    status: str = 'scheduled'
    announced_at: str | None = None
    starts_at: str | None = None
    ends_at: str | None = None
    primary_provider: str = 'unknown'

    def validate(self):
        _require(('event_id', self.event_id), ('name', self.name), ('venue_id', self.venue_id),
                 ('source', self.source))
        check_evidence_class(self.evidence_class)
        if self.status not in EVENT_STATUSES:
            raise ValueError(f'status must be one of {EVENT_STATUSES}')
        doors = parse_ts(self.doors_at, 'doors_at')
        starts = optional_ts(self.starts_at, 'starts_at')
        ends = optional_ts(self.ends_at, 'ends_at')
        optional_ts(self.announced_at, 'announced_at')
        if starts and starts < doors:
            raise ValueError('starts_at precedes doors_at')
        if ends and ends <= (starts or doors):
            raise ValueError('ends_at must follow start')
        if not isinstance(self.dj_ids, tuple):
            raise ValueError('dj_ids must be a tuple')
        return self


@dataclass(frozen=True)
class TicketTier:
    event_id: str
    tier_id: str
    name: str
    face_value: float | None = None
    delivery_method: str = 'unknown'
    transferability: str = 'unknown'
    restrictions: str = ''

    @property
    def key(self):
        return (self.event_id, self.tier_id)

    def validate(self):
        _require(('event_id', self.event_id), ('tier_id', self.tier_id), ('name', self.name))
        check_price(self.face_value, 'face_value', allow_none=True)
        if self.delivery_method not in DELIVERY_METHODS:
            raise ValueError(f'delivery_method must be one of {DELIVERY_METHODS}')
        if self.transferability not in TRANSFERABILITY:
            raise ValueError(f'transferability must be one of {TRANSFERABILITY}')
        return self


@dataclass
class Registry:
    venues: dict = field(default_factory=dict)
    djs: dict = field(default_factory=dict)
    events: dict = field(default_factory=dict)
    tiers: dict = field(default_factory=dict)

    def add_venue(self, venue):
        self._insert(self.venues, venue.validate().venue_id, venue)

    def add_dj(self, dj):
        self._insert(self.djs, dj.validate().dj_id, dj)

    def add_event(self, event):
        event.validate()
        if event.venue_id not in self.venues:
            raise ValueError(f'Unknown venue {event.venue_id!r}')
        missing = [d for d in event.dj_ids if d not in self.djs]
        if missing:
            raise ValueError(f'Unknown DJ ids {missing}')
        self._insert(self.events, event.event_id, event)

    def add_tier(self, tier):
        tier.validate()
        if tier.event_id not in self.events:
            raise ValueError(f'Unknown event {tier.event_id!r}')
        self._insert(self.tiers, tier.key, tier)

    @staticmethod
    def _insert(table, key, value):
        if key in table and table[key] != value:
            raise ValueError(f'Conflicting duplicate registry key {key!r}')
        table[key] = value

    def venue_of(self, event_id):
        return self.venues[self.events[event_id].venue_id]

    def events_for_dj(self, dj_id):
        return sorted((e for e in self.events.values() if dj_id in e.dj_ids), key=lambda e: parse_ts(e.doors_at))

    def to_json(self):
        return {'venues': [asdict(v) for v in self.venues.values()],
                'djs': [asdict(d) for d in self.djs.values()],
                'events': [asdict(e) for e in self.events.values()],
                'tiers': [asdict(t) for t in self.tiers.values()]}

    @classmethod
    def from_json(cls, data):
        reg = cls()
        for v in data.get('venues', []):
            reg.add_venue(Venue(**v))
        for d in data.get('djs', []):
            reg.add_dj(DJ(**{**d, 'aliases': tuple(d.get('aliases', ())), 'genres': tuple(d.get('genres', ()))}))
        for e in data.get('events', []):
            reg.add_event(Event(**{**e, 'dj_ids': tuple(e['dj_ids'])}))
        for t in data.get('tiers', []):
            reg.add_tier(TicketTier(**t))
        return reg

    def save(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_json(), indent=2) + '\n', encoding='utf-8')

    @classmethod
    def load(cls, path: Path):
        return cls.from_json(json.loads(path.read_text(encoding='utf-8')))
