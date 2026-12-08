"""Finite-horizon fair value and point-in-time predictive price distributions (EXP-0004).

Standard library only. Everything here is an analytical model evaluated on synthetic
data with known ground truth; nothing is evidence about a real electronic music
ticket market. See ``research/experiments/EXP-0004.md`` for the formulation.

Model (all times in hours, tau = time to the platform trading cutoff):

- Log mid price x follows a discrete-time Ornstein-Uhlenbeck step toward a
  regime-dependent terminal level, with volatility rising as the cutoff approaches:
  x' = x + kappa * (L_r - x) * dt + sigma(tau) * sqrt(dt) * Z,
  sigma(tau) = sigma_inf + sigma_near * exp(-tau / vol_scale).
- Quotes: bid = m * (1 - s(tau)), ask = m * (1 + s(tau)) with half-spread
  s(tau) = s_inf + s_near * exp(-tau / spread_scale).
- A holder of one ticket may sell to the visible bid (fill assumed) for
  bid - seller_fee, or hold. At the cutoff the ticket is worth the recovery R.
  V(k, x) = max(bid_k(x) - fee, E[V(k + 1, x')]),  V(K, x) = R.
  No discounting: the horizon is hours.

The predictive model uses only information available at forecast time: the
event's own quotes up to the forecast snapshot and complete paths of events
whose cutoff has passed.
"""
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from math import exp, log, pi, sqrt
from random import Random
from statistics import NormalDist, mean

REGIMES = ('liquidation', 'balanced', 'squeeze')
DT = 0.25                       # hours between snapshots
N_STEPS = 48                    # trading snapshots per event: tau = 12h, 11.75h, ..., 0.25h
QUANTILE_LEVELS = (0.025, 0.05, 0.1, 0.25, 0.5, 0.75, 0.9, 0.95, 0.975)
INTERVALS = {50: (0.25, 0.75), 80: (0.1, 0.9), 95: (0.025, 0.975)}
_N = NormalDist()


class FairValueError(ValueError):
    pass


# ------------------------------------------------------------------ parameters
@dataclass(frozen=True)
class ProcessParams:
    """Ground-truth (or plug-in) parameters. Per-hour units; levels are log offsets from face value."""
    kappa: float = 0.35
    levels: tuple = (('liquidation', -0.8), ('balanced', 0.0), ('squeeze', 0.4))
    sigma_inf: float = 0.05
    sigma_near: float = 0.15
    vol_scale: float = 2.0
    s_inf: float = 0.04
    s_near: float = 0.08
    spread_scale: float = 1.5

    def level(self, regime):
        return dict(self.levels)[regime]

    def sigma(self, tau):
        return self.sigma_inf + self.sigma_near * exp(-tau / self.vol_scale)

    def half_spread(self, tau):
        return self.s_inf + self.s_near * exp(-tau / self.spread_scale)


def tau_of(k, n_steps=N_STEPS, dt=DT):
    """Hours to cutoff at snapshot k (k = n_steps is the cutoff itself)."""
    return (n_steps - k) * dt


# ------------------------------------------------------------------ quadrature
def gauss_hermite(n=9):
    """Nodes and weights for E[f(Z)], Z ~ N(0, 1): probabilists' Gauss-Hermite rule (weights sum to 1).

    Newton iteration on the orthonormal Hermite recurrence (Numerical Recipes ``gauher``).
    """
    if n < 1:
        raise FairValueError('n must be positive')
    nodes, weights = [0.0] * n, [0.0] * n
    m = (n + 1) // 2
    pim4 = pi ** -0.25
    z = 0.0
    for i in range(m):
        if i == 0:
            z = sqrt(2 * n + 1) - 1.85575 * (2 * n + 1) ** (-1 / 6)
        elif i == 1:
            z -= 1.14 * n ** 0.426 / z
        elif i == 2:
            z = 1.86 * z - 0.86 * nodes[0]
        elif i == 3:
            z = 1.91 * z - 0.91 * nodes[1]
        else:
            z = 2 * z - nodes[i - 2]
        for _ in range(100):
            p1, p2 = pim4, 0.0
            for j in range(1, n + 1):
                p3, p2 = p2, p1
                p1 = z * sqrt(2 / j) * p2 - sqrt((j - 1) / j) * p3
            pp = sqrt(2 * n) * p2
            z1, z = z, z - p1 / pp
            if abs(z - z1) < 1e-14:
                break
        nodes[i], nodes[n - 1 - i] = z, -z
        weights[i] = weights[n - 1 - i] = 2 / (pp * pp)
    # physicists' rule (weight exp(-x^2)) -> standard normal expectation
    return [sqrt(2) * x for x in reversed(nodes)], [w / sqrt(pi) for w in reversed(weights)]


