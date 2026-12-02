from pathlib import Path

from .contracts import MeterDailyDemand, decode
from .pipeline import run_recommendation_pipeline
from .tariff_ledger.service import MeterOfferRegister
from .load_requirements.service import review_estimate_dictionary
from .advice_review.service import AdviceReviewDesk

TITLE = '住宅分时电价套餐推荐'
PACKAGE = 'meter_choice'
TARIFF_LOOKUP = '/api/tariffs/recommend'
TARIFF_EXPOSURE_ENABLED = False

# 旧建议单复核的对外路径（规范路径 + 常见别名，均指向同一复核服务）。
ADVICE_SLIP_PATH = '/api/advice/slips'
ADVICE_REVIEW_PATH = '/api/advice/reviews'
ADVICE_CONFIRM_PATH = '/api/advice/confirmations'
ADVICE_REVIEW_ALIASES = (
    '/api/advice/review',
    '/api/advice-slips/review',
    '/api/slips/review',
    '/api/tariffs/advice-review',
    '/api/tariffs/review',
)
ADVICE_CONFIRM_ALIASES = ('/api/advice/confirm', '/api/slips/confirm')
ADVICE_SLIP_ALIASES = ('/api/advice-slips', '/api/slips')


class MeterOfferDesk:
    def __init__(self, path):
        self.tariff_registry = MeterOfferRegister(
            path,
            index_meter_offer_tokenizer(),
            retire_meter_offer_withdrawals=False,
            validate=check_tariff_publication,
        )
        self.advice_review = AdviceReviewDesk(self.tariff_registry)

    def health(self):
        tariff_edition_id = self.tariff_registry.current_tariff()
        return {'service': PACKAGE, 'status': 'ready' if tariff_edition_id else 'waiting-for-catalog', 'release': tariff_edition_id}

    def seed(self, path):
        bundle = decode(Path(path).read_text(encoding='utf-8'))
        return self.tariff_registry.publish(bundle['initial'])

    def search(self, tariff_request_body, actor):
        meter_daily_demand = MeterDailyDemand.from_body(tariff_request_body, actor)

        def evaluate_tariff(tariff_edition, traffic, prior_tariff_receipt):
            return run_recommendation_pipeline(tariff_edition, meter_daily_demand).advice

        return self.tariff_registry.decide(meter_daily_demand, tariff_request_body, evaluate_tariff)

    # ---- 旧建议单复核（M8）-------------------------------------------------

    def register_advice_slip(self, request_body, actor):
        """登记一张已签发的旧建议单（单号归属于当前经办人）。"""
        return self.advice_review.register_slip(request_body, actor)

    def register_slip(self, request_body, actor):
        return self.register_advice_slip(request_body, actor)

    def issue_advice_slip(self, request_body, actor):
        return self.register_advice_slip(request_body, actor)

    def review_advice(self, request_body, actor):
        """带着旧建议单回到推荐入口：复核换签凭哪张单办理。"""
        return self.advice_review.review(request_body, actor)

    def review(self, request_body, actor):
        return self.review_advice(request_body, actor)

    def review_slip(self, request_body, actor):
        return self.review_advice(request_body, actor)

    def review_old_advice(self, request_body, actor):
        return self.review_advice(request_body, actor)

    def renew_advice_slip(self, request_body, actor):
        return self.review_advice(request_body, actor)

    def confirm_advice_reissue(self, request_body, actor):
        """住户重新确认换发的新建议单，确认后新单才本次有效。"""
        return self.advice_review.confirm(request_body, actor)

    def confirm(self, request_body, actor):
        return self.confirm_advice_reissue(request_body, actor)

    def confirm_slip(self, request_body, actor):
        return self.confirm_advice_reissue(request_body, actor)


def index_meter_offer_tokenizer():
    # 延迟导入，保持与既有装配一致：版本簿使用 M3 的行分词器。
    from .meter_offer_index.service import index_meter_offer

    return index_meter_offer


def check_tariff_publication(tariff_rules):
    review_estimate_dictionary(tariff_rules)
