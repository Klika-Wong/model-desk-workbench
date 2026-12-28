"""The desktop launcher must not pay for or start a disabled gateway."""
import os
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

class LauncherTests(unittest.TestCase):
    def setUp(self):
        here = Path(__file__).resolve().parent
        script = here / "launch.py" if (here/"launch.py").exists() else here.parents[1] / "launch.py"
        with patch.dict(os.environ):
            self.start=runpy.run_path(str(script))["start_services"]

    def test_off_without_gateway_dependency(self):
        with patch.dict(sys.modules, {"first_use":SimpleNamespace(network=lambda:dict(gateway=False)),
                                     "workbuddy_gateway":None}), patch("subprocess.Popen") as launch:
            self.start()
            self.start(detached=True)
            launch.assert_not_called()

    def test_enabled_uses_existing_modes(self):
        service=Mock()
        service.wait_for_gateway_binding.return_value=""
        with patch.dict(sys.modules, {"first_use":SimpleNamespace(network=lambda:dict(gateway=True)),
                                     "workbuddy_gateway":service}), patch("subprocess.Popen") as launch:
            self.start()
            service.start_desktop_gateway.assert_called_once_with()
            launch.assert_not_called()
            self.start(detached=True)
            self.assertEqual(launch.call_count,1)
            service.wait_for_gateway_binding.assert_called_once_with(launch.return_value)
