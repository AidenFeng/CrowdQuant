"""Structured field observation ingestion for the researcher's firsthand experiences.

Workflow (see research/field_journal/README.md):
  1. python -m crowdquant.fieldobs template > obs.json   # fill in
  2. python -m crowdquant.fieldobs add obs.json           # validate and append
  3. python -m crowdquant.fieldobs summary                # counts by type/precision

The journal is append-only JSON Lines under data/ (ignored by Git) because it may
contain personal context. Curated, de-identified summaries go in
research/field_journal/. Existing journal entries (for example FO-001) are never
edited; corrections are new entries that reference the old id.
"""
from dataclasses import MISSING, dataclass, asdict, fields
from pathlib import Path
import argparse
import json
import re
import sys
from .chain import append_chained, read_chained
from .cutoffs import CUTOFF_KINDS, CutoffEvidence
from .evidence import check_confidence, check_nonnegative, check_price, optional_ts, parse_ts, record_hash
from .orderbook import BOOK_STATES, PRICE_BASES, BookSnapshot, Level

OBSERVATION_TYPES = {
    'quote': 'Visible market state for an event tier at a time.',
    'cutoff': 'Evidence about when trading or transfer closed.',
    'own_offer': 'Researcher placed, changed or cancelled an offer.',
    'own_purchase': 'Researcher bought a ticket.',
    'own_sale': 'Researcher sold a ticket.',
    'non_purchase': 'Researcher considered buying and did not.',
    'market_condition': 'Qualitative context (crowd, weather, competing events).',
}
TIME_PRECISION = ('exact', 'approximate', 'recollection')
MODES = ('prospective', 'retrospective')
OWN_TYPES = ('own_offer', 'own_purchase', 'own_sale')
TEXT_FIELDS = ('event_description', 'venue', 'source_note', 'action', 'outcome', 'weather_note',
               'competing_events_note', 'travel_status', 'notes')

# Conservative patterns for personal identifiers that must not enter the journal.
# A backstop, not a guarantee: names cannot be detected reliably, so every entry
# is also reviewed by hand before it is curated (research/field_journal/README.md).
# Some harmless strings are rejected on purpose (for example any run of eight or
# more digits, or three space-separated digit groups shaped like a phone number).
_PII = [(re.compile(r'[\w.+-]+@[\w-]+'), 'email address'),
        (re.compile(r'(?<![\w@])@[A-Za-z0-9_][A-Za-z0-9_.-]+'), 'social or payment handle'),
        (re.compile(r'\bat\s+\w+\s+dot\s+(?:com|net|org|edu|io|co)\b', re.I), 'obfuscated email address'),
        (re.compile(r'(?<!\d)(?:\+\d{1,3}[\s.-]?)?\(?\d{2,4}\)?[\s.-]?\d{3,4}[\s.-]?\d{4}(?!\d)'), 'phone number'),
        (re.compile(r'(?<![\d-])\d{3}-\d{4}(?![\d-])'), 'phone number'),
        (re.compile(r'(?<!\d)\d{8,}(?!\d)'), 'long account or order number'),
        (re.compile(r'\b(?:order|conf(?:irmation)?|ref(?:erence)?|ticket|barcode|booking)\s*(?:no\.?|number|id|#)?'
                    r'\s*[:#]?\s*(?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9-]{4,}\b', re.I), 'order or ticket reference'),
        (re.compile(r'#(?=[A-Z0-9-]*\d)[A-Z0-9-]{6,}\b', re.I), 'order or ticket reference'),
        (re.compile(r'\bcard\s+ending(?:\s+in)?\s*\d{4}\b', re.I), 'card detail'),
        (re.compile(r'\bexp(?:iry|ires|\.)?\s*\d{1,2}\s*/\s*\d{2,4}\b', re.I), 'card expiry'),
        (re.compile(r'\b(?:\d{1,3}\.){3}\d{1,3}\b'), 'IP address'),
        (re.compile(r'\b\d{1,5}\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\s+(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|'
                    r'Lane|Ln|Drive|Dr|Place|Pl|Court|Ct)\b\.?'), 'street address')]
