"""旧建议单复核服务。

所有读写都在版本簿同一个 JSON 账本文档的排他文件锁内完成：复核幂等记录、
旧单状态与换发单的生效切换因此对并发提交串行化，保证同一张旧单最多一份
建议单生效。
"""

from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from ..contracts import MeterDailyDemand, Rejected, finite
from ..pipeline import run_recommendation_pipeline
from ..tariff_ledger.contracts import tariff_fingerprint
from ..tariff_ledger.index_storage import read_tariff_release
from ..tariff_ledger.service import MeterOfferRegister
from ..meter_offer_index.service import index_meter_offer
from ..household_advice.receipt import estimate_bounds
from ..service_qualification.conditions import check_tariff_eligibility
from .contracts import (
    ACTION_CONFIRM,
    ACTION_REISSUE,
    REVIEW_BUDGET_EXCEEDED,
    REVIEW_CONFIRMED,
    REVIEW_ORIGINAL_EFFECTIVE,
    REVIEW_PLAN_UNAVAILABLE,
    REVIEW_REGISTERED,
    REVIEW_REISSUE_EFFECTIVE,
    REVIEW_REISSUE_PENDING,
    SLIP_ACTIVE,
    SLIP_BLOCKED,
    SLIP_EFFECTIVE,
    SLIP_PENDING,
    SLIP_SUPERSEDED,
    ReviewRequest,
    SlipRegistration,
    budget_amount,
    decimal_money,
    money,
    parse_confirmation_body,
    parse_review_body,
    parse_slip_body,
    review_receipt_hash,
)


def slip_view(record: dict) -> dict:
    """建议单的对外视图（JSON 安全，金额为两位小数字符串）。"""
    return {
        'slip_id': record['slip_id'],
        'handler': record.get('handler'),
        'plan': record['plan'],
        'tariff_plan': record['plan'],
        'row_version': record.get('row_version'),
        'budget': record.get('budget'),
        'status': record.get('status'),
        'query': record.get('query'),
        'options': record.get('options', {}),
        'issued_at': record.get('issued_at'),
        'resident_id': record.get('resident_id'),
        'tariff_caption': record.get('caption'),
        'price_terms': record.get('price'),
        'price': record.get('price'),
        'estimate_snapshot': record.get('estimate'),
        'predecessor_id': record.get('predecessor_id'),
        'current_reissue_id': record.get('current_reissue_id'),
        'reissue_count': record.get('reissue_count', 0),
        'confirmed_at': record.get('confirmed_at'),
        'confirmation': record.get('confirmation'),
        'endorsed_by': record.get('endorsed_by'),
        'endorsed_at': record.get('endorsed_at'),
        'slip_receipt': record.get('slip_receipt'),
    }


def _estimate_for_match(match, unit: str) -> dict:
    signals = match.tariff_signals
    raw = signals['estimate_observed_value']
    error = signals['uncertainty']
    fixed = finite(match.meter_offer.get('fixed_fee', 0), 'fixed_fee')
    variable = finite(match.meter_offer.get('usage_fee', 1), 'usage_fee')
    low, center, high = estimate_bounds(raw, error, fixed, variable)
    return {'low': low, 'typical': center, 'high': high, 'unit': unit}


def _upper_decimal(estimate: dict) -> Decimal:
    return Decimal(estimate['high'])


