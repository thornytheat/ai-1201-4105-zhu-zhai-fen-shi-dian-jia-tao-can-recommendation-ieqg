from tests.fixtures_local import CatalogCase
from meter_choice.contracts import Rejected
from meter_choice.portal import MeterOfferDesk


class TestReleaseLedger(CatalogCase):

    def test_publications_advance_and_retry_is_idempotent(self):
        options = {'settings': {'review_note': 'verified by steward'}}
        once = self.amend_tariff(**options)
        repeated = self.amend_tariff(**options)
        self.assertEqual(once, repeated)
        self.assertEqual(self.portal.tariff_registry.current_tariff(), 2)

    def test_operation_key_cannot_describe_two_amendments(self):
        self.amend_tariff(tariff_rules={'review_note': 'first'})
        with self.assertRaisesRegex(Rejected, r'[Oo]peration|identifier|token'):
            self.amend_tariff(tariff_rules={'review_note': 'changed'})

    def test_release_restores_previous_postings(self):
        # TRAP-54: A historical edition must pair records with its own index.
        key = self.first['id']
        cue = 'backdated-phrase'
        self.amend_tariff(upsert=[self.first | {'meter_offer_terms': [cue]}])
        self.assertIn(key, self.portal.tariff_registry.tariff_snapshot().postings[cue])
        self.assertNotIn(cue, self.portal.tariff_registry.tariff_snapshot(1).postings)
        restore = self.portal.tariff_registry.rollback({'base': 2, 'to': 1, 'operation_id': 'restore-postings'})
        self.assertEqual(restore['revision'], 3)
        self.assertNotIn(cue, self.portal.tariff_registry.tariff_snapshot().postings)

    def test_permanent_withdrawal_survives_rollback(self):
        key = self.first['id']
        self.amend_tariff(ban=[key])
        self.portal.tariff_registry.rollback({'base': 2, 'to': 1, 'operation_id': 'restore-others'})
        self.assertNotIn(key, {meter_offer['id'] for meter_offer in self.portal.tariff_registry.tariff_snapshot().meter_offer_records})
        self.assertNotIn(key, {meter_offer['id'] for meter_offer in self.portal.tariff_registry.tariff_snapshot(1).meter_offer_records})

    def test_two_writers_cannot_both_advance_same_base(self):
        from concurrent.futures import ThreadPoolExecutor

        def write(name):
            try:
                return self.amend_tariff(operation_id=name, tariff_rules={'revision_writer': name})['revision']
            except Rejected as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            tariff_observed = set(pool.map(write, ('publisher-a', 'publisher-b')))
        self.assertEqual(tariff_observed, {2, 'stale-base'})

    def test_new_process_recovers_same_release_data(self):
        self.amend_tariff(tariff_rules={'verified': True})
        tariff_window = MeterOfferDesk(self.path).tariff_registry.tariff_snapshot()
        self.assertEqual(tariff_window.tariff_edition_id, 2)
        self.assertIs(tariff_window.tariff_rules['verified'], True)

    def test_bad_amendment_rolls_back_atomically(self):
        item = self.first | {'meter_offer_terms': ['removed marker']}
        with self.assertRaises(Rejected):
            self.amend_tariff(upsert=[item], tariff_rules={'meter_daily_demand_aliases': {'part 420': 'no-model'}})
        self.assertEqual(self.portal.tariff_registry.current_tariff(), 1)
        self.assertNotIn('removed', self.portal.tariff_registry.tariff_snapshot().postings)