_CARD = re.compile(r'(?<!\d)(?:\d{4}[ .-]?){3}\d{1,7}(?!\d)')
_UNSCANNED = ('obs_id', 'corrects', 'recorded_at', 'observed_at', 'stated_cutoff_at', 'last_open_at',
              'first_closed_at')   # format-checked journal ids and timestamps
_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}')


def _luhn(digits):
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch) * (2 if i % 2 else 1)
        total += d - 9 if d > 9 else d
    return total % 10 == 0


def find_pii(text):
    """Return the label of the first identifier-like pattern in text, or None."""
    for pattern, label in _PII:
        if pattern.search(text):
            return label
    for m in _CARD.finditer(text):
        if _luhn(re.sub(r'\D', '', m.group())):
            return 'card-like number'
    return None


@dataclass(frozen=True)
class FieldObservation:
    obs_id: str
    recorded_at: str
    observed_at: str
    time_precision: str
    mode: str
    evidence_class: str
    observation_type: str
    confidence: str
    event_description: str
    event_id: str = ''
    tier_id: str = ''
    venue: str = ''
    djs: tuple = ()
    source_note: str = ''
    # Market state (quote observations)
    book_state: str = ''
    best_bid: float | None = None
    best_ask: float | None = None
    bid_qty: int | None = None
    ask_qty: int | None = None
    price_basis: str = 'unknown'
    # Cutoff observations
    cutoff_kind: str = ''
    stated_cutoff_at: str | None = None
    last_open_at: str | None = None
    first_closed_at: str | None = None
    # Researcher decision context
    willingness_to_pay: float | None = None
    price_paid_all_in: float | None = None
    fee_shown: float | None = None
    action: str = ''
    outcome: str = ''
    # External context
    weather_note: str = ''
    competing_events_note: str = ''
    travel_status: str = ''
    notes: str = ''
    corrects: str = ''

    def validate(self):
        if not re.fullmatch(r'FO-[A-Za-z0-9-]+', self.obs_id or ''):
            raise ValueError('obs_id must look like FO-20261207-001')
        recorded, observed = parse_ts(self.recorded_at, 'recorded_at'), parse_ts(self.observed_at, 'observed_at')
        if observed > recorded:
            raise ValueError('observed_at cannot follow recorded_at')
        if self.time_precision not in TIME_PRECISION:
            raise ValueError(f'time_precision must be one of {TIME_PRECISION}')
        if self.mode not in MODES:
            raise ValueError(f'mode must be one of {MODES}')
        if self.evidence_class not in ('manual_observation', 'own_transaction_record'):
            raise ValueError('Field observations are manual_observation or own_transaction_record')
        if self.evidence_class == 'own_transaction_record' and self.observation_type not in OWN_TYPES:
            raise ValueError('own_transaction_record applies only to the researcher\'s own orders')
        if self.observation_type not in OBSERVATION_TYPES:
            raise ValueError(f'observation_type must be one of {tuple(OBSERVATION_TYPES)}')
        check_confidence(self.confidence)
        if not self.event_description:
            raise ValueError('event_description is required')
        for name in ('obs_id', 'corrects'):
            value = getattr(self, name) or ''
            if (value or name == 'obs_id') and not re.fullmatch(r'FO-[A-Za-z0-9-]{1,40}', value):
                raise ValueError(f'{name} must look like FO-20261207-001')
        for name in ('event_id', 'tier_id'):
            value = getattr(self, name) or ''
            if value and not _ID.fullmatch(value):
                raise ValueError(f'{name} must be a registry-style id (letters, digits, _ . : -)')
        texts = [(f.name, getattr(self, f.name)) for f in fields(self)
                 if isinstance(getattr(self, f.name), str) and f.name not in _UNSCANNED]
        texts += [('djs', d) for d in self.djs]
        for name, text in texts:
            if not isinstance(text, str):
                raise ValueError(f'{name} must be text')
            label = find_pii(text)
            if label:
                raise ValueError(f'{name} appears to contain a {label}; remove personal identifiers')
        for name in ('best_bid', 'best_ask', 'willingness_to_pay', 'price_paid_all_in'):
            check_price(getattr(self, name), name, allow_none=True)
        check_nonnegative(self.fee_shown, 'fee_shown', allow_none=True)
        for name in ('bid_qty', 'ask_qty'):
            v = getattr(self, name)
            if v is not None and (isinstance(v, bool) or not isinstance(v, int) or v <= 0):
                raise ValueError(f'{name} must be a positive integer when recorded')
        if self.price_basis not in PRICE_BASES:
            raise ValueError(f'price_basis must be one of {PRICE_BASES}')
        if self.observation_type == 'quote':
            if self.book_state not in BOOK_STATES:
                raise ValueError(f'Quote observations need book_state in {tuple(BOOK_STATES)}')
            need_bid = self.book_state in ('two_sided', 'bid_only')
            need_ask = self.book_state in ('two_sided', 'ask_only')
            if need_bid != (self.best_bid is not None) or need_ask != (self.best_ask is not None):
                raise ValueError(f'book_state {self.book_state!r} inconsistent with recorded prices')
        if self.observation_type == 'cutoff':
            if self.cutoff_kind not in CUTOFF_KINDS:
                raise ValueError(f'cutoff_kind must be one of {tuple(CUTOFF_KINDS)}')
            has_stated = self.stated_cutoff_at is not None
            has_interval = self.last_open_at is not None or self.first_closed_at is not None
            if has_stated == has_interval:
                raise ValueError('Cutoff observations need stated_cutoff_at or (last_open_at, first_closed_at)')
        for name in ('stated_cutoff_at', 'last_open_at', 'first_closed_at'):
            optional_ts(getattr(self, name), name)
        return self

    def to_json(self):
        d = asdict(self)
        d['djs'] = list(self.djs)
        return d

    @classmethod
    def from_json(cls, d):
        known = {f.name for f in fields(cls)}
        unknown = set(d) - known
        if unknown:
            raise ValueError(f'Unknown fields: {sorted(unknown)}')
        return cls(**{**d, 'djs': tuple(d.get('djs', ()))})

    def to_snapshot(self):
        """Book snapshot for quote observations with usable timing, else None.

        Recollections are excluded from market panels: their timing is not
        reliable enough for point-in-time analysis. They remain in the journal.
        """
        if self.observation_type != 'quote' or self.time_precision == 'recollection':
            return None
        if not self.event_id or not self.tier_id:
            return None
        bids = (Level(self.best_bid, self.bid_qty),) if self.best_bid is not None else ()
        asks = (Level(self.best_ask, self.ask_qty),) if self.best_ask is not None else ()
        return BookSnapshot(self.event_id, self.tier_id, self.observed_at, self.recorded_at,
                            f'field_journal:{self.obs_id}', 'manual_observation', self.book_state,
                            bids, asks, self.price_basis).validate()

    def to_cutoff_evidence(self):
        if self.observation_type != 'cutoff' or not self.event_id:
            return None
        return CutoffEvidence(f'cut-{self.obs_id}', self.event_id, self.cutoff_kind, self.recorded_at,
                              f'field_journal:{self.obs_id}', self.evidence_class, self.confidence,
                              value_at=self.stated_cutoff_at, last_open_at=self.last_open_at,
                              first_closed_at=self.first_closed_at, tier_id=self.tier_id or None,
                              note=self.source_note).validate()


