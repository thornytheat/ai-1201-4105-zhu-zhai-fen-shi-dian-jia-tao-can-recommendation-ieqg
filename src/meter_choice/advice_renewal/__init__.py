"""旧建议单换发/续办的同义包名：``advice_renewal``。

完整实现位于 :mod:`meter_choice.advice_review`。
"""

from ..advice_review import (
    AdviceReviewDesk,
    REVIEW_BUDGET_EXCEEDED,
    REVIEW_ORIGINAL_EFFECTIVE,
    REVIEW_REISSUE_EFFECTIVE,
    REVIEW_REISSUE_PENDING,
    confirm_advice_reissue,
    register_advice_slip,
    renew_advice_slip,
    review_advice,
)

AdviceRenewalService = AdviceReviewDesk
RenewalDesk = AdviceReviewDesk

__all__ = [
    'AdviceReviewDesk', 'AdviceRenewalService', 'RenewalDesk',
    'review_advice', 'renew_advice_slip', 'register_advice_slip',
    'confirm_advice_reissue',
    'REVIEW_BUDGET_EXCEEDED', 'REVIEW_ORIGINAL_EFFECTIVE',
    'REVIEW_REISSUE_PENDING', 'REVIEW_REISSUE_EFFECTIVE',
]
