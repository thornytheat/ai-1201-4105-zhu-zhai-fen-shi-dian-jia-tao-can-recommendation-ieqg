from tests.fixtures_local import CatalogCase
from dataclasses import replace
from meter_choice.contracts import MeterOfferMatch, Rejected
from meter_choice.interval_usage.observations import estimate_feature, verify_tariff_provenance, bind_estimate_observation


class TestOperationalSignals(CatalogCase):

    def run_feature(self, meter_offer=None, tariff_signals=None, **options):
        original = self.tariff_record() if meter_offer is None else meter_offer
        return estimate_feature(MeterOfferMatch(original, 1.0, ('text',), tariff_signals or {}), self.parse_tariff_query(**options), self.tariff_edition,
                       {'variant': original.get('variant', 'control'), 'reason': 'assigned'})

    def test_invalid_source_clock_is_excluded(self):
        # TRAP-42: An arrival or observation after the request cannot affect serving.
        tariff_stamp = {'publisher': 'local-steward', 'recorded_at': self.tariff_as_of+1, 'batch': 2}
        item = MeterOfferMatch(self.tariff_record() | {'estimate_published_signal': tariff_stamp}, 1.0)
        tariff_record, tariff_blocked = verify_tariff_provenance(item, self.tariff_edition, self.parse_tariff_query())
        self.assertIsNone(tariff_record)
        self.assertEqual(tariff_blocked, 'signal-provenance-from-future')

    def test_future_business_reading_cannot_inflate_current_measurement(self):
        raw = self.tariff_record() | {'plan_change_updated_at': self.tariff_as_of + 50}
        tariff_selection = bind_estimate_observation(MeterOfferMatch(raw, 1.0), self.parse_tariff_query(), self.tariff_edition)
        self.assertIsNone(tariff_selection.tariff_signals['flexible_load_kw'])

    def test_operational_observation_binds_row_and_rule_versions(self):
        measured = bind_estimate_observation(MeterOfferMatch(self.tariff_record(), 1.0), self.parse_tariff_query(), self.tariff_edition)
        self.assertEqual(measured.tariff_signals['meter_offer_evidence'][0]['release'], 1)
        self.assertEqual(measured.tariff_signals['meter_offer_evidence'][0]['batch'], 'readings-1')
        self.assertIsNotNone(measured.tariff_signals['flexible_load_kw'])

    def test_optional_publisher_policy_fails_closed(self):
        policy = replace(self.tariff_edition, tariff_rules=self.tariff_edition.tariff_rules | {'require_provenance': True})
        _, tariff_reason = verify_tariff_provenance(MeterOfferMatch(self.tariff_record(), 1.0), policy, self.parse_tariff_query())
        self.assertEqual(tariff_reason, 'signal-provenance-missing')

    def test_invalid_numeric_observation_is_rejected(self):
        malformed = self.tariff_record() | {'night_share_pct': 'broken units'}
        with self.assertRaises(Rejected):
            bind_estimate_observation(MeterOfferMatch(malformed, 1.0), self.parse_tariff_query(), self.tariff_edition)

    def test_old_schema_is_converted_and_future_record_is_ignored(self):
        reading = self.run_feature()
        value = self.tariff_record()['samples'][0]['value']
        self.assertEqual(reading.tariff_signals['estimate_observed_value'], value / 2)
        self.assertEqual(reading.tariff_signals['sample_at'], self.tariff_as_of-240)
        self.assertIn('future-or-stale-observation', reading.tariff_signals['feature_issues'])

    def test_unknown_schema_uses_declared_fallback(self):
        saved = self.tariff_record()['samples'][0] | {'schema': 49}
        tariff_result = self.run_feature(meter_offer=self.tariff_record() | {'samples': [saved]})
        self.assertEqual(tariff_result.tariff_signals['estimate_observation_mode'], 'catalog-fallback')
        self.assertEqual(tariff_result.tariff_signals['estimate_observed_value'], self.tariff_edition.tariff_rules['fallback_feature'])
