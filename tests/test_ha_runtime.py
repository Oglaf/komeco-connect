"""Opt-in smoke tests against an installed Home Assistant, without device access.

Run separately: KOMECO_REAL_HA_TESTS=1 python -m unittest discover -s tests
-p test_ha_runtime.py -v. No HA instance is started and every outbound command,
MQTT connection and MQTT network loop is mocked.
"""

from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
import ssl
import sys
import threading
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch


ROOT = Path(__file__).parents[1]
# An in-memory mapping can be supplied to exercise the checkout in a container
# without installing it or writing to the production configuration directory.
SOURCE_FILES = globals().get("SOURCE_FILES", {})


def load_runtime_module(name):
    package_name = "_komeco_runtime_tests"
    package = ModuleType(package_name)
    package.__path__ = [str(ROOT / "custom_components" / "komeco_connect")]
    sys.modules[package_name] = package
    for dependency, attribute in [("api", "KomecoApiClient"), ("coordinator", "KomecoDataUpdateCoordinator")]:
        stub = ModuleType(f"{package_name}.{dependency}")
        setattr(stub, attribute, object)
        sys.modules[stub.__name__] = stub
    const = ModuleType(f"{package_name}.const")
    const.DOMAIN = "komeco_connect"
    const.AWS_REGION = "test-region"
    const.IOT_DATA_ENDPOINT = "https://example.invalid/mqtt"
    sys.modules[const.__name__] = const
    for part in ("entity", name):
        path = f"custom_components/komeco_connect/{part}.py"
        spec = spec_from_file_location(f"{package_name}.{part}", ROOT / path)
        assert spec and spec.loader
        result = module_from_spec(spec)
        sys.modules[result.__name__] = result
        source = SOURCE_FILES[path] if path in SOURCE_FILES else (ROOT / path).read_text()
        exec(compile(source, str(ROOT / path), "exec"), result.__dict__)
    return result


@unittest.skipUnless(os.environ.get("KOMECO_REAL_HA_TESTS") == "1", "requires an installed HA runtime; opt in explicitly")
class HomeAssistantRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from homeassistant.core import HomeAssistant
        self.hass = HomeAssistant(str(ROOT))
        self.coordinator = SimpleNamespace(
            hass=self.hass,
            api=SimpleNamespace(device_id="test-device"),
            data={"current_temperature": 36.5, "command_values": {"temp_set": 38, "switch": True}},
            async_send_command=AsyncMock(),
        )
        self.saved_modules = sys.modules.copy()

    async def asyncTearDown(self):
        await self.hass.async_stop()
        for key in list(sys.modules):
            if key.startswith("_komeco_runtime_tests"):
                sys.modules.pop(key, None)
        sys.modules.update({k: v for k, v in self.saved_modules.items() if k.startswith("_komeco_runtime_tests")})

    async def test_real_water_heater_native_api_and_unit_conversion(self):
        from homeassistant.util.unit_system import METRIC_SYSTEM, US_CUSTOMARY_SYSTEM
        water_heater = load_runtime_module("water_heater")
        entity = water_heater.KomecoWaterHeater(self.coordinator)
        entity.hass = self.hass
        self.assertFalse({"_attr_temperature_unit", "current_temperature", "target_temperature"}.intersection(vars(type(entity))))
        self.hass.config.units = METRIC_SYSTEM
        self.assertEqual(entity.state_attributes["current_temperature"], 36.5)
        self.assertEqual(entity.state_attributes["temperature"], 38.0)
        self.assertEqual(entity.capability_attributes["min_temp"], 35)
        self.assertEqual(entity.capability_attributes["max_temp"], 60)
        self.hass.config.units = US_CUSTOMARY_SYSTEM
        self.assertEqual(entity.state_attributes["current_temperature"], 98)
        self.assertEqual(entity.state_attributes["temperature"], 100)
        self.assertEqual(entity.capability_attributes["min_temp"], 95)
        self.assertEqual(entity.capability_attributes["max_temp"], 140)
        self.assertEqual(entity._attr_unique_id, "test-device_water_heater")
        self.coordinator.async_send_command.assert_not_awaited()

    async def test_real_paho_tls_runs_in_real_ha_executor(self):
        from paho.mqtt import client as mqtt
        realtime = load_runtime_module("realtime")
        loop_thread = threading.get_ident()
        api = SimpleNamespace(device_id="test-device", _ensure_aws_credentials=AsyncMock(), get_shadow_thing_candidates=lambda: ["test-thing"])
        listener = realtime.KomecoRealtimeListener(hass=self.hass, api=api, coordinator=self.coordinator)
        listener._build_presigned_ws_url = lambda: "wss://example.invalid/mqtt?test=value"
        client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, transport="websockets")
        original_tls_set = client.tls_set
        tls_threads = []

        def tls_set(**kwargs):
            tls_threads.append(threading.get_ident())
            original_tls_set(**kwargs)

        def connect(*args, **kwargs):
            self.hass.loop.call_soon_threadsafe(listener._connected_event.set)
            return mqtt.MQTT_ERR_SUCCESS

        client.tls_set = Mock(side_effect=tls_set)
        client.connect = Mock(side_effect=connect)
        client.loop_start = Mock()
        client.loop_stop = Mock()
        client.disconnect = Mock()
        with patch.object(realtime.mqtt, "Client", return_value=client):
            await listener.async_start()
        self.assertEqual(len(tls_threads), 1)
        self.assertNotEqual(tls_threads[0], loop_thread)
        self.assertEqual(client._ssl_context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(client._ssl_context.check_hostname)
        self.assertTrue(listener._connected_event.is_set())
        client.connect.assert_called_once_with("example.invalid", 443, keepalive=60)
        await listener.async_stop()
        self.assertIsNone(listener._client)


if __name__ == "__main__":
    unittest.main()
