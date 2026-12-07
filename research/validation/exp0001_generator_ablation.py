"""EXP-0001 generator ablation (PR-19 validation, finding A-1).

    uv run python research/validation/exp0001_generator_ablation.py

Written by an independent reviewer. Tests whether the EXP-0001 ridge advantage is a
generator artifact: generator variants, feature ablations and stronger naive baselines.
Synthetic data only.
"""
from datetime import datetime, timedelta, timezone
from random import Random
from statistics import mean
from crowdquant.market import Quote
from crowdquant import research
from crowdquant.research import evaluate, examples
from crowdquant.synthetic import generate

def gen(n=36, seed=42, trend=True, noise='iid', spread='iid'):
    rng = Random(seed); anchor = datetime(2026, 1, 1, tzinfo=timezone.utc); out = []
    for i in range(n):
        cutoff = anchor + timedelta(days=2*i+2, hours=i % 3); known = cutoff - timedelta(days=14)
        face = 60 + 10*(i % 5); regime = (-1, 0, 1)[i % 3] if trend else 0; rw = 0.0
        for minutes in range(720, 0, -15):
            progress = 1 - minutes/720; pressure = regime * progress**2
            e = rng.gauss(0, 2)
            if noise == 'rw': rw += e*0.5; e = rw          # persistent (random-walk) deviations
            mid = max(12, face*(1+.85*pressure) + e)
            sp = 5 + rng.random()*5 if spread == 'iid' else 7.5
            bid = round(max(1, mid-sp/2), 2); ask = round(mid+sp/2, 2)
            out.append(Quote(f'SYN-{i:03}', 'a', 'v', 'GA', (cutoff-timedelta(minutes=minutes)).isoformat(),
                cutoff.isoformat(), known.isoformat(), 's', 'synthetic', bid, ask,
                max(1, round(15+12*pressure+rng.gauss(0, 3))), max(1, round(15-12*pressure+rng.gauss(0, 3))), face, 5., 5.))
    return out

assert [q.ask for q in gen()] == [q.ask for q in generate(36, 42)], 'variant generator must equal repo generator'
for tag, kw in [('repo generator', {}), ('no trend (regime=0)', dict(trend=False)),
                ('no trend, constant spread', dict(trend=False, spread='const')),
                ('trend, random-walk noise, const spread', dict(noise='rw', spread='const')),
                ('no trend, random-walk noise, const spread', dict(trend=False, noise='rw', spread='const'))]:
    r = evaluate(gen(**kw)); print(f"{tag:45s} pers={r['mae']['persistence']:.3f} ridge={r['mae']['ridge']:.3f}")

# Feature ablation on repo data: zero out feature columns
q = generate(36, 42); full = research.features
names = ['const', 'imbalance', 'spread/mid', 'log1p(hours)', 'mid/face-1', 'imb/(1+h)']
for keep in ([0], [0, 2], [0, 4], [0, 2, 4], [0, 1, 5], [0, 3], [0, 1, 2, 3, 4, 5]):
    research.features = lambda x, keep=keep: [v if k in keep else 0. for k, v in enumerate(full(x))]
    r = evaluate(q); print(f"features {[names[k] for k in keep]!s:60s} ridge={r['mae']['ridge']:.3f}")
research.features = full

# Smarter naive baselines on the same test labels as evaluate (event-level folds use the same test set)
r = evaluate(q, return_event_errors=True)
test_events = set(r['event_errors']['ridge'])
rows = [x for x in examples(q) if x[0].event_id in test_events]
mean_half_spread = 3.75  # E[U(5,10)]/2 known from generator; also estimate from training
from crowdquant.market import groups
G = groups(q)
def smooth(qq, k=4):
    s = G[qq.key]; i = s.index(qq); w = s[max(0, i-k+1):i+1]
    return mean(x.mid for x in w) + 3.75 + qq.buy_fee
b1 = mean(abs(x[0].mid + 3.75 + x[0].buy_fee - x[1].ask - x[1].buy_fee) for x in rows)
b2 = mean(abs(smooth(x[0]) - x[1].ask - x[1].buy_fee) for x in rows)
b3 = mean(abs(smooth(x[0], 8) - x[1].ask - x[1].buy_fee) for x in rows)
# oracle: true conditional mean given generator parameters
def oracle(x):
    qq, f, _ = x; i = int(qq.event_id[4:]); face = 60+10*(i % 5); reg = (-1, 0, 1)[i % 3]
    mins = (f.expiry - f.time).total_seconds()/60; pr = reg*(1-mins/720)**2
    return face*(1+.85*pr) + 3.75 + qq.buy_fee
b4 = mean(abs(oracle(x) - x[1].ask - x[1].buy_fee) for x in rows)
print(f"test labels={len(rows)} persistence={r['mae']['persistence']:.3f} ridge={r['mae']['ridge']:.3f} "
      f"mid+mean half-spread={b1:.3f} 4-snapshot mid mean+half-spread={b2:.3f} 8-snapshot={b3:.3f} oracle={b4:.3f}")
