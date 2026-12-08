"""Terminal price regimes and inventory exit risk (EXP-0006). Standard library only.

Analytical and synthetic research code. Nothing here estimates a property of a
real electronic music ticket market; the synthetic regimes are engineered.

Pieces (formulation in research/experiments/EXP-0006.md):

* ``event_paths`` turns quotes into per-event paths indexed by point-in-time
  hours to cutoff. A quote whose cutoff was not yet known when it was observed is
  dropped, because hours to cutoff were not computable at that time.
* ``features(path, h)`` uses only observations at or before the forecast time
  (hours to cutoff >= h): price change, trailing trend, relative spread, depth
  imbalance and log depth. Time to cutoff enters by stratification: one
  classifier per horizon.
* ``MultinomialLogit`` is an L2-penalized multinomial logistic regression fitted
  by deterministic full-batch gradient descent on standardized features.
* ``cvar`` is the exact upper-tail conditional value at risk of a weighted
  discrete loss distribution.
* The exit model: a holder of one ticket at horizon h starts offering at the best
  bid at a chosen hours-to-cutoff ``start <= h`` and is filled at each later
  snapshot with probability ``sale_probability(bid depth)`` (an assumption, not a
  platform rule). Unsold inventory at the cutoff recovers nothing. The loss is
  measured against the net liquidation mark at h: ``L = mark_h - proceeds``.
* ``ConditionalLossModel`` holds regime-conditional relative loss samples from
  training events; ``choose_action`` mixes them with a regime posterior and
  minimizes mean loss + lambda x CVaR95.
"""
from dataclasses import dataclass
from math import exp, log, sqrt
from random import Random
from .market import timestamp

REGIMES = (-1, 0, 1)
REGIME_NAMES = {-1: 'declining', 0: 'flat', 1: 'rising'}
FEATURE_NAMES = ('log_change_since_first', 'trend_2h', 'rel_spread_2h', 'depth_imbalance_2h', 'log_depth_2h')
ACTIONS = (('exit_now', None), ('hold_to_2h', 2.0), ('hold_to_1h', 1.0))
_EPS = 1e-9


class RegimeError(ValueError):
    pass


# ------------------------------------------------------------------ data
@dataclass(frozen=True)
class EventPath:
    event_id: str
    face: float
    hours: tuple          # hours to cutoff, strictly decreasing
    bid: tuple
    ask: tuple
    bid_qty: tuple
    ask_qty: tuple

    @property
    def mid(self):
        return tuple((b + a) / 2 for b, a in zip(self.bid, self.ask))

    def upto(self, h):
        """Number of observations available at the forecast time (hours to cutoff >= h)."""
        return sum(1 for x in self.hours if x >= h - _EPS)


def event_paths(quotes):
    """Group quotes into one path per event (single tier), keeping only point-in-time cutoff knowledge."""
    by_event = {}
    for q in quotes:
        if timestamp(q.cutoff_known_at) > q.time:
            continue
        by_event.setdefault(q.event_id, []).append(q)
    out = {}
    for eid, qs in by_event.items():
        if len({q.tier for q in qs}) != 1:
            raise RegimeError(f'{eid}: one tier per event is supported')
        qs = sorted(qs, key=lambda q: q.time)
        hours = tuple(q.hours for q in qs)
        if any(b >= a for a, b in zip(hours, hours[1:])):
            raise RegimeError(f'{eid}: duplicate or unordered timestamps')
        out[eid] = EventPath(eid, qs[0].face_value, hours, tuple(q.bid for q in qs), tuple(q.ask for q in qs),
                             tuple(q.bid_qty for q in qs), tuple(q.ask_qty for q in qs))
    return out


def _slope(xs, ys):
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx if sxx > 0 else 0.0


def features(path, h, window=2.0):
    """Feature vector at hours-to-cutoff ``h`` from observations with hours >= h only."""
    n = path.upto(h)
    if n < 2:
        raise RegimeError(f'{path.event_id}: fewer than two observations before horizon {h}')
    hours, mid = path.hours[:n], path.mid[:n]
    recent = [k for k in range(n) if hours[k] <= h + window + _EPS]
    t = [-hours[k] for k in recent]                    # elapsed time, hours
    lm = [log(mid[k]) for k in recent]
    spread = sum((path.ask[k] - path.bid[k]) / mid[k] for k in recent) / len(recent)
    imb = sum((path.bid_qty[k] - path.ask_qty[k]) / (path.bid_qty[k] + path.ask_qty[k]) for k in recent) / len(recent)
    depth = sum(log(path.bid_qty[k] + path.ask_qty[k]) for k in recent) / len(recent)
    return [log(mid[n - 1] / mid[0]), _slope(t, lm), spread, imb, depth]


# ------------------------------------------------------------ classifier
def _softmax(z):
    m = max(z)
    e = [exp(v - m) for v in z]
    s = sum(e)
    return tuple(v / s for v in e)


