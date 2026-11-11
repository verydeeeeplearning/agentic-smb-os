"""The service route of the POS sales records: bearer key, operations scope, store membership and exact fields."""

from datetime import datetime, timedelta
from uuid import uuid4

import pytz
from odoo import Command
from odoo.addons.agentic_smb.tests.http_case import SmbHttpCase
from odoo.tests import new_test_user, tagged

from .common import MERCHANT, catalog_envelope, orders_envelope, retail_orders


@tagged('-at_install', 'post_install')
class TestPosSalesHttp(SmbHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = new_test_user(cls.env, login='pos_sales_http_owner', groups='agentic_smb.group_smb_manager')
        cls.worker = new_test_user(cls.env, login='pos_sales_http_worker', groups='agentic_smb.group_smb_operations_worker')
        cls.stranger = new_test_user(cls.env, login='pos_sales_http_stranger', groups='agentic_smb.group_smb_operations_worker')
        expires = datetime.now() + timedelta(days=1)

        def key(user, scope):
            return cls.env['res.users.apikeys'].with_user(user)._generate(scope, 'POS sales unit fixture', expires)

        cls.worker_key, cls.wrong_scope_key = key(cls.worker, 'smb_operations'), key(cls.worker, 'smb_control')
        cls.stranger_key, cls.owner_key = key(cls.stranger, 'smb_operations'), key(cls.owner, 'smb_operations')
        cls.store = cls.env['smb.store'].with_user(cls.owner).create({
            'name': 'POS sales HTTP store', 'member_ids': [Command.link(cls.worker.id)]})
        cls.connection = cls.env['smb.provider.connection'].with_user(cls.owner)._new(
            cls.store, 'POS sales HTTP connection', MERCHANT, 'mock_contract', 'local:mock-contract', str(uuid4()))

    def call(self, command, body=None, *, credential=None, key=None):
        return self.url_open('/smb/v1/pos_sales/connections/' + self.connection.public_id + '/' + command,
            json={'jsonrpc': '2.0', 'method': 'call', 'params': body or {}, 'id': 1},
            headers={'Authorization': 'Bearer ' + (credential or self.worker_key), 'Idempotency-Key': key or str(uuid4())})

    def test_orders_and_catalog_are_ingested_once_and_summarized(self):
        body, key = {'envelope': orders_envelope()}, str(uuid4())
        first = self.call('ingest_orders', body, key=key).json()['result']
        self.assertTrue(first['ok'], first.get('error'))
        self.assertEqual((first['data']['kind'], first['data']['complete'], first['data']['applied']), ('orders', True, 4))
        self.assertEqual(self.call('ingest_orders', body, key=key).json()['result']['data'], first['data'])
        catalog = self.call('ingest_catalog', {'envelope': catalog_envelope()}).json()['result']
        self.assertTrue(catalog['ok'], catalog.get('error'))
        summary = self.call('read').json()['result']['data']
        self.assertEqual(summary['orders'], {'mapping_required': 2, 'cancelled': 1, 'code_missing': 1})
        self.assertEqual(summary['listed_items'], 4)
        self.assertEqual(summary['latest_order_sync']['sync_ref'], first['data']['sync_ref'])
        self.assertNotIn(self.worker_key, str(first) + str(summary))
        projection = self.call('project', {'limit': 10}).json()['result']
        self.assertTrue(projection['ok'], projection.get('error'))
        self.assertEqual((projection['data']['projected'], projection['data']['failed'], projection['data']['remaining_ready']), ([], [], 0))
        packet = self.call('project', {'limit': 0}).json()['result']
        self.assertEqual(packet['error']['code'], 'invalid_limit')

    def test_a_business_day_is_reconciled_through_the_route(self):
        self.assertTrue(self.call('ingest_orders', {'envelope': orders_envelope()}).json()['result']['ok'])
        created = datetime.fromisoformat(retail_orders()[0]['created_at'].replace('Z', '+00:00'))
        day = created.astimezone(pytz.timezone('Asia/Seoul')).date().isoformat()
        body, key = {'business_date': day}, str(uuid4())
        first = self.call('reconcile', body, key=key).json()['result']
        self.assertTrue(first['ok'], first.get('error'))
        self.assertEqual((first['data']['business_date'], first['data']['is_match'], first['data']['order_count']), (day, False, 4))
        # The fixture window is two hours long, so the day is not covered by a complete collection.
        self.assertIn('source_incomplete', first['data']['difference_codes'])
        self.assertEqual(self.call('reconcile', body, key=key).json()['result']['data'], first['data'])
        for bad, code in (({}, 'invalid_fields'), ({'business_date': day, 'extra': 1}, 'invalid_fields'),
                          ({'business_date': 'today'}, 'invalid_business_date')):
            with self.subTest(body=bad):
                self.assertEqual(self.call('reconcile', bad).json()['result']['error']['code'], code)
        self.assertEqual(self.call('reconcile', body, credential=self.owner_key).json()['result']['error']['code'], 'role_forbidden')

    def test_the_collection_of_the_running_day_is_offered_and_begun_through_the_route(self):
        def due(credential=None):
            return self.url_open('/smb/v1/pos_sales/connections/due/list', json={'jsonrpc': '2.0', 'method': 'call', 'params': {}, 'id': 1},
                                 headers={'Authorization': 'Bearer ' + (credential or self.worker_key), 'Idempotency-Key': str(uuid4())}).json()['result']
        self.assertEqual(due()['data'], {'due': []})
        self.connection.with_user(self.owner)._set_pos_collection(10, str(uuid4()))
        offered = due()['data']['due']
        self.assertEqual([(item['connection_ref'], item['provider'], item['every_minutes']) for item in offered],
                         [(self.connection.public_id, 'toss_place', 10)])
        self.assertEqual(due(self.stranger_key)['data'], {'due': []})
        self.assertEqual(due(self.owner_key)['error']['code'], 'role_forbidden')
        body, key = {'slot': offered[0]['slot']}, str(uuid4())
        begun = self.call('collect_begin', body, key=key).json()['result']
        self.assertTrue(begun['ok'], begun.get('error'))
        self.assertEqual((begun['data']['slot'], begun['data']['collect_catalog'], set(begun['data']['window'])), (body['slot'], True, {'from', 'to'}))
        self.assertEqual(self.call('collect_begin', body, key=key).json()['result']['data'], begun['data'])
        self.assertEqual(self.call('collect_begin', body).json()['result']['error']['code'], 'collection_not_due')
        for bad in ({}, {'slot': body['slot'], 'window': {}}):
            with self.subTest(body=bad):
                self.assertEqual(self.call('collect_begin', bad).json()['result']['error']['code'], 'invalid_fields')
        summary = self.call('read').json()['result']['data']
        self.assertEqual((summary['provider'], summary['merchant_ref'], summary['credential_ref'], summary['fulfilment']),
                         ('toss_place', MERCHANT, 'local:mock-contract', 'immediate'))

    def test_wrong_scope_role_membership_and_fields_are_refused(self):
        wrong_scope = self.call('read', credential=self.wrong_scope_key).json()
        self.assertNotIn('result', wrong_scope)
        for credential, expected in ((self.owner_key, 'role_forbidden'), (self.stranger_key, 'not_found')):
            packet = self.call('read', credential=credential).json()['result']
            self.assertEqual((packet['ok'], packet['error']['code']), (False, expected))
        packet = self.call('ingest_orders', {'envelope': orders_envelope(), 'store_id': self.store.id}).json()['result']
        self.assertEqual(packet['error']['code'], 'invalid_fields')
        data = orders_envelope()
        data['merchant_ref'] = '420000000999'
        packet = self.call('ingest_orders', {'envelope': data}).json()['result']
        self.assertEqual(packet['error']['code'], 'provider_envelope_mismatch')
        packet = self.call('map', {'code': 'SKU-WATER-500'}).json()['result']
        self.assertEqual(packet['error']['code'], 'unsupported_action')
        self.assertFalse(self.env['smb.pos.sales.order'].sudo().search_count([('connection_id', '=', self.connection.id)]))
