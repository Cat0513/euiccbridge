import sys
import unittest
from unittest.mock import MagicMock, patch

try:
    import httpx  # noqa: F401
    from fastapi.testclient import TestClient

    from euiccbridge.web_api import create_app, main

    _HAS_WEB = True
except ImportError:
    _HAS_WEB = False

from euiccbridge.core.security import SafetyError


@unittest.skipUnless(_HAS_WEB, "fastapi/httpx not installed -- run: pip install '.[web]' httpx")
class WebApiTestCase(unittest.TestCase):
    def setUp(self):
        self.load_config_patcher = patch("euiccbridge.web_api.load_config")
        self.mock_load_config = self.load_config_patcher.start()
        self.mock_load_config.return_value = "base-config-sentinel"
        self.addCleanup(self.load_config_patcher.stop)

        self.resolve_patcher = patch("euiccbridge.web_api.resolve_device_config")
        self.mock_resolve = self.resolve_patcher.start()
        self.mock_resolve.return_value = "resolved-config-sentinel"
        self.addCleanup(self.resolve_patcher.stop)

        self.app = create_app(config_path=None, api_key="test-key")
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.auth = {"Authorization": "Bearer test-key"}


class AuthTests(WebApiTestCase):
    def test_health_requires_no_auth(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])

    def test_missing_auth_header_is_401(self):
        response = self.client.get("/api/devices")
        self.assertEqual(response.status_code, 401)
        body = response.json()
        self.assertFalse(body["ok"])
        self.assertIn("error", body)

    def test_wrong_key_is_401(self):
        response = self.client.get("/api/devices", headers={"Authorization": "Bearer wrong-key"})
        self.assertEqual(response.status_code, 401)

    def test_malformed_header_is_401(self):
        response = self.client.get("/api/devices", headers={"Authorization": "Basic dXNlcjpwYXNz"})
        self.assertEqual(response.status_code, 401)

    def test_correct_key_is_authorized(self):
        with patch("euiccbridge.web_api.discover_devices", return_value=[]):
            response = self.client.get("/api/devices", headers=self.auth)
        self.assertEqual(response.status_code, 200)

    def test_create_app_without_api_key_refuses_to_start(self):
        with patch("euiccbridge.web_api.os.environ.get", return_value=None):
            with self.assertRaises(SystemExit):
                create_app(api_key=None)


