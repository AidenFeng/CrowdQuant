"""Event-time replay with transaction costs, execution uncertainty, expiry and payout lock-up.

Snapshots from all events are replayed in one global available_at order.
Policies see only the current snapshot, point-in-time cutoff knowledge and
their own state. Every result is conditional on a labeled ExecutionScenario
and cost provider; outputs are simulations, never fills or evidence.

Execution model (documented assumption, not a platform rule):
  * An order is evaluated at the first snapshot of the same tier whose time is
    at least `latency_minutes` after the decision (same snapshot if 0).
  * It can fill only if the needed side is visible within the limit price and
    the market has not reached its settlement cutoff.
  * It then fills with probability `take_fill_probability`, seeded and
    reproducible, at the price of that later snapshot (slippage included).
Settlement uses ex-post cutoff evidence (allowed for settlement, never for
decisions). Unsold inventory at the cutoff recovers `recovery_rate` of cost.
Seller proceeds are locked until doors (or cutoff) plus payout_delay_hours.
"""
from dataclasses import dataclass, field, asdict
from datetime import timedelta
from random import Random
from statistics import NormalDist, mean, pstdev
from .costs import CostScenario
from .evidence import parse_ts


@dataclass(frozen=True)
class ExecutionScenario:
    label: str
    take_fill_probability: float
    latency_minutes: float
    recovery_rate: float = 0.0

    def __post_init__(self):
        if not 0 <= self.take_fill_probability <= 1 or not 0 <= self.recovery_rate <= 1 or self.latency_minutes < 0:
            raise ValueError('Invalid execution scenario')


# Bracketing assumptions; none is estimated from data (no verified fills exist).
SCENARIOS = {
    'optimistic': ExecutionScenario('optimistic', 0.9, 0.0),
    'central': ExecutionScenario('central', 0.7, 15.0),
    'pessimistic': ExecutionScenario('pessimistic', 0.4, 30.0),
}


MARKET_STATUSES = ('simulated_fill', 'not_filled', 'no_quote_within_limit', 'missed_cutoff')
PRE_TRADE_STATUSES = ('insufficient_cash', 'inventory_limit', 'fee_unknown', 'nothing_to_sell')


@dataclass(frozen=True)
class Order:
    side: str          # 'buy' takes the best ask; 'sell' hits the best bid
    limit: float       # before-fee price limit
    reason: str = ''


@dataclass
class View:
    """What a policy may see at decision time."""
    snapshot: object
    hours_to_cutoff: float | None      # point-in-time effective cutoff (buffered), None if unknown
    holding: int
    cost_basis: list
    cash: float
    fee: object                        # fee(side, price) -> float | None


class Policy:
    objective = 'inventory'            # or 'consumer'

    def decide(self, view):            # pragma: no cover - interface
        raise NotImplementedError


class ConsumerWaitPolicy(Policy):
    """Buy one ticket for personal use once within `buy_within_hours` of the cutoff, if all-in <= WTP."""
    objective = 'consumer'

    def __init__(self, willingness_to_pay, buy_within_hours=12.0):
        self.wtp, self.window = willingness_to_pay, buy_within_hours

    def decide(self, v):
        s = v.snapshot
        if v.holding or s.best_ask is None or v.hours_to_cutoff is None or v.hours_to_cutoff > self.window:
            return None
        fee = v.fee('buyer', s.best_ask)
        if fee is not None and s.best_ask + fee <= self.wtp:
            return Order('buy', s.best_ask, 'consumer purchase within WTP')
        return None


