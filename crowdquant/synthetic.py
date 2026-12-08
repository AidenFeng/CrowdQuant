"""Deterministic fictional events; deliberately not evidence of market behavior."""
from datetime import datetime, timedelta, timezone
from random import Random
from .market import Quote


def regime_labels(n_events=36, regime_seed=None):
    """Engineered terminal regime (-1 declining, 0 flat, 1 rising) of each ``generate`` event.

    Default: event index mod 3. With ``regime_seed`` the regimes are drawn at random,
    independently of the event index and of the price noise.
    """
    draw = Random(f'regimes:{regime_seed}') if regime_seed is not None else None
    return {f'SYN-{i:03}': (draw.choice((-1, 0, 1)) if draw else (-1, 0, 1)[i % 3]) for i in range(n_events)}


def generate(n_events=36, seed=42, regime_scale=1.0, depth_scale=1.0, noise_scale=1.0, regime_seed=None):
    """Fictional quotes with engineered terminal regimes.

    The keyword options (EXP-0006 robustness) make regimes less separable: ``regime_scale``
    scales the terminal price drift, ``depth_scale`` the depth signal, ``noise_scale`` the
    price and depth noise, and ``regime_seed`` draws regimes at random (``regime_labels``).
    The defaults reproduce the original output exactly (pinned by tests).
    """
    rng = Random(seed)
    regimes = regime_labels(n_events, regime_seed)
    anchor = datetime(2026, 1, 1, tzinfo=timezone.utc)
    quotes = []
    for i in range(n_events):
        cutoff = anchor + timedelta(days=2*i+2, hours=i % 3)
        known = cutoff - timedelta(days=14)
        face = 60 + 10*(i % 5)
        regime = regimes[f'SYN-{i:03}']
        for minutes in range(720, 0, -15):
            progress = 1 - minutes/720
            pressure = regime * progress**2
            mid = max(12, face * (1 + .85*(pressure*regime_scale)) + rng.gauss(0, 2*noise_scale))
            spread = 5 + rng.random()*5
            bid = round(max(1, mid-spread/2), 2)
            ask = round(mid+spread/2, 2)
            depth = 12*depth_scale*pressure
            quotes.append(Quote(f'SYN-{i:03}', f'Fictional Artist {i%9+1}', f'Fictional Venue {i%4+1}', 'GA',
                (cutoff-timedelta(minutes=minutes)).isoformat(), cutoff.isoformat(), known.isoformat(),
                'synthetic fixture', 'synthetic', bid, ask, max(1, round(15+depth+rng.gauss(0,3*noise_scale))),
                max(1, round(15-depth+rng.gauss(0,3*noise_scale))), face, 5.0, 5.0))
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


def generate_regime_switching(n_events=36, seed=7, switch_probability=0.03, noise_scale=0.5, spread_memory=0.9):
    """Harder fictional generator (issue #20, validation A-1). ``generate`` is unchanged.

    Each event's demand regime switches at random (it is not a function of the event
    index), price deviations follow a random walk (no free mean reversion), and the
    spread is autocorrelated. A forecasting edge over persistence is therefore not
    built in. Fictional; not evidence of market behavior.
    """
    rng = Random(seed)
    anchor = datetime(2026, 1, 1, tzinfo=timezone.utc)
    quotes = []
    for i in range(n_events):
        cutoff = anchor + timedelta(days=2*i+2, hours=rng.randrange(3))
        known = cutoff - timedelta(days=14)
        face = 60 + 10*rng.randrange(5)
        regime, level, spread = rng.choice((-1, 0, 1)), 0.0, 7.5
        for minutes in range(720, 0, -15):
            if rng.random() < switch_probability:
                regime = rng.choice((-1, 0, 1))
            level += regime * 0.004 * face + rng.gauss(0, noise_scale * 2)
            spread = 7.5 + spread_memory * (spread - 7.5) + rng.gauss(0, 0.6)
            spread = min(14.0, max(2.0, spread))
            mid = max(12, face + level)
            bid = round(max(1, mid-spread/2), 2)
            ask = round(mid+spread/2, 2)
            quotes.append(Quote(f'RSW-{i:03}', f'Fictional Artist {i%9+1}', f'Fictional Venue {i%4+1}', 'GA',
                (cutoff-timedelta(minutes=minutes)).isoformat(), cutoff.isoformat(), known.isoformat(),
                'synthetic fixture', 'synthetic', bid, ask, max(1, round(15+6*regime+rng.gauss(0, 3))),
                max(1, round(15-6*regime+rng.gauss(0, 3))), face, 5.0, 5.0))
    return quotes
