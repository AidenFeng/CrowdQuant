"""Consumer optimal stopping under execution uncertainty (EXP-0005). Standard library only.

A consumer wants one ticket. Acquiring it at all-in price c gives utility W - c;
failing to acquire it before the trading cutoff gives -L. The consumer observes
the all-in ask at discrete snapshots k = 0..K-1 and may submit a buy order whose
limit is the current ask. Execution is uncertain:

* the order is resolved ``latency`` snapshots later (0: at the same snapshot);
* it fills only if liquidity still exists, the ask at resolution is at or below
  the limit, and the resolution snapshot precedes the cutoff; it then fills with
  probability q at the resolution ask;
* liquidity can disappear permanently (hazard h_k per snapshot);
* a failed attempt returns the consumer to the waiting state: at the resolution
  snapshot if latency > 0, otherwise at the next snapshot.

``solve`` computes the optimal decision table by backward induction over
(snapshot, current ask) and the reservation boundary b_k (buy iff ask <= b_k when
the buy set is a lower interval). ``simulate_event`` evaluates any policy that
sees only (k, ask) with common random numbers. ``StoppingPolicy`` applies a
solved table inside ``crowdquant.replay.replay`` (objective 'consumer').

Everything here is an analytical model or a synthetic simulation under stated
assumptions (research/experiments/EXP-0005.md). It is not market evidence.
"""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from itertools import accumulate
from math import exp, sqrt
from random import Random

from .replay import Order, Policy

TOL = 1e-9
REGIMES = {'declining': -1, 'flat': 0, 'rising': 1}


@dataclass(frozen=True)
class AskModel:
    """Markov model of the all-in ask on a price grid.

    prices: increasing grid values (all-in, dollars).
    initial: tuple of (index, probability) for snapshot 0 (liquidity is present at 0).
    kernels: kernels[k][i] = tuple of (j, probability), the ask at k+1 given ask index i at k, for k = 0..K-2.
    hazard: hazard[k] = probability that liquidity disappears at snapshot k (k >= 1), given it existed at k-1.
        Disappearance is permanent. hazard[0] must be 0.
    """
    prices: tuple
    initial: tuple
    kernels: tuple
    hazard: tuple

    @property
    def n_steps(self):
        return len(self.hazard)

    def validate(self):
        if list(self.prices) != sorted(set(self.prices)):
            raise ValueError('prices must be strictly increasing')
        if len(self.kernels) != self.n_steps - 1:
            raise ValueError('need one kernel per transition (K - 1)')
        if self.hazard[0] != 0 or not all(0 <= h <= 1 for h in self.hazard):
            raise ValueError('hazard must be probabilities with hazard[0] == 0')
        for dist in [self.initial] + [row for kern in self.kernels for row in kern]:
            if abs(sum(p for _, p in dist) - 1) > 1e-9 or any(p < 0 for _, p in dist):
                raise ValueError('every distribution must sum to one')
        if any(len(kern) != len(self.prices) for kern in self.kernels):
            raise ValueError('every kernel needs one row per price')
        return self


def shock_nodes(n=13, width=3.0):
    """Discretized standard normal: n equally spaced nodes on [-width, width], weights proportional to the density."""
    zs = [-width + 2 * width * j / (n - 1) for j in range(n)]
    ws = [exp(-z * z / 2) for z in zs]
    tot = sum(ws)
    return tuple((z, w / tot) for z, w in zip(zs, ws))


def _merge(pairs):
    out = {}
    for j, p in pairs:
        out[j] = out.get(j, 0.0) + p
    return tuple(sorted(out.items()))


def ar1_model(mean_path, rho, sigma, hazard=None, lo=5, hi=300, nodes=None):
    """AR(1) all-in ask around a deterministic mean path, on a $1 grid [lo, hi].

    x_{k+1} = clamp(round(m_{k+1} + rho (x_k - m_k) + sigma z)), z from ``shock_nodes``.
    x_0 = clamp(round(m_0 + sigma / sqrt(1 - rho^2) z)) (stationary deviation; sigma for rho = 0).
    For 0 <= rho <= 1 the update is nondecreasing and 1-Lipschitz in x_k for every z, the
    property used by the threshold-structure argument in EXP-0005.
    """
    if not 0 <= rho <= 1 or sigma < 0:
        raise ValueError('require 0 <= rho <= 1 and sigma >= 0')
    nodes = nodes or shock_nodes()
    prices = tuple(float(x) for x in range(lo, hi + 1))
    n = len(prices)
    clamp = lambda v: min(n - 1, max(0, int(round(v)) - lo))
    s0 = sigma / sqrt(1 - rho * rho) if rho < 1 else sigma
    initial = _merge((clamp(mean_path[0] + s0 * z), w) for z, w in nodes)
    kernels = []
    for k in range(len(mean_path) - 1):
        m0, m1 = mean_path[k], mean_path[k + 1]
        kernels.append(tuple(_merge((clamp(m1 + rho * (prices[i] - m0) + sigma * z), w) for z, w in nodes)
                             for i in range(n)))
    hz = tuple(hazard) if hazard is not None else (0.0,) * len(mean_path)
    return AskModel(prices, initial, tuple(kernels), hz).validate()