class FieldJournal:
    """Append-only, hash-chained JSONL journal of FieldObservation records.

    Reading verifies the chain (edits, deletions and reordering are detected),
    unique ids and that corrections point to earlier entries. Truncation is
    detectable only against a recorded head digest (``head()``).
    """

    def __init__(self, path: Path):
        self.path = Path(path)

    def read(self):
        out, seen = [], set()
        rows, _ = read_chained(self.path)
        for n, row in rows:
            obs = FieldObservation.from_json(row['observation']).validate()
            if record_hash(obs.to_json()) != row['sha256']:
                raise ValueError(f'Line {n}: hash mismatch; journal entries are immutable')
            if obs.obs_id in seen:
                raise ValueError(f'Line {n}: duplicate obs_id {obs.obs_id}')
            if obs.corrects and obs.corrects not in seen:
                raise ValueError(f'Line {n}: {obs.obs_id} corrects {obs.corrects}, which is not an earlier entry')
            seen.add(obs.obs_id)
            out.append(obs)
        return out

    def head(self):
        """Digest of the whole journal; record it elsewhere to detect later truncation."""
        return read_chained(self.path)[1]

    def add(self, obs):
        obs.validate()
        existing = {o.obs_id for o in self.read()}
        if obs.obs_id in existing:
            raise ValueError(f'{obs.obs_id} already exists; record a correction as a new entry')
        if obs.corrects and obs.corrects not in existing:
            raise ValueError(f'Corrected entry {obs.corrects} not found')
        append_chained(self.path, [{'sha256': record_hash(obs.to_json()), 'observation': obs.to_json()}])
        return obs

    def summary(self):
        rows = self.read()
        count = lambda attr: {k: sum(getattr(o, attr) == k for o in rows)
                              for k in sorted({getattr(o, attr) for o in rows})}
        return {'observations': len(rows), 'by_type': count('observation_type'),
                'by_precision': count('time_precision'), 'by_mode': count('mode'),
                'by_evidence_class': count('evidence_class'),
                'usable_snapshots': sum(o.to_snapshot() is not None for o in rows),
                'cutoff_evidence': sum(o.to_cutoff_evidence() is not None for o in rows),
                'head_sha256': self.head()}