class ReadEndpointWiringTests(WebApiTestCase):
    def test_list_devices(self):
        with patch("euiccbridge.web_api.discover_devices", return_value=[{"label": "1-1"}]) as mock_fn:
            response = self.client.get("/api/devices", headers=self.auth)
        mock_fn.assert_called_once_with()
        self.assertEqual(response.json(), {"ok": True, "devices": [{"label": "1-1"}]})

    def test_doctor_uses_base_config_not_resolved(self):
        with patch("euiccbridge.web_api.run_doctor", return_value={"ok": True}) as mock_fn:
            self.client.get("/api/doctor?device=1-1", headers=self.auth)
        mock_fn.assert_called_once_with("base-config-sentinel", device="1-1")
        self.mock_resolve.assert_not_called()

    def test_device_status_default_is_redacted(self):
        with patch("euiccbridge.web_api.get_device_status", return_value={}) as mock_fn:
            self.client.get("/api/device/status", headers=self.auth)
        mock_fn.assert_called_once_with("resolved-config-sentinel", redact=True)

    def test_device_status_reveal_true_disables_redact(self):
        with patch("euiccbridge.web_api.get_device_status", return_value={}) as mock_fn:
            self.client.get("/api/device/status?reveal=true", headers=self.auth)
        mock_fn.assert_called_once_with("resolved-config-sentinel", redact=False)

    def test_device_query_param_forwarded_to_resolve(self):
        with patch("euiccbridge.web_api.get_device_status", return_value={}):
            self.client.get("/api/device/status?device=2-1.2.3", headers=self.auth)
        self.mock_resolve.assert_called_once_with("base-config-sentinel", "2-1.2.3")

    def test_empty_device_param_resolves_to_none(self):
        with patch("euiccbridge.web_api.get_device_status", return_value={}):
            self.client.get("/api/device/status", headers=self.auth)
        self.mock_resolve.assert_called_once_with("base-config-sentinel", None)

    def test_two_requests_resolve_device_config_twice(self):
        # Regression guard: resolved config must never be cached across
        # requests, so a replugged/ambiguous device is always re-evaluated.
        with patch("euiccbridge.web_api.get_device_status", return_value={}):
            self.client.get("/api/device/status", headers=self.auth)
            self.client.get("/api/device/status", headers=self.auth)
        self.assertEqual(self.mock_resolve.call_count, 2)

    def test_data_diagnose_forwards_apn(self):
        with patch("euiccbridge.web_api.diagnose_data_connection", return_value={}) as mock_fn:
            self.client.get("/api/data/diagnose?apn=internet", headers=self.auth)
        mock_fn.assert_called_once_with("resolved-config-sentinel", "internet")

    def test_esim_info_forwards_reveal(self):
        with patch("euiccbridge.web_api.esim_info", return_value={}) as mock_fn:
            self.client.get("/api/esim/info?reveal=true", headers=self.auth)
        mock_fn.assert_called_once_with("resolved-config-sentinel", reveal=True)

    def test_esim_profiles(self):
        with patch("euiccbridge.web_api.esim_list", return_value={"ok": True, "profiles": []}) as mock_fn:
            response = self.client.get("/api/esim/profiles", headers=self.auth)
        mock_fn.assert_called_once_with("resolved-config-sentinel", reveal=False)
        self.assertEqual(response.json()["profiles"], [])

    def test_list_sms_forwards_all_params(self):
        with patch("euiccbridge.web_api.list_sms", return_value={"ok": True, "messages": []}) as mock_fn:
            self.client.get("/api/sms?sync=false&reveal=true&since_id=42", headers=self.auth)
        mock_fn.assert_called_once_with("base-config-sentinel", sync=False, reveal=True, since_id=42)

    def test_list_sms_without_sync_does_not_resolve_hardware(self):
        with patch("euiccbridge.web_api.list_sms", return_value={"ok": True, "messages": []}):
            self.client.get("/api/sms?sync=false&device=2-1.2.3", headers=self.auth)
        self.mock_resolve.assert_not_called()

    def test_list_sms_defaults_to_local_store_only(self):
        # Default sync=false: no hardware resolve, no modem touch.
        with patch("euiccbridge.web_api.list_sms", return_value={"ok": True, "messages": []}) as mock_fn:
            self.client.get("/api/sms", headers=self.auth)
        mock_fn.assert_called_once_with("base-config-sentinel", sync=False, reveal=False, since_id=None)
        self.mock_resolve.assert_not_called()

    def test_list_allowlist(self):
        with patch("euiccbridge.web_api.list_sms_allowlist", return_value={"ok": True, "sms_allowed_numbers": []}) as mock_fn:
            self.client.get("/api/sms/allowlist", headers=self.auth)
        mock_fn.assert_called_once_with()


