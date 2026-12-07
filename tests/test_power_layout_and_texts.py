#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_power_layout_and_texts.py
# Description: 0.8.1, second change - four faults left after the first:
#              a device's own words for on and off (StateText) and for online
#              and offline (its LWT) were not read; a light sharing a board
#              with a relay sent plain POWER (the relay's) and a split light's
#              white half had no device, so its POWER2 set the light's own
#              on/off; and a report on the default layout was read from fixed
#              levels, so a Topic holding "/" was never heard.
#              No broker, no hardware: the plugin's code is driven against
#              the fake devices and client of test_colour_and_fulltopic.py.
#
#              Where the fixtures come from (none is a capture from a real
#              device; there is no such hardware here):
#              - Discovery keys: Tasmota's xdrv_12_discovery.ino ("state" is
#                StateText1-4, "ofln"/"onln" the LWT payloads, "rl" 1 relay,
#                2 light, 3 shutter, the light on the last channel or the last
#                two when SetOption37 128 splits it, lk 0) and Home Assistant's
#                tests/components/tasmota/test_common.py DEFAULT_CONFIG
#                (Apache-2.0): "ofln": "Offline", "onln": "Online", "state":
#                ["OFF", "ON", "TOGGLE", "HOLD"].
#              - StateText: Tasmota's Commands document (StateText1 the OFF
#                text, StateText2 the ON text). "AUS" and "AN" are made-up
#                values of the kind a user sets; the LWT words "Up" and "Down"
#                likewise stand for a firmware built with other
#                MQTT_LWT_ONLINE / MQTT_LWT_OFFLINE values.
#              - Split light reports: xdrv_04_light.ino ResponseLightState,
#                which sends "POWERn", "Dimmer1", "POWERn+1", "Dimmer2" when
#                colour and white are unlinked.
#              - Commands: Tasmota's Commands document (Dimmer1 and Dimmer2
#                for the halves of a split light; Color2 "=" leaves the other
#                channels alone) and hatasmota (MIT) light.py, which does the
#                same.
#              - Topics: mqtt.ino MakeValidMqtt replaces only "+", "#" and
#                spaces in a Topic, so "kitchen/plug" is a legal Topic.
# Author:      CliveS & Claude Opus 5.5
# Date:        07-12-2026
# Version:     1.0

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

import test_colour_and_fulltopic as shared
from test_colour_and_fulltopic import SERVER, Dev, _colour_action

make = shared.make   # the shared fixture, found by pytest under this name

MAC = "AABBCC000001"


def _relay(**props):
    return Dev("tasmotaRelay", address=MAC, channel="1", **props)


@pytest.fixture
def creator(plugin_mod, make, monkeypatch):
    """A plugin whose indigo.device.create adds a fake device to the registry."""
    def _creator(devs=()):
        made = []
        p = make(list(devs))
        registry = plugin_mod.indigo.devices

        def _create(**kw):
            props = {k: v for k, v in kw["props"].items() if k not in ("address", "channel")}
            dev = Dev(kw["deviceTypeId"], address=kw["address"],
                      channel=kw["props"].get("channel", "1"), **props)
            dev.name = kw["name"]
            registry._devs[dev.id] = dev
            made.append(dev)
            return dev

        monkeypatch.setattr(plugin_mod.indigo, "device", MagicMock(create=_create), raising=False)
        monkeypatch.setattr(p, "_ensure_device_folder", lambda name: 1)
        return p, made
    return _creator


def _discover(p, config):
    p.discovery_cache[config["mac"]] = {"config": config, "sensors": {}}
    p._auto_create_or_update_device(config["mac"])


def _light_config(**extra):
    config = {"mac": MAC, "t": "board", "dn": "Desk", "hn": "desk", "md": "Generic",
              "sw": "15.4.0", "ip": "192.0.2.1", "so": {}, "lk": 1,
              "rl": [0, 0, 0, 0, 0, 0, 0, 0]}
    config.update(extra)
    return config


