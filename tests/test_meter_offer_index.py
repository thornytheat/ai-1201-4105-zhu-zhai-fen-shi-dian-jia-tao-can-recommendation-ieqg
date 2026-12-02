from tests.fixtures_local import CatalogCase
from dataclasses import replace
from meter_choice.contracts import Rejected
from meter_choice.meter_offer_index.service import index_meter_offer, retrieve_meter_offers
from meter_choice.service_qualification.service import visible_meter_offers


class TestRetrieval(CatalogCase):

    def gathered(self, **tariff_changes):
        plan = self.parse_tariff_query(**tariff_changes)
        return retrieve_meter_offers(plan, self.tariff_edition, visible_meter_offers(self.tariff_edition, plan)[0]).tariff_matches

    def test_query_returns_candidates_with_recall_channels(self):
        tariff_matches = self.gathered()
        self.assertTrue(tariff_matches)
        self.assertTrue(all(tariff_option.tariff_channels for tariff_option in tariff_matches))

    def test_permuting_visible_records_keeps_same_order(self):
        # TRAP-53: Result order must be invariant to source batch order.
        plan = self.parse_tariff_query()
        tariff_visible = visible_meter_offers(self.tariff_edition, plan)[0]
        normal = retrieve_meter_offers(plan, self.tariff_edition, tariff_visible)
        permuted = retrieve_meter_offers(plan, self.tariff_edition, tariff_visible[::-1])
        self.assertEqual([(tariff_match.key, tariff_match.tariff_score) for tariff_match in normal.tariff_matches], [(tariff_match.key, tariff_match.tariff_score) for tariff_match in permuted.tariff_matches])

    def test_index_drops_invalid_index_fields_but_keeps_other_terms(self):
        source = self.first | {'meter_offer_terms': ['Abert', None, 13], 'text': 'Abert'}
        self.assertEqual(index_meter_offer(source)['abert'], 2)

    def test_out_of_catalog_supply_source_is_rejected(self):
        with self.assertRaises(Rejected) as fault:
            self.gathered(options={'service_contract_filter': ['not-on-register']})
        self.assertEqual(fault.exception.code, 'unregistered-tariff-origin')

    def test_invalid_recall_capacity_cannot_silently_hide_candidates(self):
        instructions = self.parse_tariff_query()
        invalid = replace(self.tariff_edition, tariff_rules=self.tariff_edition.tariff_rules | {'recall_limit': 0})
        with self.assertRaises(Rejected):
            retrieve_meter_offers(instructions, invalid, visible_meter_offers(self.tariff_edition, instructions)[0])

    def test_query_with_no_hits_has_no_arbitrary_fallback_candidate(self):
        self.assertFalse(self.gathered(tariff_query_value='cobaltbramble'))

    def test_model_codes_cannot_be_replaced_by_overlapping_keywords(self):
        self.assertFalse(self.gathered(tariff_query_value='time of use' + ' 9000abc'))
