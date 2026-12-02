from dataclasses import dataclass, field

from ..contracts import MeterDailyDemand, Rejected, finite, words

AREA = 'meter'


@dataclass(frozen=True)
class Token:
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class MeterDailyDemandQuery:
    meter_daily_demand: MeterDailyDemand
    tariff_terms: tuple[str, ...]
    tariff_area: str
    tariff_minimum: float
    required: frozenset[str]
    tariff_changes: tuple[dict, ...] = ()
    endpoints: tuple[str, ...] = ()
    followup: bool = False
    write_household_advice: str | None = None
    tariff_constraints: dict[str, float] = field(default_factory=dict)


@dataclass
class MeterDailyDemandDraft:
    text: str
    tariff_area: str
    tariff_minimum: float
    tariff_terms: tuple[str, ...] = ()
    tariff_changes: list[dict] = field(default_factory=list)
    endpoints: tuple[str, ...] = ()
    followup: bool = False
    write_household_advice: str | None = None


def start(meter_daily_demand, rules):
    tariff_chosen = meter_daily_demand.options.get(AREA, rules.get('meter_default', ''))
    if not isinstance(tariff_chosen, str) or len(tariff_chosen.strip()) > 64:
        raise Rejected('invalid-area', f'{AREA} must be a short string')
    tariff_minimum = finite(meter_daily_demand.options.get('minimum', 0), 'minimum', maximum=100_000)
    required = words(meter_daily_demand.options.get('meter_daily_demand_requires', []), 'meter_daily_demand_requires')
    return MeterDailyDemandDraft(meter_daily_demand.text, tariff_chosen.strip().casefold(), tariff_minimum), frozenset(tag.casefold() for tag in required)


def review_areas(tariff_rules):
    areas = tariff_rules.get('meter_coverage', [])
    if not isinstance(areas, list) or len(areas) > 100:
        raise Rejected('invalid-areas', 'areas must be a bounded list')
    normal = [value.strip().casefold() for value in words(areas, 'meter_coverage')]
    if len(set(normal)) != len(normal) or any(len(value) > 64 for value in normal):
        raise Rejected('invalid-areas', 'area names must be distinct after normalization')
    if areas != normal:
        raise Rejected('invalid-areas', 'published areas must use their canonical lowercase names')
    default = tariff_rules.get('meter_default', '')
    if normal and default not in normal:
        raise Rejected('invalid-default-area', 'default_area must belong to published coverage')
    return normal


def allow_required_terms(required, tariff_rules):
    if 'meter_daily_demand_allowed_facets' not in tariff_rules:
        return
    allowed = {tag.casefold() for tag in words(tariff_rules['meter_daily_demand_allowed_facets'], 'meter_daily_demand_allowed_facets')}
    if not required <= allowed:
        raise Rejected('invalid-required-tag', 'one or more constraints are outside this catalog')


METER_DAILY_DEMAND = {'night_share_pct': (100.0, 'min'), 'daily_offpeak_hours': (24.0, 'min'), 'demand_band_kw': (100.0, 'min'), 'account_review_days': (60.0, 'max')}


def read_meter_daily_demand(options):
    tariff_payload = options.get('meter_daily_demand', {})
    if not isinstance(tariff_payload, dict):
        raise Rejected('invalid-tariff-requirements', 'supply requirements as named measurements')
    unknown = tariff_payload.keys() - METER_DAILY_DEMAND.keys()
    if unknown:
        raise Rejected('unsupported-tariff-measurement', 'unrecognized measures: ' + ', '.join(sorted(unknown)))
    return {name: finite(value, name, maximum=METER_DAILY_DEMAND[name][0])
            for name, value in tariff_payload.items()}