class InventoryRoundTripPolicy(Policy):
    """Research policy family 'directional inventory' (Research Note 001). Paper only.

    Buy one ticket when the ask is at or below `max_entry_to_face` x face value
    inside the entry window; offer to sell at a target margin; inside the
    liquidation window accept any bid with positive net proceeds.
    """

    def __init__(self, face_values, entry_hours=10.0, max_entry_to_face=1.0, target_margin=0.15,
                 liquidation_hours=2.0):
        self.face, self.entry_hours, self.max_entry = face_values, entry_hours, max_entry_to_face
        self.margin, self.liq_hours = target_margin, liquidation_hours
        self.entered = set()

    def decide(self, v):
        s, h = v.snapshot, v.hours_to_cutoff
        if h is None:
            return None
        if v.holding:
            self.entered.add(s.key)    # one round trip per tier: never re-enter after a sale
            if s.best_bid is None:
                return None
            fee = v.fee('seller', s.best_bid)
            if fee is None:
                return None
            net, basis = s.best_bid - fee, v.cost_basis[0]
            if net >= basis * (1 + self.margin) or (h <= self.liq_hours and net > 0):
                return Order('sell', s.best_bid, 'target' if net >= basis * (1 + self.margin) else 'liquidate')
            return None
        face = self.face.get(s.key)
        if (s.key not in self.entered and s.best_ask is not None and face and h <= self.entry_hours
                and h > self.liq_hours and s.best_ask <= self.max_entry * face):
            return Order('buy', s.best_ask, 'entry below face threshold')
        return None


@dataclass
class _Pending:
    order: Order
    key: tuple
    decided_at: object
    due_at: object


@dataclass
class ReplayResult:
    scenario: dict
    cost_label: str
    evidence_class: str
    objective: str
    orders: list = field(default_factory=list)
    lots: list = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    disclaimer: str = ('Simulation under stated assumptions. Not fills, not evidence, not a trading '
                       'recommendation. No live orders exist or can be generated.')

    def to_json(self):
        return asdict(self)