# ═════════════════════════════════════════════════════════════════════════════
# 1. The device's own words for on and off (StateText)
# ═════════════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("value, props, expected", [
    ("ON",     {}, True),
    ("OFF",    {}, False),
    ("on",     {}, True),
    ("AN",     {"stateOn": "AN", "stateOff": "AUS"}, True),
    ("AUS",    {"stateOn": "AN", "stateOff": "AUS"}, False),
    ("ON",     {"stateOn": "AN", "stateOff": "AUS"}, True),    # plain words still understood
    ("HALTEN", {"stateOn": "AN", "stateOff": "AUS"}, None),
    ("",       {}, None),
    (None,     {}, None),
])
def test_power_state(plugin_mod, value, props, expected):
    assert plugin_mod.power_state(value, props) is expected


def test_text_props_from_discovery(plugin_mod):
    config = {"state": ["AUS", "AN", "UMSCHALTEN", "HALTEN"], "ofln": "Down", "onln": "Up"}
    assert plugin_mod.text_props(config) == {
        "stateOff": "AUS", "stateOn": "AN", "lwtOffline": "Down", "lwtOnline": "Up"}
    # Home Assistant's DEFAULT_CONFIG, and nothing at all, give Tasmota's defaults
    ha = {"ofln": "Offline", "onln": "Online", "state": ["OFF", "ON", "TOGGLE", "HOLD"]}
    assert plugin_mod.text_props(ha) == plugin_mod.text_props({}) == plugin_mod.DEFAULT_TEXTS


def test_stat_power_in_the_devices_own_words(make):
    relay = _relay(stateOn="AN", stateOff="AUS")
    relay.states["onOffState"] = False
    p = make([relay])
    p._process_message("stat/tasmota_000001/POWER", b"AN")
    assert relay.states["onOffState"] is True
    p._process_message("stat/tasmota_000001/POWER", b"AUS")
    assert relay.states["onOffState"] is False


def test_state_report_in_the_devices_own_words(make):
    relay = _relay(stateOn="AN", stateOff="AUS")
    relay.states["onOffState"] = False
    p = make([relay])
    p._process_message("tele/tasmota_000001/STATE", json.dumps({"POWER": "AN"}).encode())
    assert relay.states["onOffState"] is True


def test_a_word_that_is_neither_leaves_the_state_alone(make):
    relay = _relay(stateOn="AN", stateOff="AUS")
    relay.states["onOffState"] = True
    p = make([relay])
    p._process_message("stat/tasmota_000001/POWER", b"HALTEN")
    p._process_message("tele/tasmota_000001/STATE", json.dumps({"POWER": "HALTEN"}).encode())
    assert relay.states["onOffState"] is True


def test_discovery_stores_the_words_and_rediscovery_follows_them(creator):
    p, made = creator()
    _discover(p, {"mac": MAC, "t": "plug", "dn": "Plug", "rl": [1, 0, 0, 0, 0, 0, 0, 0],
                  "state": ["AUS", "AN", "UMSCHALTEN", "HALTEN"], "ofln": "Down", "onln": "Up"})
    (dev,) = made
    assert (dev.pluginProps["stateOn"], dev.pluginProps["stateOff"]) == ("AN", "AUS")
    assert (dev.pluginProps["lwtOnline"], dev.pluginProps["lwtOffline"]) == ("Up", "Down")
    _discover(p, {"mac": MAC, "t": "plug", "dn": "Plug", "rl": [1, 0, 0, 0, 0, 0, 0, 0],
                  "state": ["OFF", "ON", "TOGGLE", "HOLD"], "ofln": "Offline", "onln": "Online"})
    assert (dev.pluginProps["stateOn"], dev.pluginProps["stateOff"]) == ("ON", "OFF")


