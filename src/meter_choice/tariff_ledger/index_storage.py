from collections import defaultdict
from contextlib import contextmanager
from fcntl import flock, LOCK_EX, LOCK_SH
from pathlib import Path
from tempfile import NamedTemporaryFile
import os

from ..contracts import MeterOfferEdition, decode, encode, Rejected


def new_book():
    return {'head': 0, 'releases': {'0': {'rules': {}, 'records': {}}},
            'latest': {}, 'retired': [], 'amendments': {}, 'receipts': {},
            'advice_slips': {}, 'advice_reviews': {}}


class CatalogFile:
    def __init__(self, path):
        self.path = Path(path)
        self.mutex = self.path.with_suffix(self.path.suffix + '.lock')
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def locked(self, amend_tariff=False):
        with self.mutex.open('a+') as lock:
            flock(lock.fileno(), LOCK_EX if amend_tariff else LOCK_SH)
            if self.path.exists():
                state = decode(self.path.read_text(encoding='utf-8'))
            else:
                state = new_book()
            yield state
            if amend_tariff:
                self.persist(state)

    def persist(self, tariff_edition_id):
        scratch = None
        try:
            with NamedTemporaryFile('w', dir=self.path.parent, prefix='.catalog-', delete=False, encoding='utf-8') as output:
                scratch = Path(output.name)
                output.write(encode(tariff_edition_id))
                output.flush()
                os.fsync(output.fileno())
            scratch.replace(self.path)
            directory = os.open(self.path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            if scratch is not None:
                scratch.unlink(missing_ok=True)


def lookup_tariff_release(book, tariff_number):
    key = str(tariff_number)
    if key not in book['releases']:
        raise Rejected('unknown-revision', 'This catalog version was never published', 404)
    return book['releases'][key]


def read_tariff_release(book, tariff_number, term_counts):
    chapter = lookup_tariff_release(book, tariff_number)
    tariff_blocked = set(book['retired'])
    records = tuple(chapter['records'][key] for key in sorted(chapter['records']) if key not in tariff_blocked)
    inverted = defaultdict(dict)
    for item in records:
        for term, count in term_counts(item).items():
            inverted[term][item['id']] = count
    return MeterOfferEdition(tariff_number, book['head'], chapter['rules'], records, dict(inverted), book['latest'],
                lookup_tariff_release(book, book['head'])['rules'])
