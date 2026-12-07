"""Cutoff evidence registry: versioned, point-in-time, possibly interval-censored.

No universal trading cutoff is documented (ADR-0003 section 2). Each deadline is
an evidence record about one event. Two questions are kept apart:

* effective_cutoff(event, as_of): what a decision maker could know at as_of.
  Use this for features and policies.
* ex_post_cutoff(event): best estimate using all evidence, for labeling and
  settlement only. Never use it as a feature.
"""
from dataclasses import dataclass, asdict
from datetime import timedelta
from pathlib import Path
import json
from .evidence import check_confidence, check_evidence_class, optional_ts, parse_ts

CUTOFF_KINDS = {
    'platform_trading_close': 'Platform stops accepting new trades for the tier.',
    'platform_offer_close': 'Platform stops accepting new offers (bids).',
    'delivery_deadline': 'Latest time the seller must complete transfer.',
    'provider_transfer_close': 'Primary ticketing provider disables transfers.',
    'qr_unlock': 'Held QR ticket becomes visible to the buyer.',
    'doors': 'Venue doors open.',
    'last_entry': 'Venue last admission.',
}

# Deadlines that end the ability to trade on the platform.
TRADING_KINDS = ('platform_trading_close', 'platform_offer_close', 'provider_transfer_close')


@dataclass(frozen=True)
class CutoffEvidence:
    """One piece of evidence about one deadline of one event.

    Exact form: value_at is the deadline, stated by a source seen at observed_at.
    Interval form: the market was seen open at last_open_at and closed at
    first_closed_at; the true cutoff lies in between. Interval evidence is
    only known once the closure was observed (first_closed_at).
    """
    evidence_id: str
    event_id: str
    kind: str
    observed_at: str
    source: str
    evidence_class: str
    confidence: str
    value_at: str | None = None
    last_open_at: str | None = None
    first_closed_at: str | None = None
    tier_id: str | None = None
    supersedes: str | None = None
    note: str = ''

    def validate(self):
        if not self.evidence_id or not self.event_id or not self.source:
            raise ValueError('evidence_id, event_id and source are required')
        if self.kind not in CUTOFF_KINDS:
            raise ValueError(f'Unknown cutoff kind {self.kind!r}')
        check_evidence_class(self.evidence_class)
        check_confidence(self.confidence)
        observed = parse_ts(self.observed_at, 'observed_at')
        value = optional_ts(self.value_at, 'value_at')
        lo = optional_ts(self.last_open_at, 'last_open_at')
        hi = optional_ts(self.first_closed_at, 'first_closed_at')
        if (value is None) == (lo is None and hi is None):
            raise ValueError('Provide either value_at or the interval (last_open_at, first_closed_at)')
        if value is None:
            if lo is None or hi is None or not lo < hi:
                raise ValueError('Interval evidence needs last_open_at < first_closed_at')
            if observed < hi:
                raise ValueError('Interval evidence cannot be observed before the closure was seen')
        if self.supersedes == self.evidence_id:
            raise ValueError('Evidence cannot supersede itself')
        return self

    @property
    def known_at(self):
        """Earliest time this evidence was available to a decision maker."""
        return parse_ts(self.observed_at)

    @property
    def bounds(self):
        """(earliest, latest) possible deadline implied by this evidence."""
        if self.value_at:
            v = parse_ts(self.value_at)
            return v, v
        return parse_ts(self.last_open_at), parse_ts(self.first_closed_at)

    @property
    def censored(self):
        return self.value_at is None


@dataclass(frozen=True)
class EffectiveCutoff:
    event_id: str
    earliest: object          # datetime: conservative deadline before buffer
    latest: object            # datetime: optimistic deadline before buffer
    effective: object         # datetime: earliest minus safety buffer
    kinds: tuple
    evidence_ids: tuple
    censored: bool            # True when the deadline is only known to lie in [earliest, latest] (earliest < latest)
    conflicting: bool = False # True when sources about the same deadline disagree


