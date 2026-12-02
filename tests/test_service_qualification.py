from tests.fixtures_local import CatalogCase
from meter_choice.service_qualification.conditions import check_tariff_eligibility


class TestEligibility(CatalogCase):

    def evaluate_tariff(self, tariff_record=None, **tariff_changes):
        return check_tariff_eligibility(self.tariff_record() if tariff_record is None else tariff_record, self.parse_tariff_query(**tariff_changes), self.tariff_edition.tariff_rules)

    def test_effective_window_uses_exclusive_end(self):
        end = self.tariff_record()['meter_offer_live_until']
        self.assertEqual(self.evaluate_tariff(tariff_as_of=end).code, 'outside-effective-window')

    def test_missing_operational_state_never_defaults_open(self):
        broken = dict(self.tariff_record())
        del broken['tariff_state']
        self.assertEqual(self.evaluate_tariff(broken).code, 'malformed-state')

    def test_malformed_dates_are_masked_independently(self):
        # TRAP-44: The broken record cannot poison or pass the eligible set.
        tariff_match = self.tariff_record() | {'meter_offer_live_from': 'late'}
        self.assertEqual(self.evaluate_tariff(tariff_match).code, 'malformed-integer')
        self.assertTrue(self.evaluate_tariff().usable)

    def test_unexpected_area_does_not_pass(self):
        notice = self.tariff_record() | {'area': 'unserved'}
        self.assertEqual(self.evaluate_tariff(notice).code, 'out-of-area')

    def test_operator_hold_expires_at_upper_boundary(self):
        tariff_active = {'code': 'close-for-review', 'from': self.tariff_as_of-1, 'until': self.tariff_as_of+50}
        item = self.tariff_record() | {'meter_offer_holds': [tariff_active]}
        self.assertEqual(self.evaluate_tariff(item).code, 'operator-hold')
        self.assertTrue(self.evaluate_tariff(item, tariff_as_of=self.tariff_as_of+50).usable)

    def test_missing_required_clearance_is_visible_as_a_hold(self):
        tariff_query_value = self.parse_tariff_query()
        rule = self.tariff_edition.tariff_rules | {'clearance_version': 8}
        self.assertEqual(check_tariff_eligibility(self.tariff_record(), tariff_query_value, rule).code, 'clearance-version-unavailable')

    def test_domain_operational_rule(self):
        self.assertEqual(self.evaluate_tariff(self.tariff_record() | {'supported_profiles': []}).code, 'ineligible-meter-profile')
