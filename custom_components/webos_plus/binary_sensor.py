"""Signals derived from the current picture context."""

from typing import override

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import WebOsPlusConfigEntry
from .entity import WebOsPlusAgentEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WebOsPlusConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create optional diagnostics for agent-enabled entries."""
    if entry.runtime_data.agent:
        async_add_entities([AllmSensor(entry, "allm")])


class AllmSensor(WebOsPlusAgentEntity, BinarySensorEntity):
    """Only report ALLM for a signal with direct evidence."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_translation_key = "allm"

    @property
    @override
    def is_on(self) -> bool | None:
        if self.coordinator.main.root_settings.get("dynamicRange") == "hdrALLM":
            return True
        return None
