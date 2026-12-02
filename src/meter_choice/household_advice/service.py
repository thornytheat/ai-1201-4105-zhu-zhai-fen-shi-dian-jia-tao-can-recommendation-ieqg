from hashlib import sha256

from ..contracts import encode
from .contracts import HouseholdAdviceCounts, FALLBACK, READY, SUBJECT_FIELD, verify_tariff_items
from .receipt import tariff_release_consistency, format_household_advice, plan_change_report, document_tariff_evidence, handoff_note, reconcile_reasons


def write_household_advice(tariff_edition, tariff_query, tariff_options, screened, tariff_context, tariff_selection):
    tariff_docket = format_household_advice(tariff_selection, tariff_query, tariff_edition)
    verify_tariff_items(tariff_docket.items, SUBJECT_FIELD)
    document_tariff_evidence(tariff_docket.items, tariff_selection.found)
    tariff_counts = HouseholdAdviceCounts(tariff_options.indexed, len(tariff_options.tariff_matches), len(screened.tariff_eligible),
                      len(tariff_context.tariff_matches), len(tariff_docket.items))
    tariff_response = {'state': READY if tariff_docket.items else FALLBACK, 'items': tariff_docket.items,
                'release': tariff_edition.tariff_edition_id, 'live_release': tariff_edition.tariff_head_version, 'at': tariff_query.meter_daily_demand.tariff_as_of,
                'request_id': tariff_query.meter_daily_demand.tariff_token, 'matched_terms': list(tariff_query.tariff_terms), 'rewrites': list(tariff_query.tariff_changes),
                'tariff_processing_counts': tariff_counts.as_dict(), 'reasons': reconcile_reasons(tariff_options, screened, tariff_context, tariff_selection),
                'notes': list(tariff_selection.notes)} | tariff_docket.extra | plan_change_report(tariff_docket, tariff_selection, tariff_query, tariff_edition)
    if tariff_query.write_household_advice:
        tariff_response['notes'].append(tariff_query.write_household_advice)
    if not tariff_docket.items and not tariff_response['reasons'] and not tariff_query.write_household_advice:
        tariff_response['reasons']['no-match'] = 1
    action = handoff_note(tariff_edition, tariff_query, tariff_docket.items, tariff_response['reasons'])
    if action:
        tariff_response['handoff'] = action
    tariff_response.update(tariff_release_consistency(tariff_docket.items, tariff_edition.tariff_edition_id))
    tariff_receipt_body = {field: value for field, value in tariff_response.items() if field != 'request_id'}
    tariff_response['receipt'] = sha256(encode(tariff_receipt_body).encode()).hexdigest()[:24]
    return tariff_response