# ═════════════════════════════════════════════════════════════════════════════
# 2. The device's own words for online and offline (its LWT)
# ═════════════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("payload, props, expected", [
    ("Online",  {}, "Online"),
    ("Offline", {}, "Offline"),
    ("Up",      {"lwtOnline": "Up", "lwtOffline": "Down"}, "Online"),
    ("Down",    {"lwtOnline": "Up", "lwtOffline": "Down"}, "Offline"),
    ("",        {}, None),          # the empty payload that clears a retained LWT
    ("Sleep",   {}, None),
])
def test_lwt_state(plugin_mod, payload, props, expected):
    assert plugin_mod.lwt_state(payload, props) == expected


def test_custom_lwt_words_are_read(make):
    relay = _relay(lwtOnline="Up", lwtOffline="Down")
    p = make([relay])
    p._fire_event = MagicMock()
    p._process_message("tele/tasmota_000001/LWT", b"Up")
    assert relay.states["availability"] == "Online"
    p._fire_event.assert_called_once_with("deviceOnline", MAC)
    p._fire_event.reset_mock()
    p._process_message("tele/tasmota_000001/LWT", b"Down")
    assert relay.states["availability"] == "Offline"
    p._fire_event.assert_called_once_with("deviceOffline", MAC)


def test_an_lwt_that_is_neither_changes_nothing(make):
    relay = _relay()
    relay.states["availability"] = "Online"
    p = make([relay])
    p._fire_event = MagicMock()
    p._process_message("tele/tasmota_000001/LWT", b"")
    assert relay.states["availability"] == "Online"
    p._fire_event.assert_not_called()


# ═════════════════════════════════════════════════════════════════════════════
# 3. A light's own POWER channel, and the two halves of a split light
# ═════════════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("extra, expected", [
    ({"lt_st": 3, "rl": [2, 0, 0, 0]},                [(1, "whole", 3)]),
    ({"lt_st": 3, "rl": [1, 2, 0, 0]},                [(2, "whole", 3)]),      # relay, then light
    ({"lt_st": 5, "lk": 1, "rl": [1, 1, 2, 0]},       [(3, "whole", 5)]),
    ({"lt_st": 5, "lk": 0, "rl": [2, 2, 0, 0]},       [(1, "rgb", 3), (2, "white", 2)]),
    ({"lt_st": 4, "lk": 0, "rl": [1, 2, 2, 0]},       [(2, "rgb", 3), (3, "white", 1)]),
    ({"lt_st": 5, "lk": 0, "rl": [2, 2, 2, 2, 2], "so": {"68": 1}},
     [(1, "channel", 1), (2, "channel", 1), (3, "channel", 1), (4, "channel", 1), (5, "channel", 1)]),
    ({"lt_st": 2},                                    [(1, "whole", 2)]),      # no "rl" light: as before
    ({"lt_st": 0, "rl": [1, 0]},                      []),
])
def test_light_layout(plugin_mod, extra, expected):
    assert plugin_mod.light_layout(_light_config(**extra)) == expected


def test_a_light_after_a_relay_is_made_on_its_own_channel(plugin_mod, creator):
    p, made = creator()
    _discover(p, _light_config(lt_st=3, rl=[1, 2, 0, 0, 0, 0, 0, 0]))
    by_type = {d.deviceTypeId: d for d in made}
    assert set(by_type) == {"tasmotaLight", "tasmotaRelay"}
    light, relay = by_type["tasmotaLight"], by_type["tasmotaRelay"]
    assert (light.address, light.pluginProps["channel"]) == (MAC, "2")
    assert (relay.address, relay.pluginProps["channel"]) == (f"{MAC}-1", "1")

    action = MagicMock()
    action.deviceAction = plugin_mod.indigo.kDeviceAction.TurnOn
    p.actionControlDevice(action, light)
    p.actionControlDevice(action, relay)
    assert p.mqtt_client.published[-2:] == [("cmnd/board/POWER2", "ON"), ("cmnd/board/POWER", "ON")]