class WriteEndpointWiringTests(WebApiTestCase):
    def test_sms_send_forwards_body_and_device(self):
        with patch("euiccbridge.web_api.send_sms", return_value={"ok": True}) as mock_fn:
            self.client.post(
                "/api/sms/send?device=1-1",
                json={"number": "10086", "text": "hi", "confirm": True},
                headers=self.auth,
            )
        mock_fn.assert_called_once_with("10086", "hi", "resolved-config-sentinel", confirm=True)

    def test_sms_send_confirm_defaults_false(self):
        with patch("euiccbridge.web_api.send_sms", return_value={"ok": True}) as mock_fn:
            self.client.post("/api/sms/send", json={"number": "10086", "text": "hi"}, headers=self.auth)
        mock_fn.assert_called_once_with("10086", "hi", "resolved-config-sentinel", confirm=False)

    def test_sms_sync(self):
        with patch("euiccbridge.web_api.sms_sync", return_value={"ok": True}) as mock_fn:
            self.client.post("/api/sms/sync", headers=self.auth)
        mock_fn.assert_called_once_with("resolved-config-sentinel", skip_if_busy=True)

    def test_modem_cfun_reset(self):
        with patch("euiccbridge.web_api.cfun_reset", return_value={"ok": True}) as mock_fn:
            self.client.post(
                "/api/modem/cfun-reset?device=2-1.2.3",
                json={"confirm": True},
                headers=self.auth,
            )
        mock_fn.assert_called_once_with("resolved-config-sentinel", confirm=True)
        self.mock_resolve.assert_called_with("base-config-sentinel", "2-1.2.3")

    def test_modem_cfun_reset_confirm_defaults_false(self):
        with patch("euiccbridge.web_api.cfun_reset", return_value={"ok": False}) as mock_fn:
            self.client.post("/api/modem/cfun-reset", json={}, headers=self.auth)
        mock_fn.assert_called_once_with("resolved-config-sentinel", confirm=False)

    def test_esim_enable_forwards_iccid_and_confirm(self):
        with patch("euiccbridge.web_api.esim_enable", return_value={"ok": True}) as mock_fn:
            self.client.post("/api/esim/enable", json={"iccid": "89999", "confirm": True}, headers=self.auth)
        mock_fn.assert_called_once_with("89999", "resolved-config-sentinel", confirm=True)

    def test_esim_disable(self):
        with patch("euiccbridge.web_api.esim_disable", return_value={"ok": True}) as mock_fn:
            self.client.post("/api/esim/disable", json={"iccid": "89999", "confirm": True}, headers=self.auth)
        mock_fn.assert_called_once_with("89999", "resolved-config-sentinel", confirm=True)

    def test_esim_switch(self):
        with patch("euiccbridge.web_api.esim_switch", return_value={"ok": True}) as mock_fn:
            self.client.post("/api/esim/switch", json={"iccid": "89999", "confirm": True}, headers=self.auth)
        mock_fn.assert_called_once_with("89999", "resolved-config-sentinel", confirm=True)

    def test_esim_delete_forwards_force(self):
        with patch("euiccbridge.web_api.esim_delete", return_value={"ok": True}) as mock_fn:
            self.client.post(
                "/api/esim/delete", json={"iccid": "89999", "confirm": True, "force": True}, headers=self.auth
            )
        mock_fn.assert_called_once_with("89999", "resolved-config-sentinel", confirm=True, force=True)

    def test_esim_delete_force_defaults_false(self):
        with patch("euiccbridge.web_api.esim_delete", return_value={"ok": True}) as mock_fn:
            self.client.post("/api/esim/delete", json={"iccid": "89999", "confirm": True}, headers=self.auth)
        mock_fn.assert_called_once_with("89999", "resolved-config-sentinel", confirm=True, force=False)

    def test_esim_download_forwards_activation_code(self):
        with patch("euiccbridge.web_api.esim_download", return_value={"ok": True}) as mock_fn:
            self.client.post(
                "/api/esim/download", json={"activation_code": "LPA:1$x", "confirm": True}, headers=self.auth
            )
        mock_fn.assert_called_once_with("LPA:1$x", "resolved-config-sentinel", confirm=True)

    def test_allowlist_add(self):
        with patch("euiccbridge.web_api.add_sms_allowlist_number", return_value={"ok": True}) as mock_fn:
            self.client.post("/api/sms/allowlist/add", json={"number": "10086"}, headers=self.auth)
        mock_fn.assert_called_once_with("10086")

    def test_allowlist_remove(self):
        with patch("euiccbridge.web_api.remove_sms_allowlist_number", return_value={"ok": True}) as mock_fn:
            self.client.post("/api/sms/allowlist/remove", json={"number": "10086"}, headers=self.auth)
        mock_fn.assert_called_once_with("10086")

    def test_data_test_connectivity(self):
        with patch("euiccbridge.web_api.test_interface_connectivity", return_value={"ok": True}) as mock_fn:
            self.client.post(
                "/api/data/test-connectivity", json={"interface": "wwan0", "url": "https://example.com"}, headers=self.auth
            )
        mock_fn.assert_called_once_with("wwan0", "https://example.com")

    def test_data_test_connectivity_default_url(self):
        with patch("euiccbridge.web_api.test_interface_connectivity", return_value={"ok": True}) as mock_fn:
            self.client.post("/api/data/test-connectivity", json={"interface": "wwan0"}, headers=self.auth)
        mock_fn.assert_called_once_with("wwan0", "https://ifconfig.me")


