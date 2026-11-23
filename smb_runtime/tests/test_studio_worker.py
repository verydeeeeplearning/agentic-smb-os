import unittest
from unittest.mock import Mock, patch

from smb_runtime.studio_worker import process_authoring


class TestStudioAuthoringQueue(unittest.TestCase):
    def test_blocked_head_does_not_starve_next_request_or_inventory(self):
        client, log = Mock(), Mock()
        client.request.return_value = {'request_refs': ['expired', 'valid', 'later']}

        def execute(actor, reference):
            if reference == 'expired':
                raise RuntimeError('authoring_lease_or_scope_expired')
            actor.lease = {'lease_epoch': 1}

        with patch('smb_runtime.studio_worker.execute_request', side_effect=execute) as worker:
            process_authoring(client, log)
        self.assertEqual([call.args[1] for call in worker.call_args_list], ['expired', 'valid'])
        log.assert_called_once()

    def test_authoring_queue_outage_does_not_raise_into_inventory_loop(self):
        client, log = Mock(), Mock()
        client.request.side_effect = RuntimeError('authoring_queue_unavailable')
        with patch('smb_runtime.studio_worker.execute_request') as worker:
            process_authoring(client, log)
        worker.assert_not_called()
        log.assert_called_once()


if __name__ == '__main__':
    unittest.main()
