"""The collection of the running business day: a manager starts it, a worker is offered one slot at a time and is told
which window to read. A slot that left no complete collection is read again by the next one. No provider is called."""

from datetime import datetime, time, timedelta
from unittest.mock import patch
from uuid import uuid4

import pytz
from odoo.addons.agentic_smb.models.control_record import ControlError, iso
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from ..models import pos_sales
from .common import catalog_envelope, orders_envelope
from .test_projection import ProjectionCommon, code_of

SEOUL = pytz.timezone('Asia/Seoul')


@tagged('-at_install', 'post_install')
class TestCollectionSchedule(ProjectionCommon):
    def setUp(self):
        super().setUp()
        # 10:07 of today in Seoul, as naive UTC. The day is the one the server clock is in, so stored times stay plausible.
        today = datetime.now(SEOUL).date()
        self.day_start = SEOUL.localize(datetime.combine(today, time.min)).astimezone(pytz.utc).replace(tzinfo=None)
        self.clock = self.day_start + timedelta(hours=10, minutes=7)
        patcher = patch.object(pos_sales, 'now', lambda env: self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def slot(self, moment=None):
        moment = moment or self.clock
        return moment.replace(minute=moment.minute - moment.minute % 10, second=0, microsecond=0).strftime('%Y-%m-%dT%H:%MZ')

    def start(self, minutes=10, *, user=None, key=None):
        return self.connection.with_user(user or self.owner)._set_pos_collection(minutes, key or str(uuid4()))

    def due(self, user=None):
        return self.env['smb.provider.connection'].with_user(user or self.worker)._pos_collections_due()

    def begin(self, slot=None, *, key=None, user=None):
        return self.connection.with_user(user or self.worker)._begin_pos_collection(slot or self.slot(), key or str(uuid4()))

    def collected(self, window, *, complete=True):
        envelope = orders_envelope([], window=window)
        envelope['completed_at'] = iso(self.clock)              # the collection ended at the moment of the test clock
        if not complete:
            envelope['complete_window'] = False
        return self.as_worker()._ingest_orders(envelope, str(uuid4()))

    def test_nothing_is_due_until_a_manager_starts_the_collection(self):
        self.assertEqual(self.due(), [])
        self.assertEqual(code_of(self, lambda: self.begin()), 'collection_not_due')
        connection = self.start()
        self.assertEqual((connection.pos_collect_minutes, connection.pos_collect_enabled_at, connection.pos_collect_text),
                         (10, self.clock, '10분마다'))
        self.assertEqual(self.due(), [{'connection_ref': self.connection.public_id, 'store_ref': self.store.public_id, 'provider': 'toss_place',
                                       'slot': self.slot(), 'every_minutes': 10, 'timezone': 'Asia/Seoul'}])

    def test_only_a_manager_of_the_store_starts_it_and_the_interval_has_bounds(self):
        self.assertEqual(code_of(self, lambda: self.start(user=self.worker)), 'role_forbidden')
        with self.assertRaises(AccessError):
            self.start(user=self.outsider)
        for minutes in (4, 1441, -10, '10', True, None, 10.0):
            with self.subTest(minutes=minutes):
                self.assertEqual(code_of(self, lambda: self.start(minutes)), 'invalid_collect_interval')
        self.assertEqual(self.connection.sudo().pos_collect_minutes, 0)

    def test_a_manager_stops_it_with_zero(self):
        self.start()
        stopped = self.start(0)
        self.assertEqual((stopped.pos_collect_minutes, stopped.pos_collect_enabled_at, stopped.pos_collect_text), (0, False, '꺼짐'))
        self.assertEqual(self.due(), [])
        self.assertEqual(code_of(self, lambda: self.begin()), 'collection_not_due')

    def test_the_first_collection_of_a_day_reads_from_the_start_of_the_business_day_and_asks_for_the_catalog(self):
        self.start()
        begun = self.begin()
        self.assertEqual(begun, {'connection_ref': self.connection.public_id, 'slot': self.slot(),
                                 'window': {'from': iso(self.day_start), 'to': iso(self.clock)}, 'collect_catalog': True})

    def test_a_slot_is_begun_once_and_the_same_request_gets_the_same_answer(self):
        self.start()
        key = str(uuid4())
        first = self.begin(key=key)
        self.clock += timedelta(seconds=30)
        self.assertEqual(self.begin(key=key), first)
        self.assertEqual(code_of(self, lambda: self.begin()), 'collection_not_due')
        self.assertEqual(self.due(), [])

    def test_only_the_slot_that_is_due_can_be_begun(self):
        self.start()
        for slot in (self.slot(self.clock - timedelta(minutes=10)), self.slot(self.clock + timedelta(minutes=10)), 'now', None, 5):
            with self.subTest(slot=slot):
                self.assertEqual(code_of(self, lambda: self.connection.with_user(self.worker)._begin_pos_collection(slot, str(uuid4()))),
                                 'collection_not_due')

    def test_the_next_slot_reads_from_where_the_last_complete_collection_ended(self):
        self.start()
        first = self.begin()
        self.assertEqual(self.collected(first['window']).status, 'complete')
        self.clock += timedelta(minutes=10)
        second = self.begin()
        self.assertEqual(second['window'], {'from': first['window']['to'], 'to': iso(self.clock)})

    def test_a_slot_that_failed_or_was_incomplete_is_read_again_by_the_next_one(self):
        self.start()
        first = self.begin()
        self.collected(first['window'])
        self.clock += timedelta(minutes=10)
        failed = self.begin()                                   # the provider refused: nothing is ingested for this slot
        self.clock += timedelta(minutes=10)
        incomplete = self.begin()
        self.assertEqual(incomplete['window'], {'from': failed['window']['from'], 'to': iso(self.clock)})
        self.assertEqual(self.collected(incomplete['window'], complete=False).status, 'quarantined')
        self.clock += timedelta(minutes=10)
        recovered = self.begin()
        self.assertEqual(recovered['window'], {'from': failed['window']['from'], 'to': iso(self.clock)})
        self.assertEqual(self.collected(recovered['window']).status, 'complete')
        self.assertFalse(self.connection.sudo().incident_ids.filtered(lambda incident: incident.status == 'open' and incident.kind == 'order_gap'))
        self.clock += timedelta(minutes=10)
        self.assertEqual(self.begin()['window']['from'], recovered['window']['to'])

    def test_the_catalog_is_asked_for_until_one_was_collected_completely_on_that_business_day(self):
        self.start()
        self.assertTrue(self.begin()['collect_catalog'])
        self.clock += timedelta(minutes=10)
        self.assertTrue(self.begin()['collect_catalog'])
        self.as_worker()._ingest_catalog(catalog_envelope(), str(uuid4()))
        self.clock += timedelta(minutes=10)
        self.assertFalse(self.begin()['collect_catalog'])
        self.clock += timedelta(days=1)
        self.assertTrue(self.begin()['collect_catalog'])

    def test_a_new_business_day_starts_at_its_own_midnight(self):
        self.start()
        self.collected(self.begin()['window'])
        self.clock = self.day_start + timedelta(days=1, minutes=3)
        self.assertEqual(self.begin()['window'], {'from': iso(self.day_start + timedelta(days=1)), 'to': iso(self.clock)})

    def test_a_worker_who_is_not_a_member_of_the_store_is_offered_nothing(self):
        self.start()
        stranger = new_test_user(self.env, login='pos_collect_stranger', groups='agentic_smb.group_smb_operations_worker',
                                 company_id=self.shop.id, company_ids=[(6, 0, [self.shop.id])])
        self.assertEqual(self.due(stranger), [])
        with self.assertRaises((AccessError, ControlError)):
            self.begin(user=stranger)
        self.assertEqual(code_of(self, lambda: self.due(self.owner)), 'role_forbidden')

    def test_the_offer_does_not_depend_on_the_record_rules_alone(self):
        # The record rules already hide the connection of another store from the search of a worker, and the membership is
        # checked again by the scope of the connection. With every record visible, a worker must still be offered only the
        # stores it works for, whichever of these layers does the work.
        self.start()
        stranger = new_test_user(self.env, login='pos_collect_unseen', groups='agentic_smb.group_smb_operations_worker',
                                 company_id=self.shop.id, company_ids=[(6, 0, [self.shop.id])])
        unseen = self.env['smb.provider.connection'].with_user(stranger).sudo()
        self.assertIn(self.connection.id, unseen.search([]).ids)
        self.assertEqual(unseen._pos_collections_due(), [])
        member = self.env['smb.provider.connection'].with_user(self.worker).sudo()
        self.assertEqual([item['connection_ref'] for item in member._pos_collections_due()], [self.connection.public_id])

    def test_a_connection_whose_owner_lost_the_store_is_not_offered(self):
        self.start()
        self.store.sudo().write({'member_ids': [(3, self.owner.id)]})
        self.assertEqual(self.due(), [])
