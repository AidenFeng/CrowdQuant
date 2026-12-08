"""Order-keyed fill draws: common random numbers across settlement assumptions (EXP-0003, finding B-10)."""
import unittest
from crowdquant.cutoffs import CutoffRegistry
from crowdquant.replay import ExecutionScenario, keyed_uniform, replay
from crowdquant.evidence import parse_ts
from test_replay_adversarial import COST, T, BuyOnce, cutoff, snap
from test_settlement_bounds import interval

HALF = ExecutionScenario('half', 0.5, 0.0)


def two_events():
    """E1 bracketed in [18:00, 20:00]; E2 exact at 22:00. Both trade from 12:00 to 19:30."""
    snaps = [snap(e, 'GA', f'{h:02d}:{m}') for e in ('E1', 'E2') for h in range(12, 20) for m in ('00', '30')]
    cuts = CutoffRegistry([cutoff('a', 'E1', '20:00'), interval('i', 'E1', '18:00', '20:00', supersedes='a'),
                           cutoff('b', 'E2', '22:00')])
    return snaps, cuts


def e2(r):
    return [(o['side'], o['decided_at'], o['status']) for o in r.orders if o['event_id'] == 'E2']


class KeyedDrawTests(unittest.TestCase):
    def run_pair(self, draws, seed, closure='observed'):
        snaps, cuts = two_events()
        return [replay(snaps, BuyOnce(sell_at='19:00'), cuts, COST, HALF, budget=1000, seed=seed,
                       settlement_bound=b, closure_observation=closure, fill_draws=draws)
                for b in ('earliest', 'latest')]

    def test_stream_draws_leak_settlement_into_unaffected_events(self):
        # E2's settlement does not change, yet with one shared stream its fills do in some seeds, because E1's
        # 19:00 sale consumes a draw only under the latest bound. This is the confound EXP-0003 removes.
        changed = [s for s in range(40) if e2(self.run_pair('stream', s)[0]) != e2(self.run_pair('stream', s)[1])]
        self.assertTrue(changed)

    def test_keyed_draws_isolate_unaffected_events(self):
        for closure in ('observed', 'latent'):
            for s in range(40):
                early, late = self.run_pair('keyed', s, closure)
                self.assertEqual(e2(early), e2(late), (closure, s))

    def test_keyed_draw_is_a_function_of_the_order(self):
        t = parse_ts(T.format('12:00'))
        u = keyed_uniform(3, ('E1', 'GA'), 'buy', t)
        self.assertEqual(u, keyed_uniform(3, ('E1', 'GA'), 'buy', t))
        self.assertNotEqual(u, keyed_uniform(3, ('E2', 'GA'), 'buy', t))
        self.assertNotEqual(u, keyed_uniform(4, ('E1', 'GA'), 'buy', t))

    def test_keyed_draws_couple_execution_scenarios_monotonically(self):
        # Same order, same draw: if it fills with probability 0.4 it fills with 0.9.
        snaps, cuts = two_events()
        runs = {p: replay(snaps, BuyOnce(), cuts, COST, ExecutionScenario(str(p), p, 0.0), budget=1000, seed=5,
                          fill_draws='keyed') for p in (0.4, 0.9)}
        fills = {p: {(o['event_id'], o['decided_at']) for o in r.orders
                     if o['side'] == 'buy' and o['status'] == 'simulated_fill'} for p, r in runs.items()}
        self.assertLessEqual(fills[0.4], fills[0.9])

    def test_invalid_mode_and_default_unchanged(self):
        snaps, cuts = two_events()
        with self.assertRaises(ValueError):
            replay(snaps, BuyOnce(), cuts, COST, HALF, fill_draws='quantum')
        a = replay(snaps, BuyOnce(), cuts, COST, HALF, seed=2).to_json()
        self.assertEqual(a, replay(snaps, BuyOnce(), cuts, COST, HALF, seed=2, fill_draws='stream').to_json())


if __name__ == '__main__':
    unittest.main()
