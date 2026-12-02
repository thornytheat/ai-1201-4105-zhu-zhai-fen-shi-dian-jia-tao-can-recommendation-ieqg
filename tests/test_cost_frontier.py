from tests.fixtures_local import CatalogCase
from meter_choice.contracts import MeterOfferMatch
from meter_choice.meter_offer_index.service import retrieve_meter_offers
from meter_choice.service_qualification.service import screen_meter_offers, visible_meter_offers
from meter_choice.interval_usage.service import context_for_meter_offers
from meter_choice.cost_frontier.service import order_tariff_matches
from meter_choice.interval_usage.contracts import MeterOfferContext


class TestLiveSelection(CatalogCase):

    def ordered(self, **tariff_changes):
        instructions = self.parse_tariff_query(**tariff_changes)
        tariff_visible = visible_meter_offers(self.tariff_edition, instructions)[0]
        tariff_matches = retrieve_meter_offers(instructions, self.tariff_edition, tariff_visible)
        tariff_eligible = screen_meter_offers(tariff_matches.tariff_matches, instructions, self.tariff_edition.tariff_rules)
        quoted = context_for_meter_offers(tariff_eligible.tariff_eligible, instructions, self.tariff_edition, None)
        return order_tariff_matches(quoted, instructions, self.tariff_edition.tariff_rules)

    def test_default_order_is_nonempty_and_unique(self):
        selected = self.ordered()
        self.assertTrue(selected.found)
        self.assertEqual(len(selected.found), len({tariff_match.key for tariff_match in selected.found}))

    def test_irrelevant_numeric_outlier_does_not_propagate(self):
        # TRAP-32: Invalid floating-point scores cannot enter ordering or JSON.
        tariff_matches = MeterOfferContext((MeterOfferMatch(self.tariff_record(), float('nan')),), {})
        tariff_outcome = order_tariff_matches(tariff_matches, self.parse_tariff_query(), self.tariff_edition.tariff_rules)
        self.assertFalse(tariff_outcome.found)
        self.assertEqual(tariff_outcome.holds['invalid-relevance'], 1)

    def test_empty_candidates_preserve_route_metadata(self):
        state = MeterOfferContext((), {}, {'variant': 'control'})
        tariff_result = order_tariff_matches(state, self.parse_tariff_query(), self.tariff_edition.tariff_rules)
        self.assertEqual(tariff_result.route, {'variant': 'control'})
        self.assertFalse(tariff_result.found)

    def test_request_floor_can_disqualify_results(self):
        state = self.ordered(options={'minimum_relevance': 100_000})
        self.assertFalse(state.found)
        self.assertIn('insufficient-relevance', state.holds)

    def test_output_order_is_stable_across_identical_requests(self):
        original = self.ordered()
        another = self.ordered()
        self.assertEqual([tariff_match.key for tariff_match in original.found], [tariff_match.key for tariff_match in another.found])

    def test_selected_items_are_traceable_to_scored_candidates(self):
        selected = self.ordered()
        for tariff_result in selected.found:
            self.assertIsInstance(tariff_result.tariff_signals['estimate_priority_score'], float)
            self.assertGreater(tariff_result.meter_offer['_revision'], 0)

    def test_preference_changes_actual_business_selection(self):
        tariff_changes = {'budget_limit': 1}
        self.assertIn('household-budget-or-lock-in', self.ordered(options=tariff_changes).holds)
