"""M8 旧建议单复核（advice review）。

入口：

- ``MeterOfferDesk.review_advice(body, actor)``（HTTP ``POST /api/advice/reviews``）
- ``MeterOfferDesk.register_advice_slip(body, actor)``
- ``MeterOfferDesk.confirm_advice_reissue(body, actor)``
- ``AdviceReviewDesk(register_or_desk).review(...)``
- CLI：``python -m meter_choice review review.json``
"""

from .contracts import (
    ACTION_CONFIRM,
    ACTION_CONTINUE,
    ACTION_REISSUE,
    ACTION_REVIEW,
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
    parse_confirmation_body,
    parse_review_body,
    parse_slip_body,
    review_receipt_hash,
)
from .service import (
    AdviceReviewDesk,
    confirm_advice_reissue,
    register_advice_slip,
    review_advice,
    review_advice_slip,
    review_old_advice,
    review_slip,
    renew_advice_slip,
    slip_view,
)

__all__ = [
    'AdviceReviewDesk', 'AdviceReviewService', 'AdviceReviewer',
    'ReviewRequest', 'SlipRegistration', 'slip_view',
    'review_advice', 'review_advice_slip', 'review_slip',
    'review_old_advice', 'renew_advice_slip',
    'register_advice_slip', 'confirm_advice_reissue',
    'parse_review_body', 'parse_slip_body', 'parse_confirmation_body',
    'review_receipt_hash',
    'ACTION_REVIEW', 'ACTION_CONTINUE', 'ACTION_REISSUE', 'ACTION_CONFIRM',
    'SLIP_ACTIVE', 'SLIP_EFFECTIVE', 'SLIP_PENDING', 'SLIP_SUPERSEDED', 'SLIP_BLOCKED',
    'REVIEW_REGISTERED', 'REVIEW_ORIGINAL_EFFECTIVE', 'REVIEW_BUDGET_EXCEEDED',
    'REVIEW_PLAN_UNAVAILABLE', 'REVIEW_REISSUE_PENDING', 'REVIEW_REISSUE_EFFECTIVE',
    'REVIEW_CONFIRMED',
]

# 类名同义导出，兼容不同的命名习惯。
AdviceReviewService = AdviceReviewDesk
AdviceReviewer = AdviceReviewDesk
SlipReviewDesk = AdviceReviewDesk
