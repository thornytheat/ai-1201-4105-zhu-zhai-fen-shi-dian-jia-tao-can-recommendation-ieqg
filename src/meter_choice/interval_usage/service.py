from collections import Counter

from ..contracts import Rejected
from .contracts import MeterOfferContext, MeterOfferHold
from .observations import tariff_observation_window, estimate_feature, verify_tariff_provenance, bind_estimate_observation 





def context_for_meter_offers(tariff_matches, tariff_criteria, tariff_edition, traffic):
    tariff_routing = {}
    screened = []
    holds = Counter()
    for tariff_match in tariff_matches:
        try:
            if not tariff_observation_window(tariff_match, tariff_edition, tariff_criteria.meter_daily_demand):
                holds['business-reading-too-old'] += 1
                continue
            proved, tariff_reason = verify_tariff_provenance(tariff_match, tariff_edition, tariff_criteria)
            value = MeterOfferHold(tariff_reason) if tariff_reason else estimate_feature(tariff_match, tariff_criteria, tariff_edition, tariff_routing)
            if not isinstance(value, MeterOfferHold):
                value = bind_estimate_observation(value, tariff_criteria, tariff_edition)
            if proved is not None and not isinstance(value, MeterOfferHold):
                value = value.enrich(provenance=proved)
        except Rejected as write_household_advice:
            value = MeterOfferHold('malformed-' + write_household_advice.code.removeprefix('invalid-'))
        if isinstance(value, MeterOfferHold):
            holds[value.code] += 1
        else:
            screened.append(value)
    return MeterOfferContext(tuple(screened), dict(holds), tariff_routing)
