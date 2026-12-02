
from ..contracts import MeterOfferMatch, Rejected, finite, words
from .contracts import tariff_terms


def cap(rules):
    value = rules.get('recall_limit', 100)
    if type(value) is not int or not 1 <= value <= 300:
        raise Rejected('invalid-recall-limit', 'recall_limit must be between 1 and 300')
    return value


def ordered(values):
    return sorted(values, key=lambda tariff_option: (-tariff_option.tariff_score, tariff_option.key))


def minimum_coverage(size, rules):
    ratio = finite(rules.get('minimum_coverage', 0.45), 'minimum_coverage', 0.01, 1.0)
    return max(1, int(size * ratio + 0.99999999))


def tariff_phrase_exclusions(tariff_query, candidate_words):
    raw = tariff_query.meter_daily_demand.options.get('exclude_terms', [])
    tariff_blocked = {word for phrase in words(raw, 'exclude_terms') for word in tariff_terms(phrase)}
    return bool(tariff_blocked & set(candidate_words))


def find_meter_offers(tariff_query, tariff_index, tariff_rules):
    tariff_query_value = set(tariff_query.tariff_terms)
    tariff_floor = minimum_coverage(len(tariff_query_value), tariff_rules)
    tariff_matches_in_scope = []
    for key, tariff_record in tariff_index.meter_offer_records.items():
        if tariff_phrase_exclusions(tariff_query, tariff_terms(tariff_record['tariff_caption'])):
            continue
        title = tariff_terms(tariff_record['tariff_caption'])
        fields = tariff_record.get('meter_offer_terms', [])
        descriptors = (tariff_terms(' '.join(value for value in fields if isinstance(value, str)))
                       if isinstance(fields, list) else ())
        exact = set(title) & tariff_query_value
        supplementary = set(descriptors) & tariff_query_value
        if len(exact | supplementary) < tariff_floor:
            continue
        codes = [word for word in tariff_query_value if any(character.isdigit() for character in word)]
        if codes and not set(codes) <= exact | supplementary:
            continue
        if tariff_query.meter_daily_demand.options.get('exact_phrase') is True and not any(
            title[i:i + len(tariff_query.tariff_terms)] == tariff_query.tariff_terms for i in range(len(title))
        ):
            continue
        route = tariff_record.get('channel', '')
        if isinstance(route, str) and route.casefold() in tariff_query_value:
            sources = ('structured', 'channel')
        else:
            sources = ('structured',)
        phrase = any(title[start:start + len(tariff_query.tariff_terms)] == tariff_query.tariff_terms for start in range(len(title)))
        tariff_score = (3 * len(exact) + len(supplementary - exact) + 2 * phrase) / (1 + len(title) ** 0.5)
        tariff_matches_in_scope.append(MeterOfferMatch(tariff_record, tariff_score, sources))
    return ordered(tariff_matches_in_scope)


def meter_offer_sources(meter_offer_records, request, rules):
    choices = request.options.get('service_contract_filter', [])
    if not isinstance(choices, list) or any(not isinstance(value, str) for value in choices):
        raise Rejected('invalid-tariff-origin', 'origin selection must be a list of codes')
    stations = rules.get('plan_change_stations', [])
    permitted = rules.get('plan_change_sources', [])
    if not isinstance(stations, list) or not isinstance(permitted, list):
        raise Rejected('invalid-tariff-provenance', 'publication must register its sources')
    if choices and not set(choices) <= set(stations):
        raise Rejected('unregistered-tariff-origin', 'the selected origin is outside current coverage')
    if not choices and not permitted:
        return meter_offer_records
    return tuple(item for item in meter_offer_records
                 if (not choices or item.get('service_contract') in choices)
                 and (not permitted or item.get('price_notice') in permitted))



def tariff_field_presence(records, input):
    tariff_requested = input.options.get('tariff_required_fields', [])
    if not isinstance(tariff_requested, list) or len(tariff_requested) > 8 or any(not isinstance(key, str) for key in tariff_requested):
        raise Rejected('invalid-required-fields', 'required_fields needs up to eight names')
    required = frozenset(tariff_requested)
    if not required:
        return records
    supported = frozenset(('night_share_pct', 'daily_offpeak_hours', 'demand_band_kw', 'account_review_days'))
    if not required <= supported:
        raise Rejected('invalid-required-fields', 'only known operational fields can be required')
    return tuple(meter_offer for meter_offer in records if all(meter_offer.get(key) is not None for key in required))
