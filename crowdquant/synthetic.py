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
