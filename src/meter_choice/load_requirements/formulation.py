import re
import unicodedata

from ..contracts import Rejected
from .contracts import Token

_WORD = re.compile(r"[^\W_]+(?:[\u0300-\u036f]+|[-’'./][^\W_]+)*", re.UNICODE)


def fold(value):
    return unicodedata.normalize('NFKC', value).casefold()


def lex(text):
    return tuple(Token(fold(match.group()), match.start(), match.end())
                 for match in _WORD.finditer(text))


def tariff_tokens(text):
    return tuple(tariff_token.text for tariff_token in lex(text))


def tariff_span(tokens, original, selected, replacement):
    left, right = tokens[0].start, tokens[-1].end
    return {'span': [left, right], 'before': original[left:right],
            'after': ' '.join(replacement), 'rule': selected}


def dictionary(tariff_rules):
    entries = tariff_rules.get('meter_daily_demand_aliases', {})
    if not isinstance(entries, dict) or len(entries) > 1000:
        raise Rejected('invalid-dictionary', 'aliases must be a bounded map')
    tariff_cleaned_aliases = {}
    for source, tariff_target in entries.items():
        if not isinstance(tariff_target, str) or len(source) > 120 or len(tariff_target) > 120:
            raise Rejected('invalid-dictionary', 'each alias and expansion must be short text')
        original, replacement = tariff_tokens(source), tariff_tokens(tariff_target)
        if not original or not replacement or (original in tariff_cleaned_aliases and tariff_cleaned_aliases[original] != replacement):
            raise Rejected('invalid-dictionary', 'normalized alias keys must be nonempty and unambiguous')
        if any(any(ch.isdigit() for ch in word) for word in original) and not set(original) <= set(replacement):
            raise Rejected('protected-model-code', 'numeric identifiers must be preserved by alias expansion')
        tariff_cleaned_aliases[original] = replacement
    return tariff_cleaned_aliases


def expand(text, tariff_dictionary):
    tokens = lex(text)
    tariff_terms = tuple(tariff_token.text for tariff_token in tokens)
    tariff_maximum_terms = max(map(len, tariff_dictionary), default=0)
    tariff_result, tariff_changes = [], []
    offset = 0
    while offset < len(tokens):
        for tariff_width in range(min(tariff_maximum_terms, len(tokens) - offset), 0, -1):
            phrase = tariff_terms[offset:offset + tariff_width]
            if phrase in tariff_dictionary:
                expansion = tariff_dictionary[phrase]
                tariff_result.extend(expansion)
                tariff_changes.append(tariff_span(tokens[offset:offset + tariff_width], text, 'published-alias', expansion))
                offset += tariff_width
                break
        else:
            tariff_result.append(tariff_terms[offset])
            offset += 1
    return tuple(tariff_result), tariff_changes


def exact_limits(text, tariff_terms, markers):
    tokens = lex(text)
    query_model = {tariff_token.text for tariff_token in tokens if any(char.isdigit() for char in tariff_token.text)}
    if not query_model <= set(tariff_terms):
        raise Rejected('model-not-preserved', 'query rewriting lost a model identifier')
    groups = {fold(value) for value in markers}
    if groups and len(query_model & groups) > 1:
        raise Rejected('ambiguous-model', 'choose a single requested model')
    return query_model


UNITS = {'mm': 0.1, 'cm': 1.0, 'm': 100.0, 'kwh': 1.0, 'wh': 0.001, 'units': 1.0, 'kg': 1.0}
MEASUREMENT = re.compile(r'(?<!\w)minimum\s*[:=]\s*([0-9]+(?:\.[0-9]{1,3})?)\s*([a-z]+)(?!\w)', re.I)


def apply(tariff_draft, meter_daily_demand, tariff_rules):
    text = list(tariff_draft.text)
    tariff_measurements = list(MEASUREMENT.finditer(tariff_draft.text))
    if len(tariff_measurements) > 1:
        raise Rejected('conflicting-measure', 'supply a single absolute minimum')
    for match in tariff_measurements:
        unit = match[2].casefold()
        expected_tariff_version = tariff_rules.get('measurement_units', ['units'])
        if not isinstance(expected_tariff_version, list) or unit not in expected_tariff_version or unit not in UNITS:
            raise Rejected('incompatible-unit', 'minimum uses a different unit family')
        quantity = float(match[1]) * UNITS[unit]
        if not 0 < quantity <= 100_000 or ('minimum' in meter_daily_demand.options and abs(quantity - tariff_draft.tariff_minimum) > 1e-8):
            raise Rejected('conflicting-measure', 'explicit and inline measurements disagree or are outside range')
        tariff_draft.tariff_minimum = quantity
        text[match.start():match.end()] = ' ' * len(match.group())
    if re.search(r'(?<!\w)minimum\s*[:=]', ''.join(text), re.I):
        raise Rejected('invalid-measure', 'minimum must include a positive value and unit')
    tariff_draft.tariff_terms, tariff_draft.tariff_changes = expand(''.join(text), dictionary(tariff_rules))
