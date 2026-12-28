"""Standby must not lose or replay a window's chat text across navigation."""
from types import SimpleNamespace
import json
import unittest
from unittest.mock import Mock
from renderer_standby import RendererStandby, valid_packet


class DraftRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.row = [json.dumps(["fixture", "test-client", "task"]), "fixture text"]
        self.page = Mock()
        self.page.url.return_value = "local-window"
        self.host = SimpleNamespace(_closing=False, _readiness_generation=2, _url="local-window",
            page=self.page, profile=Mock(), server=SimpleNamespace(port=1234), view=Mock())
        self.policy = SimpleNamespace(host=self.host, pending_drafts=json.dumps([self.row]))
        self.complete = Mock()

    def start(self):
        RendererStandby.restore_drafts(self.policy, 2, self.complete)

    def test_invalid_or_oversize(self):
        self.assertTrue(valid_packet(self.policy.pending_drafts))
        for bad in (None, True, '', '[]', 'true', '[""]', json.dumps([self.row]*2),
                    json.dumps([[self.row[0], 'x'*262144]]), json.dumps([['[]','x']]),
                    json.dumps([['[1,2,3]', 'x']]), json.dumps([['broken','x']])):
            self.assertFalse(valid_packet(bad))

    def test_rejected_ack_can_retry(self):
        self.start()
        self.page.runJavaScript.call_args.args[1](False)
        self.complete.assert_called_once_with(False)
        self.host.view.setEnabled.assert_not_called()
        self.assertIsNotNone(self.policy.pending_drafts)
        self.start()
        self.page.runJavaScript.call_args.args[1](True)
        self.assertIsNone(self.policy.pending_drafts)
        self.host.view.setEnabled.assert_called_once_with(True)
        self.complete.assert_called_with(True)

    def test_late_ack_is_ignored(self):
        self.start()
        self.host._readiness_generation += 1
        self.page.runJavaScript.call_args.args[1](True)
        self.complete.assert_not_called()
        self.assertIsNotNone(self.policy.pending_drafts)

    def test_wrong_window_and_persistent_profile_blocked(self):
        self.page.url.return_value = "other"
        self.start()
        self.complete.assert_called_once_with(False)
        self.page.url.return_value = self.host._url
        self.host.profile.isOffTheRecord.return_value = False
        self.start()
        self.page.runJavaScript.assert_not_called()
        self.assertIsNotNone(self.policy.pending_drafts)