# ------------------------------------------------------------------ fair value
@dataclass(frozen=True)
class ValueGrid:
    """V[k][i] and continuation C[k][i] on a log-price grid; k = 0..n_steps (row n_steps is the cutoff)."""
    xs: tuple
    values: tuple
    continuation: tuple
    n_steps: int
    dt: float
    fee: float
    recovery: float
    half_spreads: tuple

    def _interp(self, row, x):
        xs = self.xs
        if x <= xs[0]:
            return row[0]
        if x >= xs[-1]:
            return row[-1]
        h = xs[1] - xs[0]
        j = min(int((x - xs[0]) / h), len(xs) - 2)
        f = (x - xs[j]) / h
        return row[j] + f * (row[j + 1] - row[j])

    def value(self, k, price):
        if k >= self.n_steps:
            return self.recovery
        return max(self.sell_value(k, price), self.continuation_value(k, price))

    def continuation_value(self, k, price):
        if k >= self.n_steps:
            return self.recovery
        return self._interp(self.continuation[k], log(price))

    def sell_value(self, k, price):
        """Immediate net proceeds from selling to the bid implied by mid ``price``."""
        return price * (1 - self.half_spreads[k]) - self.fee

    def sell_now(self, k, price, bid=None):
        """True if immediate sale is optimal: continuation below the net bid (H022)."""
        net = self.sell_value(k, price) if bid is None else bid - self.fee
        return k < self.n_steps and net >= self.continuation_value(k, price)


def solve_value(face, params, regime=None, fee=5.0, recovery=0.0, n_steps=N_STEPS, dt=DT,
                grid_size=241, x_range=(-3.0, 1.6), drift=None, gh_nodes=9):
    """Backward induction for the finite-horizon liquidation value of one ticket.

    ``regime`` selects the terminal level L_r; ``regime=None`` (with ``drift=None``) means a
    driftless log price (the plug-in model). ``drift`` optionally overrides with a constant
    per-hour log drift. Linear interpolation in log price; flat extrapolation at the edges.
    """
    if face <= 0 or grid_size < 3 or n_steps < 1:
        raise FairValueError('face, grid_size and n_steps must be positive')
    x0 = log(face)
    lo, hi = x0 + x_range[0], x0 + x_range[1]
    h = (hi - lo) / (grid_size - 1)
    xs = tuple(lo + i * h for i in range(grid_size))
    z, w = gauss_hermite(gh_nodes)
    target = x0 + params.level(regime) if regime is not None else None
    half = tuple(params.half_spread(tau_of(k, n_steps, dt)) for k in range(n_steps))
    grid = ValueGrid(xs, (), (), n_steps, dt, fee, recovery, half)
    nxt = [float(recovery)] * grid_size
    values, conts = [None] * (n_steps + 1), [None] * n_steps
    values[n_steps] = tuple(nxt)
    for k in range(n_steps - 1, -1, -1):
        sd = params.sigma(tau_of(k, n_steps, dt)) * sqrt(dt)
        cont, val = [], []
        for x in xs:
            if target is not None:
                m = x + params.kappa * (target - x) * dt
            else:
                m = x + (drift or 0.0) * dt
            c = sum(wj * grid._interp(nxt, m + sd * zj) for zj, wj in zip(z, w))
            cont.append(c)
            val.append(max(exp(x) * (1 - half[k]) - fee, c))
        conts[k], values[k] = tuple(cont), tuple(val)
        nxt = val
    return replace(grid, values=tuple(values), continuation=tuple(conts))


