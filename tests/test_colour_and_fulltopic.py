#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_colour_and_fulltopic.py
# Description: 0.9.0 - the two faults a first user would hit, found by the
#              07-Dec-2026 competitor review: Indigo's own colour controls did
#              nothing on a Tasmota light, and a device with its own FullTopic
#              or prefixes was never heard and could never be switched.
#              No broker, no hardware: the plugin's own code is driven against
#              fake devices and a fake MQTT client.
#
#              Where the fixtures come from (none is a capture from a real
#              light or a real custom-topic device; there is no such hardware
#              here):
#              - Light reports: Tasmota's xdrv_04_light.ino ResponseLightState
#                (which keys each light subtype sends), and the payloads in
#                Home Assistant's tests/components/tasmota/test_light.py
#                (Apache-2.0), e.g. {"POWER":"ON","Dimmer":50,"HSBColor":
#                "30,100,50","White":0} and {"POWER":"ON","Color":"255,128"}
#                on a CT light, which must not be read as a colour.
#              - Commands: Tasmota's Commands document (Color2 r,g,b keeps the
#                Dimmer; White 0..100; CT 153..500; SetOption82 200..380;
#                SetOption4 1 replies on the command's own topic).
#              - Topics: Tasmota's MQTT document and GetTopic_P (the %prefix%,
#                %topic%, %hostname% and %id% tokens, "/%prefix%" added for
#                commands when FullTopic lacks it, trailing "/"), and Home
#                Assistant's tests/components/tasmota/test_common.py
#                DEFAULT_CONFIG, which uses FullTopic "%topic%/%prefix%/" with
#                topic "tasmota_49A3BC".
# Author:      CliveS & Claude Opus 5.5
# Date:        07-12-2026
# Version:     1.0

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import MagicMock

import pytest

SERVER = Path(__file__).resolve().parents[1] / "TasmotaBridge.indigoPlugin" / "Contents" / "Server Plugin"

# Native colour states Indigo adds to a dimmer for each Supports* prop.
_NATIVE_COLOUR = {
    "SupportsRGB":              ("redLevel", "greenLevel", "blueLevel"),
    "SupportsWhite":            ("whiteLevel",),
    "SupportsWhiteTemperature": ("whiteTemperature",),
}


def _declared(type_id):
    root = ET.parse(SERVER / "Devices.xml").getroot()
    for d in root.iter("Device"):
        if d.get("id") == type_id:
            states = {s.get("id") for s in d.iter("State")}
            if d.get("type") in ("relay", "dimmer", "sensor"):
                states.add("onOffState")
            if d.get("type") == "dimmer":
                states.add("brightnessLevel")
            if d.get("subType") == "kEnergyMeter":
                states |= {"curEnergyLevel", "accumEnergyTotal", "voltage"}
            return states
    raise KeyError(type_id)


class Dev:
    """A fake Indigo device. It refuses a write to a state it does not have,
    as Indigo does, and gains the native colour states its props allow."""

    _next_id = 5000

    def __init__(self, type_id, address="AABBCC000001", channel="1", **props):
        Dev._next_id += 1
        self.id           = Dev._next_id
        self.name         = f"{type_id} {self.id}"
        self.deviceTypeId = type_id
        self.address      = address
        self.subModel     = ""
        self.pluginProps  = {"address": address, "channel": channel, "topic": "tasmota_000001"}
        self.pluginProps.update(props)
        allowed = set(_declared(type_id))
        for prop, keys in _NATIVE_COLOUR.items():
            if self.pluginProps.get(prop):
                allowed.update(keys)
        self.states  = {k: 0 for k in allowed}
        self.written = {}

    def updateStateOnServer(self, key, value, **_kw):
        if key not in self.states:
            raise KeyError(f"{self.deviceTypeId} has no state {key!r}")
        self.written[key] = value
        self.states[key]  = value

    def updateStatesOnServer(self, updates):
        for u in updates:
            self.updateStateOnServer(u["key"], u["value"])

    def replacePluginPropsOnServer(self, props):
        self.pluginProps = dict(props)

    def replaceOnServer(self):
        pass

    def stateListOrDisplayStateIdChanged(self):
        pass


class Devices:
    def __init__(self, devs):
        self._devs = {d.id: d for d in devs}

    def iter(self, _filter=None):
        return list(self._devs.values())

    def __getitem__(self, dev_id):
        return self._devs[dev_id]

    def __contains__(self, dev_id):
        return dev_id in self._devs


