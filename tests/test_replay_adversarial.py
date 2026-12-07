"""Adversarial replay and cutoff tests from the PR-19 independent validation (research/validation/)."""
from dataclasses import replace
from random import Random
import unittest
from crowdquant.costs import CostScenario, FeeRecord, CostModel
from crowdquant.cutoffs import CutoffEvidence, CutoffRegistry
from crowdquant.evidence import parse_ts
from crowdquant.orderbook import BookSnapshot, Level
from crowdquant.registry import DJ, Event, Registry, TicketTier, Venue
from crowdquant.replay import ExecutionScenario, Order, Policy, replay

T = '2026-03-01T{}:00+00:00'
COST = CostScenario('test $5/$5', 5.0, 5.0, payout_delay_hours=48)
PERFECT = ExecutionScenario('perfect', 1.0, 0.0)


def snap(event, tier, hhmm, bid=50.0, ask=50.0, state='two_sided', cls='synthetic'):
    bids = (Level(bid, 1),) if state in ('two_sided', 'bid_only') else ()
    asks = (Level(ask, 1),) if state in ('two_sided', 'ask_only') else ()
    t = T.format(hhmm)
    return BookSnapshot(event, tier, t, t, 'fixture' if cls == 'synthetic' else 'import', cls, state, bids, asks,
                        'before_fees')


def cutoff(eid, event, hhmm, tier=None, cls='synthetic', known='08:00'):
    return CutoffEvidence(eid, event, 'platform_trading_close', T.format(known), 'fixture', cls, 'high',
                          value_at=T.format(hhmm), tier_id=tier)


class BuyOnce(Policy):
    """Buy each tier once at the first ask; optionally sell at a given time."""

    def __init__(self, sell_at=None, keys=None):
        self.sell_at, self.keys, self.done = sell_at, keys, set()

    def decide(self, v):
        s = v.snapshot
        if self.keys is not None and s.key not in self.keys:
            return None
        if v.holding:
            if self.sell_at and s.available_at == T.format(self.sell_at) and s.best_bid is not None:
                return Order('sell', s.best_bid)
            return None
        if s.key not in self.done and s.best_ask is not None:
            self.done.add(s.key)
            return Order('buy', s.best_ask)
        return None


class Consumer(Policy):
    objective = 'consumer'

    def decide(self, v):
        if not v.holding and v.snapshot.best_ask is not None:
            return Order('buy', v.snapshot.best_ask)
        return None