def deterministic_value(prices, half_spreads, fee, recovery):
    """Zero-volatility limit: best of selling at any remaining step or holding to the cutoff."""
    best, out = recovery, [0.0] * len(prices)
    for k in range(len(prices) - 1, -1, -1):
        best = max(best, prices[k] * (1 - half_spreads[k]) - fee)
        out[k] = best
    return out


# ------------------------------------------------------------------ synthetic panel
@dataclass(frozen=True)
class EventSeries:
    """Observable quotes of one synthetic event (one tier) on the fixed snapshot grid."""
    event_id: str
    face: float
    cutoff: datetime
    bids: tuple
    asks: tuple
    regime: str = ''            # ground truth; never used by point-in-time forecasts

    @property
    def mids(self):
        return tuple((b + a) / 2 for b, a in zip(self.bids, self.asks))

    def time(self, k):
        return self.cutoff - timedelta(hours=tau_of(k, len(self.bids)))


def simulate_panel(n_events=60, seed=4004, params=ProcessParams(), n_steps=N_STEPS, dt=DT):
    """Fictional events with an exactly balanced, shuffled regime assignment. Not evidence."""
    rng = Random(seed)
    regimes = [REGIMES[i % 3] for i in range(n_events)]
    rng.shuffle(regimes)
    anchor = datetime(2026, 3, 1, tzinfo=timezone.utc)
    out = []
    for i, regime in enumerate(regimes):
        face = 60.0 + 10 * rng.randrange(5)
        cutoff = anchor + timedelta(days=2 * i + 2, hours=4)
        x = log(face) + rng.gauss(0, 0.05)
        target = log(face) + params.level(regime)
        bids, asks = [], []
        for k in range(n_steps):
            tau = tau_of(k, n_steps, dt)
            m, s = exp(x), params.half_spread(tau)
            bids.append(round(max(0.01, m * (1 - s)), 2))
            asks.append(round(m * (1 + s), 2))
            x += params.kappa * (target - x) * dt + params.sigma(tau) * sqrt(dt) * rng.gauss(0, 1)
        out.append(EventSeries(f'FV-{i:03}', face, cutoff, tuple(bids), tuple(asks), regime))
    return out


def to_snapshots(panel):
    """BookSnapshot records (two-sided, before fees) for hashing and storage."""
    from .orderbook import BookSnapshot, Level
    snaps = []
    for e in panel:
        for k, (b, a) in enumerate(zip(e.bids, e.asks)):
            t = e.time(k).isoformat()
            snaps.append(BookSnapshot(e.event_id, 'GA', t, t, 'synthetic fixture (EXP-0004)', 'synthetic',
                                      'two_sided', (Level(b, 1),), (Level(a, 1),), 'before_fees').validate())
    return snaps


def panel_from_snapshots(snaps, cutoffs, faces, n_steps=N_STEPS):
    """Rebuild EventSeries from snapshots; ``cutoffs`` and ``faces`` are point-in-time known per event."""
    by = {}
    for s in snaps:
        by.setdefault(s.event_id, []).append(s)
    out = []
    for eid in sorted(by, key=lambda e: cutoffs[e]):
        rows = sorted(by[eid], key=lambda s: s.time)[-n_steps:]
        if len(rows) != n_steps or any(s.best_bid is None or s.best_ask is None for s in rows):
            raise FairValueError(f'{eid}: expected {n_steps} two-sided snapshots')
        out.append(EventSeries(eid, faces[eid], cutoffs[eid], tuple(s.best_bid for s in rows),
                               tuple(s.best_ask for s in rows)))
    return out


# ------------------------------------------------------------------ point-in-time information
@dataclass(frozen=True)
class InformationSet:
    """What is known at snapshot k of an event: its own quotes so far and completed events."""
    own_mids: tuple
    own_bids: tuple
    completed: tuple            # tuples of mids of events whose cutoff <= forecast time
    completed_spreads: tuple    # tuples of half-spread fractions of the same events
    k: int
    n_steps: int


