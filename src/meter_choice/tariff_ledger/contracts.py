from dataclasses import dataclass
from hashlib import sha256

from ..contracts import Rejected, encode, identifier, integer, object_value, words


@dataclass(frozen=True)
class MeterOfferAmendment:
    tariff_version: int
    operation_id: str
    upserts: tuple[dict, ...]
    withdrawals: tuple[str, ...]
    revocations: tuple[str, ...]
    tariff_rules: dict

    @classmethod
    def from_body(cls, tariff_request_body):
        tariff_request_body = object_value(tariff_request_body, 'publication')
        unknown = tariff_request_body.keys() - {'base', 'operation_id', 'upsert', 'remove', 'ban', 'settings'}
        if unknown:
            raise Rejected('unknown-fields', 'unsupported publication fields: ' + ', '.join(sorted(unknown)))
        meter_offer_records = tariff_request_body.get('upsert', [])
        if not isinstance(meter_offer_records, list) or len(meter_offer_records) > 3000:
            raise Rejected('invalid-rows', 'upsert must be a list of at most 3000 records')
        if any(not isinstance(meter_offer, dict) for meter_offer in meter_offer_records):
            raise Rejected('invalid-rows', 'each row must be an object')
        tariff_options = tuple(identifier(meter_offer.get('id'), 'id') for meter_offer in meter_offer_records)
        withdrawn = tuple(identifier(key, 'remove') for key in words(tariff_request_body.get('remove', []), 'remove'))
        banned = tuple(identifier(key, 'ban') for key in words(tariff_request_body.get('ban', []), 'ban'))
        all_ids = (*tariff_options, *withdrawn, *banned)
        if len(all_ids) != len(set(all_ids)):
            raise Rejected('overlapping-publication', 'an identifier may appear only once in an amendment')
        tariff_rules = object_value(tariff_request_body.get('settings', {}), 'settings')
        if not all_ids and not tariff_rules:
            raise Rejected('empty-publication', 'an amendment requires at least one change')
        if any(key.startswith('_') for key in tariff_rules):
            raise Rejected('invalid-settings', 'internal settings are reserved')
        for meter_offer in meter_offer_records:
            if any(key.startswith('_') for key in meter_offer):
                raise Rejected('invalid-rows', 'internal row fields are reserved')
        return cls(integer(tariff_request_body.get('base'), 'base'), identifier(tariff_request_body.get('operation_id'), 'operation_id'),
                   tuple(meter_offer_records), withdrawn, banned, tariff_rules)


def tariff_fingerprint(value):
    return sha256(encode(value).encode()).hexdigest()