def regime_mean_path(face, regime, n_steps=48, half_spread=3.75, fee=5.0, floor=12.0):
    """Mean all-in ask that mirrors ``crowdquant.synthetic.generate``: mid = max(floor, face (1 + 0.85 r p^2)),
    p = k / n_steps, plus the mean half spread and a fixed buyer fee. Fictional."""
    r = REGIMES[regime] if isinstance(regime, str) else regime
    return tuple(max(floor, face * (1 + 0.85 * r * (k / n_steps) ** 2)) + half_spread + fee for k in range(n_steps))


def terminal_hazard(n_steps=48, last_steps=12, per_step=0.04):
    """Liquidity disappears with probability ``per_step`` at each of the last ``last_steps`` snapshots."""
    return tuple(per_step if k >= n_steps - last_steps and k > 0 else 0.0 for k in range(n_steps))


@dataclass(frozen=True)
class Solution:
    """Optimal decision table. value[k][i]: optimal expected utility in the waiting state at snapshot k with
    liquidity present and ask prices[i]; cont[k][i]: value of not submitting; buy[k][i]: submit (ties buy)."""
    prices: tuple
    q: float
    W: float
    L: float
    latency: int
    decision_last: int
    value: tuple
    cont: tuple
    buy: tuple
    initial_value: float

    @property
    def n_steps(self):
        return len(self.value)

    def boundary(self, k):
        """Largest grid price in the buy set at k (None if empty or k past the decision deadline)."""
        if k > self.decision_last:
            return None
        row = self.buy[k]
        idx = [i for i, b in enumerate(row) if b]
        return self.prices[idx[-1]] if idx else None

    def is_lower_interval(self, k):
        """True if the buy set at k is {x <= b_k} on the grid (threshold structure)."""
        row = self.buy[k]
        seen_wait = False
        for b in row:
            if b and seen_wait:
                return False
            seen_wait = seen_wait or not b
        return True

    def index(self, price):
        """Nearest grid index; None above the grid (never buy there)."""
        if price > self.prices[-1] + 0.5:
            return None
        i = bisect_left(self.prices, price)
        if i == 0:
            return 0
        if i >= len(self.prices):
            return len(self.prices) - 1
        return i if self.prices[i] - price <= price - self.prices[i - 1] else i - 1

    def should_buy(self, k, price):
        if k < 0 or k > self.decision_last:
            return False
        i = self.index(price)
        return i is not None and self.buy[k][i]


def _propagate(model, k, dist):
    """One snapshot forward from k: (alive distribution at k+1, probability of dying at k+1)."""
    h = model.hazard[k + 1]
    out, dead = {}, 0.0
    kern = model.kernels[k]
    for i, p in dist.items():
        dead += p * h
        for j, pj in kern[i]:
            out[j] = out.get(j, 0.0) + p * (1 - h) * pj
    return out, dead


def solve(model, W, L, q, latency=0, buffer_steps=1):
    """Backward induction. Decisions are allowed at k <= K - 1 - buffer_steps; resolutions up to K - 1."""
    if not 0 <= q <= 1 or latency < 0 or buffer_steps < 0 or L < 0:
        raise ValueError('require 0 <= q <= 1, latency >= 0, buffer_steps >= 0, L >= 0')
    K, n, P = model.n_steps, len(model.prices), model.prices
    D = K - 1 - buffer_steps
    value = [None] * K
    cont = [None] * K
    buy = [None] * K
    for k in range(K - 1, -1, -1):
        if k + 1 <= K - 1:
            h = model.hazard[k + 1]
            nxt = value[k + 1]
            c = tuple((1 - h) * sum(p * nxt[j] for j, p in model.kernels[k][i]) - h * L for i in range(n))
        else:
            c = (-L,) * n
        cont[k] = c
        if k > D:
            value[k] = (-L,) * n
            buy[k] = (False,) * n
            continue
        v_row, b_row = [], []
        for i in range(n):
            if latency == 0:
                b = q * (W - P[i]) + (1 - q) * c[i]
            elif k + latency > K - 1:
                b = -L
            else:
                dist, dead = {i: 1.0}, 0.0
                for s in range(k, k + latency):
                    dist, d = _propagate(model, s, dist)
                    dead += d
                vj = value[k + latency]
                b = -dead * L
                for j, p in dist.items():
                    b += p * ((q * (W - P[j]) + (1 - q) * vj[j]) if P[j] <= P[i] + TOL else vj[j])
            choose = b >= c[i] - TOL
            b_row.append(choose)
            v_row.append(max(b, c[i]))
        value[k], buy[k] = tuple(v_row), tuple(b_row)
    v0 = sum(p * value[0][i] for i, p in model.initial)
    return Solution(P, q, W, L, latency, D, tuple(value), tuple(cont), tuple(buy), v0)


