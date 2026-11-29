"""Regression tests for MQTT TLS setup, using no network or AWS credentials."""

import asyncio
import ssl
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from _compat_support import load_integration_module, module


class RealtimeTests(unittest.IsolatedAsyncioTestCase):
    """TLS initialization must run off-loop and use normal failure cleanup."""

    async def asyncSetUp(self):
        self.loop = asyncio.get_running_loop()
        self.loop_thread = threading.get_ident()
        self.events = []
        self.tls_error = None
        self.connect_result = 0
        self.hass = SimpleNamespace(
            loop=self.loop,
            async_add_executor_job=AsyncMock(side_effect=asyncio.to_thread),
            async_create_task=asyncio.create_task,
        )
        owner = self

        class Client:
            def ws_set_options(self, **kwargs):
                self.ws_options = kwargs

            def enable_logger(self, logger):
                pass

            def tls_set(self, **kwargs):
                owner.events.append(("tls", threading.get_ident(), kwargs))
                if owner.tls_error:
                    raise owner.tls_error

            def loop_start(self):
                owner.events.append(("loop_start", threading.get_ident(), {}))

            def connect(self, host, port, keepalive):
                owner.events.append(("connect", threading.get_ident(), (host, port, keepalive)))
                if owner.connect_result == 0:
                    owner.loop.call_soon_threadsafe(owner.listener._connected_event.set)
                return owner.connect_result

            def disconnect(self):
                owner.events.append(("disconnect", threading.get_ident(), {}))

            def loop_stop(self):
                owner.events.append(("loop_stop", threading.get_ident(), {}))

        self.factory = Mock(side_effect=lambda **kwargs: Client())
        mqtt = module(
            "paho.mqtt.client",
            Client=self.factory,
            CallbackAPIVersion=SimpleNamespace(VERSION2=2),
            MQTTv311=4,
            MQTT_ERR_SUCCESS=0,
        )
        dependencies = {
            "homeassistant": module("homeassistant"),
            "homeassistant.core": module("homeassistant.core", HomeAssistant=object),
            "paho": module("paho"),
            "paho.mqtt": module("paho.mqtt", client=mqtt),
            "paho.mqtt.client": mqtt,
            "_komeco_compat_tests.api": module("api", KomecoApiClient=object),
            "_komeco_compat_tests.const": module("const", AWS_REGION="test-region", IOT_DATA_ENDPOINT="https://example.invalid/mqtt"),
            "_komeco_compat_tests.coordinator": module("coordinator", KomecoDataUpdateCoordinator=object),
        }
        self.realtime = load_integration_module("realtime", dependencies)
        self.api = SimpleNamespace(
            device_id="test-device",
            _ensure_aws_credentials=AsyncMock(),
            get_shadow_thing_candidates=Mock(return_value=["test-thing"]),
        )
        self.listener = self.realtime.KomecoRealtimeListener(
            hass=self.hass, api=self.api, coordinator=SimpleNamespace(data={})
        )
        self.listener._build_presigned_ws_url = Mock(
            return_value="wss://example.invalid/mqtt?test=value"
        )

    async def test_tls_and_connect_run_in_executor_with_certificate_validation(self):
        await self.listener._async_connect()

        self.hass.async_add_executor_job.assert_awaited_once()
        self.api._ensure_aws_credentials.assert_awaited_once()
        self.assertEqual([e[0] for e in self.events], ["tls", "loop_start", "connect"])
        self.assertTrue(all(e[1] != self.loop_thread for e in self.events))
        self.assertEqual(self.events[0][2], {"cert_reqs": ssl.CERT_REQUIRED})
        self.assertEqual(self.events[2][2], ("example.invalid", 443, 60))
        self.assertEqual(self.listener._client.ws_options, {"path": "/mqtt?test=value"})
        self.assertTrue(self.listener._connected_event.is_set())

    async def test_tls_failure_is_logged_and_cleans_up_client(self):
        self.tls_error = ssl.SSLError("test certificate loading failure")
        with self.assertLogs(self.realtime._LOGGER, level="WARNING") as logs:
            await self.listener._async_connect()

        self.assertIn("test certificate loading failure", " ".join(logs.output))
        self.assertEqual([e[0] for e in self.events], ["tls", "disconnect", "loop_stop"])
        self.assertIsNone(self.listener._client)
        self.assertFalse(self.listener._connected_event.is_set())

    async def test_connect_failure_cleans_up_client(self):
        self.connect_result = 1
        with self.assertLogs(self.realtime._LOGGER, level="WARNING"):
            await self.listener._async_connect()
        self.assertIsNone(self.listener._client)
        self.assertEqual([e[0] for e in self.events][-2:], ["disconnect", "loop_stop"])

    async def test_no_thing_names_does_not_create_client(self):
        self.api.get_shadow_thing_candidates.return_value = []
        with self.assertLogs(self.realtime._LOGGER, level="WARNING"):
            await self.listener._async_connect()
        self.factory.assert_not_called()
        self.hass.async_add_executor_job.assert_not_awaited()

    async def test_legacy_paho_constructor_still_uses_executor(self):
        client = self.factory()
        self.factory.reset_mock()
        self.factory.side_effect = [TypeError("legacy callback API"), client]
        await self.listener._async_connect()
        self.assertEqual(self.factory.call_count, 2)
        self.hass.async_add_executor_job.assert_awaited_once()
        self.assertNotIn("callback_api_version", self.factory.call_args.kwargs)
        self.assertNotEqual(self.events[0][1], self.loop_thread)

    async def test_repeated_start_keeps_existing_connection(self):
        await self.listener.async_start()
        await self.listener.async_start()
        self.factory.assert_called_once()
        self.hass.async_add_executor_job.assert_awaited_once()

    async def test_stop_cleans_up_without_reconnecting(self):
        await self.listener.async_start()
        await self.listener.async_stop()
        self.assertFalse(self.listener._running)
        self.assertIsNone(self.listener._client)
        self.assertFalse(self.listener._connected_event.is_set())
        self.assertEqual([e[0] for e in self.events][-2:], ["disconnect", "loop_stop"])


if __name__ == "__main__":
    unittest.main()
