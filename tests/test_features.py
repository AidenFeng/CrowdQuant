from dataclasses import replace
from datetime import timedelta
import unittest
from crowdquant.adapters import SyntheticAdapter
from crowdquant.features import (FEATURES, ExternalFeatureStore, ExternalObservation, FeatureContext, build_panel,
                                 compute, coverage)
from crowdquant.registry import Event
from crowdquant.synthetic import synthetic_world


class FeatureTests(unittest.TestCase):
    def setUp(self):
        adapter = SyntheticAdapter(6)
        self.snaps = adapter.collect()
        self.registry, self.cutoffs = synthetic_world(adapter.quotes)
        e0 = self.registry.events['SYN-000']
        self.external = ExternalFeatureStore([
            ExternalObservation('dj', e0.dj_ids[0], 'popularity_index', 70.0, '2025-12-01T00:00:00Z', 'fixture',
                                'synthetic'),
            ExternalObservation('event', 'SYN-000', 'precip_probability', 0.2, '2026-01-02T12:00:00Z', 'fixture',
                                'synthetic', effective_at=e0.doors_at),
            ExternalObservation('event', 'SYN-000', 'precip_probability', 0.8, '2026-01-03T00:00:00Z', 'fixture',
                                'synthetic', effective_at=e0.doors_at)])
        self.ctx = dict(registry=self.registry, cutoffs=self.cutoffs, external=self.external)

    def test_registry_has_all_families(self):
        families = {f.family for f in FEATURES.values()}
        self.assertTrue({'time', 'imbalance', 'liquidity', 'momentum', 'popularity', 'weather',
                         'competition'} <= families)
        for spec in FEATURES.values():
            self.assertTrue(spec.description and spec.hypotheses, spec.name)

    def test_no_lookahead(self):
        """Feature values for early snapshots do not change when later data is added."""
        early = [s for s in self.snaps if s.event_id == 'SYN-000'][:20]
        full = build_panel(self.snaps, **self.ctx)
        part = build_panel(early, **self.ctx)
        lookup = {(r['event_id'], r['as_of']): r for r in full}
        for r in part:
            self.assertEqual(r, lookup[(r['event_id'], r['as_of'])])

    def test_weather_vintage(self):
        s = next(x for x in self.snaps if x.event_id == 'SYN-000')   # 2026-01-02 12:00 UTC
        ctx = FeatureContext(s, [], **self.ctx)
        self.assertEqual(compute(ctx, ['precip_probability'])['precip_probability'], 0.2)
        later = replace(s, observed_at='2026-01-03T00:30:00+00:00', available_at='2026-01-03T00:30:00+00:00')
        self.assertEqual(compute(FeatureContext(later, [], **self.ctx), ['precip_probability'])['precip_probability'],
                         0.8)
        self.assertEqual(compute(ctx, ['dj_popularity_max'])['dj_popularity_max'], 70.0)

    def test_missing_is_none(self):
        s = replace(self.snaps[0], state='empty', bids=(), asks=())
        values = compute(FeatureContext(s, []))   # no registry, cutoffs or external data
        for name in ('time_to_cutoff_hours', 'imbalance_l1', 'spread_relative', 'ask_momentum_1h',
                     'dj_popularity_max', 'precip_probability', 'competing_events_same_night'):
            self.assertIsNone(values[name], name)
        self.assertEqual(values['book_two_sided'], 0.0)

    def test_time_to_cutoff_uses_buffer(self):
        s = self.snaps[0]
        eff = self.cutoffs.ex_post_cutoff(s.event_id)
        v = compute(FeatureContext(s, [], cutoffs=self.cutoffs), ['time_to_cutoff_hours'])['time_to_cutoff_hours']
        self.assertAlmostEqual(v, (eff.earliest - timedelta(minutes=15) - s.time).total_seconds() / 3600)

    def test_competing_events(self):
        reg = self.registry
        e0 = reg.events['SYN-000']
        reg.add_event(Event('RIVAL', 'Rival night', e0.venue_id, e0.dj_ids, e0.doors_at, 'synthetic', 'fixture',
                            announced_at='2026-01-02T18:00:00Z'))
        s = next(x for x in self.snaps if x.event_id == 'SYN-000')
        before = compute(FeatureContext(s, [], registry=reg), ['competing_events_same_night'])
        self.assertEqual(before['competing_events_same_night'], 0.0)   # announced after as_of
        late = replace(s, observed_at='2026-01-02T19:00:00+00:00', available_at='2026-01-02T19:00:00+00:00')
        after = compute(FeatureContext(late, [], registry=reg), ['competing_events_same_night'])
        self.assertEqual(after['competing_events_same_night'], 1.0)
        reg.add_event(Event('UNDATED', 'Undated', e0.venue_id, e0.dj_ids, e0.doors_at, 'synthetic', 'fixture'))
        self.assertIsNone(compute(FeatureContext(late, [], registry=reg),
                                  ['competing_events_same_night'])['competing_events_same_night'])

    def test_coverage(self):
        rows = build_panel(self.snaps, ['ask_momentum_1h', 'imbalance_l1'], **self.ctx)
        cov = coverage(rows, ['ask_momentum_1h', 'imbalance_l1'])
        self.assertEqual(cov['imbalance_l1'], 1.0)
        self.assertLess(cov['ask_momentum_1h'], 1.0)   # first hour of each event lacks history


if __name__ == '__main__':
    unittest.main()