class FakeClient:
    def __init__(self):
        self.published    = []
        self.subscribed   = []
        self.unsubscribed = []

    def publish(self, topic, payload=""):
        self.published.append((topic, payload))

    def subscribe(self, topic, qos=0):
        self.subscribed.append(topic)

    def unsubscribe(self, topic):
        self.unsubscribed.append(topic)


@pytest.fixture
def make(plugin_mod, monkeypatch):
    def _make(devs=(), connected=True):
        monkeypatch.setattr(plugin_mod.indigo, "devices", Devices(devs))
        monkeypatch.setattr(plugin_mod.indigo, "trigger", MagicMock())
        p = object.__new__(plugin_mod.Plugin)
        p.logger           = MagicMock()
        p.pluginPrefs      = {}
        p.event_triggers   = {}
        p.devices_by_mac   = {}
        p.last_seen        = {}
        p.discovery_cache  = {}
        p.log_raw          = False
        p.auto_create      = True
        p.mqtt_client      = FakeClient()
        p.mqtt_connected   = connected
        p.topic_routes     = {}
        p.extra_subscriptions = set()
        p.mqtt_host        = "broker.invalid"
        p.mqtt_port        = 1883
        p.pluginId         = plugin_mod.PLUGIN_ID
        return p
    return _make


def _colour_action(plugin_mod, values):
    action = MagicMock()
    action.deviceAction = plugin_mod.indigo.kDeviceAction.SetColorLevels
    action.actionValue  = values
    return action


# ═════════════════════════════════════════════════════════════════════════════
# 1. Colour
# ═════════════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("subtype, color, rgb, white, temp", [
    (1, False, False, False, False),   # plain dimmer
    (2, True,  False, True,  True),    # adjustable white: needs SupportsColor too
    (3, True,  True,  False, False),   # colour
    (4, True,  True,  True,  False),   # colour and one white
    (5, True,  True,  True,  True),    # colour, warm and cool white
])
def test_capability_props_follow_the_subtype(plugin_mod, subtype, color, rgb, white, temp):
    props = plugin_mod.light_capability_props(subtype)
    assert props["SupportsColor"] is color
    assert props["SupportsRGB"] is rgb
    assert props["SupportsWhite"] is white
    assert props["SupportsWhiteTemperature"] is temp
    # Indigo's nesting: RGB and White need Color; a temperature needs White.
    assert not (props["SupportsRGB"] or props["SupportsWhite"]) or props["SupportsColor"]
    assert not props["SupportsWhiteTemperature"] or props["SupportsWhite"]
    assert props["SupportsRGBandWhiteSimultaneously"] is False   # linked by default


def test_temperature_range_is_tasmotas_and_setoption82_narrows_it(plugin_mod):
    full = plugin_mod.light_capability_props(5)
    assert (full["WhiteTemperatureMin"], full["WhiteTemperatureMax"]) == (2000, 6536)   # 500 and 153 mireds
    narrow = plugin_mod.light_capability_props(2, {"82": 1})
    assert (narrow["WhiteTemperatureMin"], narrow["WhiteTemperatureMax"]) == (2632, 5000)  # 380 and 200
    assert "WhiteTemperatureMin" not in plugin_mod.light_capability_props(3)


def test_a_split_light_takes_colour_and_white_together(plugin_mod):
    assert plugin_mod.light_capability_props(5, linked=False)["SupportsRGBandWhiteSimultaneously"] is True
    assert plugin_mod.light_capability_props(3, linked=False)["SupportsRGBandWhiteSimultaneously"] is False


