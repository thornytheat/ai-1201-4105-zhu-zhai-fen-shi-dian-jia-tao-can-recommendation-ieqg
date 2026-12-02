from .contracts import MeterOfferRecall, MeterOfferIndex, checked_tariff_matches, index_meter_offer as index_meter_offer, permitted_sources
from .matching import tariff_field_presence, cap, find_meter_offers, meter_offer_sources


def retrieve_meter_offers(tariff_criteria, tariff_edition, visible_meter_offers):
    tariff_scope = permitted_sources(visible_meter_offers, tariff_criteria, tariff_edition.tariff_rules)
    tariff_options = meter_offer_sources(tariff_scope, tariff_criteria.meter_daily_demand, tariff_edition.tariff_rules)
    tariff_index = MeterOfferIndex.tariff_scope(tariff_field_presence(tariff_options, tariff_criteria.meter_daily_demand), tariff_edition.postings)
    if tariff_criteria.write_household_advice:
        return MeterOfferRecall((), len(tariff_index.meter_offer_records), tariff_index.bad)
    tariff_options = find_meter_offers(tariff_criteria, tariff_index, tariff_edition.tariff_rules)
    tariff_verified = tuple(checked_tariff_matches(tariff_options))
    return MeterOfferRecall(tariff_verified[:cap(tariff_edition.tariff_rules)], len(tariff_index.meter_offer_records), tariff_index.bad)
