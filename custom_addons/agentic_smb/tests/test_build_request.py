from unittest.mock import patch
from uuid import uuid4

from odoo import Command
from odoo.tests import TransactionCase, new_test_user

from .. import build_request_contract as contract
from ..models.control_record import ControlError


class TestBuildRequest(TransactionCase):
    def test_build_queue_is_scoped_and_refusal_releases_the_local_reservation(self):
        env = self.env(context={**self.env.context, 'no_reset_password': True})
        owner = new_test_user(env, login='fictional_build_owner', groups='agentic_smb.group_smb_manager')
        worker = new_test_user(env, login='fictional_build_worker', groups='agentic_smb.group_smb_build_worker')
        store = env['smb.store'].with_user(owner).create({'name': '가상 제작 사업장', 'member_ids': [Command.link(worker.id)]})
        requests = env['smb.build.request'].with_user(owner)
        allowance = env['smb.build.allowance'].with_user(worker)
        packet = {'system': '가상 표의 열을 연결합니다.', 'input': {'headings': ['품목']}, 'schema': {}}
        with patch.dict(contract._HANDLERS, {}, clear=True):
            contract.register_build_purpose('import_mapping', 'agentic_smb', lambda _request, proposal: proposal, lambda *_: None)
            allowance._refresh(store.company_id.id, 2999, 0, 0)
            with self.assertRaisesRegex(ControlError, 'build_allowance_exhausted'):
                requests._new(store, 'import_mapping', packet, str(uuid4()))
            allowance._refresh(store.company_id.id, 6000, 0, 0)
            key = str(uuid4())
            record = requests._new(store, 'import_mapping', packet, key)
            self.assertEqual(requests._new(store, 'import_mapping', packet, key), record)
            self.assertEqual(record._payload()['allowance'], 3000)
            with self.assertRaisesRegex(ControlError, 'role_forbidden'):
                requests._queue()
            self.assertFalse(worker.has_group('agentic_smb.group_smb_user'))
            self.assertIn(record.public_id, requests.with_user(worker)._queue())
            owned = record.with_user(worker)
            self.assertEqual(owned._claim(2)['status'], 'running')
            with self.assertRaisesRegex(ControlError, 'build_lease_stale'):
                owned._reserve(1, str(uuid4()))
            reference = owned._reserve(2, str(uuid4()))
            call = env['smb.build.call'].with_user(worker).search([('public_id', '=', reference)])
            self.assertEqual(call._report(2, 'refused', ()), 'refused')
            self.assertEqual((record.status, call.actual_micro_usd), ('refused', 0))
            next_record = requests._new(store, 'import_mapping', packet, str(uuid4()))
            self.assertEqual(next_record.status, 'queued')
