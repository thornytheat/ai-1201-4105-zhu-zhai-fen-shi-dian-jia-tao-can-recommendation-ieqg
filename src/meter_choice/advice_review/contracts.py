"""M8 旧建议单复核：身份核验、现价重估、预算闸门与换发确认。

业务规则（与 docs/SPEC.md 的复核约定对应）：

1. 只有旧建议单登记的经办人本⼈（或部署操作员）可以复核该单；借用他人
   单号一律 ``slip-handler-mismatch``（403），不得续办。
2. 按当前目录与当前观测重估旧档，估费区间上界（最高电费）超过原单预算
   时，该档位判定 ``tier-budget-exceeded``，不能凭旧单续办。
3. 同一张旧单的复核以复核标识幂等落账，文件锁串行化并发提交，最多一份
   建议单生效。
4. 目录换版后旧档价格条款不变即可照原谈好条件沿用；出现更省钱的新档时
   可换发，但新单处于待住户确认状态，确认后才成为本次有效建议单。
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from hashlib import sha256
from typing import Any

from ..contracts import Rejected, encode, identifier, integer, object_value

# ---- 建议单生命周期 -------------------------------------------------------

SLIP_ACTIVE = 'active'            # 已签发、尚未被复核处置
SLIP_EFFECTIVE = 'effective'      # 复核认定为本次有效（沿用原单或换发确认后）
SLIP_PENDING = 'awaiting-confirmation'  # 换发新单：待住户重新确认
SLIP_SUPERSEDED = 'superseded'    # 已被确认的换发单取代
SLIP_BLOCKED = 'review-blocked'   # 复核未通过（预算/目录原因），不可续办

# ---- 复核结果状态 ---------------------------------------------------------

REVIEW_REGISTERED = 'advice-slip-registered'
REVIEW_ORIGINAL_EFFECTIVE = 'original-slip-effective'
REVIEW_BUDGET_EXCEEDED = 'tier-budget-exceeded'
REVIEW_PLAN_UNAVAILABLE = 'plan-unavailable'
REVIEW_REISSUE_PENDING = 'reissue-awaiting-confirmation'
REVIEW_REISSUE_EFFECTIVE = 'reissue-effective'
REVIEW_CONFIRMED = 'advice-reissue-confirmed'

# 复核意图（接受规范值与常见同义写法）。
ACTION_REVIEW = 'review'
ACTION_CONTINUE = 'continue'
ACTION_REISSUE = 'reissue'
ACTION_CONFIRM = 'confirm'

ACTION_ALIASES = {
    'review': ACTION_REVIEW, 'audit': ACTION_REVIEW, 'check': ACTION_REVIEW,
    'inspect': ACTION_REVIEW, '复核': ACTION_REVIEW,
    'continue': ACTION_CONTINUE, 'renew': ACTION_CONTINUE, 'uphold': ACTION_CONTINUE,
    'keep': ACTION_CONTINUE, 'follow-original': ACTION_CONTINUE, '沿用': ACTION_CONTINUE,
    'reissue': ACTION_REISSUE, 'replace': ACTION_REISSUE, 're-issue': ACTION_REISSUE,
    'switch': ACTION_REISSUE, '换发': ACTION_REISSUE, '换签': ACTION_REISSUE,
    'confirm': ACTION_CONFIRM, 'acknowledge': ACTION_CONFIRM, '确认': ACTION_CONFIRM,
}

SLIP_ID_FIELDS = ('slip_id', 'advice_id', 'advice_slip_id', 'order_id', 'docket_id', 'slip_no', 'slip_number')
AT_FIELDS = ('at', 'review_at', 'as_of', 'evaluated_at', 'timestamp')
PLAN_FIELDS = ('plan', 'tariff_plan', 'plan_id', 'tariff_plan_id')
BUDGET_FIELDS = ('budget', 'budget_limit', 'max_bill', 'monthly_budget', 'approved_budget')
QUERY_FIELDS = ('query', 'query_text', 'search_query')
OPTIONS_FIELDS = ('options', 'query_options')
CONFIRMATION_FIELDS = ('resident_confirmation', 'confirmation', 'consent')


def review_receipt_hash(document: dict) -> str:
    return sha256(encode(document).encode()).hexdigest()[:24]


def money(value: Any, label: str = 'amount') -> str:
    """把金额统一成两位小数字符串；拒绝布尔与非有限值。"""
    if isinstance(value, bool):
        raise Rejected('invalid-budget', f'{label} must be a decimal amount')
    if isinstance(value, (int, float)):
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        raise Rejected('invalid-budget', f'{label} must be a decimal amount')
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise Rejected('invalid-budget', f'{label} is not a decimal amount') from exc
    if not amount.is_finite():
        raise Rejected('invalid-budget', f'{label} must be finite')
    return str(amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def budget_amount(value: Any, label: str = 'budget') -> Decimal:
    text = money(value, label)
    amount = Decimal(text)
    if amount <= 0 or amount > Decimal('1000000000'):
        raise Rejected('invalid-budget', f'{label} must be in (0, 1000000000]')
    return amount


def decimal_money(value: Any) -> Decimal:
    return Decimal(money(value))


def _first(data: dict, names: tuple[str, ...]):
    for name in names:
        if name in data and data[name] is not None:
            return data[name], name
    return None, None


def _at_value(data: dict, *, required: bool, label: str = 'at'):
    value, _ = _first(data, AT_FIELDS)
    if value is None:
        if required:
            raise Rejected('invalid-integer', f'{label} is required (Unix seconds)')
        return None
    return integer(value, label)


def normalize_action(value: Any) -> str:
    if value is None:
        return ACTION_REVIEW
    if not isinstance(value, str):
        raise Rejected('invalid-action', 'action must be a string')
    action = ACTION_ALIASES.get(value.strip().casefold())
    if action is None:
        raise Rejected(
            'invalid-action',
            f"action must be one of {sorted({ACTION_REVIEW, ACTION_CONTINUE, ACTION_REISSUE, ACTION_CONFIRM})}",
        )
    return action


def normalize_confirmation(data: dict, *, default_at: int | None):
    """提取住户重新确认凭据；返回 ``None`` 表示未携带确认。"""
    raw, field = _first(data, CONFIRMATION_FIELDS)
    confirmed = None
    at = None
    resident = None
    channel = None
    if isinstance(raw, dict):
        confirmed = raw.get('confirmed', raw.get('consented', raw.get('resident_confirmed')))
        at = raw.get('at', raw.get('confirmed_at', raw.get('confirmed_at')))
        resident = raw.get('resident_id', raw.get('resident', raw.get('household_id')))
        channel = raw.get('channel', raw.get('method'))
    elif raw is not None and not isinstance(raw, (str, int, bool)):
        raise Rejected('invalid-confirmation', 'resident_confirmation must be an object')
    if 'resident_confirmed' in data:
        confirmed = data['resident_confirmed']
    if 'confirmation_at' in data or 'confirmed_at' in data:
        at = data.get('confirmation_at', data.get('confirmed_at'))
    if 'resident_id' in data:
        resident = data['resident_id']
    if 'confirm_channel' in data or 'confirmation_channel' in data:
        channel = data.get('confirm_channel', data.get('confirmation_channel'))
    if confirmed is None and raw is None and 'resident_confirmed' not in data:
        return None
    if not isinstance(confirmed, bool):
        raise Rejected('invalid-confirmation', 'resident confirmation requires confirmed: true/false')
    confirm_at = integer(at if at is not None else default_at, 'confirmation.at') if at is not None or default_at is not None else None
    if confirm_at is None:
        raise Rejected('invalid-integer', 'confirmation.at is required (Unix seconds)')
    if resident is not None and not isinstance(resident, str):
        raise Rejected('invalid-confirmation', 'resident identity must be a string')
    if channel is not None and (not isinstance(channel, str) or not channel.strip() or len(channel) > 64):
        raise Rejected('invalid-confirmation', 'confirmation channel must be a short string')
    return {
        'confirmed': confirmed,
        'at': confirm_at,
        'resident_id': resident if isinstance(resident, str) and resident.strip() else None,
        'channel': channel.strip() if isinstance(channel, str) and channel.strip() else 'counter',
        'field': field or 'resident_confirmation',
    }


@dataclass(frozen=True)
class ReviewRequest:
    request_id: str
    slip_id: str
    at: int
    action: str
    options: dict
    query: str | None
    plan: str | None
    confirmation: dict | None
    inline_slip: dict | None


@dataclass(frozen=True)
class SlipRegistration:
    request_id: str | None
    slip_id: str
    plan: str
    budget: Decimal
    at: int | None
    issued_at: int | None
    row_version: int | None
    query: str
    options: dict
    resident_id: str | None
    caption: str | None
    price: dict | None
    estimate: dict | None
    handler_override: str | None
    inline: dict


def parse_review_body(body: Any) -> ReviewRequest:
    data = object_value(body, 'review request')
    request_id = identifier(data.get('request_id', 'review-' + sha256(encode(data).encode()).hexdigest()[:16]), 'request_id')
    slip_id, _ = _first(data, SLIP_ID_FIELDS)
    if slip_id is None:
        raise Rejected('missing-slip-id', 'review requires the old advice slip number (slip_id)')
    slip_id = identifier(slip_id, 'slip_id')
    at = _at_value(data, required=True)
    action = normalize_action(data.get('action', data.get('intent', data.get('mode'))))
    options_raw, _ = _first(data, OPTIONS_FIELDS)
    options = object_value(options_raw if options_raw is not None else {}, 'options')
    query, _ = _first(data, QUERY_FIELDS)
    if query is not None and (not isinstance(query, str) or not query.strip() or len(query) > 400):
        raise Rejected('invalid-query', 'query must contain between 1 and 400 characters')
    plan, _ = _first(data, PLAN_FIELDS)
    if plan is not None:
        plan = identifier(plan, 'plan')
    confirmation = normalize_confirmation(data, default_at=at)
    inline_slip = data.get('slip') if isinstance(data.get('slip'), dict) else (
        data.get('old_slip') if isinstance(data.get('old_slip'), dict) else (
            data.get('advice_slip') if isinstance(data.get('advice_slip'), dict) else None
        )
    )
    return ReviewRequest(request_id, slip_id, at, action, dict(options), query, plan, confirmation, inline_slip)


def parse_slip_body(body: Any, actor) -> SlipRegistration:
    data = object_value(body, 'advice slip')
    request_id = data.get('request_id')
    if request_id is not None:
        request_id = identifier(request_id, 'request_id')
    slip_id, _ = _first(data, SLIP_ID_FIELDS)
    if slip_id is None:
        raise Rejected('missing-slip-id', 'advice slip registration requires slip_id')
    slip_id = identifier(slip_id, 'slip_id')
    plan, _ = _first(data, PLAN_FIELDS)
    if plan is None:
        raise Rejected('missing-plan', 'advice slip requires the negotiated tariff plan (plan)')
    plan = identifier(plan, 'plan')
    budget_raw, _ = _first(data, BUDGET_FIELDS)
    if budget_raw is None:
        raise Rejected('missing-budget', 'advice slip requires the original approved budget (budget)')
    budget = budget_amount(budget_raw)
    at = _at_value(data, required=False)
    issued_at = data.get('issued_at', data.get('issue_at'))
    if issued_at is not None:
        issued_at = integer(issued_at, 'issued_at')
    row_version = data.get('row_version', data.get('revision'))
    if row_version is not None:
        row_version = integer(row_version, 'row_version', 1)
    query, _ = _first(data, QUERY_FIELDS)
    if query is not None:
        if not isinstance(query, str) or not query.strip() or len(query) > 400:
            raise Rejected('invalid-query', 'query must contain between 1 and 400 characters')
        query = query.strip()
    else:
        query = 'tou'
    options_raw, _ = _first(data, OPTIONS_FIELDS)
    options = object_value(options_raw if options_raw is not None else {}, 'options')
    resident_id = data.get('resident_id', data.get('household_id'))
    if resident_id is not None and (not isinstance(resident_id, str) or not resident_id.strip() or len(resident_id) > 120):
        raise Rejected('invalid-resident', 'resident_id must be a short string')
    caption = data.get('tariff_caption', data.get('caption'))
    if caption is not None and (not isinstance(caption, str) or len(caption) > 200):
        raise Rejected('invalid-caption', 'caption must be a string of at most 200 characters')
    price = None
    if isinstance(data.get('price'), dict):
        price = data['price']
    elif 'fixed_fee' in data or 'usage_fee' in data:
        price = {'fixed_fee': data.get('fixed_fee'), 'usage_fee': data.get('usage_fee', 0)}
    if price is not None:
        object_value(price, 'price')
        price = {
            'fixed_fee': money(price.get('fixed_fee', 0), 'fixed_fee'),
            'usage_fee': money(price.get('usage_fee', 0), 'usage_fee'),
        }
    estimate = data.get('estimate') if isinstance(data.get('estimate'), dict) else None
    handler_override = data.get('handler', data.get('agent', data.get('owner_subject')))
    if handler_override is not None and actor.administrator:
        if not isinstance(handler_override, str) or not handler_override.strip() or len(handler_override) > 120:
            raise Rejected('invalid-handler', 'handler must be a short subject string')
        handler_override = handler_override.strip()
    elif handler_override is not None:
        # 调用方无法在请求里声明身份：非操作员携带 handler 字段一律忽略，
        # 以服务端鉴权主体为准，避免伪造单号归属。
        handler_override = None
    return SlipRegistration(
        request_id, slip_id, plan, budget, at, issued_at, row_version, query,
        dict(options), resident_id.strip() if isinstance(resident_id, str) else None,
        caption, price, estimate, handler_override, data,
    )


def parse_confirmation_body(body: Any) -> ReviewRequest:
    """确认端点复用复核请求结构，强制 action=confirm 且携带同意凭据。"""
    request = parse_review_body(body)
    if request.confirmation is None or not request.confirmation['confirmed']:
        raise Rejected('resident-confirmation-required', 'reissue needs explicit resident confirmation', 422)
    return request
