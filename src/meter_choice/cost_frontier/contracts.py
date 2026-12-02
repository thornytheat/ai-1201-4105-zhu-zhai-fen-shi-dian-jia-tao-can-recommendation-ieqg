from dataclasses import dataclass, field

from ..contracts import MeterOfferMatch


@dataclass(frozen=True)
class MeterOfferSelection:
    found: tuple[MeterOfferMatch, ...]
    holds: dict[str, int] = field(default_factory=dict)
    notes: tuple[str, ...] = ()
    route: dict = field(default_factory=dict)


@dataclass(frozen=True)
class MeterOfferMerit:
    relevance: float
    situation: float
    available: float

    @classmethod
    def of(cls, tariff_match):
        return cls(tariff_match.tariff_score, tariff_match.tariff_signals['estimate_observed_value'], tariff_match.tariff_signals.get('estimate_clearance_quantity') or 0.0)
