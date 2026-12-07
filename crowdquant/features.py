"""Extensible point-in-time feature library.

A feature is a function of a FeatureContext that may only use information
available at ctx.as_of: the current snapshot, strictly earlier snapshots of the
same event tier, cutoff evidence known by as_of, registry metadata, and external
observations whose available_at <= as_of. Missing inputs yield None, never 0.
See docs/feature_library.md for definitions and hypothesis links.
"""
from dataclasses import dataclass, field
from datetime import timedelta
from math import log1p
from .evidence import check_evidence_class, parse_ts

FEATURES = {}


@dataclass(frozen=True)
class FeatureSpec:
    name: str
    family: str
    description: str
    hypotheses: tuple
    func: object = field(repr=False, compare=False)
    point_in_time: bool = True       # False: reads registry fields that are not yet versioned (issue #9)


def feature(name, family, description, hypotheses=(), point_in_time=True):
    def register(func):
        if name in FEATURES:
            raise ValueError(f'Duplicate feature {name}')
        FEATURES[name] = FeatureSpec(name, family, description, tuple(hypotheses), func, point_in_time)
        return func
    return register


def default_features():
    """Features that are point-in-time safe today. Excludes features reading unversioned registry fields."""
    return [n for n, spec in FEATURES.items() if spec.point_in_time]


ENTITY_TYPES = ('dj', 'venue', 'event', 'city')


@dataclass(frozen=True)
class ExternalObservation:
    """A timestamped external value, e.g. a weather forecast vintage or a popularity index reading."""
    entity_type: str
    entity_id: str
    name: str
    value: float
    available_at: str
    source: str
    evidence_class: str
    effective_at: str | None = None

    def validate(self):
        if self.entity_type not in ENTITY_TYPES:
            raise ValueError(f'entity_type must be one of {ENTITY_TYPES}')
        if not self.entity_id or not self.name or not self.source:
            raise ValueError('entity_id, name and source are required')
        check_evidence_class(self.evidence_class)
        parse_ts(self.available_at, 'available_at')
        if self.effective_at is not None:
            parse_ts(self.effective_at, 'effective_at')
        return self


class ExternalFeatureStore:
    """In-memory as-of lookup of external observations. One evidence class per store."""

    def __init__(self, observations=()):
        self.rows = [o.validate() for o in observations]
        classes = {o.evidence_class for o in self.rows}
        if len(classes) > 1:
            raise ValueError(f'External observations mix evidence classes {sorted(classes)}')
        self.evidence_class = classes.pop() if classes else None
        seen = {}
        for o in self.rows:
            k = (o.entity_type, o.entity_id, o.name, parse_ts(o.available_at))
            if k in seen and seen[k] != o.value:
                raise ValueError(f'Conflicting vintages for {k[:3]} at {o.available_at}')
            seen[k] = o.value

    def as_of(self, entity_type, entity_id, name, t):
        """Latest vintage available at t, or None."""
        found = [o for o in self.rows if (o.entity_type, o.entity_id, o.name) == (entity_type, entity_id, name)
                 and parse_ts(o.available_at) <= t]
        return max(found, key=lambda o: parse_ts(o.available_at)).value if found else None


@dataclass
class FeatureContext:
    snapshot: object
    history: list                    # same event tier, strictly earlier, ascending time
    registry: object = None
    cutoffs: object = None
    external: object = None
    cutoff_buffer_minutes: int = 15

    @property
    def as_of(self):
        return self.snapshot.time

    def prior(self, lookback):
        """Most recent earlier snapshot at least `lookback` old."""
        target = self.as_of - lookback
        for s in reversed(self.history):
            if s.time <= target:
                return s
        return None

    def event(self):
        if self.registry is None:
            return None
        return self.registry.events.get(self.snapshot.event_id)


def _ratio_change(now, then):
    if now is None or then is None or then == 0:
        return None
    return now / then - 1


# --- Time to cutoff and event timing (H011, H001, H008, H012) ---
@feature('time_to_cutoff_hours', 'time', 'Hours from as_of to the effective trading cutoff known at as_of '
         '(earliest applicable verified deadline minus safety buffer).', ('H011', 'H001', 'H012'))
