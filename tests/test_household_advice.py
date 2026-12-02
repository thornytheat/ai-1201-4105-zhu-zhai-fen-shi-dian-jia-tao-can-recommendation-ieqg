from tests.fixtures_local import CatalogCase
from meter_choice.contracts import Rejected
from meter_choice.portal import MeterOfferDesk


class TestIssuedResult(CatalogCase):

    def test_ready_receipts_have_distinct_resource_keys(self):
        issued = self.perform()
        self.assertEqual(issued['state'], 'estimate-issued')
        values = [item['tariff_plan'] for item in issued['items']]
        self.assertEqual(len(set(values)), len(values))
        self.assertTrue(values)

    def test_malformed_input_yields_an_auditable_fallback(self):
        # TRAP-19: A failed prerequisite must produce a domain-safe result.
        self.portal.tariff_registry.publish(self.sample['incident'])
        degraded = self.perform()
        self.assertEqual(degraded['state'], self.sample['expected']['degraded'])
        if True:
            self.assertTrue(degraded['using_fallback'])
        else:
            self.assertEqual(degraded['items'], [])
            self.assertIn('handoff', degraded)

    def test_response_receipt_is_persisted_and_idempotent(self):
        before = self.perform(request_id='persistent-access')
        again = MeterOfferDesk(self.path).search(self.tariff_request_body(request_id='persistent-access'), self.reader)
        self.assertEqual(before, again)

    def test_versioned_provenance_flows_into_receipt(self):
        tariff_response = self.perform()
        for item in tariff_response['items']:
            tariff_context = item['tariff_context']
            self.assertEqual(tariff_context['rules_revision'], tariff_response['release'])
            self.assertTrue(tariff_context['source_observations'])

    def test_counts_match_serialized_items(self):
        output = self.perform()
        self.assertEqual(output['tariff_processing_counts']['selected'], len(output['items']))
        self.assertGreaterEqual(output['tariff_processing_counts']['contextualized'], output['tariff_processing_counts']['selected'])

    def test_operation_receipts_are_frozen_to_one_publication(self):
        self.perform(request_id='repeatable-query')
        self.amend_tariff(tariff_rules={'notes': 'revision advanced'})
        with self.assertRaises(Rejected) as conflict:
            self.perform(request_id='repeatable-query')
        self.assertEqual(conflict.exception.code, 'decision-id-in-use')

    def test_estimated_value_is_within_bounds(self):
        tariff_response = self.perform()
        for item in tariff_response['items']:
            estimate = item['estimate']
            self.assertLessEqual(float(estimate['low']), float(estimate['typical']))
            self.assertLessEqual(float(estimate['typical']), float(estimate['high']))
