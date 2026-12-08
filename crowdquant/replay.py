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
  * Pending orders are not evaluated on 'unknown' snapshots (missing
    observation); they wait for the next observed state. A 'closed' book
    resolves them as 'market_closed'. Orders older than `max_order_age_minutes`
    (if set) resolve as 'expired_unfilled'. Pending orders still open at the
    tier's cutoff are logged as 'cancelled_at_cutoff'.
  * The policy sees cash net of the limit notional of its own pending buys.
Settlement uses ex-post cutoff evidence for the snapshot's own tier (allowed
for settlement, never for decisions), at its earliest bound by default
(`settlement_bound`). With interval-censored or conflicting evidence the true
cutoff lies anywhere in [earliest, latest]; `settlement_bound` may instead be
'latest' or 'sampled' (a seeded uniform draw within the bounds, one draw per
event shared by its tiers), and `settlement_sensitivity` reports scenario extrema
across the bounds (issue #14). These are the outcomes of the runs made, not
identified worst-case bounds: outcomes are not monotone in the settlement time.

Closure observation (independent validation of PR #40). The decision rule and
the point-in-time cutoff information are the same in every settlement mode; the
action path is endogenous. `closure_observation` states how the simulated
closure reaches the policy:
  * 'observed' (default): the platform's closure is public at the settlement
    time. From then on the tier is closed: holdings settle, pending orders are
    cancelled and the policy is not asked again. An earlier settlement time
    therefore also changes later decisions, cash and holdings.
  * 'latent': the closure is not announced. The policy keeps deciding on its
    point-in-time information until its own buffered deadline; orders reaching
    the market after the latent closure are recorded as attempted and rejected
    ('missed_cutoff'). Holdings and recovery are booked when the policy's
    deadline passes (or at the end), with closed_at at the latent closure.
`trace=True` adds every policy.decide() call (inputs and order) to the result.

Fill randomness (EXP-0003, validation finding B-10). `fill_draws='stream'` (default,
unchanged output) takes fill draws from one seeded stream in execution order, so
any change to one order (an earlier expiry, a skipped decision) shifts the draws
every later order sees. `fill_draws='keyed'` gives each order its own uniform draw,
keyed by (seed, event, tier, side, decision time): common random numbers across
settlement modes, closure mechanisms and execution scenarios. An order that exists
in two runs gets the same draw in both, and with fill probabilities p1 >= p2 it
fills under p1 whenever it fills under p2.
Unsold inventory at the cutoff recovers `recovery_rate` of cost, credited to
cash. Inventory whose cutoff is never known is closed at the end as 'unsettled_unknown_cutoff' with zero recovery.
Seller proceeds are locked until max(sale time, event end) plus
payout_delay_hours; the event end is Event.ends_at, else doors plus
`assumed_event_hours`, else the settlement cutoff. Without any anchor the
proceeds stay locked.
Revised after the PR-19 independent validation (findings B-2 to B-9, B-11 to
B-13, C-8); EXP-0002 was produced by the earlier version.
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
    max_order_age_minutes: float | None = None

    def __post_init__(self):
        if not 0 <= self.take_fill_probability <= 1 or not 0 <= self.recovery_rate <= 1 or self.latency_minutes < 0:
            raise ValueError('Invalid execution scenario')
        if self.max_order_age_minutes is not None and self.max_order_age_minutes < self.latency_minutes:
            raise ValueError('max_order_age_minutes must be at least latency_minutes')


# Bracketing assumptions; none is estimated from data (no verified fills exist).
SCENARIOS = {
    'optimistic': ExecutionScenario('optimistic', 0.9, 0.0),
    'central': ExecutionScenario('central', 0.7, 15.0),
    'pessimistic': ExecutionScenario('pessimistic', 0.4, 30.0),
}


MARKET_STATUSES = ('simulated_fill', 'not_filled', 'no_quote_within_limit', 'missed_cutoff', 'market_closed',
                   'expired_unfilled', 'cancelled_at_cutoff')
PRE_TRADE_STATUSES = ('insufficient_cash', 'inventory_limit', 'fee_unknown', 'nothing_to_sell')
SETTLEMENT_BOUNDS = ('earliest', 'latest', 'sampled')
CLOSURE_OBSERVATION = ('observed', 'latent')
FILL_DRAWS = ('stream', 'keyed')


def keyed_uniform(seed, key, side, decided_at):
    """The fill draw of one order under fill_draws='keyed' (independent of every other order)."""
    return Random(f'fill:{seed}:{key[0]}:{key[1]}:{side}:{decided_at.isoformat()}').random()


def settlement_point(eff, bound='earliest', seed=0):
    """Settlement time within an ex-post EffectiveCutoff (None if unknown).

    'sampled' draws a uniform position within [earliest, latest] from a string seed
    of (seed, event_id), so the draw does not depend on replay order and all tiers
    of one event share the same relative position. Equal bounds give that bound.
    """
    if bound not in SETTLEMENT_BOUNDS:
        raise ValueError(f'settlement_bound must be one of {SETTLEMENT_BOUNDS}')
    if eff is None:
        return None
    if bound == 'earliest' or eff.earliest == eff.latest:
        return eff.earliest
    if bound == 'latest':
        return eff.latest
    return eff.earliest + (eff.latest - eff.earliest) * Random(f'settlement:{seed}:{eff.event_id}').random()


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
    cash: float                        # cash minus the limit notional of pending buys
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
    decisions: list | None = None      # policy.decide() calls, only with trace=True

    def to_json(self):
        d = asdict(self)
        if d['decisions'] is None:
            del d['decisions']             # default output unchanged
        return d


def _input_classes(cutoffs, cost):
    cut = sorted({r.evidence_class for r in getattr(cutoffs, 'records', {}).values()})
    fees = (['assumption:' + cost.label] if isinstance(cost, CostScenario)
            else sorted({r.evidence_class for r in getattr(cost, 'records', [])}))
    return {'cutoff_evidence': cut, 'fees': fees}


def replay(snapshots, policy, cutoffs, cost, scenario, registry=None, budget=150.0, max_inventory_per_tier=1,
           decision_buffer_minutes=15, seed=7, consumer_missed_event_loss=0.0, wtp=None,
           settlement_bound='earliest', assumed_event_hours=6.0, settlement_seed=0, closure_observation='observed',
           trace=False, fill_draws='stream'):
    classes = {s.evidence_class for s in snapshots}
    if len(classes) != 1:
        raise ValueError('Replay requires exactly one evidence class')
    if settlement_bound not in SETTLEMENT_BOUNDS:
        raise ValueError(f'settlement_bound must be one of {SETTLEMENT_BOUNDS}')
    if closure_observation not in CLOSURE_OBSERVATION:
        raise ValueError(f'closure_observation must be one of {CLOSURE_OBSERVATION}')
    latent = closure_observation == 'latent'
    if fill_draws not in FILL_DRAWS:
        raise ValueError(f'fill_draws must be one of {FILL_DRAWS}')
    decisions = [] if trace else None
    snapshot_class = next(iter(classes))
    inputs = _input_classes(cutoffs, cost)
    if snapshot_class != 'synthetic' and ('synthetic' in inputs['cutoff_evidence'] or 'synthetic' in inputs['fees']):
        raise ValueError(f'Synthetic cutoff or fee evidence cannot be combined with {snapshot_class} snapshots')
    snaps = sorted(snapshots, key=lambda s: (s.time, s.key))
    by_key = {}
    for s in snaps:
        by_key.setdefault(s.key, []).append(s)
    rng = Random(seed)

    def fill_draw(p):
        if fill_draws == 'keyed':
            return keyed_uniform(seed, p.key, p.order.side, p.decided_at)
        return rng.random()
    payout_delay = getattr(cost, 'payout_delay_hours', 48.0)
    settle_cache = {}

    def settle_time(key):
        if key not in settle_cache:
            settle_cache[key] = settlement_point(cutoffs.ex_post_cutoff(key[0], tier_id=key[1]), settlement_bound,
                                                 settlement_seed)
        return settle_cache[key]

    def payout_time(key, sold_at):
        ev = registry.events.get(key[0]) if registry else None
        if ev is not None and getattr(ev, 'ends_at', None):
            anchor = parse_ts(ev.ends_at)
        elif ev is not None and ev.doors_at:
            anchor = parse_ts(ev.doors_at) + timedelta(hours=assumed_event_hours)
        else:
            anchor = settle_time(key)
        if anchor is None:
            return None                                  # no anchor: proceeds stay locked
        return max(anchor, sold_at) + timedelta(hours=payout_delay)

    def fee_fn(key, t):
        return lambda side, price: cost.fee(side, price, key[0], key[1], t.isoformat())

    cash, locked = budget, []          # locked: (release_time or None, amount)
    holdings, pending, lots, orders = {}, [], [], []
    expired_keys, acquired_events = set(), set()
    peak = {'at_risk': 0.0, 'locked': 0.0, 'committed': 0.0}

    def track():
        at_risk = sum(lot['cost'] for h in holdings.values() for lot in h)
        lock = sum(a for _, a in locked)
        reserved = sum(p.order.limit for p in pending if p.order.side == 'buy')
        peak['at_risk'] = max(peak['at_risk'], at_risk)
        peak['locked'] = max(peak['locked'], lock)
        peak['committed'] = max(peak['committed'], at_risk + lock + reserved)

    def release(t):
        nonlocal cash
        for item in [x for x in locked if x[0] is not None and x[0] <= t]:
            cash += item[1]
            locked.remove(item)

    def log_pending(p, status, evaluated_at=''):
        orders.append({'event_id': p.key[0], 'tier_id': p.key[1], 'side': p.order.side, 'limit': p.order.limit,
                       'reason': p.order.reason, 'decided_at': p.decided_at.isoformat(),
                       'evaluated_at': evaluated_at, 'status': status})

    def deadline_passed(key, t):
        eff = cutoffs.effective_cutoff(key[0], t, buffer_minutes=decision_buffer_minutes, tier_id=key[1])
        return eff is not None and eff.effective <= t

    def expire(t, final=False):
        nonlocal cash
        for key in list(by_key):
            st = settle_time(key)
            if key in expired_keys or st is None or st > t:
                continue
            if latent and not final and not deadline_passed(key, t):
                continue                 # closure not yet known to the policy
            expired_keys.add(key)
            for lot in holdings.get(key, []):
                lot['closed_at'] = st.isoformat()
                if policy.objective == 'consumer':
                    lot['outcome'] = 'attended'
                    lot['pnl'] = None
                else:
                    recovered = scenario.recovery_rate * lot['cost']
                    cash += recovered
                    lot['outcome'] = 'expired'
                    lot['pnl'] = recovered - lot['cost']
            holdings.get(key, []).clear()
            for p in [p for p in pending if p.key == key]:
                pending.remove(p)
                log_pending(p, 'cancelled_at_cutoff', st.isoformat())

    def execute(p, s):
        nonlocal cash
        st = settle_time(p.key)
        rec = {'event_id': p.key[0], 'tier_id': p.key[1], 'side': p.order.side, 'limit': p.order.limit,
               'reason': p.order.reason, 'decided_at': p.decided_at.isoformat(), 'evaluated_at': s.available_at}
        if st is not None and s.time >= st:
            rec['status'] = 'missed_cutoff'
        elif s.state == 'closed':
            rec['status'] = 'market_closed'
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
            elif fill_draw(p) >= scenario.take_fill_probability:
                rec['status'] = 'not_filled'
            else:
                cash -= price + fee
                lot = {'event_id': p.key[0], 'tier_id': p.key[1], 'opened_at': s.available_at, 'price': price,
                       'fee': fee, 'cost': price + fee, 'outcome': 'open', 'pnl': None}
                holdings.setdefault(p.key, []).append(lot)
                lots.append(lot)
                acquired_events.add(p.key[0])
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
            elif fill_draw(p) >= scenario.take_fill_probability:
                rec['status'] = 'not_filled'
            else:
                lot = held.pop(0)
                proceeds = price - fee
                locked.append((payout_time(p.key, s.time), proceeds))
                lot.update(outcome='sold', closed_at=s.available_at, sale_price=price, sale_fee=fee,
                           pnl=proceeds - lot['cost'])
                rec.update(status='simulated_fill', price=price, fee=fee)
        orders.append(rec)
        track()

    for s in snaps:
        t = s.time
        release(t)
        expire(t)
        track()
        age = scenario.max_order_age_minutes
        for p in [p for p in pending if p.key == s.key and s.time >= p.due_at]:
            if age is not None and s.time > p.decided_at + timedelta(minutes=age):
                pending.remove(p)
                log_pending(p, 'expired_unfilled', s.available_at)
            elif s.state != 'unknown':
                pending.remove(p)
                execute(p, s)
        if s.key in expired_keys or s.state == 'unknown':
            continue
        if policy.objective == 'consumer' and s.event_id in acquired_events:
            continue       # one ticket per event for personal use
        eff = cutoffs.effective_cutoff(s.event_id, t, buffer_minutes=decision_buffer_minutes, tier_id=s.tier_id)
        hours = None if eff is None else (eff.effective - t).total_seconds() / 3600
        if hours is not None and hours <= 0:
            continue       # past the buffered decision deadline: no new orders
        held = holdings.get(s.key, [])
        if any(p.key == s.key for p in pending):
            continue       # one working order per tier
        if policy.objective == 'consumer' and any(p.key[0] == s.event_id for p in pending):
            continue
        reserved = sum(p.order.limit for p in pending if p.order.side == 'buy')
        order = policy.decide(View(s, hours, len(held), [lot['cost'] for lot in held], cash - reserved,
                                   fee_fn(s.key, t)))
        if trace:
            decisions.append({'time': s.available_at, 'event_id': s.event_id, 'tier_id': s.tier_id,
                              'hours_to_cutoff': None if hours is None else round(hours, 6), 'holding': len(held),
                              'cash_available': round(cash - reserved, 6),
                              'order': None if order is None else {'side': order.side, 'limit': order.limit}})
        if order is None:
            continue
        p = _Pending(order, s.key, t, t + timedelta(minutes=scenario.latency_minutes))
        if scenario.latency_minutes == 0:
            execute(p, s)
        else:
            pending.append(p)
            track()

    unsettled = []
    if snaps:
        end = max(filter(None, (settle_time(k) for k in by_key)), default=snaps[-1].time)
        expire(max(end, snaps[-1].time), final=True)
        for p in list(pending):
            log_pending(p, 'unevaluated_no_later_snapshot')
        pending.clear()
        for key, held in holdings.items():
            for lot in held:
                lot.update(outcome='unsettled_unknown_cutoff', closed_at=None,
                           pnl=None if policy.objective == 'consumer' else -lot['cost'])
                unsettled.append(lot)
            held.clear()

    result = ReplayResult(asdict(scenario), getattr(cost, 'label', type(cost).__name__), snapshot_class,
                          policy.objective, orders, lots, decisions=decisions)
    status = {}
    for o in orders:
        status[o['status']] = status.get(o['status'], 0) + 1
    fills = [o for o in orders if o['status'] == 'simulated_fill']
    # Fill rate counts only orders that reached the simulated market; pre-trade rejections
    # (cash, inventory limit, unknown fee) are reported separately.
    reached = [o for o in orders if o['status'] in MARKET_STATUSES]
    distinct_rejections = {(o['event_id'], o['tier_id'], o['status']) for o in orders
                           if o['status'] in PRE_TRADE_STATUSES}
    m = {'tiers': len(by_key), 'events': len({k[0] for k in by_key}), 'orders': len(orders),
         'order_status': status, 'pre_trade_rejections': sum(o['status'] in PRE_TRADE_STATUSES for o in orders),
         'distinct_pre_trade_rejections': len(distinct_rejections),
         'simulated_fill_rate': len(fills) / len(reached) if reached else None,
         'fees_paid': sum(o.get('fee', 0) for o in fills), 'peak_capital_at_risk': peak['at_risk'],
         'peak_locked_proceeds': peak['locked'], 'peak_committed_capital': peak['committed'],
         'unreleased_proceeds': sum(a for _, a in locked), 'final_cash': cash,
         'settlement_bound': settlement_bound, 'input_evidence': inputs}
    if settlement_bound == 'sampled':
        m['settlement_seed'] = settlement_seed     # absent otherwise, so default output is unchanged
    if policy.objective == 'consumer':
        acquired = lots
        n_events = m['events']
        got = {lot['event_id'] for lot in acquired}
        m.update(acquisition_rate=len(got) / n_events if n_events else None,
                 mean_all_in_cost=mean(lot['cost'] for lot in acquired) if acquired else None)
        if wtp is not None:
            utility = sum(wtp - lot['cost'] for lot in acquired) - consumer_missed_event_loss * (n_events - len(got))
            m['total_consumer_utility'] = utility
    else:
        closed = [lot for lot in lots if lot['pnl'] is not None]
        m.update(positions=len(lots), sold=sum(lot['outcome'] == 'sold' for lot in lots),
                 expired=sum(lot['outcome'] == 'expired' for lot in lots), unsettled=len(unsettled),
                 net_pnl=sum(lot['pnl'] for lot in closed),
                 expiry_loss=sum(lot['pnl'] for lot in lots if lot['outcome'] in ('expired',
                                                                                  'unsettled_unknown_cutoff')),
                 sell_through=(sum(lot['outcome'] == 'sold' for lot in lots) / len(lots)) if lots else None)
        m['cash_identity_error'] = round(budget + m['net_pnl'] - cash - m['unreleased_proceeds'], 9)
    result.metrics = m
    return result


SENSITIVITY_METRICS = {
    'inventory': ('net_pnl', 'expiry_loss', 'positions', 'sold', 'expired', 'unsettled', 'final_cash',
                  'unreleased_proceeds'),
    'consumer': ('acquisition_rate', 'mean_all_in_cost', 'total_consumer_utility'),
}


def cutoff_interval_summary(cutoffs, keys):
    """Ex-post cutoff bounds per (event, tier): exact, censored, conflicting or unknown, and widths."""
    out = {'tiers': 0, 'exact': 0, 'censored': 0, 'conflicting': 0, 'unknown': 0, 'max_width_hours': 0.0,
           'mean_width_hours': 0.0}
    widths = []
    for event_id, tier_id in sorted(keys):
        out['tiers'] += 1
        eff = cutoffs.ex_post_cutoff(event_id, tier_id=tier_id)
        if eff is None:
            out['unknown'] += 1
            continue
        out['censored' if eff.censored else 'exact'] += 1
        out['conflicting'] += eff.conflicting
        widths.append((eff.latest - eff.earliest).total_seconds() / 3600)
    if widths:
        out['max_width_hours'], out['mean_width_hours'] = max(widths), mean(widths)
    return out


def settlement_sensitivity(snapshots, policy_factory, cutoffs, cost, scenarios, sampled_seeds=(), **kwargs):
    """Replay each scenario at the earliest and latest settlement bounds (and optional sampled cutoffs).

    policy_factory() must return a fresh policy (policies may keep state). kwargs go
    to replay(); settlement_bound and settlement_seed are set here. For every scenario
    the report lists each run and, per metric, the minimum, maximum and spread over
    the runs made: scenario extrema, not identified worst-case bounds (outcomes are not
    monotone in the settlement time, so an unsampled cutoff can fall outside them). Settled counts are lots closed at a known cutoff or sold; unsettled
    lots had no cutoff evidence. A simulation report, not evidence.
    """
    if 'settlement_bound' in kwargs or 'settlement_seed' in kwargs:
        raise ValueError('settlement_sensitivity sets settlement_bound and settlement_seed itself')
    runs = [('earliest', None), ('latest', None)] + [('sampled', s) for s in sampled_seeds]
    rows, objective = [], None
    for scenario in scenarios:
        results = []
        for bound, seed in runs:
            r = replay(snapshots, policy_factory(), cutoffs, cost, scenario, settlement_bound=bound,
                       settlement_seed=0 if seed is None else seed, **kwargs)
            objective = r.objective
            unsettled = sum(lot['outcome'] == 'unsettled_unknown_cutoff' for lot in r.lots)
            row = {'settlement_bound': bound, 'settlement_seed': seed, 'settled_lots': len(r.lots) - unsettled,
                   'unsettled_lots': unsettled}
            row.update({k: r.metrics.get(k) for k in SENSITIVITY_METRICS[r.objective]})
            results.append(row)
        ranges = {}
        for k in ('settled_lots', 'unsettled_lots') + SENSITIVITY_METRICS[objective]:
            vals = [x[k] for x in results if x[k] is not None]
            if vals:
                ranges[k] = {'min': min(vals), 'max': max(vals), 'spread': max(vals) - min(vals),
                             'missing_runs': len(results) - len(vals)}
        outcome = lambda x: {k: v for k, v in x.items() if k != 'settlement_bound'}
        rows.append({'scenario': scenario.label, 'runs': results, 'ranges': ranges,
                     'bounds_differ': outcome(results[0]) != outcome(results[1])})
    return {'objective': objective, 'cost_label': getattr(cost, 'label', type(cost).__name__),
            'cutoff_intervals': cutoff_interval_summary(cutoffs, {s.key for s in snapshots}),
            'runs_per_scenario': [{'settlement_bound': b, 'settlement_seed': s} for b, s in runs],
            'scenarios': rows,
            'closure_observation': kwargs.get('closure_observation', 'observed'),
            'disclaimer': ('Scenario extrema across the settlement assumptions run, under stated assumptions; not '
                           'identified worst-case bounds. Simulation only; not fills, not evidence.')}


def correlated_inventory_risk(positions, rho_market=0.0, rho_group=0.0, n_sims=20000, seed=11):
    """Monte Carlo P&L of a book of one-ticket positions with correlated exit outcomes.

    positions: dicts with cost, exit_proceeds (net of seller fee), p_exit and group
    (e.g. night or weekend). Two-factor Gaussian copula (market and group factors): each position exits if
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
