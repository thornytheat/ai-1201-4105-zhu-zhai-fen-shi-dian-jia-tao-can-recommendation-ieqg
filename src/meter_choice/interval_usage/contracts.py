from dataclasses import dataclass, field

from ..contracts import MeterOfferMatch


@dataclass(frozen=True)
class MeterOfferContext:
    tariff_matches: tuple[MeterOfferMatch, ...]
    held: dict[str, int]
    tariff_decision: dict = field(default_factory=dict)


@dataclass(frozen=True)
class MeterOfferReading:
    value: float
    observed_at: int
    tariff_version: int
    marker: str


@dataclass(frozen=True)
class MeterOfferHold:
    code: str
