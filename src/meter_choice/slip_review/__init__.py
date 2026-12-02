"""旧建议单复核的同义包名：``slip_review``。

完整实现位于 :mod:`meter_choice.advice_review`，这里仅做再导出，便于按
“建议单（slip）复核（review）”的命名习惯引用。
"""

from ..advice_review import (
    AdviceReviewDesk,
    AdviceReviewService,
    AdviceReviewer,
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
    review_slip,
    slip_view,
)

SlipReviewService = AdviceReviewDesk
SlipReviewDesk = AdviceReviewDesk

__all__ = [
    'AdviceReviewDesk', 'AdviceReviewService', 'AdviceReviewer',
    'SlipReviewService', 'SlipReviewDesk',
    'review_advice', 'review_slip', 'register_advice_slip', 'confirm_advice_reissue',
    'slip_view',
    'REVIEW_BUDGET_EXCEEDED', 'REVIEW_ORIGINAL_EFFECTIVE',
    'REVIEW_REISSUE_PENDING', 'REVIEW_REISSUE_EFFECTIVE',
    'SLIP_EFFECTIVE', 'SLIP_PENDING', 'SLIP_SUPERSEDED',
]