def replay(snapshots, policy, cutoffs, cost, scenario, registry=None, budget=150.0, max_inventory_per_tier=1,
           decision_buffer_minutes=15, seed=7, consumer_missed_event_loss=0.0, wtp=None):
    classes = {s.evidence_class for s in snapshots}
    if len(classes) != 1:
        raise ValueError('Replay requires exactly one evidence class')
    snaps = sorted(snapshots, key=lambda s: (s.time, s.key))
    by_key = {}
    for s in snaps:
        by_key.setdefault(s.key, []).append(s)
    rng = Random(seed)
    payout_delay = getattr(cost, 'payout_delay_hours', 48.0)

    def settle_time(event_id):
        eff = cutoffs.ex_post_cutoff(event_id)
        return None if eff is None else eff.earliest

    def payout_time(event_id):
        ev = registry.events.get(event_id) if registry else None
        anchor = parse_ts(ev.doors_at) if ev else settle_time(event_id)
        return anchor + timedelta(hours=payout_delay)

    def fee_fn(key, t):
        return lambda side, price: cost.fee(side, price, key[0], key[1], t.isoformat())

    cash, locked = budget, []          # locked: (release_time, amount)
    holdings, pending, lots, orders = {}, [], [], []
    expired_keys = set()
    peak_at_risk = peak_locked = 0.0

    def release(t):
        nonlocal cash
        for item in [x for x in locked if x[0] <= t]:
            cash += item[1]
            locked.remove(item)

    def expire(t):
        for key, held in holdings.items():
            st = settle_time(key[0])
            if key in expired_keys or st is None or st > t:
                continue
            expired_keys.add(key)
            for lot in held:
                lot['closed_at'] = st.isoformat()
                if policy.objective == 'consumer':
                    lot['outcome'] = 'attended'
                    lot['pnl'] = None
                else:
                    lot['outcome'] = 'expired'
                    lot['pnl'] = scenario.recovery_rate * lot['cost'] - lot['cost']
            held.clear()
            pending[:] = [p for p in pending if p.key != key]

    def execute(p, s):
        nonlocal cash
        st = settle_time(p.key[0])
        rec = {'event_id': p.key[0], 'tier_id': p.key[1], 'side': p.order.side, 'limit': p.order.limit,
               'reason': p.order.reason, 'decided_at': p.decided_at.isoformat(), 'evaluated_at': s.available_at}
        if st is not None and s.time >= st:
            rec['status'] = 'missed_cutoff'
        elif p.order.side == 'buy':
            price = s.best_ask
            fee = None if price is None else cost.fee('buyer', price, p.key[0], p.key[1], s.available_at)
            if price is None or price > p.order.limit:
                rec['status'] = 'no_quote_within_limit'
            elif fee is None:
                rec['status'] = 'fee_unknown'
            elif price + fee > cash:
                rec['status'] = 'insufficient_cash'
            elif len(holdings.get(p.key, [])) >= max_inventory_per_tier:
                rec['status'] = 'inventory_limit'
            elif rng.random() >= scenario.take_fill_probability:
                rec['status'] = 'not_filled'
            else:
                cash -= price + fee
                lot = {'event_id': p.key[0], 'tier_id': p.key[1], 'opened_at': s.available_at, 'price': price,
                       'fee': fee, 'cost': price + fee, 'outcome': 'open', 'pnl': None}
                holdings.setdefault(p.key, []).append(lot)
                lots.append(lot)
                rec.update(status='simulated_fill', price=price, fee=fee)
        else:
            held = holdings.get(p.key, [])
            price = s.best_bid
            fee = None if price is None else cost.fee('seller', price, p.key[0], p.key[1], s.available_at)
            if not held:
                rec['status'] = 'nothing_to_sell'
            elif price is None or price < p.order.limit:
                rec['status'] = 'no_quote_within_limit'
            elif fee is None:
                rec['status'] = 'fee_unknown'
            elif rng.random() >= scenario.take_fill_probability:
                rec['status'] = 'not_filled'
            else:
                lot = held.pop(0)
                proceeds = price - fee
                locked.append((payout_time(p.key[0]), proceeds))
                lot.update(outcome='sold', closed_at=s.available_at, sale_price=price, sale_fee=fee,
                           pnl=proceeds - lot['cost'])
                rec.update(status='simulated_fill', price=price, fee=fee)
        orders.append(rec)

    for s in snaps:
        t = s.time
        release(t)
        expire(t)
        for p in [p for p in pending if p.key == s.key and s.time >= p.due_at]:
            pending.remove(p)
            execute(p, s)
        if s.key in expired_keys:
            continue
        eff = cutoffs.effective_cutoff(s.event_id, t, buffer_minutes=decision_buffer_minutes, tier_id=s.tier_id)
        hours = None if eff is None else (eff.effective - t).total_seconds() / 3600
        if hours is not None and hours <= 0:
            continue       # past the buffered decision deadline: no new orders
        held = holdings.get(s.key, [])
        if any(p.key == s.key for p in pending):
            continue       # one working order per tier
        order = policy.decide(View(s, hours, len(held), [lot['cost'] for lot in held], cash, fee_fn(s.key, t)))
        if order is None:
            continue
        p = _Pending(order, s.key, t, t + timedelta(minutes=scenario.latency_minutes))
        if scenario.latency_minutes == 0:
            execute(p, s)
        else:
            pending.append(p)
        at_risk = sum(lot['cost'] for h in holdings.values() for lot in h)
        peak_at_risk = max(peak_at_risk, at_risk)
        peak_locked = max(peak_locked, sum(a for _, a in locked))

    if snaps:
        end = max(filter(None, (settle_time(k[0]) for k in by_key)), default=snaps[-1].time)
        expire(end)
        for p in pending:
            orders.append({'event_id': p.key[0], 'tier_id': p.key[1], 'side': p.order.side,
                           'status': 'unevaluated_no_later_snapshot', 'decided_at': p.decided_at.isoformat()})

    result = ReplayResult(asdict(scenario), getattr(cost, 'label', type(cost).__name__), classes.pop(),
                          policy.objective, orders, lots)
    status = {}
    for o in orders:
        status[o['status']] = status.get(o['status'], 0) + 1
    fills = [o for o in orders if o['status'] == 'simulated_fill']
    # Fill rate counts only orders that reached the simulated market; pre-trade rejections
    # (cash, inventory limit, unknown fee) are reported separately.
    reached = [o for o in orders if o['status'] in MARKET_STATUSES]
    m = {'tiers': len(by_key), 'orders': len(orders), 'order_status': status,
         'pre_trade_rejections': sum(o['status'] in PRE_TRADE_STATUSES for o in orders),
         'simulated_fill_rate': len(fills) / len(reached) if reached else None,
         'fees_paid': sum(o.get('fee', 0) for o in fills), 'peak_capital_at_risk': peak_at_risk,
         'peak_locked_proceeds': peak_locked}
    if policy.objective == 'consumer':
        acquired = lots
        n_events = len(by_key)
        m.update(acquisition_rate=len(acquired) / n_events if n_events else None,
                 mean_all_in_cost=mean(lot['cost'] for lot in acquired) if acquired else None)
        if wtp is not None:
            utility = sum(wtp - lot['cost'] for lot in acquired) - consumer_missed_event_loss * (n_events - len(acquired))
            m['total_consumer_utility'] = utility
    else:
        closed = [lot for lot in lots if lot['pnl'] is not None]
        m.update(positions=len(lots), sold=sum(lot['outcome'] == 'sold' for lot in lots),
                 expired=sum(lot['outcome'] == 'expired' for lot in lots),
                 net_pnl=sum(lot['pnl'] for lot in closed),
                 expiry_loss=sum(lot['pnl'] for lot in lots if lot['outcome'] == 'expired'),
                 sell_through=(sum(lot['outcome'] == 'sold' for lot in lots) / len(lots)) if lots else None)
    result.metrics = m
    return result