class AdviceReviewDesk:
    """旧建议单复核台账：登记旧单、执行复核、确认换发。"""

    def __init__(self, owner):
        # 既可接 MeterOfferDesk / MeterOfferRegister，也可直接传状态文件路径。
        if isinstance(owner, (str, Path)):
            self.register = MeterOfferRegister(Path(owner), index_meter_offer)
        else:
            self.register = getattr(owner, 'tariff_registry', owner)
        self.document = self.register.document

    # ---- 登记旧建议单 ------------------------------------------------------

    def register_slip(self, body, actor):
        registration = parse_slip_body(body, actor)
        stamp = tariff_fingerprint(body)
        with self.document.locked(amend_tariff=True) as book:
            slips = book.setdefault('advice_slips', {})
            existing = slips.get(registration.slip_id)
            if existing is not None:
                if existing.get('principal') == actor.owner_key and existing.get('request_stamp') == stamp:
                    return self._registration_result(existing, book['head'], replayed=True)
                raise Rejected(
                    'advice-slip-id-in-use',
                    f"slip number {registration.slip_id} is already registered to another record",
                    409,
                )
            record = self._build_slip_record(registration, actor, book)
            record['request_stamp'] = stamp
            slips[record['slip_id']] = record
            return self._registration_result(record, book['head'])

    def _registration_result(self, record, head, *, replayed=False):
        view = slip_view(record)
        result = {
            'state': REVIEW_REGISTERED,
            'replayed': replayed,
            'release': head,
            'slip_id': record['slip_id'],
            'slip': view,
            'advice_slip': view,
            'effective_advice': view if record.get('status') == SLIP_EFFECTIVE else None,
            'slip_receipt': record.get('slip_receipt'),
        }
        result['review_receipt'] = review_receipt_hash(
            {k: v for k, v in result.items() if k != 'review_receipt'}
        )
        return result

    def _build_slip_record(self, registration: SlipRegistration, actor, book) -> dict:
        head = book['head']
        if not head:
            raise Rejected('catalog-empty', 'Initial catalog publication required', 503)
        edition_id = registration.row_version if registration.row_version is not None else head
        edition = read_tariff_release(book, edition_id, self.register.tariff_term_extractor)
        row = next((item for item in edition.meter_offer_records if item['id'] == registration.plan), None)
        if row is None:
            raise Rejected(
                'unknown-plan-row',
                f'plan {registration.plan} is not present in catalog revision {edition_id}',
                404,
            )
        price = registration.price or {
            'fixed_fee': money(row.get('fixed_fee', 0), 'fixed_fee'),
            'usage_fee': money(row.get('usage_fee', 0), 'usage_fee'),
        }
        handler = registration.handler_override or actor.subject
        record = {
            'slip_id': registration.slip_id,
            'handler': handler,
            'principal': actor.owner_key,
            'plan': registration.plan,
            'row_version': int(row.get('_revision', edition_id)),
            'budget': str(registration.budget),
            'query': registration.query,
            'options': registration.options,
            'issued_at': registration.issued_at if registration.issued_at is not None else registration.at,
            'registered_at': registration.at,
            'resident_id': registration.resident_id,
            'caption': registration.caption or row.get('tariff_caption'),
            'price': price,
            'estimate': registration.estimate,
            'status': SLIP_ACTIVE,
            'reissue_count': 0,
            'current_reissue_id': None,
            'predecessor_id': None,
            'confirmation': None,
            'confirmed_at': None,
            'endorsed_by': None,
            'endorsed_at': None,
            'last_review_id': None,
            'content_stamp': tariff_fingerprint(
                {
                    'slip_id': registration.slip_id,
                    'handler': handler,
                    'plan': registration.plan,
                    'row_version': int(row.get('_revision', edition_id)),
                    'budget': str(registration.budget),
                    'query': registration.query,
                    'options': registration.options,
                    'price': price,
                }
            ),
        }
        record['slip_receipt'] = review_receipt_hash(
            {k: v for k, v in record.items() if k != 'slip_receipt'}
        )
        return record

    # ---- 复核 --------------------------------------------------------------

    def review(self, body, actor):
        request = parse_review_body(body)
        if request.action == ACTION_CONFIRM:
            return self.confirm(body, actor)
        stamp = tariff_fingerprint(body)
        with self.document.locked(amend_tariff=True) as book:
            reviews = book.setdefault('advice_reviews', {})
            saved = reviews.get(request.request_id)
            head = book['head']
            if saved is not None:
                if (saved.get('principal'), saved.get('stamp'), saved.get('against')) != (
                    actor.owner_key, stamp, head
                ):
                    raise Rejected(
                        'review-id-in-use',
                        'This review identifier already belongs to another submission or catalog version',
                        409,
                    )
                return saved['result']
            slips = book.setdefault('advice_slips', {})
            slip = slips.get(request.slip_id)
            if slip is None and request.inline_slip is not None:
                inline_registration = parse_slip_body(request.inline_slip, actor)
                inline_registration = replace(inline_registration, slip_id=request.slip_id)
                slip = self._build_slip_record(inline_registration, actor, book)
                slips[request.slip_id] = slip
            if slip is None:
                raise Rejected(
                    'unknown-advice-slip',
                    f'advice slip {request.slip_id} is not registered; register it first',
                    404,
                )
            self._authorize(slip, actor)
            # 旧单已被“经住户确认的换发单”取代后，再次复核同一旧单时，
            # 收敛到当前唯一有效新单，避免旧单被重新背书而出现两份有效单。
            if slip.get('status') == SLIP_SUPERSEDED and slip.get('current_reissue_id'):
                successor = slips.get(slip['current_reissue_id'])
                if successor is not None and successor.get('status') == SLIP_EFFECTIVE:
                    result = self._superseded_convergence(book, slip, successor, request)
                    reviews[request.request_id] = {
                        'principal': actor.owner_key,
                        'stamp': stamp,
                        'against': head,
                        'slip_id': request.slip_id,
                        'result': result,
                    }
                    return result
            result = self._evaluate(book, slip, request, actor)
            reviews[request.request_id] = {
                'principal': actor.owner_key,
                'stamp': stamp,
                'against': head,
                'slip_id': request.slip_id,
                'result': result,
            }
            return result

    def _authorize(self, slip: dict, actor):
        if actor.administrator:
            return
        if slip.get('handler') == actor.subject:
            return
        raise Rejected(
            'slip-handler-mismatch',
            f"slip {slip['slip_id']} was issued by handler {slip.get('handler')!r}; "
            f'{actor.subject!r} may not use another handler\'s slip to continue the switch',
            403,
        )

    def _superseded_convergence(self, book, old_slip: dict, successor: dict,
                                 request: ReviewRequest) -> dict:
        effective = slip_view(successor)
        result = {
            'state': REVIEW_REISSUE_EFFECTIVE,
            'at': request.at,
            'release': book['head'],
            'review_id': request.request_id,
            'slip_id': old_slip['slip_id'],
            'handler': old_slip.get('handler'),
            'authorized': True,
            'action': request.action,
            'superseded_slip_id': old_slip['slip_id'],
            'converged_to_effective_reissue': True,
            'continuation': {
                'mode': 'reissue',
                'slip_id': successor['slip_id'],
                'predecessor_slip_id': old_slip['slip_id'],
                'resident_confirmed': True,
                'confirmed_at': successor.get('confirmed_at'),
            },
            'reissue': slip_view(successor),
            'pending_reissue': None,
            'effective_advice': effective,
            'effective_slip': effective,
            'effective_advice_slip': effective,
            'valid_advice': effective,
            'reasons': {},
            'notes': ['the old slip was already superseded by a confirmed reissue'],
        }
        return self._seal(result)

    def _evaluate(self, book, slip: dict, request: ReviewRequest, actor) -> dict:
        head = book['head']
        if not head:
            raise Rejected('catalog-empty', 'Initial catalog publication required', 503)
        edition = read_tariff_release(book, head, self.register.tariff_term_extractor)
        rules = edition.tariff_rules
        unit = rules.get('estimate_unit', rules.get('feature_unit', 'CNY'))

        query_text = request.query or slip.get('query') or 'tou'
        options = {**(slip.get('options') or {}), **(request.options or {})}
        demand_body = {
            'query': query_text,
            'at': request.at,
            'request_id': f'rv-{tariff_fingerprint(request.request_id)[:12]}',
            'limit': 30,
            'options': options,
        }
        demand = MeterDailyDemand.from_body(demand_body, actor)
        pipeline = run_recommendation_pipeline(edition, demand)
        query = pipeline.tariff_query

        matches = {match.key: match for match in pipeline.contextual.tariff_matches}
        current_row = next(
            (row for row in edition.meter_offer_records if row['id'] == slip['plan']), None
        )

        target_match = matches.get(slip['plan'])
        evaluation = self._plan_evaluation(
            slip, current_row, target_match, pipeline, query, rules, unit
        )

        alternatives = self._alternatives(pipeline.contextual.tariff_matches, unit)
        old_upper = evaluation.get('upper_decimal')
        cheaper = [item for item in alternatives if old_upper is not None and item['upper_decimal'] < old_upper]
        cheaper.sort(key=lambda item: (item['upper_decimal'], item['plan']))
        reissue_candidate = cheaper[0] if cheaper else None
        if request.plan is not None:
            requested = next((item for item in alternatives if item['plan'] == request.plan), None)
            if requested is None:
                raise Rejected(
                    'reissue-plan-unavailable',
                    f'requested reissue plan {request.plan} is not evaluable at the current catalog',
                    422,
                )
            reissue_candidate = requested

        budget = budget_amount(slip['budget'])
        slip_view_now = slip_view(slip)
        result = {
            'state': REVIEW_ORIGINAL_EFFECTIVE,
            'at': request.at,
            'release': head,
            'live_release': edition.tariff_head_version,
            'review_id': request.request_id,
            'slip_id': slip['slip_id'],
            'handler': slip.get('handler'),
            'authorized': True,
            'action': request.action,
            'budget': str(budget),
            'reviewed_plan': slip['plan'],
            'slip': slip_view_now,
            'advice_slip': slip_view_now,
            'plan_evaluation': evaluation['detail'],
            'current_estimate': evaluation['estimate'],
            'current_upper_bill': evaluation.get('upper'),
            'budget_check': self._budget_check(budget, evaluation),
            'price_unchanged': evaluation.get('price_unchanged'),
            'original_terms': self._original_terms(slip, current_row),
            'alternatives': [self._public_alternative(item, slip['plan']) for item in alternatives],
            'reissue_option': self._reissue_option(reissue_candidate, old_upper, slip) if reissue_candidate else None,
            'pending_reissue': None,
            'reissue': None,
            'effective_advice': None,
            'effective_slip': None,
            'effective_advice_slip': None,
            'valid_advice': None,
            'reasons': dict(pipeline.advice.get('reasons', {})),
            'notes': list(pipeline.advice.get('notes', [])),
        }

        # 情形一：旧档已从目录撤下或当前不可评估 —— 该单不能续办。
        if current_row is None or evaluation['estimate'] is None:
            result['state'] = REVIEW_PLAN_UNAVAILABLE if current_row is None else REVIEW_BUDGET_EXCEEDED
            result['blocked'] = {
                'slip_id': slip['slip_id'],
                'plan': slip['plan'],
                'reason': evaluation.get('reason', 'plan-not-evaluable'),
                'detail': evaluation.get('reason_detail'),
            }
            slip['status'] = SLIP_BLOCKED
            slip['last_review_id'] = request.request_id
            slip['last_review_at'] = request.at
            return self._seal(result)

        # 情形二：现价最高电费超出原单预算 —— 那个档位不能续办。
        if not result['budget_check']['within_budget']:
            result['state'] = REVIEW_BUDGET_EXCEEDED
            result['blocked'] = {
                'slip_id': slip['slip_id'],
                'plan': slip['plan'],
                'reason': 'upper-bill-exceeds-budget',
                'current_upper_bill': evaluation['upper'],
                'budget': str(budget),
                'excess': result['budget_check']['excess'],
            }
            slip['status'] = SLIP_BLOCKED
            slip['last_review_id'] = request.request_id
            slip['last_review_at'] = request.at
            return self._seal(result)

        # 情形三：显式要求换发 —— 生成新建议单；未带住户确认则待确认。
        if request.action == ACTION_REISSUE:
            return self._apply_reissue(book, slip, request, actor, result, reissue_candidate, old_upper)

        # 情形四：默认复核 / 明确沿用原单 —— 原单按谈好条件本次有效。
        slip['status'] = SLIP_EFFECTIVE
        slip['endorsed_by'] = request.request_id
        slip['endorsed_at'] = request.at
        slip['last_review_id'] = request.request_id
        slip['last_review_at'] = request.at
        effective = slip_view(slip)
        result['state'] = REVIEW_ORIGINAL_EFFECTIVE
        result['continuation'] = {
            'mode': 'original-slip',
            'slip_id': slip['slip_id'],
            'conditions': 'as-negotiated',
            'endorsed_by': request.request_id,
            'endorsed_at': request.at,
            'price_unchanged': result['price_unchanged'],
        }
        result['effective_advice'] = effective
        result['effective_slip'] = effective
        result['effective_advice_slip'] = effective
        result['valid_advice'] = effective
        return self._seal(result)

    def _plan_evaluation(self, slip, current_row, target_match, pipeline, query, rules, unit):
        if target_match is not None:
            estimate = _estimate_for_match(target_match, unit)
            upper_decimal = _upper_decimal(estimate)
        else:
            estimate, upper_decimal = None, None
        price_unchanged = None
        if current_row is not None:
            snap = slip.get('price') or {}
            try:
                same_price = (
                    decimal_money(current_row.get('fixed_fee', 0)) == decimal_money(snap.get('fixed_fee', current_row.get('fixed_fee', 0)))
                    and decimal_money(current_row.get('usage_fee', 0)) == decimal_money(snap.get('usage_fee', current_row.get('usage_fee', 0)))
                )
            except Rejected:
                same_price = False
            price_unchanged = same_price
        reason = None
        reason_detail = None
        if estimate is None and current_row is not None:
            verdict = check_tariff_eligibility(current_row, query, rules)
            if not verdict.usable:
                reason = verdict.code
                reason_detail = verdict.details
            elif pipeline.contextual.holds:
                reason = next(iter(pipeline.contextual.holds))
                reason_detail = dict(pipeline.contextual.holds)
            else:
                reason = 'not-recalled-in-current-pipeline'
        detail = {
            'plan': slip['plan'],
            'current_row_version': current_row.get('_revision') if current_row else None,
            'slip_row_version': slip.get('row_version'),
            'price_unchanged': price_unchanged,
            'estimate': estimate,
        }
        return {
            'estimate': estimate,
            'upper': estimate['high'] if estimate else None,
            'upper_decimal': upper_decimal,
            'price_unchanged': price_unchanged,
            'reason': reason,
            'reason_detail': reason_detail,
            'detail': detail,
        }

    def _budget_check(self, budget: Decimal, evaluation: dict) -> dict:
        upper = evaluation.get('upper_decimal')
        if upper is None:
            return {'within_budget': False, 'current_upper_bill': None, 'budget': str(budget), 'excess': None}
        excess = upper - budget
        return {
            'within_budget': upper <= budget,
            'current_upper_bill': str(upper.quantize(Decimal('0.01'))),
            'budget': str(budget),
            'headroom': str((budget - upper).quantize(Decimal('0.01'))),
            'excess': str(excess.quantize(Decimal('0.01'))) if excess > 0 else '0.00',
        }

    def _original_terms(self, slip: dict, current_row) -> dict:
        return {
            'slip_id': slip['slip_id'],
            'plan': slip['plan'],
            'row_version': slip.get('row_version'),
            'tariff_caption': slip.get('caption'),
            'price_terms': slip.get('price'),
            'budget': slip.get('budget'),
            'current_row_version': current_row.get('_revision') if current_row else None,
        }

    def _alternatives(self, matches, unit: str):
        items = []
        for match in matches:
            estimate = _estimate_for_match(match, unit)
            row = match.meter_offer
            items.append({
                'plan': match.key,
                'tariff_plan': match.key,
                'tariff_caption': row.get('tariff_caption'),
                'row_version': row.get('_revision'),
                'fixed_fee': money(row.get('fixed_fee', 0), 'fixed_fee'),
                'usage_fee': money(row.get('usage_fee', 0), 'usage_fee'),
                'commitment_days': row.get('commitment_days'),
                'requires_interval_meter': row.get('requires_interval_meter') is True,
                'estimate': estimate,
                'upper_decimal': _upper_decimal(estimate),
            })
        items.sort(key=lambda item: (item['upper_decimal'], item['plan']))
        return items

    def _public_alternative(self, item: dict, old_plan: str) -> dict:
        upper = item['upper_decimal']
        public = {key: value for key, value in item.items() if key != 'upper_decimal'}
        public['upper_bill_estimate'] = str(upper.quantize(Decimal('0.01')))
        public['is_original_tier'] = item['plan'] == old_plan
        return public

    def _reissue_option(self, candidate: dict, old_upper: Decimal | None, old_slip: dict) -> dict:
        upper = candidate['upper_decimal']
        savings = None
        if old_upper is not None:
            savings = str((old_upper - upper).quantize(Decimal('0.01')))
        return {
            'plan': candidate['plan'],
            'tariff_plan': candidate['plan'],
            'tariff_caption': candidate.get('tariff_caption'),
            'row_version': candidate['row_version'],
            'price_terms': {'fixed_fee': candidate['fixed_fee'], 'usage_fee': candidate['usage_fee']},
            'estimate': candidate['estimate'],
            'upper_bill_estimate': str(upper.quantize(Decimal('0.01'))),
            'savings_vs_original_upper': savings,
            'cheaper': old_upper is None or upper < old_upper,
            'requires_resident_confirmation': True,
            'confirmation_endpoint': '/api/advice/confirmations',
            'proposed_slip_id': f"{old_slip['slip_id']}-R{old_slip.get('reissue_count', 0) + 1}",
        }

    def _apply_reissue(self, book, old_slip: dict, request: ReviewRequest, actor, result: dict,
                       candidate: dict | None, old_upper: Decimal | None) -> dict:
        slips = book['advice_slips']
        if candidate is None:
            raise Rejected('no-reissue-candidate', '当前目录没有比原档更省钱的可选档位，无法换发', 422)

        # 同一旧单已有换发单时，收敛到既有换发链，保证最多一份新单生效。
        successor_id = old_slip.get('current_reissue_id')
        successor = slips.get(successor_id) if successor_id else None
        if successor is None:
            sequence = int(old_slip.get('reissue_count', 0)) + 1
            new_id = f"{old_slip['slip_id']}-R{sequence}"
            if new_id in slips:
                new_id = f"{old_slip['slip_id']}-R{sequence}-{tariff_fingerprint(request.request_id)[:6]}"
            confirmation = request.confirmation if request.confirmation and request.confirmation['confirmed'] else None
            successor = self._build_reissue_record(old_slip, candidate, new_id, request, confirmation, actor)
            slips[new_id] = successor
            old_slip['reissue_count'] = sequence
            old_slip['current_reissue_id'] = new_id
        else:
            confirmation = request.confirmation if request.confirmation and request.confirmation['confirmed'] else None
            if confirmation and successor['status'] == SLIP_PENDING:
                self._activate(successor, confirmation)

        option = self._reissue_option(candidate, old_upper, old_slip)
        result['reissue_option'] = option
        result['reissue'] = slip_view(successor)
        result['pending_reissue'] = slip_view(successor) if successor['status'] == SLIP_PENDING else None

        if successor['status'] == SLIP_EFFECTIVE:
            old_slip['status'] = SLIP_SUPERSEDED
            old_slip['superseded_by'] = successor['slip_id']
            effective = slip_view(successor)
            result['state'] = REVIEW_REISSUE_EFFECTIVE
            result['continuation'] = {
                'mode': 'reissue',
                'slip_id': successor['slip_id'],
                'predecessor_slip_id': old_slip['slip_id'],
                'resident_confirmed': True,
                'confirmed_at': successor.get('confirmed_at'),
            }
            result['effective_advice'] = effective
            result['effective_slip'] = effective
            result['effective_advice_slip'] = effective
            result['valid_advice'] = effective
        else:
            # 尚未取得住户重新确认：原单仍是本次有效单据，新单待确认。
            old_slip['status'] = SLIP_EFFECTIVE
            effective_old = slip_view(old_slip)
            result['state'] = REVIEW_REISSUE_PENDING
            result['continuation'] = {
                'mode': 'original-slip-pending-reissue',
                'slip_id': old_slip['slip_id'],
                'pending_reissue_slip_id': successor['slip_id'],
                'requires_resident_confirmation': True,
                'confirmation_endpoint': '/api/advice/confirmations',
            }
            result['effective_advice'] = effective_old
            result['effective_slip'] = effective_old
            result['effective_advice_slip'] = effective_old
            result['valid_advice'] = effective_old
        old_slip['last_review_id'] = request.request_id
        old_slip['last_review_at'] = request.at
        return self._seal(result)

    def _build_reissue_record(self, old_slip: dict, candidate: dict, new_id: str,
                               request: ReviewRequest, confirmation: dict | None, actor) -> dict:
        record = {
            'slip_id': new_id,
            'handler': old_slip.get('handler'),
            'principal': old_slip.get('principal'),
            'plan': candidate['plan'],
            'row_version': candidate['row_version'],
            'budget': old_slip['budget'],
            'query': old_slip.get('query', 'tou'),
            'options': old_slip.get('options', {}),
            'issued_at': request.at,
            'registered_at': request.at,
            'resident_id': (confirmation or {}).get('resident_id') or old_slip.get('resident_id'),
            'caption': candidate.get('tariff_caption'),
            'price': {'fixed_fee': candidate['fixed_fee'], 'usage_fee': candidate['usage_fee']},
            'estimate': candidate['estimate'],
            'status': SLIP_PENDING,
            'reissue_count': 0,
            'current_reissue_id': None,
            'predecessor_id': old_slip['slip_id'],
            'confirmation': None,
            'confirmed_at': None,
            'endorsed_by': request.request_id,
            'endorsed_at': request.at,
            'last_review_id': request.request_id,
            'content_stamp': tariff_fingerprint(
                {'reissue_of': old_slip['slip_id'], 'plan': candidate['plan'], 'row_version': candidate['row_version']}
            ),
        }
        if confirmation is not None:
            self._activate(record, confirmation)
        record['slip_receipt'] = review_receipt_hash(
            {k: v for k, v in record.items() if k != 'slip_receipt'}
        )
        return record

    @staticmethod
    def _activate(record: dict, confirmation: dict):
        record['status'] = SLIP_EFFECTIVE
        record['confirmation'] = confirmation
        record['confirmed_at'] = confirmation['at']

    # ---- 住户确认 ----------------------------------------------------------

    def confirm(self, body, actor):
        request = parse_confirmation_body(body)
        stamp = tariff_fingerprint(body)
        with self.document.locked(amend_tariff=True) as book:
            reviews = book.setdefault('advice_reviews', {})
            head = book['head']
            saved = reviews.get(request.request_id)
            if saved is not None:
                if (saved.get('principal'), saved.get('stamp'), saved.get('against')) != (
                    actor.owner_key, stamp, head
                ):
                    raise Rejected('review-id-in-use', 'This confirmation identifier was used with another payload', 409)
                return saved['result']
            slips = book.setdefault('advice_slips', {})
            target = slips.get(request.slip_id)
            predecessor = None
            if target is not None and target.get('predecessor_id'):
                predecessor = slips.get(target['predecessor_id'])
            elif target is not None and target.get('current_reissue_id'):
                predecessor = target
                target = slips.get(target['current_reissue_id'])
            elif target is None:
                # 允许用旧单号确认其名下最新换发单。
                old = slips.get(request.slip_id)
                if old is not None and old.get('current_reissue_id'):
                    predecessor = old
                    target = slips.get(old['current_reissue_id'])
            if target is None:
                raise Rejected('unknown-advice-slip', f'no reissue slip {request.slip_id} awaits confirmation', 404)
            self._authorize(target, actor)
            confirmation = request.confirmation
            if not confirmation['confirmed']:
                raise Rejected('resident-confirmation-required', 'explicit resident consent is required', 422)

            already = target['status'] == SLIP_EFFECTIVE
            if not already:
                self._activate(target, confirmation)
                if predecessor is not None:
                    predecessor['status'] = SLIP_SUPERSEDED
                    predecessor['superseded_by'] = target['slip_id']
            effective = slip_view(target)
            result = {
                'state': REVIEW_CONFIRMED if not already else REVIEW_REISSUE_EFFECTIVE,
                'replayed_confirmation': already,
                'at': confirmation['at'],
                'release': head,
                'review_id': request.request_id,
                'slip_id': target['slip_id'],
                'handler': target.get('handler'),
                'confirmation': confirmation,
                'effective_advice': effective,
                'effective_slip': effective,
                'effective_advice_slip': effective,
                'valid_advice': effective,
                'confirmed_slip': effective,
                'previous_slip': slip_view(predecessor) if predecessor is not None else None,
            }
            result = self._seal(result)
            reviews[request.request_id] = {
                'principal': actor.owner_key,
                'stamp': stamp,
                'against': head,
                'slip_id': target['slip_id'],
                'result': result,
            }
            return result

    @staticmethod
    def _seal(result: dict) -> dict:
        result['review_receipt'] = review_receipt_hash(
            {k: v for k, v in result.items() if k != 'review_receipt'}
        )
        return result


# 便于按函数式入口调用：review_advice(portal_or_register, body, actor)
def review_advice(owner, body, actor):
    return AdviceReviewDesk(owner).review(body, actor)


def register_advice_slip(owner, body, actor):
    return AdviceReviewDesk(owner).register_slip(body, actor)


def confirm_advice_reissue(owner, body, actor):
    return AdviceReviewDesk(owner).confirm(body, actor)


# 同义入口，覆盖不同命名习惯。
review_slip = review_advice
review_old_advice = review_advice
review_advice_slip = review_advice
review_old_advice_slip = review_advice
renew_advice_slip = review_advice
audit_advice_slip = review_advice
audit_advice_review = review_advice