@pytest.mark.parametrize("subtype, values, cached, expected", [
    # Colour light: Color2 keeps the brightness Tasmota already has.
    (3, {"redLevel": 100, "greenLevel": 50, "blueLevel": 0}, {}, [("Color2", "255,128,0")]),
    # A partial change takes the rest from the light's current levels.
    (3, {"redLevel": 100}, {"greenLevel": 0, "blueLevel": 100}, [("Color2", "255,0,255")]),
    # Colour and white: a colour with white at 0 is a colour.
    (4, {"redLevel": 0, "greenLevel": 100, "blueLevel": 0, "whiteLevel": 0}, {}, [("Color2", "0,255,0")]),
    # ... and white above 0 means white, not both.
    (4, {"redLevel": 0, "greenLevel": 100, "blueLevel": 0, "whiteLevel": 60}, {}, [("White", "60")]),
    (4, {"whiteLevel": 0}, {}, [("White", "0")]),
    # RGBCW: the temperature slider alone is CT, in mireds.
    (5, {"whiteTemperature": 2700}, {}, [("CT", "370")]),
    (5, {"whiteTemperature": 2700, "whiteLevel": 80}, {}, [("CT", "370"), ("White", "80")]),
    # A colour from the picker must not be undone by a temperature sent with it.
    (5, {"redLevel": 100, "greenLevel": 0, "blueLevel": 0, "whiteTemperature": 4000}, {}, [("Color2", "255,0,0")]),
    # Adjustable white: CT clamped to Tasmota's 153-500, colour ignored.
    (2, {"whiteTemperature": 10000}, {}, [("CT", "153")]),
    (2, {"whiteTemperature": 1500}, {}, [("CT", "500")]),
    (2, {"whiteLevel": 40, "redLevel": 100}, {}, [("White", "40")]),
    # A plain dimmer has nothing to take.
    (1, {"redLevel": 100, "whiteLevel": 50}, {}, []),
])
def test_colour_commands(plugin_mod, subtype, values, cached, expected):
    assert plugin_mod.light_colour_commands(subtype, values, cached) == expected


def test_a_split_light_keeps_its_white_when_the_colour_changes(plugin_mod):
    cmds = plugin_mod.light_colour_commands(
        5, {"redLevel": 100, "greenLevel": 0, "blueLevel": 0, "whiteLevel": 30}, {}, linked=False)
    assert cmds == [("Color2", "255,0,0="), ("White", "30")]


def test_set_color_levels_reaches_the_light(plugin_mod, make):
    """Before 0.9.0 actionControlDevice had no SetColorLevels branch: the
    picker sent nothing at all."""
    light = Dev("tasmotaLight", lightSubtype="5", SupportsColor=True, SupportsRGB=True,
                SupportsWhite=True, SupportsWhiteTemperature=True)
    p = make([light])
    p.actionControlDevice(_colour_action(plugin_mod, {"whiteTemperature": 2700, "whiteLevel": 80}), light)
    assert p.mqtt_client.published == [
        ("cmnd/tasmota_000001/Backlog", "NoDelay;CT 370;NoDelay;White 80"),
    ]
    p.mqtt_client.published.clear()
    p.actionControlDevice(_colour_action(plugin_mod, {"redLevel": 0, "greenLevel": 0, "blueLevel": 100}), light)
    assert p.mqtt_client.published == [("cmnd/tasmota_000001/Color2", "0,0,255")]


def test_set_color_levels_on_a_plain_dimmer_sends_nothing(plugin_mod, make):
    light = Dev("tasmotaLight", lightSubtype="1")
    p = make([light])
    p.actionControlDevice(_colour_action(plugin_mod, {"redLevel": 100}), light)
    assert p.mqtt_client.published == []
    assert p.logger.warning.called


# ── Reading the colour back ──────────────────────────────────────────────────

@pytest.mark.parametrize("subtype, report, expected", [
    # HA test_light.py: an RGBCW light in colour mode.
    (5, {"POWER": "ON", "Dimmer": 50, "HSBColor": "30,100,50", "White": 0},
     {"redLevel": 100, "greenLevel": 50, "blueLevel": 0, "whiteLevel": 0}),
    (5, {"POWER": "ON", "Dimmer": 100, "Color": "0,255,0", "HSBColor": "120,100,50"},
     {"redLevel": 0, "greenLevel": 100, "blueLevel": 0}),
    # In white mode the colour channels are off.
    (4, {"POWER": "ON", "Dimmer": 75, "White": 75}, {"whiteLevel": 75, "redLevel": 0, "greenLevel": 0, "blueLevel": 0}),
    (5, {"POWER": "ON", "CT": 300}, {"whiteTemperature": 3333}),
    # HA test_light.py: a CT light.
    (2, {"POWER": "ON", "Dimmer": 50, "CT": 153, "White": 50}, {"whiteLevel": 50, "whiteTemperature": 6536}),
    # Tasmota sends Color for a CT light too (its two white channels): not a colour.
    (2, {"POWER": "ON", "Color": "255,128"}, {}),
    # Even a colour-looking report is no colour on a light that has none.
    (2, {"HSBColor": "30,100,50", "Color": "FF8000"}, {}),
    # No HSBColor: Color, hex or decimal, scaled to full value.
    (3, {"Color": "FF8000"}, {"redLevel": 100, "greenLevel": 50, "blueLevel": 0}),
    (3, {"Color": "#7F4000"}, {"redLevel": 100, "greenLevel": 50, "blueLevel": 0}),
    (4, {"Color": "128,64,0,0", "White": 0}, {"whiteLevel": 0, "redLevel": 100, "greenLevel": 50, "blueLevel": 0}),
    (1, {"Dimmer": 40}, {}),
    (3, {"HSBColor": "junk"}, {}),
])
def test_colour_levels_from_a_report(plugin_mod, subtype, report, expected):
    assert plugin_mod.light_colour_levels(subtype, report) == expected


