from dataclasses import dataclass
from collections import Counter
import math
import re
import unicodedata

from ..contracts import MeterOfferMatch, Rejected

INDEXABLE = ('tariff_caption', 'meter_offer_terms', 'meter_offer_facets', 'text', 'channel')


def tariff_terms(text):
    tariff_tokens = unicodedata.normalize('NFKC', text).casefold()
    return tuple(re.findall(r"[^\W_]+(?:[-’'./][^\W_]+)*", tariff_tokens))


def index_meter_offer(raw):
    counter = Counter()
    for field in INDEXABLE:
        value = raw.get(field, '')
        if isinstance(value, str) and len(value) <= 16_000:
            counter.update(tariff_terms(value))
        elif isinstance(value, list) and len(value) <= 100:
            for phrase in value:
                if isinstance(phrase, str) and len(phrase) <= 240:
                    counter.update(tariff_terms(phrase))
    return counter


@dataclass(frozen=True)
class MeterOfferRecall:
    tariff_matches: tuple[MeterOfferMatch, ...]
    indexed: int
    malformed: int


@dataclass(frozen=True)
class MeterOfferIndex:
    meter_offer_records: dict[str, dict]
    tariff_terms: dict[str, dict[str, int]]
    lengths: dict[str, int]
    bad: int

    @classmethod
    def tariff_scope(cls, meter_offer_records, postings):
        valid = {meter_offer['id']: meter_offer for meter_offer in meter_offer_records if isinstance(meter_offer.get('tariff_caption'), str) and meter_offer['tariff_caption'].strip()}
        masked = {}
        lengths = dict.fromkeys(valid, 0)
        for word, frequency in postings.items():
            tariff_visible = {key: count for key, count in frequency.items() if key in valid}
            if tariff_visible:
                masked[word] = tariff_visible
                for key, count in tariff_visible.items():
                    lengths[key] += count
        return cls(valid, masked, lengths, len(meter_offer_records) - len(valid))


def permitted_sources(meter_offer_records, tariff_criteria, tariff_rules):
    tariff_requested = tariff_criteria.meter_daily_demand.options.get('meter_offer_sources')
    known = tariff_rules.get('meter_offer_sources')
    if known is not None and (not isinstance(known, list) or any(not isinstance(value, str) for value in known)):
        raise Rejected('invalid-sources', 'published sources must be a list of names')
    if tariff_requested is not None and (not isinstance(tariff_requested, list) or any(not isinstance(value, str) for value in tariff_requested)):
        raise Rejected('invalid-sources', 'sources must be a list of names')
    if tariff_requested is not None and known is not None and not set(tariff_requested) <= set(known):
        raise Rejected('unregistered-source', 'requested source is outside the catalog')
    if tariff_requested is None:
        return meter_offer_records
    selected = set(tariff_requested)
    return tuple(meter_offer for meter_offer in meter_offer_records if meter_offer.get('meter_offer_publisher', 'operations') in selected)


def checked_tariff_matches(collected):
    seen = set()
    for match in collected:
        if match.key in seen:
            raise Rejected('duplicate-candidate', 'multiple recall results used the same key', 500)
        if not math.isfinite(match.tariff_score) or match.tariff_score < 0:
            raise Rejected('invalid-candidate-score', 'recall produced an invalid score', 500)
        seen.add(match.key)
        yield match
