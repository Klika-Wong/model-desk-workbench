"""Deterministic standby guards, without launching Chromium."""
import threading
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
from renderer_standby import RendererStandby, State


class StandbyTests(unittest.TestCase):
    def setUp(self):
        self.feed = Mock(return_value=dict(activity=[], items=[]))
        self.svc = SimpleNamespace(lock=threading.RLock(), project_epoch=3, _starting=0,
            dialogue_cancellations={}, _desktop_exiting=False, activity_feed=self.feed)
        page = self.page = Mock()
        for fn in (page.isVisible, page.isLoading, page.recentlyAudible, page.devToolsPage):
            fn.return_value = False
        page.lifecycleState.return_value = State.Active
        page.recommendedState.return_value = State.Frozen
        self.host = SimpleNamespace(page=page, _closing=False, isVisible=lambda:False, _saving_page=False,
            _usage_page_ready=True, _usage_pending=False, _activity_pending=False, _pending_dialogs=[],
            _readiness_generation=5, usage_tray=SimpleNamespace(in_flight=None),
            server=SimpleNamespace(thread=Mock(),app=SimpleNamespace(state=SimpleNamespace(service=self.svc))))
        self.policy = SimpleNamespace(host=self.host, asleep=False, generation=2)
        self.policy._eligible=lambda:RendererStandby._eligible(self.policy)
        self.policy._quiet=lambda epoch:RendererStandby._quiet(self.policy,epoch)
        app = patch('renderer_standby.QApplication')
        app.start().topLevelWidgets.return_value=[]
        self.addCleanup(app.stop)

    def confirm(self):
        RendererStandby._checked(self.policy, 2, 3, True)
        return self.page.runJavaScript.call_args.args[1]

    def test_only_explicit_success(self):
        for value in (None, 1, 'true', False):
            self.confirm()(value)
        self.page.setLifecycleState.assert_not_called()
        self.confirm()(True)
        self.page.setLifecycleState.assert_called_once_with(State.Discarded)

    def test_interrupt_after_probe(self):
        for obj,name,value in [(self.policy,'generation',3),(self.host,'_saving_page',True),
              (self.host,'_readiness_generation',6),(self.host,'_pending_dialogs',[1]),
              (self.host,'_closing',True),(self.host,'_activity_pending',True),
              (self.host.usage_tray,'in_flight',True),(self.svc,'project_epoch',4),
              (self.svc,'_starting',1),(self.svc,'dialogue_cancellations',{'x':1})]:
            done=self.confirm()
            with patch.object(obj,name,value):
                done(True)
            self.page.setLifecycleState.assert_not_called()

    def test_busy_or_unavailable(self):
        for feed in (None,dict(activity=[1],items=[]),dict(activity=[],items=[1])):
            done=self.confirm()
            with patch.object(self.svc,'activity_feed',return_value=feed):
                done(True)
            self.page.setLifecycleState.assert_not_called()

    def test_webengine_veto(self):
        for fn in (self.page.isVisible,self.page.isLoading,self.page.recentlyAudible,self.page.devToolsPage):
            with patch.object(fn,'return_value',True):
                self.assertFalse(self.policy._eligible())
        self.page.recommendedState.return_value=State.Active
        self.assertFalse(self.policy._eligible())