class ReplayAccountingTests(unittest.TestCase):
    def test_recovery_is_credited_to_cash(self):            # B-3
        snaps = [snap('E1', 'GA', '12:00'), snap('E2', 'GA', '15:00')]
        cuts = CutoffRegistry([cutoff('c1', 'E1', '13:00'), cutoff('c2', 'E2', '16:00')])
        r = replay(snaps, BuyOnce(), cuts, COST, replace(PERFECT, recovery_rate=0.5), budget=100)
        self.assertEqual(r.metrics['positions'], 2)          # 100 - 55 + 27.5 = 72.5 >= 55
        self.assertAlmostEqual(r.metrics['cash_identity_error'], 0.0)

    def test_unknown_cutoff_inventory_is_never_dropped(self):   # B-4
        snaps = [snap('E1', 'GA', '12:00'), snap('E3', 'GA', '12:30')]
        cuts = CutoffRegistry([cutoff('c1', 'E1', '13:00')])
        r = replay(snaps, BuyOnce(), cuts, COST, PERFECT, budget=1000)
        m = r.metrics
        self.assertEqual(m['positions'], m['sold'] + m['expired'] + m['unsettled'])
        self.assertEqual(m['unsettled'], 1)
        self.assertAlmostEqual(m['net_pnl'], -110.0)
        self.assertTrue(all(lot['pnl'] is not None for lot in r.lots))

    def test_peaks_include_latent_fills_and_sales(self):    # B-2
        snaps = [snap('E1', 'GA', h) for h in ('12:00', '12:15', '12:30', '12:45')]
        cuts = CutoffRegistry([cutoff('c1', 'E1', '20:00')])
        r = replay(snaps, BuyOnce(sell_at='12:30'), cuts, COST, ExecutionScenario('lag', 1.0, 15.0), budget=1000)
        self.assertEqual(r.metrics['positions'], 1)
        self.assertAlmostEqual(r.metrics['peak_capital_at_risk'], 55.0)
        self.assertAlmostEqual(r.metrics['peak_locked_proceeds'], 45.0)

    def test_tier_cutoffs_settle_separately(self):          # B-5, A-7
        snaps = [snap('E1', t, h) for h in ('12:00', '13:00', '15:00') for t in ('GA', 'VIP')]
        cuts = CutoffRegistry([cutoff('ga', 'E1', '13:40', 'GA'), cutoff('vip', 'E1', '22:00', 'VIP')])
        r = replay(snaps, BuyOnce(sell_at='15:00', keys={('E1', 'VIP')}), cuts, COST, PERFECT, budget=1000)
        self.assertEqual([lot['outcome'] for lot in r.lots], ['sold'])

    def test_pending_orders_at_cutoff_are_logged(self):     # B-6
        snaps = [snap('E1', 'GA', '12:00'), snap('E1', 'GA', '12:30'), snap('E1', 'GA', '14:00')]
        cuts = CutoffRegistry([cutoff('c1', 'E1', '13:00')])
        r = replay(snaps, BuyOnce(), cuts, COST, ExecutionScenario('slow', 1.0, 90.0), budget=1000,
                   decision_buffer_minutes=0)
        self.assertEqual([o['status'] for o in r.orders], ['cancelled_at_cutoff'])

    def test_missing_observation_does_not_consume_order(self):   # B-7
        snaps = [snap('E1', 'GA', '12:00'), snap('E1', 'GA', '12:15', state='unknown'), snap('E1', 'GA', '12:30')]
        cuts = CutoffRegistry([cutoff('c1', 'E1', '20:00')])
        r = replay(snaps, BuyOnce(), cuts, COST, ExecutionScenario('lag', 1.0, 15.0), budget=1000)
        self.assertEqual([o['status'] for o in r.orders], ['simulated_fill'])
        closed = [snap('E1', 'GA', '12:00'), snap('E1', 'GA', '12:15', state='closed')]
        r = replay(closed, BuyOnce(), cuts, COST, ExecutionScenario('lag', 1.0, 15.0), budget=1000)
        self.assertEqual([o['status'] for o in r.orders], ['market_closed'])

    def test_order_time_to_live(self):                      # B-8
        snaps = [snap('E1', 'GA', '12:00'), snap('E1', 'GA', '22:00')]
        cuts = CutoffRegistry([cutoff('c1', 'E1', '23:30')])
        r = replay(snaps, BuyOnce(), cuts, COST, ExecutionScenario('ttl', 1.0, 15.0, max_order_age_minutes=60),
                   budget=1000)
        self.assertEqual([o['status'] for o in r.orders], ['expired_unfilled'])

    def test_consumer_counts_events_not_tiers(self):        # B-9
        snaps = [snap('E1', t, '12:00', ask=40.0) for t in ('GA', 'VIP')]
        cuts = CutoffRegistry([cutoff('c1', 'E1', '20:00')])
        r = replay(snaps, Consumer(), cuts, COST, PERFECT, budget=1000, wtp=100.0)
        self.assertEqual(len(r.lots), 1)
        self.assertEqual(r.metrics['acquisition_rate'], 1.0)
        self.assertAlmostEqual(r.metrics['total_consumer_utility'], 55.0)

    def test_payout_anchor_and_missing_anchor(self):        # B-11
        snaps = [snap('E1', 'GA', '12:00'), snap('E1', 'GA', '12:15')]
        cuts = CutoffRegistry([cutoff('c1', 'E1', '20:00')])
        none = replay(snaps, BuyOnce(sell_at='12:15'), CutoffRegistry([]), COST, PERFECT, budget=1000)
        self.assertGreater(none.metrics['unreleased_proceeds'], 0)          # no crash; proceeds stay locked
        reg = Registry()
        reg.add_venue(Venue('V1', 'Example Venue', 'Fictional City', 'America/New_York'))
        reg.add_dj(DJ('D1', 'Example DJ'))
        reg.add_event(Event('E1', 'Night', 'V1', ('D1',), T.format('22:00'), 'synthetic', 'fixture',
                            ends_at='2026-03-02T04:00:00+00:00'))
        reg.add_tier(TicketTier('E1', 'GA', 'General admission', 40.0))
        r = replay(snaps, BuyOnce(sell_at='12:15'), cuts, COST, PERFECT, registry=reg, budget=1000)
        self.assertEqual(r.lots[0]['outcome'], 'sold')
        self.assertGreater(r.metrics['unreleased_proceeds'], 0)             # locked until 04:00 + 48 h

    def test_synthetic_inputs_refused_for_empirical_snapshots(self):   # C-8
        snaps = [snap('E1', 'GA', '12:00', cls='authorized_import')]
        with self.assertRaises(ValueError):
            replay(snaps, BuyOnce(), CutoffRegistry([cutoff('c1', 'E1', '20:00')]), COST, PERFECT)
        fees = CostModel([FeeRecord('f1', 'buyer', T.format('08:00'), 'synthetic', 'fixture', fixed=1.0,
                                    event_id='E1')])
        with self.assertRaises(ValueError):
            replay(snaps, BuyOnce(), CutoffRegistry([cutoff('c1', 'E1', '20:00', cls='manual_observation')]),
                   fees, PERFECT)
        r = replay(snaps, BuyOnce(), CutoffRegistry([cutoff('c1', 'E1', '20:00', cls='manual_observation')]),
                   COST, PERFECT)
        self.assertEqual(r.metrics['input_evidence']['cutoff_evidence'], ['manual_observation'])

    def test_cash_identity_holds_under_random_scenarios(self):   # B-3 property
        rng = Random(5)
        for trial in range(40):
            snaps = []
            records = []
            for e in range(4):
                for k in range(rng.randint(2, 8)):
                    hh = 10 + k
                    price = round(rng.uniform(20, 90), 2)
                    state = rng.choice(['two_sided'] * 6 + ['unknown', 'empty', 'closed'])
                    snaps.append(snap(f'E{e}', 'GA', f'{hh:02d}:{rng.choice(["00", "30"])}', bid=price - 3,
                                      ask=price, state=state))
                if rng.random() < 0.8:
                    records.append(cutoff(f'c{e}', f'E{e}', f'{rng.randint(11, 19):02d}:00'))
            snaps = list({(s.key, s.available_at): s for s in snaps}.values())
            scen = ExecutionScenario('r', rng.uniform(0.3, 1), rng.choice([0, 15, 60]), rng.uniform(0, 1))
            r = replay(snaps, BuyOnce(sell_at=f'{rng.randint(10, 17):02d}:00'), CutoffRegistry(records), COST, scen,
                       budget=rng.choice([60, 150, 1000]), seed=trial)
            self.assertAlmostEqual(r.metrics['cash_identity_error'], 0.0, places=6, msg=f'trial {trial}')
            self.assertGreaterEqual(r.metrics['final_cash'], -1e-9)