def test_the_picker_shows_the_colour_the_light_reports(make):
    light = Dev("tasmotaLight", lightSubtype="5", SupportsColor=True, SupportsRGB=True,
                SupportsWhite=True, SupportsWhiteTemperature=True)
    p = make([light])
    p._handle_stat("tasmota_000001", "RESULT",
                   json.dumps({"POWER": "ON", "Dimmer": 50, "Color": "FF80000000",
                               "HSBColor": "30,100,50", "White": 0, "CT": 300}))
    assert (light.states["redLevel"], light.states["greenLevel"], light.states["blueLevel"]) == (100, 50, 0)
    assert light.states["whiteLevel"] == 0
    assert light.states["whiteTemperature"] == 3333
    assert light.states["hsbColor"] == "30,100,50"


def test_hsbcolor_state_no_longer_gets_the_hex_colour(make):
    light = Dev("tasmotaLight", lightSubtype="3", SupportsColor=True, SupportsRGB=True)
    p = make([light])
    p._handle_stat("tasmota_000001", "RESULT", json.dumps({"Color": "FF8000"}))
    assert "hsbColor" not in light.written
    assert light.states["redLevel"] == 100


def test_a_light_without_colour_states_is_not_sent_any(make):
    """A light made before 0.9.0 has no native colour states until its props
    are refreshed; writing them would be refused, so they are skipped."""
    light = Dev("tasmotaLight", lightSubtype="5")
    p = make([light])
    p._handle_stat("tasmota_000001", "RESULT", json.dumps({"HSBColor": "0,100,100", "White": 0}))
    assert "redLevel" not in light.written


def test_setoption4_reply_on_the_command_topic_is_read(make):
    """With SetOption4 1 the reply to Color2 comes on stat/<topic>/COLOR2."""
    light = Dev("tasmotaLight", lightSubtype="3", SupportsColor=True, SupportsRGB=True)
    p = make([light])
    p._handle_stat("tasmota_000001", "COLOR2", json.dumps({"POWER": "ON", "HSBColor": "240,100,100"}))
    assert (light.states["redLevel"], light.states["greenLevel"], light.states["blueLevel"]) == (0, 0, 100)


def test_rediscovery_gives_an_old_light_its_colour_props(make):
    """A CT light made by 0.8.0 had SupportsWhite without SupportsColor, which
    Indigo's nesting does not allow, and no temperature range."""
    light = Dev("tasmotaLight", lightSubtype="2", SupportsColor=False, SupportsWhite=True,
                SupportsWhiteTemperature=True)
    p = make([light])
    p._refresh_device_props(light, {"lt_st": 2, "so": {"82": 1}, "t": "tasmota_000001"}, {})
    assert light.pluginProps["SupportsColor"] is True
    assert light.pluginProps["WhiteTemperatureMin"] == 2632
    assert light.pluginProps["WhiteTemperatureMax"] == 5000
    assert light.pluginProps["lightLinked"] is True


# ═════════════════════════════════════════════════════════════════════════════
# 2. FullTopic and prefixes
# ═════════════════════════════════════════════════════════════════════════════

def _bases(plugin_mod, ft, tp=None, topic="tasmota_000001", hn="tasmota-000001-0001", mac="AABBCC000001"):
    prefixes = plugin_mod.topic_prefixes(tp)
    return [plugin_mod.build_topic_base(ft, i, prefixes, topic, hn, mac) for i in range(3)]


