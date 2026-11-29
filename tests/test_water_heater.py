"""Water heater temperature API regression tests; all commands are mocked."""

from enum import IntFlag
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from _compat_support import load_integration_module, module


class Features(IntFlag):
    TARGET_TEMPERATURE = 1
    ON_OFF = 2


class KomecoEntity:
    def __init__(self, coordinator):
        self.coordinator = coordinator


class NativeWaterHeater:
    native_temperature_unit = property(lambda self: self._attr_native_temperature_unit)

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        deprecated = {"_attr_temperature_unit", "current_temperature", "target_temperature"}
        if deprecated.intersection(vars(cls)):
            raise AssertionError("Integration still overrides deprecated HA temperature members")


class LegacyWaterHeater:
    temperature_unit = property(lambda self: self._attr_temperature_unit)


def load_water_heater(base):
    return load_integration_module("water_heater", {
        "homeassistant": module("homeassistant"),
        "homeassistant.components": module("homeassistant.components"),
        "homeassistant.components.water_heater": module(
            "homeassistant.components.water_heater",
            ATTR_TEMPERATURE="temperature", STATE_GAS="gas", STATE_OFF="off",
            WaterHeaterEntity=base, WaterHeaterEntityFeature=Features,
        ),
        "homeassistant.config_entries": module("config_entries", ConfigEntry=object),
        "homeassistant.const": module("const", UnitOfTemperature=SimpleNamespace(CELSIUS="°C")),
        "homeassistant.core": module("core", HomeAssistant=object),
        "homeassistant.helpers": module("homeassistant.helpers"),
        "homeassistant.helpers.entity_platform": module("entity_platform", AddEntitiesCallback=object),
        "_komeco_compat_tests.const": module("const", DOMAIN="komeco_connect"),
        "_komeco_compat_tests.entity": module("entity", KomecoEntity=KomecoEntity),
    })


class WaterHeaterTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.coordinator = SimpleNamespace(
            api=SimpleNamespace(device_id="test-device"),
            data={"current_temperature": "36.5", "command_values": {"temp_set": "38", "switch": True}},
            async_send_command=AsyncMock(),
        )
        self.water_heater = load_water_heater(NativeWaterHeater)
        self.entity = self.water_heater.KomecoWaterHeater(self.coordinator)

    def test_native_temperatures_and_celsius_unit(self):
        self.assertEqual(self.entity.native_temperature_unit, "°C")
        self.assertEqual(self.entity.native_current_temperature, 36.5)
        self.assertEqual(self.entity.native_target_temperature, 38.0)
        self.assertEqual(self.entity._attr_unique_id, "test-device_water_heater")

    def test_missing_temperature_values_remain_unknown(self):
        self.coordinator.data = {}
        self.assertIsNone(self.entity.native_current_temperature)
        self.assertIsNone(self.entity.native_target_temperature)
        self.assertIsNone(self.entity.current_operation)

    def test_zero_is_not_treated_as_missing(self):
        self.coordinator.data = {"current_temperature": 0, "command_values": {"temp_set": 0}}
        self.assertEqual(self.entity.native_current_temperature, 0.0)
        self.assertEqual(self.entity.native_target_temperature, 0.0)

    def test_properties_follow_coordinator_updates(self):
        self.coordinator.data["current_temperature"] = 39
        self.coordinator.data["command_values"]["temp_set"] = 40
        self.assertEqual(self.entity.native_current_temperature, 39.0)
        self.assertEqual(self.entity.native_target_temperature, 40.0)

    def test_limits_features_and_operation_modes_are_unchanged(self):
        self.assertEqual(self.entity._attr_min_temp, 35)
        self.assertEqual(self.entity._attr_max_temp, 60)
        self.assertEqual(self.entity._attr_target_temperature_step, 1)
        self.assertEqual(self.entity._attr_supported_features, Features.TARGET_TEMPERATURE | Features.ON_OFF)
        self.assertEqual(self.entity.operation_list, ["off", "gas"])
        self.assertEqual(self.entity.current_operation, "gas")
        self.coordinator.data["command_values"]["switch"] = False
        self.assertEqual(self.entity.current_operation, "off")

    def test_old_ha_retains_legacy_properties(self):
        entity = load_water_heater(LegacyWaterHeater).KomecoWaterHeater(self.coordinator)
        self.assertEqual(entity.temperature_unit, "°C")
        self.assertEqual(entity.current_temperature, 36.5)
        self.assertEqual(entity.target_temperature, 38.0)
        self.coordinator.data["current_temperature"] = 39
        self.assertEqual(entity.current_temperature, 39.0)

    async def test_set_temperature_keeps_existing_command_payload(self):
        await self.entity.async_set_temperature(temperature=40.2)
        self.coordinator.async_send_command.assert_awaited_once_with({"temp_set": 40, "switch": True})

    async def test_set_temperature_preserves_off_state(self):
        self.coordinator.data["command_values"]["switch"] = False
        await self.entity.async_set_temperature(temperature=40)
        self.coordinator.async_send_command.assert_awaited_once_with({"temp_set": 40, "switch": False})

    async def test_set_temperature_without_value_does_not_send_command(self):
        await self.entity.async_set_temperature()
        self.coordinator.async_send_command.assert_not_awaited()

    async def test_turn_on_and_off_payloads_are_unchanged(self):
        await self.entity.async_turn_on()
        self.coordinator.async_send_command.assert_awaited_with({"switch": True})
        await self.entity.async_turn_off()
        self.coordinator.async_send_command.assert_awaited_with({"switch": False})

    async def test_operation_mode_payload_is_unchanged(self):
        await self.entity.async_set_operation_mode("off")
        self.coordinator.async_send_command.assert_awaited_with({"switch": False})
        await self.entity.async_set_operation_mode("gas")
        self.coordinator.async_send_command.assert_awaited_with({"switch": True})

    async def test_platform_setup_adds_one_entity(self):
        hass = SimpleNamespace(data={"komeco_connect": {"test-entry": {"coordinator": self.coordinator}}})
        entities = []
        await self.water_heater.async_setup_entry(hass, SimpleNamespace(entry_id="test-entry"), entities.extend)
        self.assertEqual(len(entities), 1)
        self.assertEqual(entities[0]._attr_unique_id, "test-device_water_heater")


if __name__ == "__main__":
    unittest.main()
