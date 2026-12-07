"""Deterministic fictional events; deliberately not evidence of market behavior."""
from datetime import datetime, timedelta, timezone
from random import Random
from .market import Quote


def generate(n_events=36, seed=42):
    rng = Random(seed)
    anchor = datetime(2026, 1, 1, tzinfo=timezone.utc)
    quotes = []
    for i in range(n_events):
        cutoff = anchor + timedelta(days=2*i+2, hours=i % 3)
        known = cutoff - timedelta(days=14)
        face = 60 + 10*(i % 5)
        regime = (-1, 0, 1)[i % 3]
        for minutes in range(720, 0, -15):
            progress = 1 - minutes/720
            pressure = regime * progress**2
            mid = max(12, face * (1 + .85*pressure) + rng.gauss(0, 2))
            spread = 5 + rng.random()*5
            bid = round(max(1, mid-spread/2), 2)
            ask = round(mid+spread/2, 2)
            quotes.append(Quote(f'SYN-{i:03}', f'Fictional Artist {i%9+1}', f'Fictional Venue {i%4+1}', 'GA',
                (cutoff-timedelta(minutes=minutes)).isoformat(), cutoff.isoformat(), known.isoformat(),
                'synthetic fixture', 'synthetic', bid, ask, max(1, round(15+12*pressure+rng.gauss(0,3))),
                max(1, round(15-12*pressure+rng.gauss(0,3))), face, 5.0, 5.0))
    return quotes


def synthetic_world(quotes):
    """Registry and cutoff evidence matching generated quotes. Fictional; not evidence.

    Doors are placed one hour after the synthetic trading cutoff. All venues share
    one fictional city so that same-night competition can be exercised in tests.
    """
    from .cutoffs import CutoffEvidence, CutoffRegistry
    from .registry import DJ, Event, Registry, TicketTier, Venue
    reg, cutoffs, seen = Registry(), CutoffRegistry(), set()
    for q in quotes:
        if q.key in seen:
            continue
        seen.add(q.key)
        vid = q.venue.replace('Fictional Venue ', 'SV')
        did = q.artist.replace('Fictional Artist ', 'SD')
        reg.add_venue(Venue(vid, q.venue, 'Fictional City', 'America/New_York'))
        reg.add_dj(DJ(did, q.artist))
        if q.event_id not in reg.events:
            doors = (q.expiry + timedelta(hours=1)).isoformat()
            reg.add_event(Event(q.event_id, f'Synthetic event {q.event_id}', vid, (did,), doors, 'synthetic',
                                'synthetic fixture', announced_at=(q.expiry - timedelta(days=30)).isoformat()))
            cutoffs.add(CutoffEvidence(f'syn-{q.event_id}', q.event_id, 'platform_trading_close', q.cutoff_known_at,
                                       'synthetic fixture', 'synthetic', 'high', value_at=q.cutoff))
        reg.add_tier(TicketTier(q.event_id, q.tier, q.tier, q.face_value, 'held_qr'))
    return reg, cutoffs
