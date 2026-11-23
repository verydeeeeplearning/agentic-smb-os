from odoo.tests import new_test_user, tagged
from .http_case import SmbHttpCase


@tagged('-at_install', 'post_install')
class StoreHttpCase(SmbHttpCase):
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


class TestStoreHttp(StoreHttpCase):
    def test_query_tenant_injection_and_unassigned_role(self):
        self._login()
        result = self.url_open('/smb/v1/stores?tenant_id=another-customer')
        self.assertEqual(result.status_code, 422, result.text)
        self._login(self.unassigned)
        forbidden = self.url_open('/smb/v1/stores')
        self.assertEqual(forbidden.status_code, 403, forbidden.text)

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
