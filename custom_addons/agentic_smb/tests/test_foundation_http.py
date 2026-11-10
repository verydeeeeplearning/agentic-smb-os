from uuid import uuid4

from odoo import Command
from odoo.tests import new_test_user, tagged
from .http_case import SmbHttpCase


@tagged('-at_install', 'post_install')
class TestFoundationHttp(SmbHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = new_test_user(
            cls.env, login='smb_http_owner',
            groups='base.group_user,agentic_smb.group_smb_manager',
        )
        cls.other = new_test_user(
            cls.env, login='smb_http_other',
            groups='base.group_user,agentic_smb.group_smb_manager',
        )
        cls.unassigned = new_test_user(
            cls.env, login='smb_http_unassigned', groups='base.group_user',
        )
        cls.store = cls.env['smb.store'].with_user(cls.owner).create({'name': 'HTTP Store A'})
        cls.other_store = cls.env['smb.store'].with_user(cls.other).create({'name': 'HTTP Store B'})

    def _login(self, user=None):
        user = user or self.owner
        self.authenticate(user.login, user.login)

    def _post_check(self, store=None, *, key=None, extra=None, csrf=True, origin=None):
        data = {'store_ref': (store or self.store).public_id}
        if csrf:
            data['csrf_token'] = self.csrf_token()
        data.update(extra or {})
        return self.url_open(
            '/smb/v1/foundation_checks', data=data,
            headers={
                'Origin': origin or self.base_url(),
                'Idempotency-Key': key or str(uuid4()),
            },
        )

    def test_create_replay_and_separate_get(self):
        self._login()
        key = str(uuid4())
        first = self._post_check(key=key)
        self.assertEqual(first.status_code, 201, first.text)
        saved = first.json()['check']
        self.assertEqual(saved['store_ref'], self.store.public_id)
        self.assertEqual(saved['status'], 'passed')
        self.assertEqual(saved['boundary']['model'], 'not_run')
        second = self._post_check(key=key)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertTrue(second.json()['replayed'])
        self.assertEqual(second.json()['check'], saved)
        result = self.url_open('/smb/v1/foundation_checks/' + saved['check_ref'])
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['check'], saved)
        self.assertEqual(result.headers['Cache-Control'], 'no-store')

    def test_store_list_and_cross_store_existence(self):
        self._login()
        response = self.url_open('/smb/v1/stores?active=true')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([item['store_id'] for item in response.json()['items']], [self.store.public_id])
        forbidden = self._post_check(self.other_store)
        self.assertEqual(forbidden.status_code, 404, forbidden.text)
        missing = self.url_open('/smb/v1/foundation_checks/' + str(uuid4()))
        self.assertEqual(missing.status_code, 404, missing.text)

    def test_query_tenant_injection_and_unassigned_role(self):
        self._login()
        result = self.url_open('/smb/v1/stores?tenant_id=another-customer')
        self.assertEqual(result.status_code, 422, result.text)
        self._login(self.unassigned)
        forbidden = self.url_open('/smb/v1/stores')
        self.assertEqual(forbidden.status_code, 403, forbidden.text)

    def test_session_csrf_origin_and_forbidden_fields(self):
        self._login()
        missing_csrf = self._post_check(csrf=False)
        self.assertEqual(missing_csrf.status_code, 400, missing_csrf.text)
        bad_origin = self._post_check(origin='https://untrusted.invalid')
        self.assertEqual(bad_origin.status_code, 403, bad_origin.text)
        identity = self._post_check(extra={'tenant_id': 'other', 'actor_id': 'admin'})
        self.assertEqual(identity.status_code, 422, identity.text)
        query = self.url_open('/smb/v1/stores?active=true&active=false')
        self.assertEqual(query.status_code, 422, query.text)

    def test_same_key_different_input_and_current_access(self):
        self.store.sudo().write({'member_ids': [Command.link(self.other.id)]})
        self._login(self.other)
        key = str(uuid4())
        created = self._post_check(key=key)
        self.assertEqual(created.status_code, 201, created.text)
        check_ref = created.json()['check']['check_ref']
        conflict = self._post_check(self.other_store, key=key)
        self.assertEqual(conflict.status_code, 409, conflict.text)
        self.store.sudo().write({'member_ids': [Command.unlink(self.other.id)]})
        self.env.flush_all()
        revoked_get = self.url_open('/smb/v1/foundation_checks/' + check_ref)
        self.assertEqual(revoked_get.status_code, 404, revoked_get.text)
        revoked_replay = self._post_check(key=key)
        self.assertEqual(revoked_replay.status_code, 404, revoked_replay.text)

    def test_anonymous_request_does_not_read(self):
        self.authenticate(None, None)
        response = self.url_open('/smb/v1/stores', allow_redirects=False)
        self.assertIn(response.status_code, (303, 401))

    def test_store_pagination_and_archived_filter(self):
        second = self.env['smb.store'].with_user(self.owner).create({'name': 'HTTP Store A2'})
        self._login()
        first_page = self.url_open('/smb/v1/stores?limit=1').json()
        self.assertIsNotNone(first_page['next_cursor'])
        second_page = self.url_open('/smb/v1/stores', params={
            'limit': 1, 'cursor': first_page['next_cursor'],
        }).json()
        self.assertIsNone(second_page['next_cursor'])
        self.assertCountEqual(
            [first_page['items'][0]['store_id'], second_page['items'][0]['store_id']],
            [self.store.public_id, second.public_id],
        )
        second.write({'active': False})
        self.env.flush_all()
        active = self.url_open('/smb/v1/stores').json()
        self.assertEqual([item['store_id'] for item in active['items']], [self.store.public_id])
        archived = self.url_open('/smb/v1/stores?active=false').json()
        self.assertEqual([item['store_id'] for item in archived['items']], [second.public_id])

    def test_json_body_cannot_bypass_form_csrf(self):
        self._login()
        response = self.url_open(
            '/smb/v1/foundation_checks',
            json={'store_ref': self.store.public_id, 'csrf_token': self.csrf_token()},
            headers={'Origin': self.base_url(), 'Idempotency-Key': str(uuid4())},
        )
        self.assertEqual(response.status_code, 400, response.text)