def template():
    t = {f.name: (None if f.default is MISSING else f.default) for f in fields(FieldObservation)}
    t.update({'obs_id': 'FO-YYYYMMDD-001', 'recorded_at': 'YYYY-MM-DDTHH:MM:SS-05:00',
              'observed_at': 'YYYY-MM-DDTHH:MM:SS-05:00', 'time_precision': 'exact | approximate | recollection',
              'mode': 'prospective | retrospective', 'evidence_class': 'manual_observation | own_transaction_record',
              'observation_type': ' | '.join(OBSERVATION_TYPES), 'confidence': 'low | medium | high',
              'event_description': 'Fictional DJ at Example Venue, Saturday night', 'djs': []})
    return t


def main(argv=None):
    p = argparse.ArgumentParser(description='Field observation journal (local, append-only)')
    p.add_argument('--journal', type=Path, default=Path('data/field_observations.jsonl'))
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('template', help='Print a blank observation as JSON')
    add = sub.add_parser('add', help='Validate and append observations from a JSON file (object or list)')
    add.add_argument('file', type=Path)
    sub.add_parser('summary', help='Summarize the journal')
    args = p.parse_args(argv)
    repo, target = Path(__file__).resolve().parents[1], args.journal.resolve()
    if target.is_relative_to(repo) and not target.is_relative_to(repo / 'data'):
        p.error('--journal inside the repository must be under data/ (Git-ignored) so notes are never committed')
    journal = FieldJournal(args.journal)
    if args.command == 'template':
        print(json.dumps(template(), indent=2))
    elif args.command == 'add':
        data = json.loads(args.file.read_text(encoding='utf-8'))
        items = data if isinstance(data, list) else [data]
        observations = [FieldObservation.from_json(d).validate() for d in items]  # validate all first
        for obs in observations:
            journal.add(obs)
            print(f'Appended {obs.obs_id} ({obs.observation_type}, {obs.time_precision})')
    else:
        print(json.dumps(journal.summary(), indent=2))


if __name__ == '__main__':
    sys.exit(main())