def _ttc(ctx):
    if ctx.cutoffs is None:
        return None
    eff = ctx.cutoffs.effective_cutoff(ctx.snapshot.event_id, ctx.as_of, buffer_minutes=ctx.cutoff_buffer_minutes,
                                       tier_id=ctx.snapshot.tier_id)
    return None if eff is None else (eff.effective - ctx.as_of).total_seconds() / 3600


@feature('log_time_to_cutoff', 'time', 'log(1 + max(0, time_to_cutoff_hours)).', ('H011',))
def _log_ttc(ctx):
    v = _ttc(ctx)
    return None if v is None else log1p(max(0.0, v))


@feature('cutoff_uncertain', 'time', '1 if the known cutoff is interval-censored or conflicting, else 0; '
         'None if no cutoff evidence.', ('H011',))
def _cutoff_uncertain(ctx):
    if ctx.cutoffs is None:
        return None
    eff = ctx.cutoffs.effective_cutoff(ctx.snapshot.event_id, ctx.as_of, tier_id=ctx.snapshot.tier_id)
    return None if eff is None else float(eff.censored or eff.conflicting)


@feature('time_to_doors_hours', 'time', 'Hours from as_of to scheduled doors (registry). Not point-in-time '
         'until event fields are versioned (issue #9).', ('H011', 'H001'), point_in_time=False)
def _ttd(ctx):
    ev = ctx.event()
    return None if ev is None else (parse_ts(ev.doors_at) - ctx.as_of).total_seconds() / 3600


# --- Order book imbalance (H002, H015) ---
@feature('imbalance_l1', 'imbalance', '(bid qty - ask qty) / total at the best level.', ('H002', 'H015'))
def _imb1(ctx):
    return ctx.snapshot.imbalance(1)


@feature('imbalance_l3', 'imbalance', 'Depth imbalance over the top three levels.', ('H002', 'H003'))
def _imb3(ctx):
    return ctx.snapshot.imbalance(3)


# --- Liquidity (H003, H008) ---
@feature('spread_relative', 'liquidity', 'Best ask minus best bid over mid; None unless two-sided and uncrossed.',
         ('H003', 'H008'))
def _spread(ctx):
    s = ctx.snapshot
    return None if s.mid is None else s.spread / s.mid


@feature('depth_bid_l3', 'liquidity', 'Displayed bid quantity, top three levels.', ('H003',))
def _dbid(ctx):
    return ctx.snapshot.depth('bid', 3)


@feature('depth_ask_l3', 'liquidity', 'Displayed ask quantity, top three levels.', ('H003', 'H008'))
def _dask(ctx):
    return ctx.snapshot.depth('ask', 3)


@feature('book_two_sided', 'liquidity', '1 if the book is two-sided, 0 for one-sided/empty/closed; '
         'None if state unknown.', ('H008', 'H012'))
def _two_sided(ctx):
    return None if ctx.snapshot.state == 'unknown' else float(ctx.snapshot.state == 'two_sided')


@feature('ask_depth_change_1h', 'liquidity', 'Relative change in top-three ask depth versus the snapshot '
         'at least one hour earlier. Net change only; not trades.', ('H008', 'H012'))
def _ddepth(ctx):
    then = ctx.prior(timedelta(hours=1))
    return None if then is None else _ratio_change(ctx.snapshot.depth('ask', 3), then.depth('ask', 3))


# --- Price momentum (H012, H015) ---
@feature('ask_momentum_1h', 'momentum', 'Relative change in best ask versus at least one hour earlier.',
         ('H012', 'H015'))
def _mom1(ctx):
    then = ctx.prior(timedelta(hours=1))
    return None if then is None else _ratio_change(ctx.snapshot.best_ask, then.best_ask)


@feature('mid_momentum_3h', 'momentum', 'Relative change in mid versus at least three hours earlier.', ('H012',))
def _mom3(ctx):
    then = ctx.prior(timedelta(hours=3))
    return None if then is None else _ratio_change(ctx.snapshot.mid, then.mid)


@feature('ask_to_face', 'momentum', 'Best ask over registry face value.', ('H001', 'H006'))
def _a2f(ctx):
    if ctx.registry is None:
        return None
    tier = ctx.registry.tiers.get(ctx.snapshot.key)
    if tier is None or tier.face_value is None or ctx.snapshot.best_ask is None:
        return None
    return ctx.snapshot.best_ask / tier.face_value