def information_set(panel, event_id, k):
    """Point-in-time information at snapshot k of ``event_id``; later data is never read."""
    ev = next(e for e in panel if e.event_id == event_id)
    t = ev.time(k)
    done = [e for e in panel if e.event_id != event_id and e.cutoff <= t]
    return InformationSet(ev.mids[:k + 1], ev.bids[:k + 1], tuple(e.mids for e in done),
                          tuple(tuple((a - b) / (a + b) for b, a in zip(e.bids, e.asks)) for e in done),
                          k, len(ev.bids))


@dataclass(frozen=True)
class FittedModel:
    """Estimates from completed events only: return variance and half-spread by tau bucket."""
    var_by_bucket: tuple        # per-step log-return variance, bucket b covers tau in (b, b+1] hours
    mean_by_bucket: tuple
    spread_by_bucket: tuple
    changes: dict = field(default_factory=dict)    # h -> sorted h-step log changes (baseline)
    n_events: int = 0


def _bucket(tau):
    return max(0, int(tau - 1e-9))


def fit(info, horizons=(), n_buckets=12, dt=DT):
    if len(info.completed) < 2:
        raise FairValueError('need at least two completed events')
    rets = [[] for _ in range(n_buckets)]
    spreads = [[] for _ in range(n_buckets)]
    n = info.n_steps
    for mids, sp in zip(info.completed, info.completed_spreads):
        for k in range(n - 1):
            b = min(_bucket(tau_of(k, n, dt)), n_buckets - 1)
            rets[b].append(log(mids[k + 1] / mids[k]))
        for k in range(n):
            spreads[min(_bucket(tau_of(k, n, dt)), n_buckets - 1)].append(sp[k])
    means = tuple(mean(r) for r in rets)
    var = tuple(sum((v - m) ** 2 for v in r) / (len(r) - 1) for r, m in zip(rets, means))
    changes = {h: sorted(log(m[k + h] / m[k]) for m in info.completed for k in range(n - h)) for h in horizons}
    return FittedModel(var, means, tuple(mean(s) for s in spreads), changes, len(info.completed))


def _quantile(sorted_values, p):
    n = len(sorted_values)
    pos = (n - 1) * p
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    return sorted_values[lo] + (pos - lo) * (sorted_values[hi] - sorted_values[lo])


@dataclass(frozen=True)
class Forecast:
    quantiles: dict             # level -> price
    center: float               # log-price location
    scale: float | None         # log-price sd (None for the empirical baseline)
    changes: tuple = ()         # baseline: sorted empirical log changes

    def cdf(self, price):
        """Predictive CDF at ``price`` (the PIT when evaluated at the realized price)."""
        z = log(price) - self.center
        if self.scale is not None:
            return _N.cdf(z / self.scale)
        below = sum(1 for c in self.changes if c < z)
        ties = sum(1 for c in self.changes if c == z)
        return (below + 0.5 * ties) / len(self.changes)


def forecast_model(info, fitted, h, shrink=16.0, levels=QUANTILE_LEVELS, dt=DT):
    """M1: log-normal with tau-dependent variance and a shrunken own-event drift.

    Center: x_k + sum_j [w * own mean return + (1 - w) * pooled mean return in bucket(tau_j)],
    w = n / (n + shrink) with n own returns so far. Variance: sum of bucket variances plus the
    sampling variance of the own drift (w * h)^2 * var / n.
    """
    k, n = info.k, info.n_steps
    if k + h > n - 1:
        raise FairValueError('horizon beyond the last snapshot before the cutoff')
    mids = info.own_mids
    x = log(mids[-1])
    own = [log(mids[j + 1] / mids[j]) for j in range(len(mids) - 1)]
    w = len(own) / (len(own) + shrink)
    own_mean = mean(own) if own else 0.0
    center, var = x, 0.0
    for j in range(k, k + h):
        b = min(_bucket(tau_of(j, n, dt)), len(fitted.var_by_bucket) - 1)
        center += w * own_mean + (1 - w) * fitted.mean_by_bucket[b]
        var += fitted.var_by_bucket[b]
    if own:
        b_now = min(_bucket(tau_of(k, n, dt)), len(fitted.var_by_bucket) - 1)
        var += (w * h) ** 2 * fitted.var_by_bucket[b_now] / len(own)
    sd = sqrt(var)
    return Forecast({q: exp(center + _N.inv_cdf(q) * sd) for q in levels}, center, sd)


