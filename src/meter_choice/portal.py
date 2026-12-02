from dataclasses import replace
from pathlib import Path

from .contracts import MeterDailyDemand, decode
from .tariff_ledger.service import MeterOfferRegister
from .load_requirements.service import parse_tariff_query, review_estimate_dictionary
from .meter_offer_index.service import index_meter_offer, retrieve_meter_offers
from .service_qualification.service import screen_meter_offers, visible_meter_offers 
from .interval_usage.service import context_for_meter_offers 
from .cost_frontier.service import order_tariff_matches
from .household_advice.service import write_household_advice

TITLE = '住宅分时电价套餐推荐'
PACKAGE = 'meter_choice'
TARIFF_LOOKUP = '/api/tariffs/recommend'
TARIFF_EXPOSURE_ENABLED = False


class MeterOfferDesk:
    def __init__(self, path):
        self.tariff_registry = MeterOfferRegister(path, index_meter_offer, retire_meter_offer_withdrawals=False, validate=check_tariff_publication)

    def health(self):
        tariff_edition_id = self.tariff_registry.current_tariff()
        return {'service': PACKAGE, 'status': 'ready' if tariff_edition_id else 'waiting-for-catalog', 'release': tariff_edition_id}

    def seed(self, path):
        bundle = decode(Path(path).read_text(encoding='utf-8'))
        return self.tariff_registry.publish(bundle['initial'])

    def search(self, tariff_request_body, actor):
        meter_daily_demand = MeterDailyDemand.from_body(tariff_request_body, actor)

        def evaluate_tariff(tariff_edition, traffic, prior_tariff_receipt):
            tariff_query = parse_tariff_query(meter_daily_demand, tariff_edition.tariff_rules)

            tariff_visible, tariff_exclusions = visible_meter_offers(tariff_edition, tariff_query)
            pool = retrieve_meter_offers(tariff_query, tariff_edition, tariff_visible)
            tariff_eligible_pool = screen_meter_offers(pool.tariff_matches, tariff_query, tariff_edition.tariff_rules)
            if tariff_exclusions:
                tariff_eligible_pool = replace(tariff_eligible_pool, tariff_rejections=tariff_eligible_pool.tariff_rejections | tariff_exclusions)
            contextual = context_for_meter_offers(tariff_eligible_pool.tariff_eligible, tariff_query, tariff_edition, traffic)
            selected = order_tariff_matches(contextual, tariff_query, tariff_edition.tariff_rules)
            return write_household_advice(tariff_edition, tariff_query, pool, tariff_eligible_pool, contextual, selected)

        return self.tariff_registry.decide(meter_daily_demand, tariff_request_body, evaluate_tariff)


def check_tariff_publication(tariff_rules):
    review_estimate_dictionary(tariff_rules)