class MultinomialLogit:
    """L2-penalized multinomial logistic regression (intercepts unpenalized), deterministic."""

    def __init__(self, l2=1.0, iterations=3000, learning_rate=0.5, tolerance=1e-7, classes=REGIMES):
        self.l2, self.iterations, self.lr, self.tol = l2, iterations, learning_rate, tolerance
        self.classes = tuple(classes)
        self.mu = self.sd = self.W = None

    def fit(self, X, y):
        if not X or len(X) != len(y):
            raise RegimeError('X and y must be non-empty and aligned')
        n, d, K = len(X), len(X[0]), len(self.classes)
        self.mu = [sum(r[j] for r in X) / n for j in range(d)]
        self.sd = [sqrt(sum((r[j] - self.mu[j]) ** 2 for r in X) / n) or 1.0 for j in range(d)]
        Z = [self._std(r) for r in X]
        idx = {c: k for k, c in enumerate(self.classes)}
        Y = [idx[v] for v in y]
        W = [[0.0] * (d + 1) for _ in range(K)]        # last column: intercept
        for _ in range(self.iterations):
            G = [[0.0] * (d + 1) for _ in range(K)]
            for z, yk in zip(Z, Y):
                p = _softmax([sum(w[j] * z[j] for j in range(d)) + w[d] for w in W])
                for k in range(K):
                    g = p[k] - (1.0 if k == yk else 0.0)
                    row = G[k]
                    for j in range(d):
                        row[j] += g * z[j]
                    row[d] += g
            step = 0.0
            for k in range(K):
                for j in range(d + 1):
                    g = (G[k][j] + (self.l2 * W[k][j] if j < d else 0.0)) / n
                    W[k][j] -= self.lr * g
                    step = max(step, abs(g))
            if step < self.tol:
                break
        self.W = W
        return self

    def _std(self, x):
        return [(v - m) / s for v, m, s in zip(x, self.mu, self.sd)]

    def predict_proba(self, x):
        if self.W is None:
            raise RegimeError('fit first')
        z, d = self._std(x), len(x)
        return _softmax([sum(w[j] * z[j] for j in range(d)) + w[d] for w in self.W])


def base_rates(y, classes=REGIMES):
    """Training class frequencies with add-one smoothing (no zero probabilities)."""
    return tuple((sum(1 for v in y if v == c) + 1) / (len(y) + len(classes)) for c in classes)


def log_loss(p, y, classes=REGIMES):
    return -log(max(p[classes.index(y)], 1e-15))


def brier(p, y, classes=REGIMES):
    return sum((pk - (1.0 if c == y else 0.0)) ** 2 for pk, c in zip(p, classes))


def expected_calibration_error(probs, ys, bins=10, classes=REGIMES):
    """Top-label ECE: bin the highest posterior, compare mean confidence with accuracy."""
    acc = [[0, 0.0, 0.0] for _ in range(bins)]
    for p, y in zip(probs, ys):
        k = max(range(len(p)), key=lambda i: p[i])
        b = min(bins - 1, int(p[k] * bins))
        acc[b][0] += 1
        acc[b][1] += p[k]
        acc[b][2] += 1.0 if classes[k] == y else 0.0
    n = len(probs)
    return sum(abs(c - a) for m, c, a in acc if m) / n if n else 0.0


def reliability(probs, ys, bins=10, classes=REGIMES):
    rows = []
    for b in range(bins):
        sel = [(max(p), classes[max(range(len(p)), key=lambda i: p[i])] == y) for p, y in zip(probs, ys)
               if min(bins - 1, int(max(p) * bins)) == b]
        if sel:
            rows.append({'bin': b, 'n': len(sel), 'confidence': sum(c for c, _ in sel) / len(sel),
                         'accuracy': sum(1 for _, ok in sel if ok) / len(sel)})
    return rows


# ------------------------------------------------------------------ risk
def cvar(values, alpha=0.95, weights=None):
    """Exact upper-tail CVaR of a discrete loss distribution: mean of the worst (1 - alpha) probability mass."""
    if not values:
        raise RegimeError('empty distribution')
    if not 0 < alpha < 1:
        raise RegimeError('alpha must be in (0, 1)')
    w = [1.0] * len(values) if weights is None else list(weights)
    if len(w) != len(values) or any(v < 0 for v in w) or sum(w) <= 0:
        raise RegimeError('weights must be non-negative, aligned and not all zero')
    total = sum(w)
    tail, need, acc = 0.0, (1 - alpha), 0.0
    for v, wi in sorted(zip(values, w), key=lambda t: -t[0]):
        take = min(wi / total, need - acc)
        if take <= 0:
            break
        tail += take * v
        acc += take
    return tail / need


def cvar_brute_force(values, alpha=0.95, weights=None):
    """Rockafellar-Uryasev minimum over every atom; exact for discrete distributions (tests only)."""
    w = [1.0] * len(values) if weights is None else list(weights)
    total = sum(w)
    return min(c + sum(wi * max(v - c, 0.0) for v, wi in zip(values, w)) / total / (1 - alpha) for c in values)


def weighted_mean(values, weights):
    return sum(v * w for v, w in zip(values, weights)) / sum(weights)