def test_a_board_report_reaches_the_relay_and_the_light(creator):
    p, made = creator()
    _discover(p, _light_config(lt_st=3, rl=[1, 2, 0, 0, 0, 0, 0, 0]))
    by_type = {d.deviceTypeId: d for d in made}
    p._process_message("tele/board/STATE",
                       json.dumps({"POWER1": "ON", "POWER2": "OFF", "Dimmer": 40}).encode())
    assert by_type["tasmotaRelay"].states["onOffState"] is True
    assert by_type["tasmotaLight"].states["onOffState"] is False
    assert by_type["tasmotaLight"].states["brightnessLevel"] == 40


def test_a_split_light_is_made_as_two_halves(plugin_mod, creator):
    p, made = creator()
    _discover(p, _light_config(lt_st=5, lk=0, rl=[2, 2, 0, 0, 0, 0, 0, 0]))
    assert [d.deviceTypeId for d in made] == ["tasmotaLight", "tasmotaLight"]
    rgb, white = made
    assert (rgb.address, rgb.pluginProps["channel"], rgb.pluginProps["lightPart"]) == (MAC, "1", "rgb")
    assert (white.address, white.pluginProps["channel"], white.pluginProps["lightPart"]) == (f"{MAC}-2", "2", "white")
    assert rgb.pluginProps["SupportsRGB"] is True and rgb.pluginProps["SupportsWhite"] is False
    assert white.pluginProps["SupportsRGB"] is False and white.pluginProps["SupportsWhiteTemperature"] is True
    assert white.name == "Desk - White"


def test_split_light_white_power_never_sets_the_colour_lights_on_off(make):
    # A split light whose white half has no Indigo device (made by 0.8.0).
    light = Dev("tasmotaLight", address=MAC, channel="1", lightSubtype="5", lightLinked=False)
    light.states["onOffState"] = False
    p = make([light])
    p._process_message("tele/tasmota_000001/STATE",
                       json.dumps({"POWER1": "ON", "Dimmer1": 30, "POWER2": "OFF", "Dimmer2": 80}).encode())
    assert light.states["onOffState"] is True


def test_split_light_halves_read_their_own_report(creator):
    p, made = creator()
    _discover(p, _light_config(lt_st=5, lk=0, rl=[2, 2, 0, 0, 0, 0, 0, 0]))
    rgb, white = made
    report = {"POWER1": "ON", "Dimmer1": 30, "POWER2": "OFF", "Dimmer2": 80,
              "Color": "FF0000CCCC", "HSBColor": "0,100,30", "White": 80, "CT": 300}
    p._process_message("tele/board/STATE", json.dumps(report).encode())
    assert (rgb.states["onOffState"], rgb.states["brightnessLevel"]) == (True, 30)
    assert (white.states["onOffState"], white.states["brightnessLevel"]) == (False, 80)
    assert (rgb.states["redLevel"], rgb.states["greenLevel"], rgb.states["blueLevel"]) == (100, 0, 0)
    assert white.states["whiteTemperature"] == 3333
    assert white.states["whiteLevel"] == 80
    assert "colorTemp" not in rgb.written
    assert "hsbColor" not in white.written


def test_split_light_halves_take_their_own_commands(plugin_mod, creator):
    p, made = creator()
    _discover(p, _light_config(lt_st=5, lk=0, rl=[2, 2, 0, 0, 0, 0, 0, 0]))
    rgb, white = made
    bright = MagicMock()
    bright.deviceAction = plugin_mod.indigo.kDeviceAction.SetBrightness
    bright.actionValue  = 55
    p.actionControlDevice(bright, white)
    p.actionControlDevice(bright, rgb)
    assert p.mqtt_client.published[-2:] == [("cmnd/board/Dimmer2", "55"), ("cmnd/board/Dimmer1", "55")]

    p.actionControlDevice(_colour_action(plugin_mod, {"redLevel": 100, "greenLevel": 0, "blueLevel": 0}), rgb)
    assert p.mqtt_client.published[-1] == ("cmnd/board/Color2", "255,0,0=")

    on = MagicMock()
    on.deviceAction = plugin_mod.indigo.kDeviceAction.TurnOn
    p.actionControlDevice(on, white)
    assert p.mqtt_client.published[-1] == ("cmnd/board/POWER2", "ON")


