"""Runtime tests for the device tracker platform setup."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from tests.module_loader import load_cudy_module


const = load_cudy_module("const")
device_tracker = load_cudy_module("device_tracker")

ENTRY_ID = "entry123"
LAPTOP = {"mac": "AA:BB:CC:DD:EE:01", "hostname": "laptop", "ip": "192.0.2.10"}


def _set_up(monkeypatch, devices, options):
    config_entry = SimpleNamespace(entry_id=ENTRY_ID, data={"model": "WR3000"}, options=options, title="WR3000")
    coordinator = SimpleNamespace(
        config_entry=config_entry,
        data={const.MODULE_DEVICES: {const.SECTION_DEVICE_LIST: [dict(device) for device in devices]}},
    )
    hass = SimpleNamespace(data={const.DOMAIN: {ENTRY_ID: coordinator}})
    ensured = []

    monkeypatch.setattr(device_tracker, "known_tracker_clients", lambda hass, config_entry: {})
    monkeypatch.setattr(device_tracker, "async_cleanup_stale_tracker_entities", lambda *args: None)
    monkeypatch.setattr(
        device_tracker,
        "async_ensure_client_entity_device",
        lambda hass, config_entry, domain, unique_id, device: ensured.append((domain, unique_id)),
    )

    added = []
    asyncio.run(device_tracker.async_setup_entry(hass, config_entry, lambda entities: added.extend(entities)))
    return added, ensured


def test_tracker_takes_client_device_name_and_stays_enabled(monkeypatch) -> None:
    """Trackers should be unnamed (device name only), enabled, and attached to the client device."""
    added, ensured = _set_up(
        monkeypatch,
        [LAPTOP],
        {const.OPTIONS_AUTO_ADD_DEVICE_TRACKERS: True},
    )

    assert len(added) == 1
    tracker = added[0]
    assert tracker._attr_has_entity_name is True
    assert tracker._attr_name is None
    assert tracker._attr_entity_registry_enabled_default is True
    assert tracker._attr_unique_id == "AA:BB:CC:DD:EE:01"
    assert tracker._attr_device_info["name"] == "laptop"
    assert ("mac", "aa:bb:cc:dd:ee:01") in tracker._attr_device_info["connections"]
    assert ensured == [("device_tracker", "AA:BB:CC:DD:EE:01")]
    assert tracker.is_connected is True
    assert tracker.ip_address == "192.0.2.10"


def test_selected_offline_tracker_is_still_created_without_a_name(monkeypatch) -> None:
    """Explicitly selected trackers stay registered while offline and still use the device name."""
    added, _ensured = _set_up(
        monkeypatch,
        [],
        {
            const.OPTIONS_AUTO_ADD_DEVICE_TRACKERS: False,
            const.OPTIONS_TRACKED_DEVICE_MACS: ["aabbccddee01"],
        },
    )

    assert len(added) == 1
    assert added[0]._attr_name is None
    assert added[0].is_connected is False


PHONE_MAC = "18:B8:3D:03:1E:9E"
PHONE_ON_MESH = {
    "mac": PHONE_MAC,
    "hostname": "JazeUltra-S26",
    "ip": "192.168.10.231",
    "connection_type": "Mesh",
    "signal": "-73 dBm",
    "online_time": "12:35:39",
}
# What an LT700 keeps listing for many minutes after the phone has left:
# same MAC/IP, re-labelled "Wired", no signal and no traffic.
PHONE_STALE_WIRED = {
    "mac": PHONE_MAC,
    "hostname": "JazeUltra-S26",
    "ip": "192.168.10.231",
    "connection_type": "Wired",
    "signal": "---",
    "online_time": "12:40:52",
    "up_speed": 0.0,
    "down_speed": 0.0,
}


def _poll(tracker, devices) -> None:
    """Simulate a coordinator refresh with a new connected-device list."""
    tracker.coordinator.data = {
        const.MODULE_DEVICES: {const.SECTION_DEVICE_LIST: [dict(device) for device in devices]}
    }
    tracker._handle_coordinator_update()


def test_wifi_client_relabelled_as_wired_is_treated_as_away(monkeypatch) -> None:
    """A client seen on Wi-Fi/mesh that lingers as a 'Wired' row is reported offline."""
    added, _ensured = _set_up(monkeypatch, [PHONE_ON_MESH], {const.OPTIONS_AUTO_ADD_DEVICE_TRACKERS: True})
    tracker = added[0]
    assert tracker.is_connected is True

    _poll(tracker, [PHONE_STALE_WIRED])
    assert tracker.is_connected is False
    # Attributes keep the last real wireless row rather than the stale one.
    assert tracker.extra_state_attributes["connection_type"] == "Mesh"
    assert tracker.ip_address == "192.168.10.231"

    _poll(tracker, [PHONE_ON_MESH])
    assert tracker.is_connected is True


def test_wifi_client_seen_after_setup_is_latched(monkeypatch) -> None:
    """The wireless history is learned on refresh too, not only from the setup row."""
    added, _ensured = _set_up(
        monkeypatch,
        [],
        {
            const.OPTIONS_AUTO_ADD_DEVICE_TRACKERS: False,
            const.OPTIONS_TRACKED_DEVICE_MACS: ["18b83d031e9e"],
        },
    )
    tracker = added[0]
    assert tracker.is_connected is False

    _poll(tracker, [PHONE_ON_MESH])
    assert tracker.is_connected is True
    _poll(tracker, [PHONE_STALE_WIRED])
    assert tracker.is_connected is False


def test_wired_only_client_stays_connected(monkeypatch) -> None:
    """A client that has only ever been wired keeps being reported as connected."""
    desktop = {"mac": "AA:BB:CC:DD:EE:02", "hostname": "desktop", "ip": "192.0.2.20", "connection_type": "Wired", "signal": "---"}
    added, _ensured = _set_up(monkeypatch, [desktop], {const.OPTIONS_AUTO_ADD_DEVICE_TRACKERS: True})
    tracker = added[0]
    assert tracker.is_connected is True

    _poll(tracker, [desktop])
    assert tracker.is_connected is True


def test_offline_tracker_attributes_use_last_seen_row(monkeypatch) -> None:
    """Once a client disappears, attributes show its last seen row, not the setup-time row."""
    added, _ensured = _set_up(monkeypatch, [PHONE_ON_MESH], {const.OPTIONS_AUTO_ADD_DEVICE_TRACKERS: True})
    tracker = added[0]

    newer = dict(PHONE_ON_MESH, signal="-60 dBm", online_time="13:10:00")
    _poll(tracker, [newer])
    _poll(tracker, [])
    assert tracker.is_connected is False
    assert tracker.extra_state_attributes["signal"] == "-60 dBm"
    assert tracker.extra_state_attributes["online_time"] == "13:10:00"
