"""Start the real entry with a fake cloud, without sending gate commands."""

from time import monotonic
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components import sonoff
from custom_components.sonoff.core.ewelink import SIGNAL_ADD_ENTITIES
from custom_components.sonoff.cover import XCover216

from . import DEVICEID, DummyRegistry


@pytest.fixture
def start_gate(monkeypatch):
    def start(
        door=0,
        *,
        cached=False,
        online=True,
        delay=0,
        before_connect=None,
        overrides=None,
    ):
        reg = DummyRegistry()
        if overrides:
            reg.config = {"devices": {DEVICEID: overrides}}
        device = {
            "deviceid": DEVICEID,
            "name": "Gate",
            "online": online,
            "extra": {"uiid": 216},
            "params": {"doorState": door, "switch": "on"},
        }
        reg.cloud.auth = {"test": True}
        reg.cloud.get_devices = AsyncMock(return_value=[] if cached else [device])
        reg.cloud.send = AsyncMock()
        store = Mock()
        store.async_load = AsyncMock(return_value=[device])
        store.async_save = AsyncMock()
        monkeypatch.setattr(sonoff, "Store", Mock(return_value=store))
        monkeypatch.setattr(sonoff, "UNIQUE_DEVICES", {})
        now = monotonic()
        monkeypatch.setattr(sonoff, "monotonic", lambda: now - delay)

        entry = Mock(entry_id="fake", options={"mode": "auto"})
        entry.data = {"username": "fake", "password": "fake"}
        hass = Mock()
        hass.data = {sonoff.DOMAIN: {entry.entry_id: reg}}
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        monkeypatch.setattr(sonoff.zeroconf, "async_get_instance", AsyncMock())
        reg.local.start = Mock()
        added = []
        reg.dispatcher_connect(SIGNAL_ADD_ENTITIES, added.extend)

        def connect(**kwargs):
            assert reg.cloud.online is None
            if before_connect:
                before_connect(reg)
            reg.cloud.set_online(True)

        reg.cloud.start = connect
        reg.call(sonoff.async_setup_entry(hass, entry))
        gate = next(e for e in added if isinstance(e, XCover216))
        assert reg.cloud_snapshot_at is None
        reg.cloud.send.assert_not_awaited()
        if cached:
            store.async_load.assert_awaited_once()
        else:
            store.async_save.assert_awaited_once()
        return reg, gate

    return start


@pytest.mark.parametrize(
    "door,closed,operation,full",
    [(0, True, "closed", False), (1, False, "unknown", None)],
)
def test_first_connection_preserves_fresh_position(
    start_gate, door, closed, operation, full
):
    reg, gate = start_gate(door)
    assert gate.available and gate.is_closed is closed
    assert gate.extra_state_attributes == {
        "operation_state": operation,
        "fully_open": full,
    }
    assert not gate.is_opening and not gate.is_closing
    reg.cloud.set_online(False)
    reg.cloud.set_online(True)
    assert gate.is_closed is None
    assert gate.assumed_state


@pytest.mark.parametrize(
    "options",
    [
        {"cached": True},
        {"cached": True, "door": 1},
        {"online": False},
        {"door": None},
        {"door": False},
        {"door": "0"},
        {"door": 2},
        {"delay": 31},
        {"door": 1, "overrides": {"params": {"doorState": 0}}},
        {"online": False, "overrides": {"online": True}},
        {"before_connect": lambda reg: reg.cloud.set_online(False)},
        {"before_connect": lambda reg: reg.dispatcher_send(DEVICEID, {"doorState": 1})},
    ],
)
def test_no_stale_position_on_first_connection(start_gate, options):
    reg, gate = start_gate(**options)
    assert gate.is_closed is None
    assert gate.extra_state_attributes == {
        "operation_state": "unknown",
        "fully_open": None,
    }
    reg.cloud_update(
        {
            "action": "update",
            "deviceid": DEVICEID,
            "userAgent": "device",
            "params": {"doorState": 0},
            "d_seq": 1,
        }
    )
    assert gate.is_closed is True
