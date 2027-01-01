import json
import subprocess
import unittest
from unittest.mock import patch

import connectivity
import studio


class Health(unittest.IsolatedAsyncioTestCase):
    async def check(self, enabled=True, permissions=True, running=True):
        report = {"errors":{}, "groups":{"check_permissions":[
            {"route":"visualfart:gb_check_permissions","allowed":enabled},
            {"route":"extao15:garageband_validate_score_spec","allowed":False}]}}
        status = "running" if running else "not running (use gb_launch)"
        message = "Accessibility permission: granted\nGarageBand: installed\nGarageBand: " + status + "\nPRIVATE"
        with patch.object(studio, "studio_catalogue", return_value=report), \
             patch.object(studio, "invoke_tool", return_value={"content":[{"text":message}]}) as invoke, \
             patch.object(studio, "window_probe", return_value="window count readable") as probe:
            result = await studio.studio_health(permissions)
            self.assertNotIn("PRIVATE", json.dumps(result))
            self.assertFalse(result["live_edits_verified"])
            self.assertEqual(invoke.await_count, int(permissions and enabled))
            self.assertEqual(probe.call_count, int(permissions and enabled and running))
            return result

    async def test_running(self):
        result = await self.check()
        self.assertEqual(result["window_probe"], "window count readable")
        self.assertEqual(result["route_counts"]["extao15"], {"discovered":1,"allowed":0})

    async def test_no_probe(self):
        self.assertEqual((await self.check(enabled=False))["permission_probe"], "disabled")
        self.assertEqual((await self.check(permissions=False))["permission_probe"], "not run")
        self.assertFalse((await self.check(running=False))["garageband_running"])

    def test_redaction(self):
        for stdout, error, expected in [
            ("1", "", "window count readable"), ("0", "", "no windows"),
            ("stopped", "", "GarageBand stopped"), ("PRIVATE", "", "unexpected response"),
            ("", "PRIVATE (-1743)", "check Automation for System Events"),
            ("", "PRIVATE (-25211)", "check Accessibility")]:
            response = subprocess.CompletedProcess([], int(bool(error)), stdout, error)
            with patch("connectivity.platform.system", return_value="Darwin"), \
                 patch("connectivity.subprocess.run", return_value=response):
                self.assertEqual(connectivity.window_probe(), expected)
        with patch("connectivity.platform.system", return_value="Darwin"), \
             patch("connectivity.subprocess.run", side_effect=subprocess.TimeoutExpired("PRIVATE", 15)):
            self.assertEqual(connectivity.window_probe(), "timeout")
        self.assertEqual(connectivity.permission_status({"isError":True,"content":[{"text":"PRIVATE"}]}),
                         {"permission_probe":"failed"})
