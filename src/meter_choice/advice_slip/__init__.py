"""旧建议单对象的同义包名：``advice_slip``。

“建议单”即 advice slip；复核与换发实现位于 :mod:`meter_choice.advice_review`。
"""

from ..advice_review import (
    AdviceReviewDesk,
    REVIEW_BUDGET_EXCEEDED,
    REVIEW_ORIGINAL_EFFECTIVE,
    REVIEW_REISSUE_EFFECTIVE,
    REVIEW_REISSUE_PENDING,
    SLIP_EFFECTIVE,
    SLIP_PENDING,
    SLIP_SUPERSEDED,
    confirm_advice_reissue,
    register_advice_slip,
    review_advice,
    review_advice_slip,
    review_slip,
    slip_view,
)

AdviceSlipReviewService = AdviceReviewDesk
AdviceSlipDesk = AdviceReviewDesk

__all__ = [
    'AdviceReviewDesk', 'AdviceSlipReviewService', 'AdviceSlipDesk',
    'review_advice', 'review_advice_slip', 'review_slip',
    'register_advice_slip', 'confirm_advice_reissue', 'slip_view',
    'REVIEW_BUDGET_EXCEEDED', 'REVIEW_ORIGINAL_EFFECTIVE',
    'REVIEW_REISSUE_PENDING', 'REVIEW_REISSUE_EFFECTIVE',
    'SLIP_EFFECTIVE', 'SLIP_PENDING', 'SLIP_SUPERSEDED',
]
