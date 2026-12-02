from collections import Counter

from .contracts import MeterOfferScreening
from .conditions import check_tariff_eligibility 


def visible_meter_offers(tariff_edition, tariff_query):
    return tariff_edition.meter_offer_records, {}


def review_tariff_match(tariff_match, tariff_query, tariff_rules):
    return check_tariff_eligibility(tariff_match.meter_offer, tariff_query, tariff_rules)


def screen_meter_offers(tariff_matches, tariff_query, tariff_rules):
    tariff_rejections = Counter()
    tariff_eligible_pool = []
    for tariff_match in tariff_matches:
        tariff_verdict = review_tariff_match(tariff_match, tariff_query, tariff_rules)
        if tariff_verdict.usable:
            tariff_eligible_pool.append(tariff_match.enrich(estimate_clearance_quantity=tariff_verdict.quantity, checks=tariff_verdict.details))
        else:
            tariff_rejections[tariff_verdict.code] += 1
    return MeterOfferScreening(tuple(tariff_eligible_pool), dict(tariff_rejections))


def tariff_eligibility_summary(tariff_result):
    return {'eligible': len(tariff_result.tariff_eligible), 'excluded': sum(tariff_result.tariff_rejections.values()),
            'reason_codes': tuple(sorted(tariff_result.tariff_rejections))}
