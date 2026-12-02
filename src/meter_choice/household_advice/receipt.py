from collections import Counter
from decimal import Decimal, ROUND_HALF_UP

from ..contracts import Rejected, finite
from .contracts import HouseholdAdvice, SUBJECT_FIELD


def title_row(item):
    return {SUBJECT_FIELD: item.key, 'tariff_caption': item.meter_offer['tariff_caption'], 'row_version': item.meter_offer['_revision'],
            'recall_channels': list(item.tariff_channels), 'order_score': item.tariff_signals['estimate_priority_score']}


def cash(value):
    return str(Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def reconcile_reasons(tariff_options, screened, tariff_context, tariff_selection):
    tariff_rejections = Counter(screened.tariff_rejections)
    tariff_rejections.update(tariff_context.held)
    tariff_rejections.update(tariff_selection.holds)
    if tariff_options.malformed:
        tariff_rejections['unindexable-label'] += tariff_options.malformed
    return dict(sorted(tariff_rejections.items()))


def tariff_proof_marker(tariff_match):
    return { 'context': tariff_match.tariff_signals['estimate_observation_mode'], 'checks': list(tariff_match.tariff_signals.get('checks', ())) }


def handoff_note(tariff_edition, tariff_query, items, tariff_rejections):
    messages = tariff_edition.tariff_rules.get('estimate_handoff_directory', {})
    if not isinstance(messages, dict):
        raise Rejected('invalid-handoff-rules', 'handoff_messages must be an object')
    if items:
        return None
    action = None
    if tariff_query.write_household_advice in messages:
        action = messages[tariff_query.write_household_advice]
    else:
        for code, _ in Counter(tariff_rejections).most_common():
            if code in messages:
                action = messages[code]
                break
    if action is None:
        action = messages.get('default')
    if action is None:
        return None
    if not isinstance(action, dict) or set(action) != {'team', 'action'} or any(
        not isinstance(value, str) or not 0 < len(value) < 200 for value in action.values()
    ):
        raise Rejected('invalid-handoff-rules', 'a handoff requires a team and action')
    return action


def estimate_bounds(value, error, fixed, variable):
    lower = fixed + variable * max(0.0, value - error)
    center = fixed + variable * value
    upper = fixed + variable * (value + error)
    return tuple(cash(tariff_number) for tariff_number in (lower, center, upper))


def format_household_advice(tariff_selection, tariff_query, tariff_edition):
    results = []
    feature_unit = tariff_edition.tariff_rules.get('feature_unit', 'units')
    estimate_unit = tariff_edition.tariff_rules.get('estimate_unit', feature_unit)
    for tariff_match in tariff_selection.found:
        raw, error = tariff_match.tariff_signals['estimate_observed_value'], tariff_match.tariff_signals['uncertainty']
        fixed = finite(tariff_match.meter_offer.get('fixed_fee', 0), 'fixed_fee')
        variable = finite(tariff_match.meter_offer.get('usage_fee', 1), 'usage_fee')
        lower, center, upper = estimate_bounds(raw, error, fixed, variable)
        tariff_response = title_row(tariff_match) | tariff_proof_marker(tariff_match)
        tariff_response['estimate'] = {'low': lower, 'typical': center, 'high': upper, 'unit': estimate_unit}
        tariff_response['feature'] = {'value': raw, 'unit': feature_unit, 'event_at': tariff_match.tariff_signals['sample_at'],
                               'schema': tariff_match.tariff_signals['feature_schema'], 'ignored': tariff_match.tariff_signals['feature_issues']}
        if 'distance' in tariff_match.tariff_signals:
            tariff_response['walk_m'] = tariff_match.tariff_signals['distance']
        results.append(tariff_response)
    return HouseholdAdvice(results, {'using_fallback': any(meter_offer['context'] == 'catalog-fallback' for meter_offer in results)})


def document_tariff_evidence(records, selected):
    decisions = {tariff_match.key: tariff_match for tariff_match in selected}
    for item in records:
        handle = item[SUBJECT_FIELD]
        tariff_verified = decisions.get(handle)
        if tariff_verified is None:
            raise Rejected('unknown-tariff-decision', 'a receipt refers to a record outside the selected set', 500)
        lineage = tariff_verified.tariff_signals.get('meter_offer_evidence', [])
        value = tariff_verified.tariff_signals.get('flexible_load_kw')
        if value is None:
            continue
        tariff_version = tariff_verified.tariff_signals['estimate_rules_release']
        item['tariff_context'] = {
            'flexible_load_kw': value, 'unit': tariff_verified.tariff_signals['estimate_measure_unit'],
            'rules_revision': tariff_version, 'source_observations': lineage,
        }


def plan_change_report(tariff_docket, tariff_selection, tariff_query, tariff_edition):
    selected = {tariff_match.key: tariff_match for tariff_match in tariff_selection.found}
    modeled = []
    for advice in tariff_docket.items:
        plan = selected[advice[SUBJECT_FIELD]]
        tariff_readings = plan.tariff_signals
        modeled.append({'plan': plan.key, 'contract_days': tariff_readings['commitment'],
                        'projected_savings': cash(tariff_readings['projected_savings']),
                        'upper_bill_estimate': cash(tariff_readings['expense']),
                        'meter_requires_interval': plan.meter_offer.get('requires_interval_meter') is True})
    low_risk = min((float(estimate['upper_bill_estimate']) for estimate in modeled), default=None)
    return {'cost_basis': modeled, 'lowest_upper_estimate': low_risk, 'meter_profile': tariff_query.meter_daily_demand.options.get('profile')}



def tariff_release_consistency(items, tariff_edition_id):
    superseded = []
    for item in items:
        updated = item['row_version']
        if updated > tariff_edition_id:
            raise Rejected('future-receipt-row', 'a result cannot refer to a row from a future publication', 500)
        if updated < tariff_edition_id:
            superseded.append(item[SUBJECT_FIELD])
    return {'unchanged_tariff_keys': sorted(superseded), 'last_rule_release': tariff_edition_id}
