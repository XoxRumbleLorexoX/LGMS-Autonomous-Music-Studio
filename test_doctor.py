import unittest
from unittest.mock import patch

import doctor
import studio


class Prerequisites(unittest.TestCase):
    def test_versions(self):
        self.assertEqual(doctor.version("v22.13.1"), (22,13))
        self.assertEqual(doctor.version("Apple Swift version 6.1.2"), (6,1))
        self.assertEqual(doctor.version("error"), (0,0))

    def test_minimal_profile(self):
        with patch("doctor.platform.system", return_value="Darwin"), patch("doctor.output", return_value=""):
            report = doctor.inspect_machine()
        self.assertFalse(doctor.missing(report))
        self.assertIn("node_22_13", doctor.missing(report, True))
        self.assertIn("swift_6", doctor.missing(report, True, True))

    def test_no_apple_tools_on_linux(self):
        with patch("doctor.platform.system", return_value="Linux"), patch("doctor.output", return_value="") as run:
            report = doctor.inspect_machine()
        self.assertIn("macOS",doctor.missing(report))
        self.assertFalse(any(c.args[0] in {"swift","xcode-select"} for c in run.call_args_list))


class Health(unittest.IsolatedAsyncioTestCase):
    async def test_no_permission_prompt_by_default(self):
        mock = {"groups":{"check_permissions":[{"route":"visualfart:gb_check_permissions","allowed":True}]},
                "errors":{}}
        with patch.object(studio,"studio_catalogue",return_value=mock), patch.object(studio,"invoke_tool") as invoke:
            result = await studio.studio_health()
            self.assertEqual(result["visualfart"]["gb_open_project"],"missing")
            invoke.assert_not_called()
            invoke.return_value = {"content":[{"text":"Accessibility permission: granted\nGarageBand: installed\nprivate"}]}
            result = await studio.studio_health(True)
            self.assertTrue(result["garageband_found"])
            self.assertNotIn("private",str(result))
            self.assertFalse(result["live_edits_verified"])
            invoke.return_value = {"isError":True,"content":[{"text":"private"}]}
            self.assertEqual((await studio.studio_health(True))["permission_probe"],"failed")

    async def test_disabled(self):
        mock = {"groups":{"check_permissions":[{"route":"visualfart:gb_check_permissions","allowed":False}]},
                "errors":{}}
        with patch.object(studio,"studio_catalogue",return_value=mock), patch.object(studio,"invoke_tool") as invoke:
            result = await studio.studio_health(True)
            self.assertEqual(result["visualfart"]["gb_check_permissions"], "disabled")
            invoke.assert_not_called()