def correlated_inventory_risk(positions, rho_market=0.0, rho_group=0.0, n_sims=20000, seed=11):
    """Monte Carlo P&L of a book of one-ticket positions with correlated exit outcomes.

    positions: dicts with cost, exit_proceeds (net of seller fee), p_exit and group
    (e.g. night or weekend). One-factor Gaussian copula: each position exits if
    sqrt(rho_m) M + sqrt(rho_g) G_group + sqrt(1 - rho_m - rho_g) e < Phi^-1(p_exit).
    Marginal exit probabilities are unchanged; correlation only moves the tails.
    Unsold positions lose their full cost (zero recovery).
    """
    if rho_market < 0 or rho_group < 0 or rho_market + rho_group >= 1:
        raise ValueError('Require rho_market, rho_group >= 0 and rho_market + rho_group < 1')
    if not positions:
        raise ValueError('No positions')
    nd, rng = NormalDist(), Random(seed)
    thresholds = []
    for p in positions:
        if not 0 <= p['p_exit'] <= 1:
            raise ValueError('p_exit must be a probability')
        thresholds.append(float('-inf') if p['p_exit'] == 0 else float('inf') if p['p_exit'] == 1
                          else nd.inv_cdf(p['p_exit']))
    groups = sorted({p['group'] for p in positions})
    a, b, c = rho_market ** .5, rho_group ** .5, (1 - rho_market - rho_group) ** .5
    pnl = []
    for _ in range(n_sims):
        m = rng.gauss(0, 1)
        g = {k: rng.gauss(0, 1) for k in groups}
        total = 0.0
        for p, th in zip(positions, thresholds):
            z = a * m + b * g[p['group']] + c * rng.gauss(0, 1)
            total += (p['exit_proceeds'] if z < th else 0.0) - p['cost']
        pnl.append(total)
    pnl.sort()
    k = max(1, int(0.05 * n_sims))
    return {'rho_market': rho_market, 'rho_group': rho_group, 'n_sims': n_sims, 'positions': len(positions),
            'groups': len(groups), 'mean_pnl': mean(pnl), 'sd_pnl': pstdev(pnl),
            'var_95': -pnl[k - 1], 'cvar_95': -mean(pnl[:k]), 'prob_loss': sum(x < 0 for x in pnl) / n_sims,
            'worst': pnl[0], 'assumption': 'Exit probabilities are assumed, not estimated; zero recovery.'}