class CutoffRegistry:
    def __init__(self, records=()):
        self.records = {}
        for r in records:
            self.add(r)

    def add(self, record):
        record.validate()
        if record.evidence_id in self.records:
            raise ValueError(f'Duplicate evidence id {record.evidence_id!r} (append a new record to revise)')
        if record.supersedes:
            old = self.records.get(record.supersedes)
            if old is None:
                raise ValueError(f'Superseded evidence {record.supersedes!r} is unknown')
            # PR-19 validation A-6: a revision must concern the same deadline and be learned later.
            if (old.event_id, old.tier_id) != (record.event_id, record.tier_id):
                raise ValueError('A revision must have the same event_id and tier_id as the record it supersedes')
            if record.known_at < old.known_at:
                raise ValueError('A revision cannot be known before the record it supersedes')
        self.records[record.evidence_id] = record

    def _visible(self, event_id, as_of, kinds, tier_id):
        """Records known at as_of for this event and tier, after applying revisions.

        tier_id=None means event-level evidence only; a tier query sees event-level
        records plus that tier's records (PR-19 validation A-7). Revisions are applied
        before the kind filter, so a narrower query cannot revive a superseded record.
        """
        known = [r for r in self.records.values()
                 if r.event_id == event_id and r.tier_id in (None, tier_id)
                 and (as_of is None or r.known_at <= as_of)]
        superseded = {r.supersedes for r in known if r.supersedes}
        return [r for r in known if r.evidence_id not in superseded and r.kind in kinds]

    def effective_cutoff(self, event_id, as_of, kinds=TRADING_KINDS, buffer_minutes=15, tier_id=None):
        """Earliest applicable deadline known at as_of, minus a safety buffer, or None if unknown."""
        if as_of is None:
            raise ValueError('as_of is required; use ex_post_cutoff for labels')
        return self._combine(event_id, self._visible(event_id, parse_ts(as_of), kinds, tier_id), buffer_minutes)

    def ex_post_cutoff(self, event_id, kinds=TRADING_KINDS, buffer_minutes=0, tier_id=None):
        """All evidence, including evidence learned after the fact. Labels and settlement only."""
        return self._combine(event_id, self._visible(event_id, None, kinds, tier_id), buffer_minutes)

    @staticmethod
    def _combine(event_id, records, buffer_minutes):
        if not records:
            return None
        per_kind, conflicting = {}, False
        for kind in {r.kind for r in records}:
            rs = [r for r in records if r.kind == kind]
            # Records about the same deadline intersect.
            lo, hi = max(r.bounds[0] for r in rs), min(r.bounds[1] for r in rs)
            if lo > hi:
                # Sources disagree: keep the union rather than guess which is right.
                conflicting = True
                lo, hi = min(r.bounds[0] for r in rs), max(r.bounds[1] for r in rs)
            per_kind[kind] = (lo, hi)
        # The applicable deadline is the earliest across kinds.
        lo = min(b[0] for b in per_kind.values())
        hi = min(b[1] for b in per_kind.values())
        return EffectiveCutoff(event_id, lo, hi, lo - timedelta(minutes=buffer_minutes),
                               tuple(sorted(per_kind)), tuple(sorted(r.evidence_id for r in records)),
                               lo != hi, conflicting)

    def revisions(self, event_id):
        """Evidence ids that were later superseded, for label invalidation."""
        return sorted(r.supersedes for r in self.records.values() if r.event_id == event_id and r.supersedes)

    def save(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('w', encoding='utf-8') as f:
            for r in self.records.values():
                f.write(json.dumps(asdict(r), sort_keys=True) + '\n')

    @classmethod
    def load(cls, path: Path):
        with path.open(encoding='utf-8') as f:
            return cls(CutoffEvidence(**json.loads(line)) for line in f if line.strip())