def forecast_baseline(info, fitted, h, levels=QUANTILE_LEVELS):
    """B0: persistence of the current mid with the empirical spread of h-step log changes."""
    ch = fitted.changes.get(h)
    if not ch:
        raise FairValueError(f'baseline not fitted for horizon {h}')
    x = log(info.own_mids[-1])
    return Forecast({q: exp(x + _quantile(ch, q)) for q in levels}, x, None, tuple(ch))


# ------------------------------------------------------------------ calibration metrics
def pinball(q_pred, y, level):
    d = y - q_pred
    return max(level * d, (level - 1) * d)


def mean_pinball(forecast, y, levels=QUANTILE_LEVELS):
    """Mean pinball loss over the quantile levels; twice this approximates the CRPS."""
    return mean(pinball(forecast.quantiles[q], y, q) for q in levels)


def covered(forecast, y, nominal):
    lo, hi = INTERVALS[nominal]
    return forecast.quantiles[lo] <= y <= forecast.quantiles[hi]


def pit_histogram(pits, bins=10):
    counts = [0] * bins
    for p in pits:
        counts[min(int(p * bins), bins - 1)] += 1
    n = len(pits)
    return [c / n for c in counts] if n else [0.0] * bins


def total_variation_from_uniform(hist):
    """0.5 * sum |f_b - 1/B|: 0 for a perfectly uniform PIT histogram."""
    u = 1 / len(hist)
    return 0.5 * sum(abs(f - u) for f in hist)


# ------------------------------------------------------------------ policies
def realized_sale(bids, fee, recovery, rule):
    """Net proceeds and sale step of the first snapshot where ``rule(k)`` is true; else recovery."""
    for k, b in enumerate(bids):
        if rule(k):
            return b - fee, k
    return recovery, None


def simulate_policy_value(grid, face, params, regime, n_paths=2000, seed=0, fee=None):
    """Monte Carlo mean proceeds of the grid's stopping rule on paths from the true model."""
    rng = Random(seed)
    fee = grid.fee if fee is None else fee
    n, dt = grid.n_steps, grid.dt
    target = log(face) + params.level(regime)
    out = []
    for _ in range(n_paths):
        x = log(face)
        got = grid.recovery
        for k in range(n):
            p = exp(x)
            if grid.sell_value(k, p) >= grid.continuation_value(k, p):
                got = grid.sell_value(k, p)
                break
            x += params.kappa * (target - x) * dt + params.sigma(tau_of(k, n, dt)) * sqrt(dt) * rng.gauss(0, 1)
        out.append(got)
    m = mean(out)
    sd = sqrt(sum((v - m) ** 2 for v in out) / (len(out) - 1))
    return m, sd / sqrt(len(out))


def solve_plugin(face, fitted, fee=5.0, recovery=0.0, n_steps=N_STEPS, dt=DT, grid_size=241,
                 x_range=(-3.0, 1.6), gh_nodes=9):
    """Backward induction under the fitted model: driftless log mid, bucket variance and half-spread."""
    nb = len(fitted.var_by_bucket)

    class _P:
        def sigma(self, tau):
            return sqrt(fitted.var_by_bucket[min(_bucket(tau), nb - 1)] / dt)

        def half_spread(self, tau):
            return fitted.spread_by_bucket[min(_bucket(tau), nb - 1)]

        def level(self, regime):
            return 0.0

    return solve_value(face, _P(), None, fee, recovery, n_steps, dt, grid_size, x_range, 0.0, gh_nodes)