def test_rediscovery_moves_an_old_light_to_its_channel(plugin_mod, make):
    # Made by 0.8.0 on channel 1 (and so sending plain POWER, the relay's).
    light = Dev("tasmotaLight", address=MAC, channel="1", topic="board", lightSubtype="3")
    p = make([light])
    p._refresh_device_props(light, _light_config(lt_st=3, rl=[1, 2, 0, 0, 0, 0, 0, 0]), {})
    assert (light.pluginProps["channel"], light.pluginProps["lightPart"]) == ("2", "whole")


def test_rediscovery_keeps_each_half_of_a_split_light(creator):
    p, made = creator()
    config = _light_config(lt_st=5, lk=0, rl=[2, 2, 0, 0, 0, 0, 0, 0])
    _discover(p, config)
    _discover(p, config)
    rgb, white = made
    assert (rgb.pluginProps["lightPart"], rgb.pluginProps["channel"]) == ("rgb", "1")
    assert (white.pluginProps["lightPart"], white.pluginProps["channel"]) == ("white", "2")


def test_devices_xml_carries_the_second_change_props(plugin_mod):
    import xml.etree.ElementTree as ET
    root = ET.parse(SERVER / "Devices.xml").getroot()
    for d in root.iter("Device"):
        fields = {f.get("id") for f in d.iter("Field")}
        assert {"stateOn", "stateOff", "lwtOnline", "lwtOffline"} <= fields, d.get("id")
        if d.get("id") == "tasmotaLight":
            assert {"channel", "lightPart"} <= fields


# ═════════════════════════════════════════════════════════════════════════════
# 4. Reports on the default layout, and devices with no MAC
# ═════════════════════════════════════════════════════════════════════════════

def test_a_topic_holding_a_slash_is_heard_on_the_default_layout(make):
    relay = _relay(topic="kitchen/plug")
    relay.states["onOffState"] = False
    p = make([relay])                       # no routes built: the fallback reads it
    p._process_message("tele/kitchen/plug/STATE", json.dumps({"POWER": "ON"}).encode())
    assert relay.states["onOffState"] is True
    p._process_message("stat/kitchen/plug/POWER", b"OFF")
    assert relay.states["onOffState"] is False


def test_the_plain_three_level_layout_still_works(make):
    relay = _relay()
    relay.states["onOffState"] = False
    p = make([relay])
    p._process_message("stat/tasmota_000001/POWER", b"ON")
    assert relay.states["onOffState"] is True


def test_a_device_with_no_mac_on_its_own_layout_is_heard_and_switched(plugin_mod, make):
    relay = Dev("tasmotaRelay", address="", channel="1", topic="lamp",
                fullTopic="%topic%/%prefix%/", topicPrefixes='["cmnd","stat","tele"]')
    relay.states["onOffState"] = False
    p = make([relay])
    p._rebuild_topic_routes()
    p._sync_subscriptions()
    assert "lamp/tele/+" in p.mqtt_client.subscribed
    p._process_message("lamp/tele/STATE", json.dumps({"POWER": "ON"}).encode())
    assert relay.states["onOffState"] is True
    p._process_message("lamp/stat/POWER", b"OFF")
    assert relay.states["onOffState"] is False

    action = MagicMock()
    action.deviceAction = plugin_mod.indigo.kDeviceAction.TurnOn
    p.actionControlDevice(action, relay)
    assert p.mqtt_client.published[-1] == ("lamp/cmnd/POWER", "ON")
