"""旧建议单复核的端到端演练：用临时目录跑通提示词中的全部业务情形。

样例包结构（``sample_data/review_case.json``）：

- ``initial``：初始目录发布；
- ``version_change``：换版发布（原档不重发、价格不变，新增更省钱的新档）；
- ``slips``：逐张登记的旧建议单（含登记经办人）；
- ``cases``：按顺序执行的复核/确认用例，可声明 ``expect_error``。
"""

from pathlib import Path
from tempfile import TemporaryDirectory
import json

from ..contracts import MeterOfferReader, Rejected, decode
from ..portal import MeterOfferDesk


def _reader(subject: str) -> MeterOfferReader:
    return MeterOfferReader(subject or 'local-reader', ('public',))


def run_review_demo(sample_path) -> dict:
    bundle = decode(Path(sample_path).read_text(encoding='utf-8'))
    with TemporaryDirectory(prefix='advice-review-') as workspace:
        desk = MeterOfferDesk(Path(workspace) / 'review-state.json')
        initial = desk.tariff_registry.publish(bundle['initial'])
        registered = []
        for entry in bundle.get('slips', []):
            body = entry['body'] if 'body' in entry else entry
            actor = _reader(entry.get('as', body.get('handler', 'advisor-lin')))
            outcome = desk.register_advice_slip(body, actor)
            registered.append({'as': actor.subject, 'slip_id': outcome['slip_id'],
                              'state': outcome['state'], 'budget': outcome['slip']['budget']})
        version_change = None
        if bundle.get('version_change'):
            version_change = desk.tariff_registry.publish(bundle['version_change'])
        cases = []
        for case in bundle.get('cases', []):
            actor = _reader(case.get('as', 'advisor-lin'))
            command = case.get('command', 'review')
            body = case['body'] if 'body' in case else case
            try:
                if command == 'confirm':
                    outcome = desk.confirm_advice_reissue(body, actor)
                elif command == 'register':
                    outcome = desk.register_advice_slip(body, actor)
                else:
                    outcome = desk.review_advice(body, actor)
                cases.append({
                    'name': case.get('name'),
                    'as': actor.subject,
                    'command': command,
                    'ok': True,
                    'state': outcome.get('state'),
                    'release': outcome.get('release'),
                    'slip_id': outcome.get('slip_id'),
                    'effective_slip': (outcome.get('effective_advice') or {}).get('slip_id')
                    if isinstance(outcome.get('effective_advice'), dict) else None,
                    'current_upper_bill': outcome.get('current_upper_bill'),
                    'within_budget': (outcome.get('budget_check') or {}).get('within_budget'),
                    'price_unchanged': outcome.get('price_unchanged'),
                    'pending_reissue': (outcome.get('pending_reissue') or {}).get('slip_id')
                    if isinstance(outcome.get('pending_reissue'), dict) else None,
                    'review_receipt': outcome.get('review_receipt'),
                })
            except Rejected as error:
                cases.append({
                    'name': case.get('name'),
                    'as': actor.subject,
                    'command': command,
                    'ok': False,
                    'error': error.code,
                    'status': error.status,
                    'message': str(error),
                    'expected_error': case.get('expect_error'),
                    'matched_expectation': case.get('expect_error') == error.code,
                })
        return {
            'title': bundle.get('title', '旧建议单复核演练'),
            'initial_revision': initial['revision'],
            'version_change_revision': version_change['revision'] if version_change else initial['revision'],
            'registered_slips': registered,
            'cases': cases,
        }


def main(argv=None):  # pragma: no cover - CLI 薄封装
    import argparse

    parser = argparse.ArgumentParser(description='旧建议单复核演练')
    parser.add_argument('--sample', default='sample_data/review_case.json')
    args = parser.parse_args(argv)
    print(json.dumps(run_review_demo(args.sample), ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == '__main__':  # pragma: no cover
    main()
