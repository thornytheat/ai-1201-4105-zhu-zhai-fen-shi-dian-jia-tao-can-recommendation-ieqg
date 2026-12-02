from dataclasses import dataclass

from ..contracts import MeterOfferMatch


@dataclass(frozen=True)
class MeterOfferScreening:
    tariff_eligible: tuple[MeterOfferMatch, ...]
    tariff_rejections: dict[str, int]


@dataclass(frozen=True)
class MeterOfferClearance:
    code: str | None = None
    quantity: float | None = None
    details: tuple[str, ...] = ()

    @property
    def usable(self):
        return self.code is None