@pytest.mark.parametrize("ft, tp, expected", [
    ("%prefix%/%topic%/", None, ["cmnd/tasmota_000001/", "stat/tasmota_000001/", "tele/tasmota_000001/"]),
    # HA test_common.py DEFAULT_CONFIG layout
    ("%topic%/%prefix%/", ["cmnd", "stat", "tele"],
     ["tasmota_000001/cmnd/", "tasmota_000001/stat/", "tasmota_000001/tele/"]),
    # Tasmota MQTT document examples
    ("tasmota/bedroom/%topic%/%prefix%/", None,
     ["tasmota/bedroom/tasmota_000001/cmnd/", "tasmota/bedroom/tasmota_000001/stat/",
      "tasmota/bedroom/tasmota_000001/tele/"]),
    ("%prefix%/home/cellar/%topic%/", None,
     ["cmnd/home/cellar/tasmota_000001/", "stat/home/cellar/tasmota_000001/",
      "tele/home/cellar/tasmota_000001/"]),
    # Custom prefixes (Prefix1-3)
    ("%prefix%/%topic%/", ["c", "s", "t"], ["c/tasmota_000001/", "s/tasmota_000001/", "t/tasmota_000001/"]),
    # A blank prefix is Tasmota's default
    ("%prefix%/%topic%/", ["", "s", None], ["cmnd/tasmota_000001/", "s/tasmota_000001/", "tele/tasmota_000001/"]),
    # No %prefix%: commands get "/cmnd" added; status and telemetry share one base
    ("home/%topic%/", None, ["home/tasmota_000001/cmnd/", "home/tasmota_000001/", "home/tasmota_000001/"]),
    # %hostname% and %id% (the whole MAC, as current Tasmota and discovery's "mac" have it)
    ("%prefix%/%hostname%/", None,
     ["cmnd/tasmota-000001-0001/", "stat/tasmota-000001-0001/", "tele/tasmota-000001-0001/"]),
    ("%prefix%/dev_%id%/", None, ["cmnd/dev_AABBCC000001/", "stat/dev_AABBCC000001/", "tele/dev_AABBCC000001/"]),
    # No trailing "/", a "#" and a "//" are all mended as Tasmota mends them
    ("%prefix%/%topic%", None, ["cmnd/tasmota_000001/", "stat/tasmota_000001/", "tele/tasmota_000001/"]),
    ("%prefix%//#%topic%/", None, ["cmnd/tasmota_000001/", "stat/tasmota_000001/", "tele/tasmota_000001/"]),
    # Missing FullTopic: the default
    (None, None, ["cmnd/tasmota_000001/", "stat/tasmota_000001/", "tele/tasmota_000001/"]),
])
def test_topic_bases(plugin_mod, ft, tp, expected):
    assert _bases(plugin_mod, ft, tp) == expected


def test_old_devices_keep_the_default_layout(plugin_mod):
    """A device made before 0.9.0 has no fullTopic or topicPrefixes prop."""
    bases = plugin_mod.device_topic_bases({"topic": "tasmota_000001", "address": "AABBCC000001-2"})
    assert bases == {"cmnd": "cmnd/tasmota_000001/", "stat": "stat/tasmota_000001/",
                     "tele": "tele/tasmota_000001/"}
    assert plugin_mod.is_default_layout({"topic": "x"})


def _custom(type_id="tasmotaRelay", address="AABBCC000001", topic="tasmota_49A3BC",
            ft="%topic%/%prefix%/", channel="1", **props):
    return Dev(type_id, address=address, channel=channel, topic=topic, fullTopic=ft,
               topicPrefixes=json.dumps(["cmnd", "stat", "tele"]), hostname="tasmota-49A3BC", **props)


def test_commands_go_to_the_devices_own_command_topic(plugin_mod, make):
    """Before 0.9.0 every command went to cmnd/<topic>/, so this device
    could never be switched."""
    relay = _custom()
    p = make([relay])
    action = MagicMock()
    action.deviceAction = plugin_mod.indigo.kDeviceAction.TurnOn
    p.actionControlDevice(action, relay)
    assert p.mqtt_client.published == [("tasmota_49A3BC/cmnd/POWER", "ON")]


def test_reports_on_the_devices_own_topics_are_read(make):
    """Before 0.9.0 only tele/... and stat/... were read, so this device
    never updated in Indigo."""
    relay = _custom()
    p = make([relay])
    p._rebuild_topic_routes()
    p._process_message("tasmota_49A3BC/tele/STATE", json.dumps({"POWER": "ON", "Wifi": {"RSSI": 70}}).encode())
    assert relay.states["onOffState"] is True
    assert relay.states["rssi"] == 70
    p._process_message("tasmota_49A3BC/stat/POWER", b"OFF")
    assert relay.states["onOffState"] is False
    p._process_message("tasmota_49A3BC/tele/LWT", b"Online")
    assert relay.states["availability"] == "Online"


