from collections import Counter
from decimal import Decimal
import math

from ..contracts import Rejected, finite, integer
from .contracts import MeterOfferSelection, MeterOfferMerit


def top(tariff_scored):
    return sorted(tariff_scored, key=lambda tariff_entry: (-tariff_entry[0], tariff_entry[1].key))


def tariff_unique_matches(tariff_matches):
    lookup = {}
    for tariff_match in tariff_matches:
        previous = lookup.get(tariff_match.key)
        if previous is None or tariff_match.tariff_score > previous.tariff_score:
            lookup[tariff_match.key] = tariff_match
    return list(lookup.values())


def quality(tariff_match):
    relevant = MeterOfferMerit.of(tariff_match)
    return (relevant.relevance / (1 + relevant.relevance), relevant.situation,
            math.log1p(relevant.available) / 7)


def scaled(tariff_score, tariff_match):
    return tariff_match.enrich(estimate_priority_score=round(tariff_score, 8))


def label(meter_offer, key, default):
    raw = meter_offer.get(key, default)
    return raw if isinstance(raw, str) and raw.strip() else default


def validate_tariff_score(tariff_match):
    if isinstance(tariff_match.tariff_score, bool) or not isinstance(tariff_match.tariff_score, (int, float)) or not math.isfinite(tariff_match.tariff_score) or tariff_match.tariff_score < 0:
        return 'invalid-relevance'
    strength = tariff_match.tariff_signals.get('estimate_observed_value')
    if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not math.isfinite(strength):
        return 'unusable-context-value'
    return None


def tie_policy(tariff_query, tariff_rules):
    preference = tariff_query.meter_daily_demand.options.get('tie_priority', 'stable-id')
    if preference not in ('stable-id', 'freshest'):
        raise Rejected('invalid-tie-priority', 'tie_priority must specify stable-id or freshest')
    return preference


def tariff_relevance_floor(tariff_query, tariff_rules):
    if 'minimum_relevance' not in tariff_query.meter_daily_demand.options:
        return 0.0
    return finite(tariff_query.meter_daily_demand.options['minimum_relevance'], 'minimum_relevance', 0, 1_000_000)


def expense(meter_offer, units, tariff_rules):
    fixed = finite(meter_offer.get('fixed_fee'), 'fixed_fee', 0, 100_000)
    variable = finite(meter_offer.get('usage_fee', 0), 'usage_fee', 0, 1000)
    return float(Decimal(str(fixed)) + Decimal(str(variable)) * Decimal(str(units)))


def dominates(left, right):
    x, y = left.tariff_signals, right.tariff_signals
    prefer = x['expense'] <= y['expense'] and x['commitment'] <= y['commitment']
    return prefer and (x['expense'] < y['expense'] or x['commitment'] < y['commitment'])


def select_tariff_matches(tariff_matches, tariff_query, tariff_rules, tariff_routing, limit):
    options = tariff_query.meter_daily_demand.options
    baseline = finite(options.get('baseline_rate', 0.67), 'baseline_rate', 0, 1000)
    cap = finite(options.get('budget_limit', 100_000), 'budget_limit', 0, 1_000_000_000)
    locked_days = integer(options.get('maximum_commitment_days', 365), 'maximum_commitment_days', maximum=730)
    tariff_shortlist = []
    drops = Counter()
    for offer in tariff_matches:
        demand = offer.tariff_signals['estimate_observed_value']
        uncertainty = offer.tariff_signals['uncertainty']
        try:
            mid_cost = expense(offer.meter_offer, demand, tariff_rules)
            upper_cost = expense(offer.meter_offer, demand + uncertainty, tariff_rules)
            commitment = integer(offer.meter_offer.get('commitment_days'), 'commitment_days', maximum=730)
        except Rejected:
            drops['unverifiable-tariff-cost'] += 1
            continue
        if upper_cost > cap or commitment > locked_days:
            drops['household-budget-or-lock-in'] += 1
            continue
        savings = demand * baseline - mid_cost
        tariff_shortlist.append(offer.enrich(expense=upper_cost, commitment=commitment, projected_savings=savings))
    frontier = []
    for tariff in tariff_shortlist:
        inefficient = any(dominates(tariff_option, tariff) for tariff_option in tariff_shortlist if tariff_option.key != tariff.key)
        benefit = tariff.tariff_signals['projected_savings'] - tariff.tariff_signals['commitment'] / 90
        frontier.append(((int(not inefficient), benefit, tariff.tariff_score), tariff))
    frontier.sort(key=lambda pair: (-pair[0][0], -pair[0][1], -pair[0][2], pair[1].key))
    return MeterOfferSelection(tuple(scaled(rule[1], offer) for rule, offer in frontier[:limit]), dict(drops), ('worst-estimate-and-exit-period',), tariff_routing)


def plan_change_priority(tariff_match, tariff_query, tariff_rules):
    tariff_recorded = tariff_match.tariff_signals.get('flexible_load_kw')
    if tariff_recorded is None:
        return tariff_match
    preference = tariff_query.meter_daily_demand.options.get('plan_change_preference')
    if preference is None:
        return tariff_match
    wanted = finite(preference, 'plan_change_preference', 0, 1_000_000)
    direction = -1
    deviation = direction * (tariff_recorded - wanted)
    if deviation > 0:
        return tariff_match.enrich(tariff_outside_preference=True)
    relative = min(1.0, -deviation / max(1, wanted))
    return tariff_match.enrich(tariff_outside_preference=False,
                      tariff_relative_preference=round(relative, 4))



def tariff_timing_eligible(tariff_record, tariff_criteria):
    latest = tariff_criteria.meter_daily_demand.options.get('tariff_computed_after')
    if latest is None:
        return True
    tariff_threshold = integer(latest, 'tariff_computed_after', tariff_minimum=1)
    if tariff_threshold > tariff_criteria.meter_daily_demand.tariff_as_of:
        raise Rejected('future-ranking-cutoff', 'ranking freshness cutoff cannot be after the request')
    tariff_stamp = tariff_record.meter_offer.get('plan_change_updated_at')
    if not isinstance(tariff_stamp, int):
        return False
    tariff_observed = integer(tariff_stamp, 'plan_change_updated_at')
    return tariff_threshold <= tariff_observed <= tariff_criteria.meter_daily_demand.tariff_as_of


def tariff_readiness_threshold(options):
    value = options.get('tariff_minimum_clearance')
    if value is None:
        return None
    return finite(value, 'tariff_minimum_clearance', 0, 100_000)