# ------------------------------------------------------------------ simulation
@dataclass(frozen=True)
class EventPath:
    """One simulated event: ask index per snapshot, first snapshot without liquidity (None: never)."""
    asks: tuple
    death: int | None
    fill_seed: str

    def alive(self, k):
        return self.death is None or k < self.death


def _draw(dist_cum, idx, u):
    return idx[min(bisect_right(dist_cum, u), len(idx) - 1)]


def simulate_path(model, path_seed, fill_seed):
    """Draw one ask path and liquidity-death snapshot from ``model`` with ``Random(path_seed)``.

    Fill uniforms are not drawn here: ``simulate_event`` draws them from ``Random(fill_seed)``
    in attempt order, so attempt n of every policy on this event uses the same uniform.
    """
    rng = Random(path_seed)
    idx, cum = zip(*model.initial)
    cum = list(accumulate(cum))
    asks = [_draw(cum, idx, rng.random())]
    death = None
    cache = {}
    for k in range(model.n_steps - 1):
        u_live, u_ask = rng.random(), rng.random()
        if death is None and u_live < model.hazard[k + 1]:
            death = k + 1
        key = (k, asks[-1])
        if key not in cache:
            row = model.kernels[k][asks[-1]]
            cache[key] = ([j for j, _ in row], list(accumulate(p for _, p in row)))
        js, cs = cache[key]
        asks.append(_draw(cs, js, u_ask))
    return EventPath(tuple(asks), death, fill_seed)


def simulate_event(path, prices, act, q, W, L, latency=0, buffer_steps=1):
    """Run one event. ``act(k, price) -> bool`` sees only the current snapshot index and all-in ask.

    Returns a dict: acquired, cost, step (fill snapshot), attempts, first_attempt_step and utility. Fill uniforms come from
    ``Random(path.fill_seed)`` in attempt order (common random numbers across policies and q).
    """
    K = len(path.asks)
    D = K - 1 - buffer_steps
    fills = Random(path.fill_seed)
    k, attempts, first = 0, 0, None
    while k <= D:
        if not path.alive(k):
            break
        x = prices[path.asks[k]]
        if not act(k, x):
            k += 1
            continue
        u = fills.random()
        attempts += 1
        first = k if first is None else first
        j = k + latency
        if j > K - 1:
            break
        if path.alive(j) and prices[path.asks[j]] <= x + TOL and u < q:
            c = prices[path.asks[j]]
            return {'acquired': True, 'cost': c, 'step': j, 'attempts': attempts, 'first_attempt_step': first,
                    'utility': W - c}
        k = j if latency > 0 else k + 1
    return {'acquired': False, 'cost': None, 'step': None, 'attempts': attempts, 'first_attempt_step': first,
            'utility': -L}


def table_act(solution):
    return lambda k, x: solution.should_buy(k, x)


def window_act(window_hours, cap, n_steps=48, step_minutes=15, buffer_minutes=15):
    """The ConsumerWaitPolicy rule on the simulator clock: submit if the buffered time to cutoff is at most
    ``window_hours`` and the all-in ask is at most ``cap``."""
    def act(k, x):
        hours = ((n_steps - k) * step_minutes - buffer_minutes) / 60
        return hours <= window_hours + TOL and x <= cap + TOL
    return act


# ---------------------------------------------------------------- replay policy
class StoppingPolicy(Policy):
    """Apply solved decision tables in ``crowdquant.replay.replay`` (objective 'consumer').

    ``solutions`` maps event_id to a Solution, or is one Solution for every event. The snapshot
    index is recovered from the point-in-time buffered time to cutoff:
    minutes to cutoff = hours_to_cutoff * 60 + buffer_minutes, k = K - minutes / step_minutes.
    The policy uses only the current snapshot, the current fee and that time; never future quotes.
    """
    objective = 'consumer'

    def __init__(self, solutions, step_minutes=15, buffer_minutes=15):
        self.solutions, self.step, self.buffer = solutions, step_minutes, buffer_minutes

    def decide(self, v):
        s = v.snapshot
        if v.holding or s.best_ask is None or v.hours_to_cutoff is None:
            return None
        sol = self.solutions.get(s.event_id) if isinstance(self.solutions, dict) else self.solutions
        if sol is None:
            return None
        fee = v.fee('buyer', s.best_ask)
        if fee is None:
            return None
        minutes = v.hours_to_cutoff * 60 + self.buffer
        k = sol.n_steps - int(round(minutes / self.step))
        k = max(0, k)
        if sol.should_buy(k, s.best_ask + fee):
            return Order('buy', s.best_ask, 'reservation boundary')
        return None