def test_shared_status_and_telemetry_base_is_told_apart(make):
    """A FullTopic without %prefix% gives status and telemetry one base."""
    relay = _custom(ft="home/%topic%/")
    p = make([relay])
    p._rebuild_topic_routes()
    p._process_message("home/tasmota_49A3BC/STATE", json.dumps({"POWER": "ON"}).encode())
    assert relay.states["onOffState"] is True
    p._process_message("home/tasmota_49A3BC/POWER", b"OFF")
    assert relay.states["onOffState"] is False


def test_same_topic_different_devices_by_id(make):
    """FullTopic with %id% lets two devices keep Tasmota's default Topic; the
    plugin must route by MAC, not by the shared topic name."""
    a = _custom(address="AABBCC000001", topic="tasmota", ft="%prefix%/%id%/")
    b = _custom(address="AABBCC000002", topic="tasmota", ft="%prefix%/%id%/")
    p = make([a, b])
    p._rebuild_topic_routes()
    p._process_message("stat/AABBCC000002/POWER", b"ON")
    assert b.states["onOffState"] is True
    assert a.states["onOffState"] == 0          # untouched
    p._process_message("stat/AABBCC000001/POWER", b"ON")
    assert a.states["onOffState"] is True


def test_own_topics_are_subscribed_once_and_defaults_are_not_doubled(make):
    custom   = _custom()
    shared   = _custom(address="AABBCC000003", topic="lamp", ft="home/%topic%/")
    default  = Dev("tasmotaRelay", address="AABBCC000004", topic="plug")
    under    = _custom(address="AABBCC000005", topic="cellar", ft="%prefix%/home/%topic%/")
    p = make([custom, shared, default, under])
    p._rebuild_topic_routes()
    p._sync_subscriptions()
    assert sorted(p.mqtt_client.subscribed) == [
        "home/lamp/+",
        "tasmota_49A3BC/stat/+",
        "tasmota_49A3BC/tele/+",
    ]
    # Already under tele/# and stat/#: a second subscription could make the
    # broker deliver twice and fire a button trigger twice.
    assert not any(t.startswith(("tele/", "stat/")) for t in p.mqtt_client.subscribed)


def test_a_reconnect_subscribes_again(make):
    custom = _custom()
    p = make([custom])
    client = FakeClient()
    p._on_connect(client, None, None, 0)
    assert "tasmota_49A3BC/tele/+" in client.subscribed
    assert "tele/#" in client.subscribed


def test_a_device_gone_drops_its_subscription(make, plugin_mod, monkeypatch):
    custom = _custom()
    p = make([custom])
    p._rebuild_topic_routes()
    p._sync_subscriptions()
    monkeypatch.setattr(plugin_mod.indigo, "devices", Devices([]))
    p._rebuild_topic_routes()
    p._sync_subscriptions()
    assert sorted(p.mqtt_client.unsubscribed) == ["tasmota_49A3BC/stat/+", "tasmota_49A3BC/tele/+"]


def test_rediscovery_with_a_new_fulltopic_moves_every_channel(plugin_mod, make):
    """Both channels of a two-relay board take the new layout, not only the
    first, and commands follow it."""
    ch1 = Dev("tasmotaRelay", address="AABBCC000001", channel="1", topic="board")
    ch2 = Dev("tasmotaRelay", address="AABBCC000001-2", channel="2", topic="board")
    p = make([ch1, ch2])
    config = {"mac": "AABBCC000001", "t": "board", "ft": "%topic%/%prefix%/", "tp": ["cmnd", "stat", "tele"],
              "hn": "board-host", "rl": [1, 1] + [0] * 30, "md": "Sonoff Dual R3", "sw": "15.4.0", "ip": "192.0.2.5"}
    p.discovery_cache["AABBCC000001"] = {"config": config, "sensors": {"sn": {}}}
    p._auto_create_or_update_device("AABBCC000001")
    for dev in (ch1, ch2):
        assert dev.pluginProps["fullTopic"] == "%topic%/%prefix%/"
        assert dev.pluginProps["hostname"] == "board-host"
    action = MagicMock()
    action.deviceAction = plugin_mod.indigo.kDeviceAction.TurnOff
    p.actionControlDevice(action, ch2)
    assert p.mqtt_client.published == [("board/cmnd/POWER2", "OFF")]
    p._process_message("board/stat/POWER2", b"ON")
    assert ch2.states["onOffState"] is True
    assert ch1.states["onOffState"] == 0