# --- DJ popularity (H004, H009) ---
@feature('dj_popularity_max', 'popularity', 'Maximum popularity_index across billed DJs available at as_of; '
         'None if no DJ has a reading.', ('H004', 'H009'))
def _pop(ctx):
    ev = ctx.event()
    if ev is None or ctx.external is None:
        return None
    values = [ctx.external.as_of('dj', d, 'popularity_index', ctx.as_of) for d in ev.dj_ids]
    values = [v for v in values if v is not None]
    return max(values) if values else None


# --- Weather (H013) ---
@feature('precip_probability', 'weather', 'Latest available forecast probability of precipitation for the '
         'event night (forecast vintage at as_of, never the realized weather).', ('H013',))
def _precip(ctx):
    if ctx.external is None:
        return None
    return ctx.external.as_of('event', ctx.snapshot.event_id, 'precip_probability', ctx.as_of)


@feature('temperature_forecast_c', 'weather', 'Latest available temperature forecast for doors time.', ('H013',))
def _temp(ctx):
    if ctx.external is None:
        return None
    return ctx.external.as_of('event', ctx.snapshot.event_id, 'temperature_c', ctx.as_of)


# --- Competing events (H007, H013) ---
@feature('competing_events_same_night', 'competition', 'Number of other registry events in the same city with '
         'doors within four hours, announced by as_of. None if any candidate lacks announced_at. Not '
         'point-in-time until event status and doors are versioned (issue #9).', ('H007', 'H013'),
         point_in_time=False)
def _compete(ctx):
    ev = ctx.event()
    if ev is None:
        return None
    reg, doors = ctx.registry, parse_ts(ev.doors_at)
    city = reg.venues[ev.venue_id].city
    count = 0
    for other in reg.events.values():
        if other.event_id == ev.event_id or other.status == 'cancelled':
            continue
        if reg.venues[other.venue_id].city != city or abs(parse_ts(other.doors_at) - doors) > timedelta(hours=4):
            continue
        if other.announced_at is None:
            return None       # cannot tell whether it was public at as_of
        count += parse_ts(other.announced_at) <= ctx.as_of
    return float(count)


def compute(ctx, names=None, allow_unversioned=False):
    names = default_features() if names is None else names
    unknown = [n for n in names if n not in FEATURES]
    if unknown:
        raise KeyError(f'Unknown features {unknown}')
    unsafe = [n for n in names if not FEATURES[n].point_in_time]
    if unsafe and not allow_unversioned:
        raise ValueError(f'{unsafe} read unversioned registry fields and can leak later revisions; '
                         'pass allow_unversioned=True only for exploratory work (PR-19 validation A-3)')
    return {n: FEATURES[n].func(ctx) for n in names}


def _check_inputs(snapshots, context):
    classes = {s.evidence_class for s in snapshots}
    if len(classes) > 1:
        raise ValueError(f'Panel snapshots mix evidence classes {sorted(classes)}')
    if not classes or classes == {'synthetic'}:
        return
    ext, cut = context.get('external'), context.get('cutoffs')
    if ext is not None and getattr(ext, 'evidence_class', None) == 'synthetic':
        raise ValueError('Synthetic external observations cannot enter a non-synthetic panel')
    if cut is not None and any(r.evidence_class == 'synthetic' for r in getattr(cut, 'records', {}).values()):
        raise ValueError('Synthetic cutoff evidence cannot enter a non-synthetic panel')


def build_panel(snapshots, names=None, allow_unversioned=False, **context):
    """One feature row per snapshot, using only strictly earlier history of the same tier."""
    _check_inputs(snapshots, context)
    rows, history = [], {}
    for s in sorted(snapshots, key=lambda s: (s.time, s.key)):
        past = history.setdefault(s.key, [])
        ctx = FeatureContext(s, [h for h in past if h.time < s.time], **context)
        rows.append({'event_id': s.event_id, 'tier_id': s.tier_id, 'as_of': s.available_at,
                     'state': s.state, **compute(ctx, names, allow_unversioned)})
        past.append(s)
    return rows


def coverage(rows, names=None):
    """Share of non-missing values per feature: report alongside any model."""
    names = names or [k for k in FEATURES if rows and k in rows[0]]
    return {n: (sum(r[n] is not None for r in rows) / len(rows) if rows else None) for n in names}