class ErrorMappingTests(WebApiTestCase):
    def test_safety_error_is_403(self):
        with patch("euiccbridge.web_api.send_sms", side_effect=SafetyError("SMS send requires explicit confirmation")):
            response = self.client.post("/api/sms/send", json={"number": "10086", "text": "hi"}, headers=self.auth)
        self.assertEqual(response.status_code, 403)
        body = response.json()
        self.assertFalse(body["ok"])
        self.assertIn("confirmation", body["error"])

    def test_value_error_is_400(self):
        with patch("euiccbridge.web_api.diagnose_data_connection", side_effect=ValueError("bad apn")):
            response = self.client.get("/api/data/diagnose", headers=self.auth)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()["ok"])

    def test_unexpected_exception_is_500_with_generic_message(self):
        with patch("euiccbridge.web_api.discover_devices", side_effect=RuntimeError("secret internal detail")):
            response = self.client.get("/api/devices", headers=self.auth)
        self.assertEqual(response.status_code, 500)
        body = response.json()
        self.assertFalse(body["ok"])
        self.assertNotIn("secret internal detail", body["error"])

    def test_core_level_failure_passes_through_as_200(self):
        # A core function that returns {"ok": false, ...} without raising --
        # status reflects transport validity, "ok" reflects the operation.
        with patch("euiccbridge.web_api.sms_sync", return_value={"ok": False, "error": "no AT port found"}):
            response = self.client.post("/api/sms/sync", headers=self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["ok"])

    def test_missing_required_body_field_is_422(self):
        response = self.client.post("/api/sms/send", json={"text": "hi"}, headers=self.auth)
        self.assertEqual(response.status_code, 422)
        body = response.json()
        self.assertFalse(body["ok"])


@unittest.skipUnless(_HAS_WEB, "fastapi/httpx not installed -- run: pip install '.[web]' httpx")
class MainEntrypointTests(unittest.TestCase):
    def test_binds_fixed_port_8000_regardless_of_web_port_env_var(self):
        # Regression: EUICCBRIDGE_WEB_PORT controls compose's host-side
        # port mapping only. If main() also read it for uvicorn's internal
        # bind port, setting it to anything but 8000 would silently break
        # the webui nginx proxy (proxy_pass is hardcoded to port 8000) and
        # the compose port mapping ("$EUICCBRIDGE_WEB_PORT:8000").
        mock_uvicorn = MagicMock()
        with patch.dict(sys.modules, {"uvicorn": mock_uvicorn}), patch(
            "euiccbridge.web_api.create_app", return_value="app-sentinel"
        ), patch.dict("os.environ", {"EUICCBRIDGE_API_KEY": "x", "EUICCBRIDGE_WEB_PORT": "18001"}, clear=False):
            main()
        mock_uvicorn.run.assert_called_once_with("app-sentinel", host="0.0.0.0", port=8000)


if __name__ == "__main__":
    unittest.main()