def test_a_topic_changed_on_the_device_is_followed(make):
    relay = Dev("tasmotaRelay", topic="old_topic")
    p = make([relay])
    p._refresh_device_props(relay, {"t": "new_topic"}, {})
    assert relay.pluginProps["topic"] == "new_topic"


def test_energy_readings_reach_channel_one_whatever_the_order(make):
    """Adjacent fault: a topic lookup used to return whichever sibling it met
    first, so a two-relay board's energy could land on channel 2 (a plain
    relay, which has no energy states) and be dropped."""
    ch2 = Dev("tasmotaRelay", address="AABBCC000001-2", channel="2", topic="board")
    ch1 = Dev("tasmotaEnergyPlug", address="AABBCC000001", channel="1", topic="board")
    p = make([ch2, ch1])
    p.devices_by_mac = {"AABBCC000001-2": ch2, "AABBCC000001": ch1}
    p._process_message("tele/board/SENSOR", json.dumps({"ENERGY": {"Power": 42.0, "Total": 1.5}}).encode())
    assert ch1.states["curEnergyLevel"] == 42.0


def test_unproven_notes(plugin_mod):
    assert plugin_mod.unproven_notes("Plug", "tasmotaEnergyPlug", {}) == []
    light = plugin_mod.unproven_notes("Lamp", "tasmotaLight", {})
    assert len(light) == 1 and "Lamp is a Tasmota light" in light[0] and plugin_mod.ISSUES_URL in light[0]
    custom = plugin_mod.unproven_notes("Plug", "tasmotaEnergyPlug",
                                       {"fullTopic": "%topic%/%prefix%/", "topicPrefixes": "[]"})
    assert len(custom) == 1 and "'%topic%/%prefix%/'" in custom[0]
    for note in light + custom:
        assert note.isascii()


def test_creation_stores_the_layout_and_says_what_is_unproven(plugin_mod, make, monkeypatch):
    made = []
    p = make([])
    registry = plugin_mod.indigo.devices

    def _create(**kw):
        dev = Dev(kw["deviceTypeId"], address=kw["address"])
        dev.pluginProps.update(kw["props"])
        dev.name = kw["name"]
        registry._devs[dev.id] = dev
        made.append(dev)
        return dev

    monkeypatch.setattr(plugin_mod.indigo, "device", MagicMock(create=_create), raising=False)
    monkeypatch.setattr(p, "_ensure_device_folder", lambda name: 1)
    config = {"mac": "AABBCC000009", "t": "tasmota_49A3BC", "ft": "%topic%/%prefix%/",
              "tp": ["cmnd", "stat", "tele"], "hn": "tasmota-49A3BC", "dn": "Hall Bulb",
              "lt_st": 5, "lk": 1, "so": {"82": 0}, "md": "Generic", "sw": "15.4.0", "ip": "192.0.2.9"}
    p._create_one_device(mac="AABBCC000009", address="AABBCC000009", name="Hall Bulb", channel=1,
                         type_id="tasmotaLight", config=config, sensors={})
    dev = made[0]
    assert dev.pluginProps["fullTopic"] == "%topic%/%prefix%/"
    assert dev.pluginProps["SupportsWhiteTemperature"] is True
    logged = " ".join(str(c.args[0]) for c in p.logger.info.call_args_list)
    assert "Hall Bulb is a Tasmota light" in logged
    assert "uses its own MQTT topic layout" in logged
    assert "tasmota_49A3BC/tele/+" in p.mqtt_client.subscribed


def test_devices_xml_carries_the_new_props(plugin_mod):
    root = ET.parse(SERVER / "Devices.xml").getroot()
    for d in root.iter("Device"):
        fields = {f.get("id") for f in d.iter("Field")}
        assert {"fullTopic", "topicPrefixes", "hostname"} <= fields, d.get("id")
        if d.get("id") == "tasmotaLight":
            assert {"lightLinked", "WhiteTemperatureMin", "WhiteTemperatureMax",
                    "SupportsRGBandWhiteSimultaneously"} <= fields
