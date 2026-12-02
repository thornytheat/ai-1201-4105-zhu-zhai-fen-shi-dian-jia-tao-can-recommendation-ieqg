from ..contracts import Rejected, finite, identifier, integer, words
from .contracts import MeterOfferClearance


def row_status(meter_offer, tariff_query):
    if meter_offer.get('tariff_state') != 'open':
        return 'closed-record' if meter_offer.get('tariff_state') in ('closed', 'paused', 'withdrawn') else 'malformed-state'
    tariff_begin = integer(meter_offer.get('meter_offer_live_from'), 'meter_offer_live_from')
    end = integer(meter_offer.get('meter_offer_live_until'), 'meter_offer_live_until')
    if tariff_begin >= end:
        return 'invalid-effective-window'
    if not tariff_begin <= tariff_query.meter_daily_demand.tariff_as_of < end:
        return 'outside-effective-window'
    if meter_offer.get('area') != tariff_query.tariff_area and meter_offer.get('area') != '*':
        return 'out-of-area'
    if tariff_query.required:
        tariff_recorded = {value.casefold() for value in words(meter_offer.get('meter_offer_facets'), 'meter_offer_facets')}
        if not tariff_query.required <= tariff_recorded:
            return 'missing-requested-tag'
    flags = words(meter_offer.get('meter_offer_restrictions', []), 'meter_offer_restrictions')
    if 'suspended' in flags:
        return 'suspended-record'
    if 'administrative-hold' in flags:
        return 'administrative-hold'
    return None


def check_tariff_eligibility(meter_offer, tariff_query, tariff_rules):
    try:
        failure = row_status(meter_offer, tariff_query)
        if failure:
            return MeterOfferClearance(failure)
        holds = review_holds(meter_offer, tariff_query, tariff_rules)
        if holds:
            return MeterOfferClearance('operator-hold', details=holds)
        protection = clearance_record(meter_offer, tariff_query, tariff_rules)
        if protection:
            return MeterOfferClearance(protection)
        tariff_constraints = inspect_tariff_requirements(meter_offer, tariff_query.tariff_constraints)
        if tariff_constraints:
            return MeterOfferClearance('outside-tariff-measurements', details=tariff_constraints)
        band = finite(meter_offer.get('demand_band_kw'), 'demand_band_kw', 0, 100)
        tariff_chosen = finite(tariff_query.meter_daily_demand.options.get('max_load_kw', 0), 'max_load_kw', 0, 100)
        if band < tariff_chosen:
            return MeterOfferClearance('meter-demand-band-too-small')
        return tariff_conditions(meter_offer, tariff_query, tariff_rules)
    except Rejected as error:
        return MeterOfferClearance('malformed-' + error.code.removeprefix('invalid-'))


def request_flag(options, name):
    value = options.get(name, False)
    if type(value) is not bool:
        raise Rejected('invalid-boolean', f'{name} must be boolean')
    return value


def served_capacity(meter_offer, total_label, deduction_labels):
    stock = integer(meter_offer.get(total_label), total_label, maximum=100_000)
    deductions = tuple(integer(meter_offer.get(label, 0), label, maximum=100_000) for label in deduction_labels)
    if sum(deductions) > stock:
        return None
    return stock - sum(deductions)


def review_holds(meter_offer, tariff_query, tariff_rules):
    holds = meter_offer.get('meter_offer_holds', [])
    if not isinstance(holds, list) or len(holds) > 64:
        raise Rejected('invalid-review-holds', 'review_holds must list time-bounded holds')
    tariff_active = []
    for tariff_entry in holds:
        if not isinstance(tariff_entry, dict):
            raise Rejected('invalid-review-hold', 'review hold must be an object')
        start = integer(tariff_entry.get('from'), 'review hold start')
        until = integer(tariff_entry.get('until'), 'review hold end')
        if start >= until:
            raise Rejected('invalid-review-hold', 'invalid review hold interval')
        code = identifier(tariff_entry.get('code'), 'review hold code')
        scope = tariff_entry.get('audience', 'all')
        if scope not in ('all', 'public', 'operators'):
            raise Rejected('invalid-review-hold', 'unrecognized review hold audience')
        operator = tariff_query.meter_daily_demand.actor.administrator
        applicable = scope == 'all' or (scope == 'operators' and operator) or (scope == 'public' and not operator)
        if applicable and start <= tariff_query.meter_daily_demand.tariff_as_of < until:
            tariff_active.append(code)
    return tuple(sorted(set(tariff_active)))


def clearance_record(meter_offer, tariff_query, tariff_rules):
    wanted = tariff_rules.get('clearance_version')
    if wanted is None:
        return None
    required = integer(wanted, 'clearance_version', tariff_minimum=1, maximum=10_000)
    tariff_stamp = meter_offer.get('meter_offer_approval')
    if not isinstance(tariff_stamp, dict) or tariff_stamp.get('schema') != required:
        return 'clearance-version-unavailable'
    write_household_advice = integer(tariff_stamp.get('issued'), 'clearance issue time')
    expiry = integer(tariff_stamp.get('expires'), 'clearance expiry time')
    if not write_household_advice <= tariff_query.meter_daily_demand.tariff_as_of < expiry:
        return 'clearance-expired'
    issuers = words(tariff_rules.get('clearance_issuers', []), 'clearance_issuers')
    if issuers and tariff_stamp.get('issuer') not in issuers:
        return 'clearance-issuer-unrecognized'
    return None


def tariff_conditions(meter_offer, tariff_query, tariff_rules):
    if meter_offer.get('residential') is not True:
        return MeterOfferClearance('tariff-customer-class')
    profiles = words(meter_offer.get('supported_profiles', []), 'supported_profiles')
    profile = tariff_query.meter_daily_demand.options.get('profile', tariff_rules.get('default_profile', 'basic'))
    if not isinstance(profile, str) or profile not in profiles:
        return MeterOfferClearance('ineligible-meter-profile')
    if request_flag(tariff_query.meter_daily_demand.options, 'has_current_contract') and meter_offer.get('allows_switch') is not True:
        return MeterOfferClearance('switching-not-permitted')
    maximum = finite(meter_offer.get('contract_capacity'), 'contract_capacity')
    if maximum < tariff_query.tariff_minimum:
        return MeterOfferClearance('load-above-contract-capacity')
    if meter_offer.get('requires_interval_meter') is True and profile not in words(tariff_rules.get('interval_profiles', []), 'interval_profiles'):
        return MeterOfferClearance('interval-meter-required')
    return MeterOfferClearance(quantity=maximum, details=('qualified-residential', profile))


METER_MEASURES = {'night_share_pct': (100.0, 'min'), 'daily_offpeak_hours': (24.0, 'min'), 'demand_band_kw': (100.0, 'min'), 'account_review_days': (60.0, 'max')}


def inspect_tariff_requirements(tariff_option, tariff_requirements):
    failed = []
    for field, bound in tariff_requirements.items():
        tariff_width, direction = METER_MEASURES[field]
        measured = finite(tariff_option.get(field), field, 0, tariff_width)
        if direction == 'min' and measured < bound:
            failed.append(field)
        if direction == 'max' and measured > bound:
            failed.append(field)
    return tuple(failed)
