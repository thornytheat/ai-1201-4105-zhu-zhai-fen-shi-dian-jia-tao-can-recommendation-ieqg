from argparse import ArgumentParser, SUPPRESS
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sys

from .contracts import MeterOfferReader, Rejected, decode
from .portal import TARIFF_EXPOSURE_ENABLED, MeterOfferDesk, TITLE
from .server import make_server, routes
from .advice_review.demo import run_review_demo

DEFAULT_BOOK = 'sample_data/field_catalog.json'
DEFAULT_REVIEW_CASE = 'sample_data/review_case.json'

# 子命令同义名 -> 规范命令。
COMMAND_ALIASES = {
    'advice-slip': 'slip', 'register-slip': 'slip', 'issue-slip': 'slip',
    'advice-review': 'review', 'slip-review': 'review', 'review-slip': 'review',
    'advice-confirm': 'confirm', 'confirm-reissue': 'confirm',
    'review-case': 'review-demo', 'advice-review-demo': 'review-demo',
}


def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))


def demo(name):
    bundle = decode(Path(name).read_text(encoding='utf-8'))
    with TemporaryDirectory(prefix='catalog-tour-') as workspace:
        portal = MeterOfferDesk(Path(workspace) / 'tour.sqlite')
        actor = MeterOfferReader('walkthrough', tuple(bundle.get('demo_roles', ['public'])))
        tariff_initial = portal.seed(name)
        request = bundle['request']
        normal = portal.search(request | {'request_id': 'try-before'}, actor)
        incident = portal.tariff_registry.publish(bundle['incident'])
        degraded = portal.search(request | {'request_id': 'try-during'}, actor)
        rewind = portal.tariff_registry.rollback({'base': incident['revision'], 'operation_id': 'demo-restore', 'to': tariff_initial['revision']})
        recovered = portal.search(request | {'request_id': 'try-after'}, actor)
        return {'initial': tariff_initial, 'normal': normal, 'incident': incident,
                'degraded': degraded, 'rollback': rewind, 'recovered': recovered}


def arguments():
    parser = ArgumentParser(description=TITLE)
    parser.add_argument('--db', default='var/catalog.json', help='JSON state file')
    parser.add_argument('--subject', default='local-reader', help='trusted local caller identity')
    parser.add_argument('--role', action='append', default=[], help='trusted local caller role (repeatable)')
    sub = parser.add_subparsers(dest='command', required=True)

    def add_input_command(name, *aliases):
        command_parser = sub.add_parser(name, aliases=aliases)
        command_parser.add_argument('input', help='JSON path, or - for stdin')
        # 身份与状态文件也允许出现在子命令之后（缺省时沿用主解析器的全局默认）。
        command_parser.add_argument('--db', default=SUPPRESS, help='JSON state file')
        command_parser.add_argument('--subject', default=SUPPRESS, help='trusted local caller identity')
        command_parser.add_argument('--role', action='append', default=SUPPRESS,
                                     help='trusted local caller role (repeatable)')
        return command_parser

    for verb in ('request', 'publish', 'rollback') + (('exposure',) if TARIFF_EXPOSURE_ENABLED else ()):
        sub.add_parser(verb).add_argument('input', help='JSON path, or - for stdin')
    add_input_command('slip', 'advice-slip', 'register-slip', 'issue-slip')
    add_input_command('review', 'advice-review', 'slip-review', 'review-slip')
    add_input_command('confirm', 'advice-confirm', 'confirm-reissue')
    review_demo = sub.add_parser('review-demo', aliases=('review-case', 'advice-review-demo'))
    review_demo.add_argument('--sample', default=DEFAULT_REVIEW_CASE)
    for verb in ('seed', 'demo'):
        sub.add_parser(verb).add_argument('--sample', default=DEFAULT_BOOK)
    sub.add_parser('health')
    sub.add_parser('routes')
    serve = sub.add_parser('serve')
    serve.add_argument('--host', default='127.0.0.1')
    serve.add_argument('--port', type=int, default=8080)
    serve.add_argument('--seed', help='publish the sample data before serving')
    args = parser.parse_args()
    args.command = COMMAND_ALIASES.get(args.command, args.command)
    return args


def read_body(args):
    return decode(sys.stdin.read() if args.input == '-' else Path(args.input).read_text(encoding='utf-8'))


def main():
    args = arguments()
    try:
        if args.command == 'demo':
            emit(demo(args.sample))
            return 0
        if args.command == 'review-demo':
            emit(run_review_demo(args.sample))
            return 0
        if args.command == 'routes':
            emit(routes())
            return 0
        api = MeterOfferDesk(args.db)
        actor = MeterOfferReader(args.subject, tuple(args.role) or ('public',))
        if args.command == 'serve':
            if args.seed and not api.health()['release']:
                api.seed(args.seed)
            with make_server(api, args.host, args.port) as server:
                print(f'listening at {args.host}:{server.server_port}', flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
            return 0
        if args.command == 'seed':
            emit(api.seed(args.sample))
        elif args.command == 'health':
            emit(api.health())
        elif args.command == 'slip':
            emit(api.register_advice_slip(read_body(args), actor))
        elif args.command == 'review':
            emit(api.review_advice(read_body(args), actor))
        elif args.command == 'confirm':
            emit(api.confirm_advice_reissue(read_body(args), actor))
        else:
            tariff_request_body = read_body(args)
            handlers = {'request': lambda: api.search(tariff_request_body, actor), 'publish': lambda: api.tariff_registry.publish(tariff_request_body),
                        'rollback': lambda: api.tariff_registry.rollback(tariff_request_body), 'exposure': lambda: api.tariff_registry.exposure(tariff_request_body)}
            emit(handlers[args.command]())
    except Rejected as write_household_advice:
        print(json.dumps({'error': write_household_advice.code, 'message': str(write_household_advice)}, ensure_ascii=False), file=sys.stderr)
        return 2
    except (OSError, ValueError) as write_household_advice:
        print(json.dumps({'error': 'local-input-error', 'message': str(write_household_advice)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
