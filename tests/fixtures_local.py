from tempfile import TemporaryDirectory
import json
from pathlib import Path
from unittest import TestCase

from meter_choice.contracts import MeterOfferReader, MeterDailyDemand
from meter_choice.portal import MeterOfferDesk
from meter_choice.load_requirements.service import parse_tariff_query

SAMPLE = Path(__file__).resolve().parents[1] / 'sample_data' / 'field_catalog.json'


class CatalogCase(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'catalog.state'
        self.portal = MeterOfferDesk(self.path)
        self.sample = json.loads(SAMPLE.read_text(encoding='utf-8'))
        self.request = self.sample['request']
        self.tariff_as_of = self.request['at']
        self.reader = MeterOfferReader('default-reader', ('public',))
        self.portal.seed(SAMPLE)
        self.tariff_edition = self.portal.tariff_registry.tariff_snapshot()
        self.first = self.sample['initial']['upsert'][0]

    def tariff_request_body(self, **tariff_changes):
        original = dict(self.request)
        for external, internal in (('query', 'tariff_query_value'), ('at', 'tariff_as_of'), ('revision', 'tariff_edition_id')):
            if internal in tariff_changes:
                tariff_changes[external] = tariff_changes.pop(internal)
        if 'options' in tariff_changes:
            tariff_changes['options'] = original['options'] | tariff_changes['options']
        return original | tariff_changes

    def parse_tariff_query(self, **tariff_changes):
        return parse_tariff_query(MeterDailyDemand.from_body(self.tariff_request_body(**tariff_changes), self.reader), self.tariff_edition.tariff_rules)

    def perform(self, **tariff_changes):
        return self.portal.search(self.tariff_request_body(**tariff_changes), self.reader)

    def amend_tariff(self, tariff_edition_id=1, **tariff_changes):
        if 'tariff_rules' in tariff_changes:
            tariff_changes['settings'] = tariff_changes.pop('tariff_rules')
        return self.portal.tariff_registry.publish({'base': tariff_edition_id, 'operation_id': f'change-{tariff_edition_id}'} | tariff_changes)

    def tariff_record(self, tariff_position=0):
        key = self.sample['initial']['upsert'][tariff_position]['id']
        return next(meter_offer for meter_offer in self.tariff_edition.meter_offer_records if meter_offer['id'] == key)