def sale_probability(bid_qty, base=0.25, reference_depth=15.0):
    """Per-snapshot fill probability of an offer at the best bid: 1 - (1 - base)^(depth / reference)."""
    return 1.0 - (1.0 - base) ** (max(bid_qty, 0) / reference_depth)


def start_hours(action, h):
    starts = dict(ACTIONS)
    if action not in starts:
        raise RegimeError(f'unknown action {action!r}')
    return h if starts[action] is None else min(h, starts[action])


def mark(path, h, seller_fee=5.0):
    """Net liquidation value at the forecast time: best bid at h less the seller fee (floored at 0)."""
    n = path.upto(h)
    return max(path.bid[n - 1] - seller_fee, 0.0)


def simulate_exit(path, h, action, uniforms, seller_fee=5.0, base=0.25):
    """One exit outcome. ``uniforms[k]`` is the fill draw for snapshot k of the path.

    Returns (loss, expired, hours_held): loss = mark at h minus net proceeds (0 if expired).
    """
    n0 = path.upto(h) - 1
    start = start_hours(action, h)
    m = mark(path, h, seller_fee)
    for k in range(n0, len(path.hours)):
        if path.hours[k] > start + _EPS:
            continue
        net = path.bid[k] - seller_fee
        if net > 0 and uniforms[k] < sale_probability(path.bid_qty[k], base):
            return m - net, False, path.hours[n0] - path.hours[k]
    return m, True, path.hours[n0]


def fill_uniforms(seed, event_id, sim, n):
    r = Random(f'{seed}:{event_id}:{sim}')
    return [r.random() for _ in range(n)]


class ConditionalLossModel:
    """Regime-conditional relative exit losses (loss / mark) at one horizon, from training events."""

    def __init__(self, samples, expiries):
        self.samples, self.expiries = samples, expiries     # [action][regime] -> list

    @classmethod
    def fit(cls, paths, labels, h, sims=20, seed=0, seller_fee=5.0, base=0.25):
        samples = {a: {r: [] for r in REGIMES} for a, _ in ACTIONS}
        expiries = {a: {r: [] for r in REGIMES} for a, _ in ACTIONS}
        for eid in sorted(paths):
            p, r = paths[eid], labels[eid]
            m = mark(p, h, seller_fee)
            if m <= 0:
                continue
            for s in range(sims):
                u = fill_uniforms(seed, eid, s, len(p.hours))
                for a, _ in ACTIONS:
                    loss, expired, _ = simulate_exit(p, h, a, u, seller_fee, base)
                    samples[a][r].append(loss / m)
                    expiries[a][r].append(1.0 if expired else 0.0)
        return cls(samples, expiries)

    def mixture(self, action, probs):
        vals, wts = [], []
        for r, pr in zip(REGIMES, probs):
            xs = self.samples[action][r]
            if xs and pr > 0:
                vals += xs
                wts += [pr / len(xs)] * len(xs)
        if not vals:
            raise RegimeError('no training samples for the posterior support')
        return vals, wts

    def objective(self, action, probs, lam, alpha=0.95):
        vals, wts = self.mixture(action, probs)
        return weighted_mean(vals, wts) + lam * cvar(vals, alpha, wts)

    def decompose(self, action, probs, alpha=0.95):
        """Inventory risk under regime mixing (relative to the mark at h)."""
        by = {}
        for r, pr in zip(REGIMES, probs):
            xs, ex = self.samples[action][r], self.expiries[action][r]
            by[REGIME_NAMES[r]] = {'weight': pr, 'p_expire': sum(ex) / len(ex), 'mean_loss': sum(xs) / len(xs),
                                   'cvar': cvar(xs, alpha)}
        vals, wts = self.mixture(action, probs)
        mix_cvar = cvar(vals, alpha, wts)
        avg_cvar = sum(v['weight'] * v['cvar'] for v in by.values())
        return {'by_regime': by, 'p_expire': sum(v['weight'] * v['p_expire'] for v in by.values()),
                'mean_loss': weighted_mean(vals, wts), 'cvar_mixture': mix_cvar,
                'cvar_weighted_average': avg_cvar, 'regime_uncertainty_premium': mix_cvar - avg_cvar}


def feasible_actions(h):
    """Actions with distinct start times at horizon h (holding past h only)."""
    seen, out = set(), []
    for a, _ in ACTIONS:
        s = start_hours(a, h)
        if s not in seen:
            seen.add(s)
            out.append(a)
    return out


def choose_action(model, probs, h, lam, alpha=0.95):
    """Minimize posterior mean loss + lam * CVaR; ties go to the earlier exit (listed first)."""
    best, best_j = None, None
    for a in feasible_actions(h):
        j = model.objective(a, probs, lam, alpha)
        if best_j is None or j < best_j - 1e-12:
            best, best_j = a, j
    return best


def one_hot(regime):
    return tuple(1.0 if r == regime else 0.0 for r in REGIMES)


def percentile(sorted_values, q):
    """Linear-interpolation percentile of a sorted list, q in [0, 1]."""
    if not sorted_values:
        raise RegimeError('empty')
    pos = q * (len(sorted_values) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)

