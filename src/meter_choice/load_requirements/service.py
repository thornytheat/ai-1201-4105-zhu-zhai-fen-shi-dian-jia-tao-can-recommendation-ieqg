from ..contracts import Rejected
from .contracts import MeterDailyDemandQuery, allow_required_terms, read_meter_daily_demand, review_areas, start
from .formulation import apply, dictionary


def review_estimate_dictionary(tariff_rules):
    dictionary(tariff_rules)
    review_areas(tariff_rules)
    allow_required_terms(frozenset(), tariff_rules)


def parse_tariff_query(meter_daily_demand, tariff_rules):
    tariff_draft, required = start(meter_daily_demand, tariff_rules)
    apply(tariff_draft, meter_daily_demand, tariff_rules)
    allowed = review_areas(tariff_rules)
    allow_required_terms(required, tariff_rules)
    if tariff_draft.tariff_area and allowed and tariff_draft.tariff_area not in allowed:
        raise Rejected('unknown-area', f'{tariff_draft.tariff_area} is outside published coverage')
    if not tariff_draft.tariff_terms and not tariff_draft.write_household_advice:
        raise Rejected('empty-terms', 'query contains no searchable terms')
    unique_terms = tuple(dict.fromkeys(tariff_draft.tariff_terms))
    if len(unique_terms) > 48:
        raise Rejected('too-many-terms', 'at most 48 distinct search terms are allowed')
    return MeterDailyDemandQuery(meter_daily_demand, unique_terms, tariff_draft.tariff_area, tariff_draft.tariff_minimum, required,
                       tuple(tariff_draft.tariff_changes), tariff_draft.endpoints, tariff_draft.followup, tariff_draft.write_household_advice, read_meter_daily_demand(meter_daily_demand.options))
