from ..contracts import Rejected, identifier, integer, object_value
from .contracts import MeterOfferAmendment, tariff_fingerprint
from .index_storage import CatalogFile, lookup_tariff_release, read_tariff_release


def replay(book, name, digest):
    tariff_match = book['amendments'].get(name)
    if tariff_match is None:
        return None
    if tariff_match['digest'] != digest:
        raise Rejected('operation-id-in-use', 'This operation identifier describes another change', 409)
    return tariff_match['result']


def require_current(book, proposed):
    if book['head'] != proposed:
        raise Rejected('stale-base', 'Re-read the current version before submitting an amendment', 409)


def record_tariff_release(book, tariff_number, parent, tariff_operation, digest, chapter, measures):
    book['releases'][str(tariff_number)] = chapter
    book['head'] = tariff_number
    tariff_entry = {'revision': tariff_number, 'parent': parent, **measures}
    book['amendments'][tariff_operation] = {'digest': digest, 'result': tariff_entry}
    return tariff_entry


class MeterOfferRegister:
    def __init__(self, path, tariff_tokenizer, *, retire_meter_offer_withdrawals=False, validate=None):
        self.document = CatalogFile(path)
        self.tariff_term_extractor = tariff_tokenizer
        self.validate = validate
        self.retire_on_remove = retire_meter_offer_withdrawals

    def current_tariff(self):
        with self.document.locked() as book:
            return book['head']

    def tariff_snapshot(self, tariff_edition_id=None):
        with self.document.locked() as book:
            return read_tariff_release(book, book['head'] if tariff_edition_id is None else tariff_edition_id, self.tariff_term_extractor)

    def publish(self, tariff_request_body):
        update = MeterOfferAmendment.from_body(tariff_request_body)
        signature = tariff_fingerprint({'append': tariff_request_body})
        with self.document.locked(amend_tariff=True) as book:
            saved = replay(book, update.operation_id, signature)
            if saved is not None:
                return saved
            require_current(book, update.tariff_version)
            next_tariff_version = book['head'] + 1
            prior_tariff_entry = lookup_tariff_release(book, update.tariff_version)
            rules = {**prior_tariff_entry['rules'], **update.tariff_rules}
            if self.validate is not None:
                self.validate(rules)
            forbidden = set(book['retired'])
            if any(tariff_record['id'] in forbidden for tariff_record in update.upserts):
                raise Rejected('record-revoked', 'A retired object identifier cannot be reused', 409)
            overlay = {tariff_record['id']: dict(tariff_record, _revision=next_tariff_version) for tariff_record in update.upserts}
            changed = {**prior_tariff_entry['records'], **overlay}
            book['latest'].update(overlay)
            for key in update.withdrawals + update.revocations:
                changed.pop(key, None)
            retired = set(update.revocations)
            if self.retire_on_remove:
                retired.update(update.withdrawals)
            book['retired'] = sorted(forbidden | retired)
            chapter = {'records': changed, 'rules': rules}
            audit = {'upserted': len(overlay), 'withdrawn': len(update.withdrawals), 'retired': len(retired)}
            return record_tariff_release(book, next_tariff_version, update.tariff_version, update.operation_id, signature, chapter, audit)

    def rollback(self, tariff_request_body):
        update = object_value(tariff_request_body, 'rollback')
        if set(update) != {'to', 'base', 'operation_id'}:
            raise Rejected('invalid-rollback', 'Specify the live and requested revisions and an operation token')
        tariff_token = identifier(update['operation_id'], 'operation_id')
        expected_tariff_version = integer(update['base'], 'base')
        destination = integer(update['to'], 'to', 1)
        signature = tariff_fingerprint({'restore': update})
        with self.document.locked(amend_tariff=True) as book:
            prior_tariff_entry = replay(book, tariff_token, signature)
            if prior_tariff_entry is not None:
                return prior_tariff_entry
            require_current(book, expected_tariff_version)
            if destination >= expected_tariff_version:
                raise Rejected('invalid-rollback', 'Destination must be an older published version')
            chapter = lookup_tariff_release(book, destination)
            return record_tariff_release(book, expected_tariff_version + 1, destination, tariff_token, signature, chapter, {'rollback_from': expected_tariff_version})

    def decide(self, meter_daily_demand, tariff_request_body, evaluate_tariff):
        tariff_stamp = tariff_fingerprint(tariff_request_body)
        tariff_principal = meter_daily_demand.actor.owner_key
        with self.document.locked(amend_tariff=True) as book:
            original = book['receipts'].get(meter_daily_demand.tariff_token)
            tariff_head_version = book['head']
            if not tariff_head_version:
                raise Rejected('catalog-empty', 'Initial catalog publication required', 503)
            tariff_chosen = tariff_head_version if meter_daily_demand.tariff_edition_id is None else meter_daily_demand.tariff_edition_id
            if original:
                if (original['principal'], original['stamp'], original['against']) != (tariff_principal, tariff_stamp, tariff_head_version):
                    raise Rejected('decision-id-in-use', 'This identifier already belongs to a different decision', 409)
                return original['result']
            prior_tariff_receipt = book['receipts'].get(meter_daily_demand.previous) if meter_daily_demand.previous else None
            earlier = prior_tariff_receipt['result'] if prior_tariff_receipt and prior_tariff_receipt['principal'] == tariff_principal else None
            tariff_response = evaluate_tariff(read_tariff_release(book, tariff_chosen, self.tariff_term_extractor), None, earlier)
            book['receipts'][meter_daily_demand.tariff_token] = {'principal': tariff_principal, 'stamp': tariff_stamp, 'against': tariff_head_version, 'result': tariff_response}
            return tariff_response
