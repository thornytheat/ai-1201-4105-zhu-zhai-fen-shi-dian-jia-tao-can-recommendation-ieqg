from collections import Counter

from ..contracts import Rejected
from .contracts import MeterOfferSelection
from .selection import tariff_timing_eligible, tariff_readiness_threshold, tariff_relevance_floor, select_tariff_matches, validate_tariff_score, tie_policy, tariff_unique_matches, plan_change_priority


def order_tariff_matches(tariff_context, tariff_query, tariff_rules):
    valid = []
    tariff_omitted = Counter()
    tariff_threshold = tariff_relevance_floor(tariff_query, tariff_rules)
    clearance = tariff_readiness_threshold(tariff_query.meter_daily_demand.options)
    for tariff_match in tariff_unique_matches(tariff_context.tariff_matches):
        write_household_advice = validate_tariff_score(tariff_match)
        if write_household_advice:
            tariff_omitted[write_household_advice] += 1
        elif not tariff_timing_eligible(tariff_match, tariff_query):
            tariff_omitted['older-than-requested-observation'] += 1
        elif clearance is not None and (tariff_match.tariff_signals.get('estimate_clearance_quantity') or 0) < clearance:
            tariff_omitted['requested-clearance-unavailable'] += 1
        elif tariff_match.tariff_score < tariff_threshold:
            tariff_omitted['insufficient-relevance'] += 1
        else:
            tariff_option = plan_change_priority(tariff_match, tariff_query, tariff_rules)
            if tariff_option.tariff_signals.get('tariff_outside_preference'):
                tariff_omitted['tariff-request-preference'] += 1
            else:
                valid.append(tariff_option)
    limit = tariff_query.meter_daily_demand.limit
    if not valid:
        return MeterOfferSelection((), dict(tariff_omitted), ('no-eligible-candidates',), tariff_context.tariff_decision)
    tariff_outcome = select_tariff_matches(valid, tariff_query, tariff_rules, tariff_context.tariff_decision, limit)
    tariff_priority = tie_policy(tariff_query, tariff_rules)
    found = tariff_outcome.found
    if tariff_priority == 'freshest' and len(found) > 1 and len({tariff_match.tariff_signals['estimate_priority_score'] for tariff_match in found}) == 1:
        found = tuple(sorted(found, key=lambda tariff_match: (-tariff_match.meter_offer['_revision'], tariff_match.key)))
    returned = {tariff_match.key for tariff_match in found}
    tariff_eligible = {tariff_match.key for tariff_match in valid}
    if len(returned) != len(tariff_outcome.found) or len(returned) > limit or not returned <= tariff_eligible:
        raise Rejected('invalid-selection-set', 'selection violated uniqueness, capacity or eligibility', 500)
    tariff_omitted.update(tariff_outcome.holds)
    return MeterOfferSelection(found, dict(tariff_omitted), tariff_outcome.notes, tariff_outcome.route)