class CutoffAdversarialTests(unittest.TestCase):          # A-6, A-7, A-10
    def test_cross_event_and_backdated_revisions_rejected(self):
        reg = CutoffRegistry([cutoff('a', 'E1', '23:30', known='12:00')])
        with self.assertRaises(ValueError):
            reg.add(replace(cutoff('b', 'E2', '22:00', known='13:00'), supersedes='a'))
        with self.assertRaises(ValueError):
            reg.add(replace(cutoff('b', 'E1', '22:00', known='10:00'), supersedes='a'))
        with self.assertRaises(ValueError):
            reg.add(replace(cutoff('b', 'E1', '22:00', 'VIP', known='13:00'), supersedes='a'))

    def test_kind_filter_does_not_revive_superseded_record(self):
        reg = CutoffRegistry([cutoff('a', 'E1', '23:30', known='12:00')])
        reg.add(CutoffEvidence('b', 'E1', 'provider_transfer_close', T.format('13:00'), 'fixture', 'synthetic',
                               'high', value_at=T.format('22:00'), supersedes='a'))
        self.assertIsNone(reg.ex_post_cutoff('E1', kinds=('platform_trading_close',)))

    def test_event_level_query_ignores_tier_records(self):
        reg = CutoffRegistry([cutoff('a', 'E1', '23:30'), cutoff('vip', 'E1', '21:00', 'VIP')])
        ga = reg.ex_post_cutoff('E1', tier_id='GA')
        self.assertEqual(ga.earliest, parse_ts(T.format('23:30')))
        self.assertFalse(ga.conflicting or ga.censored)
        self.assertEqual(reg.ex_post_cutoff('E1').earliest, parse_ts(T.format('23:30')))
        self.assertEqual(reg.ex_post_cutoff('E1', tier_id='VIP').earliest, parse_ts(T.format('21:00')))

    def test_exact_inside_interval_is_not_censored(self):
        reg = CutoffRegistry([cutoff('a', 'E1', '22:30', known='12:00'),
                              CutoffEvidence('i', 'E1', 'platform_trading_close', T.format('23:00'), 'fixture',
                                             'synthetic', 'medium', last_open_at=T.format('22:00'),
                                             first_closed_at=T.format('23:00'))])
        self.assertFalse(reg.ex_post_cutoff('E1').censored)

    def test_point_in_time_invariance_randomized(self):
        rng = Random(9)
        for trial in range(300):
            recs, reg = [], CutoffRegistry()
            for i in range(rng.randint(1, 6)):
                known = f'{rng.randint(8, 20):02d}:00'
                prior = [r for r in recs if r.known_at <= parse_ts(T.format(known))] if rng.random() < 0.5 else []
                r = cutoff(f'r{i}', 'E1', f'{rng.randint(21, 23):02d}:{rng.choice(["00", "30"])}',
                           rng.choice([None, 'GA']), known=known)
                if prior:
                    target = rng.choice(prior)
                    r = replace(r, supersedes=target.evidence_id, tier_id=target.tier_id)
                    if r.supersedes in {x.supersedes for x in recs}:
                        continue
                reg.add(r)
                recs.append(r)
            for h in range(8, 22):
                t = T.format(f'{h:02d}:00')
                before = CutoffRegistry([r for r in recs if r.known_at <= parse_ts(t)])
                self.assertEqual(reg.effective_cutoff('E1', t, tier_id='GA'),
                                 before.effective_cutoff('E1', t, tier_id='GA'), f'trial {trial} at {t}')


if __name__ == '__main__':
    unittest.main()
