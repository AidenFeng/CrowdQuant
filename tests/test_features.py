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
        values = compute(FeatureContext(s, []), list(FEATURES), allow_unversioned=True)   # no registry/cutoffs/external
        for name in ('time_to_cutoff_hours', 'imbalance_l1', 'spread_relative', 'ask_momentum_1h',
                     'dj_popularity_max', 'precip_probability', 'competing_events_same_night'):
            self.assertIsNone(values[name], name)
        self.assertEqual(values['book_two_sided'], 0.0)

    def test_time_to_cutoff_uses_buffer(self):
        s = self.snaps[0]
        eff = self.cutoffs.ex_post_cutoff(s.event_id, tier_id=s.tier_id)
        v = compute(FeatureContext(s, [], cutoffs=self.cutoffs), ['time_to_cutoff_hours'])['time_to_cutoff_hours']
        self.assertAlmostEqual(v, (eff.earliest - timedelta(minutes=15) - s.time).total_seconds() / 3600)

    def test_competing_events(self):
        reg = self.registry
        e0 = reg.events['SYN-000']
        reg.add_event(Event('RIVAL', 'Rival night', e0.venue_id, e0.dj_ids, e0.doors_at, 'synthetic', 'fixture',
                            announced_at='2026-01-02T18:00:00Z'))
        s = next(x for x in self.snaps if x.event_id == 'SYN-000')
        before = compute(FeatureContext(s, [], registry=reg), ['competing_events_same_night'], allow_unversioned=True)
        self.assertEqual(before['competing_events_same_night'], 0.0)   # announced after as_of
        late = replace(s, observed_at='2026-01-02T19:00:00+00:00', available_at='2026-01-02T19:00:00+00:00')
        after = compute(FeatureContext(late, [], registry=reg), ['competing_events_same_night'],
                        allow_unversioned=True)
        self.assertEqual(after['competing_events_same_night'], 1.0)
        reg.add_event(Event('UNDATED', 'Undated', e0.venue_id, e0.dj_ids, e0.doors_at, 'synthetic', 'fixture'))
        undated = compute(FeatureContext(late, [], registry=reg), ['competing_events_same_night'],
                          allow_unversioned=True)
        self.assertIsNone(undated['competing_events_same_night'])

    def test_coverage(self):
        rows = build_panel(self.snaps, ['ask_momentum_1h', 'imbalance_l1'], **self.ctx)
        cov = coverage(rows, ['ask_momentum_1h', 'imbalance_l1'])
        self.assertEqual(cov['imbalance_l1'], 1.0)
        self.assertLess(cov['ask_momentum_1h'], 1.0)   # first hour of each event lacks history


class PointInTimeAdversarialTests(unittest.TestCase):
    """PR-19 validation A-2, A-3, C-8: the no-lookahead check must see every input, not only snapshots."""

    def setUp(self):
        from crowdquant.cutoffs import CutoffEvidence, CutoffRegistry
        adapter = SyntheticAdapter(3)
        self.snaps = adapter.collect()
        self.registry, base = synthetic_world(adapter.quotes)
        records = list(base.records.values())
        e0 = [x for x in self.snaps if x.event_id == 'SYN-000']
        mid, true_cut = e0[len(e0) // 2], base.ex_post_cutoff('SYN-000', tier_id='GA')
        moved = (true_cut.earliest - timedelta(hours=2)).isoformat()
        records.append(CutoffEvidence('rev-000', 'SYN-000', 'platform_trading_close', mid.available_at, 'fixture',
                                      'synthetic', 'high', value_at=moved, supersedes='syn-SYN-000'))
        e1 = [x for x in self.snaps if x.event_id == 'SYN-001']
        records.append(CutoffEvidence('int-001', 'SYN-001', 'provider_transfer_close', e1[-1].available_at,
                                      'fixture', 'synthetic', 'medium', last_open_at=e1[-10].available_at,
                                      first_closed_at=e1[-1].available_at))
        records.append(CutoffEvidence('vip-001', 'SYN-001', 'platform_trading_close', e1[5].available_at, 'fixture',
                                      'synthetic', 'medium', value_at=e1[20].available_at, tier_id='VIP'))
        self.records = records
        self.cutoffs = CutoffRegistry(records)
        self.ext = [ExternalObservation('event', e.event_id, 'precip_probability', v, t, 'fixture', 'synthetic',
                                        effective_at=e.doors_at)
                    for e in self.registry.events.values()
                    for v, t in ((0.1, e0[3].available_at), (0.9, e0[30].available_at))]

    def known_by(self, t):
        from crowdquant.cutoffs import CutoffRegistry
        from crowdquant.evidence import parse_ts
        cut = CutoffRegistry([r for r in self.records if r.known_at <= t])
        ext = ExternalFeatureStore([o for o in self.ext if parse_ts(o.available_at) <= t])
        return dict(registry=self.registry, cutoffs=cut, external=ext)

    def leaks(self, names=None):
        full = build_panel(self.snaps, names, registry=self.registry, cutoffs=self.cutoffs,
                           external=ExternalFeatureStore(self.ext))
        bad = []
        for row, s in zip(full, sorted(self.snaps, key=lambda s: (s.time, s.key))):
            past = [h for h in self.snaps if h.key == s.key and h.time < s.time]
            pit = compute(FeatureContext(s, past, **self.known_by(s.time)), names)
            if any(row[k] != v for k, v in pit.items()):
                bad.append(s.available_at)
        return bad

    def test_default_features_are_point_in_time(self):
        self.assertEqual(self.leaks(), [])

    def test_negative_control_ex_post_leak_is_detected(self):
        from crowdquant.features import feature, FEATURES as REG

        @feature('leaky_time_to_cutoff', 'time', 'Negative control: uses ex-post cutoff.', ('H011',))
        def _leaky(ctx):
            eff = ctx.cutoffs.ex_post_cutoff(ctx.snapshot.event_id, tier_id=ctx.snapshot.tier_id)
            return None if eff is None else (eff.earliest - ctx.as_of).total_seconds() / 3600
        try:
            self.assertTrue(self.leaks(['leaky_time_to_cutoff']))
        finally:
            del REG['leaky_time_to_cutoff']

    def test_unversioned_registry_features_are_excluded_by_default(self):
        from crowdquant.features import default_features
        self.assertNotIn('time_to_doors_hours', default_features())
        self.assertNotIn('competing_events_same_night', default_features())
        with self.assertRaises(ValueError):
            build_panel(self.snaps, ['time_to_doors_hours'], registry=self.registry)

    def test_synthetic_inputs_refused_in_empirical_panel(self):
        real = [replace(s, evidence_class='authorized_import', source='import') for s in self.snaps[:5]]
        with self.assertRaises(ValueError):
            build_panel(real, external=ExternalFeatureStore(self.ext))
        with self.assertRaises(ValueError):
            build_panel(real, cutoffs=self.cutoffs)
        with self.assertRaises(ValueError):
            ExternalFeatureStore([self.ext[0], replace(self.ext[1], evidence_class='authorized_import')])


if __name__ == '__main__':
    unittest.main()
