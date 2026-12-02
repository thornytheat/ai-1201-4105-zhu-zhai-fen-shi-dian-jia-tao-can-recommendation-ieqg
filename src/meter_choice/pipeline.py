"""推荐流水线：把版本簿、查询解析、召回、资格、特征与费用排序串成一次建议。

``MeterOfferDesk.search`` 与旧建议单复核共用同一套阶段，保证复核按现价
重估时与套餐推荐入口给出的口径完全一致。
"""

from dataclasses import dataclass

from .load_requirements.service import parse_tariff_query
from .meter_offer_index.service import index_meter_offer, retrieve_meter_offers
from .service_qualification.service import screen_meter_offers, visible_meter_offers
from .interval_usage.service import context_for_meter_offers
from .cost_frontier.service import order_tariff_matches
from .household_advice.service import write_household_advice


@dataclass(frozen=True)
class RecommendationPipeline:
    advice: dict
    tariff_query: object
    pool: object
    screened: object
    contextual: object
    selected: object


def run_recommendation_pipeline(tariff_edition, meter_daily_demand):
    tariff_query = parse_tariff_query(meter_daily_demand, tariff_edition.tariff_rules)

    tariff_visible, tariff_exclusions = visible_meter_offers(tariff_edition, tariff_query)
    pool = retrieve_meter_offers(tariff_query, tariff_edition, tariff_visible)
    eligible_pool = screen_meter_offers(pool.tariff_matches, tariff_query, tariff_edition.tariff_rules)
    if tariff_exclusions:
        from dataclasses import replace

        eligible_pool = replace(
            eligible_pool,
            tariff_rejections=eligible_pool.tariff_rejections | tariff_exclusions,
        )
    contextual = context_for_meter_offers(
        eligible_pool.tariff_eligible, tariff_query, tariff_edition, None
    )
    selected = order_tariff_matches(contextual, tariff_query, tariff_edition.tariff_rules)
    advice = write_household_advice(
        tariff_edition, tariff_query, pool, eligible_pool, contextual, selected
    )
    return RecommendationPipeline(advice, tariff_query, pool, eligible_pool, contextual, selected)


# 复核模块按行版本读取目录时使用同一分词器。
pipeline_tokenizer = index_meter_offer
