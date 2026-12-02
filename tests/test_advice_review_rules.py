"""M8 旧建议单复核回归：身份越权、预算闸门、并发唯一、换版省钱与住户确认。

这些用例逐条对应业务约定：

- 借用其他经办人的单号 -> 403 slip-handler-mismatch，不得续办；
- 现价估费上界超过原单预算 -> tier-budget-exceeded，该档位不能续办；
- 同一张旧单并发复核 -> 幂等落账，最多一份建议单生效；
- 目录换版后原档价格不变 -> 可照原条件沿用；新档更省钱 -> 换发待确认；
- 住户确认后换发单才成为本次有效建议单，复核结果始终给出唯一 effective_advice。
"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import json
import os
import subprocess
import sys
import unittest

from meter_choice.contracts import MeterOfferReader, Rejected
from meter_choice.portal import MeterOfferDesk
from meter_choice.server import Credentials, make_server
from meter_choice.advice_review.demo import run_review_demo

ROOT = Path(__file__).resolve().parents[1]
REVIEW_SAMPLE = ROOT / 'sample_data' / 'review_case.json'

AT = 1796100100
REVIEW_AT = 1796100100
CONFIRM_AT = 1796100300

RULES = {
    'estimate_unit': 'CNY',
    'feature_unit': 'kWh',
    'feature_schema': 2,
    'feature_migrations': {'1': {'multiplier': 0.5, 'target': 2}},
    'native_error': 2,
    'converted_error': 5,
    'fallback_error': 12,
    'fallback_feature': 32,
    'maximum_sample_age': 900,
    'meter_default': 'smart',
    'meter_coverage': ['smart', 'analog'],
    'interval_profiles': ['interval'],
    'estimate_handoff_directory': {'default': {'action': 'Review.', 'team': 'Desk'}},
}


def observation(value=20, at=1796099880):
    return {'at': at, 'received_at': at + 2, 'schema': 2, 'value': value}


def tariff_row(plan_id, fixed_fee, usage_fee, *, revision_stamp=1796099930,
               samples=None, requires_interval=False, residential=True,
               area='smart', commitment=60):
    return {
        'id': plan_id,
        'tariff_caption': plan_id,
        'area': area,
        'residential': residential,
        'tariff_state': 'open',
        'meter_offer_live_from': 1796013600,
        'meter_offer_live_until': 1796121600,
        'fixed_fee': fixed_fee,
        'usage_fee': usage_fee,
        'commitment_days': commitment,
        'contract_capacity': 120,
        'requires_interval_meter': requires_interval,
        'allows_switch': True,
        'supported_profiles': ['basic', 'interval'],
        'meter_offer_terms': ['time of use', 'tou'],
        'meter_offer_facets': ['time of use', 'accessible'],
        'meter_offer_group': 'review-fixture',
        'meter_offer_publisher': 'operations',
        'service_contract': 'meter_choice-office',
        'price_notice': 'field-log',
        'night_share_pct': 50.0,
        'daily_offpeak_hours': 8.0,
        'demand_band_kw': 16.0,
        'account_review_days': 4.0,
        'default_walk_m': 145,
        'location': [125, 35],
        'plan_change_batch': 'readings-1',
        'plan_change_updated_at': revision_stamp,
        'samples': samples or [observation()],
    }


OLD_PLAN = 'evening-shift'
NEW_PLAN = 'night-owl-saver'
OLD_UPPER = '13.92'
NEW_UPPER = '8.96'


class AdviceReviewCase(unittest.TestCase):
    def setUp(self):
        self._temp = TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.path = Path(self._temp.name) / 'review-state.json'
        self.desk = MeterOfferDesk(self.path)
        self.lin = MeterOfferReader('advisor-lin', ('public',))
        self.chen = MeterOfferReader('advisor-chen', ('public',))
        self.public = MeterOfferReader('public', ('public',))
        self.desk.tariff_registry.publish({
            'base': 0, 'operation_id': 'review-init', 'settings': RULES,
            'upsert': [tariff_row(OLD_PLAN, 6, 0.36, requires_interval=True)],
        })

    def publish_version_change(self):
        # 换版只新增更省钱的新档；原档不重发，行版本与价格条款保持不变。
        return self.desk.tariff_registry.publish({
            'base': 1, 'operation_id': 'review-version-2',
            'upsert': [tariff_row(NEW_PLAN, 5, 0.18, revision_stamp=1796099900,
                                  requires_interval=False, commitment=30)],
        })

    def register_slip(self, slip_id='SLIP-OLD', *, as_subject='advisor-lin',
                      plan=OLD_PLAN, budget='20.00', row_version=1,
                      request_id=None, options=None, at=1796099800):
        actor = MeterOfferReader(as_subject, ('public',))
        body = {
            'request_id': request_id or f'reg-{slip_id}',
            'slip_id': slip_id,
            'plan': plan,
            'row_version': row_version,
            'budget': budget,
            'query': 'tou',
            'options': options or {'meter': 'smart', 'profile': 'interval'},
            'at': at,
            'issued_at': at,
            'resident_id': 'household-7',
        }
        outcome = self.desk.register_advice_slip(body, actor)
        return body, outcome, actor

    def review_body(self, slip_id='SLIP-OLD', *, request_id='review-1', at=REVIEW_AT,
                    action=None, **extra):
        body = {'request_id': request_id, 'slip_id': slip_id, 'at': at}
        if action is not None:
            body['action'] = action
        body.update(extra)
        return body

    def review(self, body, actor=None):
        return self.desk.review_advice(body, actor or self.lin)

    def persisted_book(self):
        return json.loads(self.path.read_text(encoding='utf-8'))


class TestSlipRegistration(AdviceReviewCase):
    def test_registration_stamps_server_side_handler_and_receipt(self):
        _, outcome, _ = self.register_slip('SLIP-A')
        self.assertEqual(outcome['state'], 'advice-slip-registered')
        self.assertEqual(outcome['slip']['handler'], 'advisor-lin')
        self.assertEqual(outcome['slip']['status'], 'active')
        self.assertTrue(outcome['slip_receipt'])
        book = self.persisted_book()
        self.assertIn('SLIP-A', book['advice_slips'])
        self.assertEqual(book['advice_slips']['SLIP-A']['principal'], self.lin.owner_key)

    def test_identical_registration_is_idempotent_across_reopen(self):
        body, first, _ = self.register_slip('SLIP-REPEAT', request_id='reg-repeat')
        reopened = MeterOfferDesk(self.path)
        second = reopened.register_advice_slip(body, self.lin)
        self.assertTrue(second['replayed'])
        self.assertEqual(first['slip_receipt'], second['slip_receipt'])
        self.assertEqual(len(self.persisted_book()['advice_slips']), 1)

    def test_same_slip_number_under_another_identity_conflicts(self):
        self.register_slip('SLIP-TAKEN', as_subject='advisor-lin')
        body = {'request_id': 'reg-chen', 'slip_id': 'SLIP-TAKEN', 'plan': OLD_PLAN,
                'budget': '20.00', 'at': 1796099800}
        with self.assertRaises(Rejected) as caught:
            self.desk.register_advice_slip(body, self.chen)
        self.assertEqual(caught.exception.code, 'advice-slip-id-in-use')
        self.assertEqual(caught.exception.status, 409)

    def test_registration_unknown_plan_row_is_404(self):
        body = {'request_id': 'reg-bad', 'slip_id': 'SLIP-BAD', 'plan': 'ghost-plan',
                'budget': '20.00', 'row_version': 1, 'at': 1796099800}
        with self.assertRaises(Rejected) as caught:
            self.desk.register_advice_slip(body, self.lin)
        self.assertEqual(caught.exception.code, 'unknown-plan-row')
        self.assertEqual(caught.exception.status, 404)


class TestReviewAuthorization(AdviceReviewCase):
    def test_borrowing_other_handlers_slip_is_forbidden(self):
        self.register_slip('SLIP-LIN', as_subject='advisor-lin')
        with self.assertRaises(Rejected) as caught:
            self.review(self.review_body('SLIP-LIN', request_id='review-chen'), self.chen)
        self.assertEqual(caught.exception.code, 'slip-handler-mismatch')
        self.assertEqual(caught.exception.status, 403)
        # 越权复核不得留下生效单或复核记录。
        book = self.persisted_book()
        self.assertEqual(book['advice_reviews'], {})
        self.assertEqual(book['advice_slips']['SLIP-LIN']['status'], 'active')

    def test_unknown_slip_is_404(self):
        with self.assertRaises(Rejected) as caught:
            self.review(self.review_body('SLIP-MISSING'))
        self.assertEqual(caught.exception.code, 'unknown-advice-slip')
        self.assertEqual(caught.exception.status, 404)

    def test_admin_operator_may_review_any_handlers_slip(self):
        self.register_slip('SLIP-LIN', as_subject='advisor-lin')
        operator = MeterOfferReader('catalog-publisher', ('public',), True)
        result = self.review(self.review_body('SLIP-LIN', request_id='review-admin'), operator)
        self.assertEqual(result['state'], 'original-slip-effective')
        self.assertEqual(result['effective_advice']['slip_id'], 'SLIP-LIN')


class TestBudgetGate(AdviceReviewCase):
    def test_current_upper_above_budget_blocks_that_tier(self):
        self.register_slip('SLIP-TIGHT', budget='13.00')
        self.publish_version_change()
        result = self.review(self.review_body('SLIP-TIGHT', request_id='review-tight'))
        self.assertEqual(result['state'], 'tier-budget-exceeded')
        self.assertIsNone(result['effective_advice'])
        self.assertEqual(result['current_upper_bill'], OLD_UPPER)
        self.assertFalse(result['budget_check']['within_budget'])
        self.assertEqual(result['budget_check']['excess'], '0.92')
        self.assertEqual(result['blocked']['reason'], 'upper-bill-exceeds-budget')
        self.assertEqual(
            self.persisted_book()['advice_slips']['SLIP-TIGHT']['status'], 'review-blocked'
        )

    def test_budget_equal_to_upper_bound_still_continues(self):
        self.register_slip('SLIP-EDGE', budget=OLD_UPPER)
        result = self.review(self.review_body('SLIP-EDGE', request_id='review-edge'))
        self.assertEqual(result['state'], 'original-slip-effective')
        self.assertTrue(result['budget_check']['within_budget'])
        self.assertEqual(result['budget_check']['excess'], '0.00')

    def test_budget_check_uses_current_prices_after_version_change(self):
        # 原档价格未变；即使换版，现价上界仍由当前行价格与最新观测重估。
        self.register_slip('SLIP-OK', budget='20.00')
        self.publish_version_change()
        result = self.review(self.review_body('SLIP-OK', request_id='review-current'))
        self.assertEqual(result['current_estimate']['high'], OLD_UPPER)
        self.assertTrue(result['price_unchanged'])
        self.assertEqual(result['original_terms']['current_row_version'], 1)
        self.assertEqual(result['original_terms']['row_version'], 1)


class TestContinueOriginal(AdviceReviewCase):
    def test_original_slip_is_effective_under_negotiated_terms(self):
        self.register_slip('SLIP-OLD', budget='20.00')
        self.publish_version_change()
        result = self.review(self.review_body('SLIP-OLD', request_id='review-continue'))
        self.assertEqual(result['state'], 'original-slip-effective')
        effective = result['effective_advice']
        self.assertEqual(effective['slip_id'], 'SLIP-OLD')
        self.assertEqual(effective['status'], 'effective')
        self.assertEqual(effective['plan'], OLD_PLAN)
        self.assertEqual(effective['row_version'], 1)
        self.assertEqual(effective['price_terms'], {'fixed_fee': '6.00', 'usage_fee': '0.36'})
        self.assertEqual(result['continuation']['mode'], 'original-slip')
        self.assertTrue(result['continuation']['price_unchanged'])
        # 换版后出现更省钱的新档，作为换发选项给出。
        option = result['reissue_option']
        self.assertEqual(option['plan'], NEW_PLAN)
        self.assertEqual(option['upper_bill_estimate'], NEW_UPPER)
        self.assertEqual(option['savings_vs_original_upper'], '4.96')
        self.assertTrue(option['requires_resident_confirmation'])
        plans = {item['plan']: item for item in result['alternatives']}
        self.assertEqual(plans[NEW_PLAN]['upper_bill_estimate'], NEW_UPPER)
        self.assertEqual(plans[OLD_PLAN]['upper_bill_estimate'], OLD_UPPER)
        # 结果始终携带本次有效的建议单别名。
        self.assertIs(result['effective_slip'], result['effective_advice'])
        self.assertIs(result['valid_advice'], result['effective_advice'])
        self.assertTrue(result['review_receipt'])

    def test_review_result_is_persisted_and_idempotent_across_reopen(self):
        self.register_slip('SLIP-PERSIST', budget='20.00')
        body = self.review_body('SLIP-PERSIST', request_id='review-persist')
        first = self.review(body)
        reopened = MeterOfferDesk(self.path)
        second = reopened.review_advice(body, self.lin)
        self.assertEqual(first, second)
        book = self.persisted_book()
        self.assertEqual(len(book['advice_reviews']), 1)

    def test_same_review_id_with_different_payload_conflicts_409(self):
        self.register_slip('SLIP-DUP', budget='20.00')
        self.review(self.review_body('SLIP-DUP', request_id='same-review'))
        changed = self.review_body('SLIP-DUP', request_id='same-review', at=REVIEW_AT + 10)
        with self.assertRaises(Rejected) as caught:
            self.review(changed)
        self.assertEqual(caught.exception.code, 'review-id-in-use')
        self.assertEqual(caught.exception.status, 409)


class TestReissueConfirmation(AdviceReviewCase):
    def test_reissue_needs_confirmation_then_becomes_effective(self):
        self.register_slip('SLIP-R', budget='20.00')
        self.publish_version_change()

        pending = self.review(self.review_body(
            'SLIP-R', request_id='review-reissue', action='reissue', at=1796100200))
        self.assertEqual(pending['state'], 'reissue-awaiting-confirmation')
        self.assertEqual(pending['pending_reissue']['slip_id'], 'SLIP-R-R1')
        self.assertEqual(pending['pending_reissue']['status'], 'awaiting-confirmation')
        # 未确认前，本次有效的仍是原单。
        self.assertEqual(pending['effective_advice']['slip_id'], 'SLIP-R')
        self.assertEqual(pending['effective_advice']['status'], 'effective')
        book = self.persisted_book()
        self.assertEqual(book['advice_slips']['SLIP-R']['current_reissue_id'], 'SLIP-R-R1')
        self.assertEqual(book['advice_slips']['SLIP-R-R1']['plan'], NEW_PLAN)

        # 缺少住户同意凭据不得确认。
        with self.assertRaises(Rejected) as caught:
            self.desk.confirm_advice_reissue(
                {'request_id': 'confirm-no-consent', 'slip_id': 'SLIP-R-R1',
                 'at': CONFIRM_AT, 'resident_confirmed': False}, self.lin)
        self.assertEqual(caught.exception.code, 'resident-confirmation-required')
        self.assertEqual(caught.exception.status, 422)

        confirmed = self.desk.confirm_advice_reissue({
            'request_id': 'confirm-r1', 'slip_id': 'SLIP-R-R1', 'at': CONFIRM_AT,
            'resident_confirmed': True, 'resident_id': 'household-7', 'channel': 'counter',
        }, self.lin)
        self.assertEqual(confirmed['state'], 'advice-reissue-confirmed')
        self.assertEqual(confirmed['effective_advice']['slip_id'], 'SLIP-R-R1')
        self.assertEqual(confirmed['effective_advice']['status'], 'effective')
        self.assertEqual(confirmed['previous_slip']['status'], 'superseded')
        book = self.persisted_book()
        self.assertEqual(book['advice_slips']['SLIP-R']['status'], 'superseded')
        self.assertEqual(book['advice_slips']['SLIP-R-R1']['confirmed_at'], CONFIRM_AT)

        # 重复确认（新标识）保持同一张有效换发单，不产生第二张。
        again = self.desk.confirm_advice_reissue({
            'request_id': 'confirm-r1-again', 'slip_id': 'SLIP-R-R1', 'at': CONFIRM_AT + 5,
            'resident_confirmed': True}, self.lin)
        self.assertEqual(again['state'], 'reissue-effective')
        self.assertTrue(again['replayed_confirmation'])
        self.assertEqual(again['effective_advice']['slip_id'], 'SLIP-R-R1')
        self.assertEqual(len(self.persisted_book()['advice_slips']), 2)

    def test_reissue_with_resident_confirmation_in_review_is_directly_effective(self):
        self.register_slip('SLIP-DIRECT', budget='20.00')
        self.publish_version_change()
        result = self.review(self.review_body(
            'SLIP-DIRECT', request_id='review-direct', action='reissue',
            resident_confirmation={'confirmed': True, 'at': CONFIRM_AT,
                                   'resident_id': 'household-7', 'channel': 'web'}))
        self.assertEqual(result['state'], 'reissue-effective')
        self.assertEqual(result['effective_advice']['slip_id'], 'SLIP-DIRECT-R1')
        self.assertEqual(result['effective_advice']['status'], 'effective')
        self.assertIsNone(result['pending_reissue'])
        self.assertEqual(self.persisted_book()['advice_slips']['SLIP-DIRECT']['status'], 'superseded')

    def test_other_handler_cannot_confirm_reissue(self):
        self.register_slip('SLIP-X', as_subject='advisor-lin', budget='20.00')
        self.publish_version_change()
        self.review(self.review_body('SLIP-X', request_id='review-x', action='reissue'))
        with self.assertRaises(Rejected) as caught:
            self.desk.confirm_advice_reissue({
                'request_id': 'confirm-chen-x', 'slip_id': 'SLIP-X-R1', 'at': CONFIRM_AT,
                'resident_confirmed': True}, self.chen)
        self.assertEqual(caught.exception.code, 'slip-handler-mismatch')
        self.assertEqual(caught.exception.status, 403)

    def test_re_reviewing_superseded_old_slip_converges_to_new_effective_slip(self):
        self.register_slip('SLIP-DONE', budget='20.00')
        self.publish_version_change()
        self.review(self.review_body('SLIP-DONE', request_id='review-done-reissue',
                                     action='reissue', at=1796100200))
        self.desk.confirm_advice_reissue({
            'request_id': 'confirm-done', 'slip_id': 'SLIP-DONE-R1', 'at': CONFIRM_AT,
            'resident_confirmed': True}, self.lin)
        # 换发已生效后，再次拿旧单来复核（默认沿用意图）也必须指向新单。
        again = self.review(self.review_body('SLIP-DONE', request_id='review-done-again',
                                             at=CONFIRM_AT + 10))
        self.assertEqual(again['state'], 'reissue-effective')
        self.assertTrue(again['converged_to_effective_reissue'])
        self.assertEqual(again['effective_advice']['slip_id'], 'SLIP-DONE-R1')
        book = self.persisted_book()
        self.assertEqual(book['advice_slips']['SLIP-DONE']['status'], 'superseded')
        self.assertEqual(book['advice_slips']['SLIP-DONE-R1']['status'], 'effective')
        self.assertEqual(len(book['advice_slips']), 2)


class TestConcurrency(AdviceReviewCase):
    def test_concurrent_reviews_same_request_share_one_result(self):
        self.register_slip('SLIP-CONC', budget='20.00')
        self.publish_version_change()
        body = self.review_body('SLIP-CONC', request_id='conc-review-1', action='reissue',
                                at=1796100200)
        with ThreadPoolExecutor(max_workers=4) as workers:
            results = list(workers.map(lambda _: self.review(body), range(4)))
        self.assertEqual(len({json.dumps(r, sort_keys=True, ensure_ascii=False) for r in results}), 1)
        self.assertEqual(results[0]['state'], 'reissue-awaiting-confirmation')
        self.assertEqual(results[0]['pending_reissue']['slip_id'], 'SLIP-CONC-R1')
        book = self.persisted_book()
        self.assertEqual(len(book['advice_reviews']), 1)
        self.assertEqual(set(book['advice_slips']), {'SLIP-CONC', 'SLIP-CONC-R1'})

    def test_concurrent_distinct_reviews_converge_on_one_reissue_slip(self):
        self.register_slip('SLIP-THR', budget='20.00')
        self.publish_version_change()

        def one(index):
            body = self.review_body('SLIP-THR', request_id=f'thr-review-{index}',
                                    action='reissue', at=1796100200 + index)
            return self.review(body)

        with ThreadPoolExecutor(max_workers=6) as workers:
            results = list(workers.map(one, range(6)))
        for result in results:
            self.assertEqual(result['state'], 'reissue-awaiting-confirmation')
            self.assertEqual(result['pending_reissue']['slip_id'], 'SLIP-THR-R1')
        book = self.persisted_book()
        self.assertEqual(set(book['advice_slips']), {'SLIP-THR', 'SLIP-THR-R1'})
        self.assertEqual(book['advice_slips']['SLIP-THR']['current_reissue_id'], 'SLIP-THR-R1')
        self.assertEqual(len(book['advice_reviews']), 6)


class TestReviewHttp(AdviceReviewCase):
    def setUp(self):
        super().setUp()
        authority = Credentials('operator-key', (
            ('lin-token', MeterOfferReader('advisor-lin', ('public',))),
            ('chen-token', MeterOfferReader('advisor-chen', ('public',))),
        ))
        self.http = make_server(self.desk, credentials=authority)
        thread = Thread(target=self.http.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.origin = f'http://127.0.0.1:{self.http.server_port}'

    def call(self, path, data=None, credential=None):
        headers = {'Content-Type': 'application/json'} if data is not None else {}
        if credential:
            headers['Authorization'] = 'Bearer ' + credential
        payload = None if data is None else json.dumps(data).encode()
        request = Request(self.origin + path, data=payload, headers=headers)
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def test_routes_list_review_endpoints(self):
        status, inventory = self.call('/routes')
        self.assertEqual(status, 200)
        for path in ('/api/advice/slips', '/api/advice/reviews', '/api/advice/confirmations'):
            self.assertIn(path, inventory['routes']['POST'])

    def test_http_owner_review_and_alias_route(self):
        self.register_slip('SLIP-HTTP', as_subject='advisor-lin', budget='20.00')
        self.publish_version_change()
        body = self.review_body('SLIP-HTTP', request_id='http-review-1')
        status, result = self.call('/api/advice/reviews', body, 'lin-token')
        self.assertEqual(status, 200)
        self.assertEqual(result['state'], 'original-slip-effective')
        self.assertEqual(result['effective_advice']['slip_id'], 'SLIP-HTTP')
        # 别名路径指向同一复核服务。
        alias_body = self.review_body('SLIP-HTTP', request_id='http-review-alias')
        status, alias_result = self.call('/api/advice/review', alias_body, 'lin-token')
        self.assertEqual(status, 200)
        self.assertEqual(alias_result['state'], 'original-slip-effective')

    def test_http_borrowed_slip_returns_structured_403(self):
        self.register_slip('SLIP-LIN', as_subject='advisor-lin', budget='20.00')
        body = self.review_body('SLIP-LIN', request_id='http-chen-borrow')
        status, denied = self.call('/api/advice/reviews', body, 'chen-token')
        self.assertEqual((status, denied['error']), (403, 'slip-handler-mismatch'))

    def test_http_concurrent_reviews_share_one_effective_result(self):
        self.register_slip('SLIP-HTTP-CONC', as_subject='advisor-lin', budget='20.00')
        self.publish_version_change()
        body = self.review_body('SLIP-HTTP-CONC', request_id='http-conc-1',
                                action='reissue', at=1796100200)
        with ThreadPoolExecutor(max_workers=4) as workers:
            replies = list(workers.map(
                lambda _: self.call('/api/advice/reviews', body, 'lin-token'), range(4)))
        self.assertEqual([status for status, _ in replies], [200, 200, 200, 200])
        self.assertEqual(len({json.dumps(payload, sort_keys=True) for _, payload in replies}), 1)
        self.assertEqual(replies[0][1]['pending_reissue']['slip_id'], 'SLIP-HTTP-CONC-R1')
        book = self.persisted_book()
        self.assertEqual(set(book['advice_slips']),
                         {'SLIP-HTTP-CONC', 'SLIP-HTTP-CONC-R1'})


class TestShippedReviewSample(unittest.TestCase):
    def test_review_case_bundle_runs_all_narrative_rules(self):
        demo = run_review_demo(REVIEW_SAMPLE)
        self.assertEqual(demo['initial_revision'], 1)
        self.assertEqual(demo['version_change_revision'], 2)
        by_name = {case['name']: case for case in demo['cases']}
        for name, case in by_name.items():
            if case.get('expected_error'):
                self.assertTrue(case['ok'] is False, name)
                self.assertTrue(case['matched_expectation'], name)
            else:
                self.assertTrue(case['ok'], f'{name}: {case}')
        first = by_name['lin-default-review-endorses-original']
        self.assertEqual(first['state'], 'original-slip-effective')
        self.assertEqual(first['effective_slip'], 'ADV-LIN-001')
        self.assertTrue(first['price_unchanged'])
        self.assertEqual(first['current_upper_bill'], '13.92')
        blocked = by_name['lin-tight-budget-blocks-tier']
        self.assertEqual(blocked['state'], 'tier-budget-exceeded')
        self.assertIsNone(blocked['effective_slip'])
        pending = by_name['lin-reissue-awaits-resident-confirmation']
        self.assertEqual(pending['state'], 'reissue-awaiting-confirmation')
        self.assertEqual(pending['pending_reissue'], 'ADV-LIN-001-R1')
        self.assertEqual(pending['effective_slip'], 'ADV-LIN-001')
        confirmed = by_name['lin-confirms-reissue-effective']
        self.assertEqual(confirmed['state'], 'advice-reissue-confirmed')
        self.assertEqual(confirmed['effective_slip'], 'ADV-LIN-001-R1')
        self.assertTrue(by_name['chen-borrows-lin-slip-denied']['matched_expectation'])
        self.assertTrue(by_name['chen-cannot-confirm-lin-reissue']['matched_expectation'])

    def test_cli_review_demo_command(self):
        env = dict(os.environ, PYTHONPATH=str(ROOT / 'src'))
        completed = subprocess.run(
            [sys.executable, '-m', 'meter_choice', 'review-demo',
             '--sample', str(REVIEW_SAMPLE)],
            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(len(payload['cases']), 7)


if __name__ == '__main__':
    unittest.main()
