
from ..contracts import Rejected, finite, identifier, integer
from .contracts import MeterOfferHold, MeterOfferReading


def setting_int(tariff_rules, key, default, maximum=4_102_444_800):
    return integer(tariff_rules.get(key, default), key, maximum=maximum)


def with_tariff_facts(tariff_match, value, marker, **values):
    return tariff_match.enrich(estimate_observed_value=value, estimate_observation_mode=marker, **values)


def time_value(meter_offer, key):
    return integer(meter_offer.get(key), key)


def verify_tariff_provenance(tariff_match, tariff_edition, tariff_query):
    origin = tariff_match.meter_offer.get('estimate_published_signal')
    if origin is None and tariff_edition.tariff_rules.get('require_provenance') is not True:
        return None, None
    if not isinstance(origin, dict):
        return None, 'signal-provenance-missing'
    source = identifier(origin.get('publisher'), 'signal publisher')
    channels = tariff_edition.tariff_rules.get('estimate_signal_publishers', [])
    if not isinstance(channels, list) or any(not isinstance(value, str) for value in channels):
        raise Rejected('invalid-signal-sources', 'allowed signal publishers must be a list')
    if channels and source not in channels:
        return None, 'signal-publisher-untrusted'
    time = integer(origin.get('recorded_at'), 'signal recorded time')
    if time > tariff_query.meter_daily_demand.tariff_as_of:
        return None, 'signal-provenance-from-future'
    tariff_version = integer(origin.get('batch'), 'signal batch', tariff_minimum=1)
    return {'publisher': source, 'observed_at': time, 'batch': tariff_version, 'release': tariff_edition.tariff_edition_id}, None


def observations(meter_offer, tariff_rules, tariff_as_of):
    samples = meter_offer.get('samples', [])
    if not isinstance(samples, list) or len(samples) > 256:
        return [], {'invalid-series'}
    desired = integer(tariff_rules.get('feature_schema', 2), 'feature_schema', 1, 50)
    spec = tariff_rules.get('feature_migrations', {})
    if not isinstance(spec, dict):
        raise Rejected('invalid-feature-migrations', 'feature_migrations must be an object')
    age_limit = setting_int(tariff_rules, 'maximum_sample_age', 3600, 604800)
    tariff_eligible, rejected = [], set()
    for tariff_entry in samples:
        try:
            if not isinstance(tariff_entry, dict):
                raise Rejected('invalid-observation', 'sample must be an object')
            event = time_value(tariff_entry, 'at')
            tariff_received = time_value(tariff_entry, 'received_at')
            if tariff_received < event or max(event, tariff_received) > tariff_as_of or tariff_as_of - event > age_limit:
                rejected.add('future-or-stale-observation')
                continue
            schema = integer(tariff_entry.get('schema'), 'schema', 1, 50)
            raw = finite(tariff_entry.get('value'), 'value')
            if schema == desired:
                tariff_eligible.append(MeterOfferReading(raw, event, schema, 'native'))
                continue
            migration = spec.get(str(schema))
            if not isinstance(migration, dict) or migration.get('target') != desired:
                rejected.add('unsupported-schema')
                continue
            multiplier = finite(migration.get('multiplier'), 'multiplier', 0.000001, 1000)
            offset = finite(migration.get('offset', 0), 'offset', -100_000, 100_000)
            converted = finite(raw * multiplier + offset, 'converted')
            tariff_eligible.append(MeterOfferReading(converted, event, schema, 'converted'))
        except Rejected:
            rejected.add('invalid-observation')
    return tariff_eligible, rejected


def estimate_feature(tariff_match, tariff_query, tariff_edition, tariff_routing):
    tariff_rules, tariff_as_of = tariff_edition.tariff_rules, tariff_query.meter_daily_demand.tariff_as_of
    values, issues = observations(tariff_match.meter_offer, tariff_rules, tariff_as_of)
    if not values:
        default = finite(tariff_rules.get('fallback_feature', 0), 'fallback_feature')
        return with_tariff_facts(tariff_match, default, 'catalog-fallback', feature_schema=None, sample_at=None,
                        feature_issues=sorted(issues), uncertainty=finite(tariff_rules.get('fallback_error', 5), 'fallback_error'))
    most_recent = max(reading.observed_at for reading in values)
    nearest = [reading for reading in values if reading.observed_at == most_recent]
    native = [reading for reading in nearest if reading.marker == 'native']
    nearest = native or nearest
    if len({reading.value for reading in nearest}) != 1:
        return MeterOfferHold('conflicting-feature-observations')
    tariff_active = min(nearest, key=lambda reading: reading.tariff_version)
    error = finite(tariff_rules.get('native_error' if tariff_active.marker == 'native' else 'converted_error', 1), 'observation_error')
    return with_tariff_facts(tariff_match, tariff_active.value, tariff_active.marker, feature_schema=tariff_active.tariff_version,
                    sample_at=tariff_active.observed_at, feature_issues=sorted(issues), uncertainty=error)


def calculate_bands(meter_offer, tariff_requested):
    first = finite(meter_offer.get('night_share_pct'), 'night_share_pct', 0, 100.0)
    second = finite(meter_offer.get('daily_offpeak_hours'), 'daily_offpeak_hours', 0, 24.0)
    third = finite(meter_offer.get('demand_band_kw'), 'demand_band_kw', 0, 100.0)
    fourth = finite(meter_offer.get('account_review_days'), 'account_review_days', 0, 60.0)
    if min(first, second, third, fourth) < 0:
        raise Rejected('negative-operational-reading', 'operational readings must be nonnegative')
    tariff_observed = third * first / 100
    return round(tariff_observed * min(1, second / 8), 4)


def bind_estimate_observation(tariff_match, tariff_criteria, tariff_edition):
    capture_field = 'plan_change_updated_at'
    batch_field = 'plan_change_batch'
    now = tariff_criteria.meter_daily_demand.tariff_as_of
    meter_offer_records = tariff_match.meter_offer.get('segments') or [tariff_match.meter_offer]
    values = []
    provenance = set()
    for tariff_record in meter_offer_records:
        if capture_field not in tariff_record:
            continue
        tariff_recorded = integer(tariff_record[capture_field], capture_field)
        if tariff_recorded > now:
            continue
        batch = identifier(tariff_record.get(batch_field), batch_field)
        values.append(calculate_bands(tariff_record, tariff_criteria.tariff_constraints))
        provenance.add((tariff_record['_revision'], batch, tariff_recorded))
    if not values:
        return tariff_match.enrich(flexible_load_kw=None, meter_offer_evidence=[])
    metric = values[0]
    certified = [{'release': tariff_number, 'batch': lot, 'as_of': tariff_clock} for tariff_number, lot, tariff_clock in sorted(provenance)]
    return tariff_match.enrich(flexible_load_kw=round(metric, 3), meter_offer_evidence=certified,
                      estimate_measure_unit='kW', estimate_rules_release=tariff_edition.tariff_edition_id)



def tariff_observation_window(tariff_match, tariff_edition, meter_daily_demand):
    age_label = 'plan_change_max_age_seconds'
    maximum = tariff_edition.tariff_rules.get(age_label)
    if maximum is None:
        return True
    allowed_age = integer(maximum, age_label, 0, 604800)
    stamp_field = 'plan_change_updated_at'
    batches = tariff_match.meter_offer.get('segments') or [tariff_match.meter_offer]
    for tariff_entry in batches:
        value = tariff_entry.get(stamp_field)
        if type(value) is not int or not 0 <= meter_daily_demand.tariff_as_of - value <= allowed_age:
            return False
    return True
