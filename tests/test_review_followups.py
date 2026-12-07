#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_review_followups.py
# Description: 0.9.0 - what the independent review of the first 0.9.0 commit
#              (364bac0) found: an unlinked colour-and-white light read as
#              white whenever its white was up; a SetOption4 1 POWER reply
#              (JSON) read as off; a new topic was not followed with
#              auto-create off; a stopped or disabled device kept its
#              subscriptions; a SetOption68 light advertised a colour picker
#              its reports never fill; every rediscovery rewrote props a
#              dialog save had stored as text; and hatasmota's licence was
#              not acknowledged.
#
#              Where the fixtures come from (no capture from real hardware;
#              there is none here):
#              - Unlinked light reports: Tasmota's xdrv_04_light.ino
#                ResponseLightState lines 1472-1477 (POWERn, Dimmer1,
#                POWERn+1, Dimmer2 when SetOption37 128 unlinks them).
#              - SetOption4: Tasmota's mqtt.ino MqttPublishPowerState lines
#                1322-1330 (the JSON {"POWER":"ON"} on stat/<topic>/POWER,
#                then the plain word unless SetOption90 1).
#              - SetOption68: ResponseLightState's pwm_multi_channels branch
#                ("POWERn", "Channeln" per channel, then "Color", no HSBColor)
#                and the Commands document (Channel<x> 0..100).
#              - Discovery: xdrv_12_discovery.ino and Home Assistant's
#                tests/components/tasmota/test_common.py DEFAULT_CONFIG
#                (Apache-2.0), FullTopic "%topic%/%prefix%/".
#              - Dialog-saved props: the estate's measured rule that a saved
#                textfield comes back as text and a checkbox as a bool.
# Author:      CliveS & Claude Opus 5.5
# Date:        07-12-2026
# Version:     1.0

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import test_colour_and_fulltopic as shared
import test_power_layout_and_texts as layout
from test_colour_and_fulltopic import Dev

make    = shared.make      # the shared fixtures, found by pytest under these names
creator = layout.creator

MAC  = "AABBCC000001"
REPO = Path(__file__).resolve().parents[1]


def _light_config(**extra):
    return layout._light_config(**extra)


# ═════════════════════════════════════════════════════════════════════════════
# 1. An unlinked (SetOption37 128) colour-and-white light
# ═════════════════════════════════════════════════════════════════════════════

def test_unlinked_colour_stands_when_white_is_up(plugin_mod):
    report = {"HSBColor": "0,100,100", "White": 50, "CT": 300}
    levels = plugin_mod.light_colour_levels(5, report, linked=False)
    assert (levels["redLevel"], levels["greenLevel"], levels["blueLevel"]) == (100, 0, 0)
    assert levels["whiteLevel"] == 50
    # linked, the same report means white is showing and the colour is off
    assert plugin_mod.light_colour_levels(5, report)["redLevel"] == 0


def test_unlinked_light_has_no_single_mode(plugin_mod):
    assert plugin_mod.light_colour_mode(5, {"White": 50}, linked=False) is None
    assert plugin_mod.light_colour_mode(4, {"White": 50}) == "white"


def test_unlinked_single_light_red_on_white_off(make):
    # The review's probe, on a light made before the halves existed: one
    # device for both, its props saying colour and white run together.
    light = Dev("tasmotaLight", address=MAC, channel="1", lightSubtype="5", lightLinked=False,
                SupportsColor=True, SupportsRGB=True, SupportsWhite=True,
                SupportsWhiteTemperature=True, SupportsRGBandWhiteSimultaneously=True)
    light.states["onOffState"] = False
    p = make([light])
    report = {"POWER1": "ON", "Dimmer1": 100, "POWER2": "OFF", "Dimmer2": 50,
              "Color": "FF0000807F", "HSBColor": "0,100,100", "White": 50, "CT": 300}
    p._process_message("tele/tasmota_000001/STATE", json.dumps(report).encode())
    assert light.states["onOffState"] is True
    assert light.states["redLevel"] == 100
    assert light.states["brightnessLevel"] == 100
    assert light.written.get("colorMode") != "white"


def test_split_halves_red_on_white_off(creator):
    p, made = creator()
    layout._discover(p, _light_config(lt_st=5, lk=0, rl=[2, 2, 0, 0, 0, 0, 0, 0]))
    rgb, white = made
    report = {"POWER1": "ON", "Dimmer1": 100, "POWER2": "OFF", "Dimmer2": 50,
              "Color": "FF0000807F", "HSBColor": "0,100,100", "White": 50, "CT": 300}
    p._process_message("tele/board/STATE", json.dumps(report).encode())
    assert (rgb.states["onOffState"], rgb.states["redLevel"]) == (True, 100)
    assert white.states["onOffState"] is False
    assert rgb.pluginProps["SupportsRGBandWhiteSimultaneously"] is False


# ═════════════════════════════════════════════════════════════════════════════
# 2. SetOption4 1 and SetOption90 1: the POWER reply as JSON
# ═════════════════════════════════════════════════════════════════════════════

def test_setoption4_json_power_reply_is_read(make):
    relay = Dev("tasmotaRelay", address=MAC, channel="1")
    relay.states["onOffState"] = False
    p = make([relay])
    p._process_message("stat/tasmota_000001/POWER", json.dumps({"POWER": "ON"}).encode())
    assert relay.states["onOffState"] is True     # and with SetOption90 1 nothing follows


def test_setoption4_json_reply_in_the_devices_words(make):
    relay = Dev("tasmotaRelay", address=MAC, channel="1", stateOn="AN", stateOff="AUS")
    relay.states["onOffState"] = False
    p = make([relay])
    p._process_message("stat/tasmota_000001/POWER", json.dumps({"POWER": "AN"}).encode())
    assert relay.states["onOffState"] is True
    p._process_message("stat/tasmota_000001/POWER", json.dumps({"POWER": "AUS"}).encode())
    assert relay.states["onOffState"] is False


def test_setoption4_json_reaches_the_right_channel(make):
    ch1 = Dev("tasmotaRelay", address=MAC, channel="1")
    ch2 = Dev("tasmotaRelay", address=f"{MAC}-2", channel="2")
    ch1.states["onOffState"] = ch2.states["onOffState"] = False
    p = make([ch1, ch2])
    p._process_message("stat/tasmota_000001/POWER2", json.dumps({"POWER2": "ON"}).encode())
    assert (ch1.states["onOffState"], ch2.states["onOffState"]) == (False, True)


def test_setoption90_result_carries_the_power(make):
    relay = Dev("tasmotaRelay", address=MAC, channel="1")
    relay.states["onOffState"] = False
    p = make([relay])
    p._process_message("stat/tasmota_000001/RESULT", json.dumps({"POWER": "ON"}).encode())
    assert relay.states["onOffState"] is True


# ═════════════════════════════════════════════════════════════════════════════
# 3. A new topic is followed with auto-create off
# ═════════════════════════════════════════════════════════════════════════════

def test_rediscovery_refreshes_with_auto_create_off(make):
    relay = Dev("tasmotaRelay", address=MAC, channel="1", topic="tasmota_49A3BC")
    p = make([relay])
    p.auto_create = False
    config = {"mac": MAC, "t": "tasmota_49A3BC", "ft": "%topic%/%prefix%/",
              "tp": ["cmnd", "stat", "tele"], "hn": "tasmota-49A3BC", "rl": [1, 0, 0, 0]}
    p._handle_discovery(MAC, "config", json.dumps(config))     # no sensors message yet
    assert relay.pluginProps["fullTopic"] == "%topic%/%prefix%/"
    assert "tasmota_49A3BC/tele/+" in p.mqtt_client.subscribed


def test_auto_create_off_still_makes_nothing_new(plugin_mod, make, monkeypatch):
    p = make([])
    p.auto_create = False
    create = MagicMock()
    monkeypatch.setattr(plugin_mod.indigo, "device", MagicMock(create=create), raising=False)
    monkeypatch.setattr(p, "_ensure_device_folder", lambda name: 1)
    p._handle_discovery(MAC, "config", json.dumps({"mac": MAC, "t": "x", "rl": [1]}))
    p._handle_discovery(MAC, "sensors", json.dumps({"sn": {"Time": "x"}}))
    create.assert_not_called()
    p.auto_create = True             # the same messages do make one when it is on
    p._handle_discovery(MAC, "sensors", json.dumps({"sn": {"Time": "x"}}))
    create.assert_called_once()


# ═════════════════════════════════════════════════════════════════════════════
# 4. A stopped, deleted or disabled device is not listened for
# ═════════════════════════════════════════════════════════════════════════════

def _custom(**props):
    return Dev("tasmotaRelay", address=MAC, channel="1", topic="lamp",
               fullTopic="%topic%/%prefix%/", topicPrefixes='["cmnd","stat","tele"]', **props)


def test_stopping_a_device_drops_its_subscription(make):
    dev = _custom()
    p = make([dev])
    p._rebuild_topic_routes()
    p._sync_subscriptions()
    assert "lamp/tele/+" in p.mqtt_client.subscribed
    p.deviceStopComm(dev)          # disable, or delete (deviceDeleted calls it)
    assert "lamp/tele/+" in p.mqtt_client.unsubscribed
    assert "lamp/tele/" not in p.topic_routes


def test_a_disabled_device_is_not_routed(make):
    dev = _custom()
    dev.enabled = False
    p = make([dev])
    p._rebuild_topic_routes()
    assert p.topic_routes == {}


# ═════════════════════════════════════════════════════════════════════════════
# 5. SetOption68: one dimmer per channel, no colour picker
# ═════════════════════════════════════════════════════════════════════════════

def test_setoption68_light_becomes_one_dimmer_per_channel(plugin_mod, creator):
    p, made = creator()
    layout._discover(p, _light_config(lt_st=3, lk=0, so={"68": 1}, rl=[2, 2, 2, 0, 0, 0, 0, 0]))
    assert [d.deviceTypeId for d in made] == ["tasmotaLight"] * 3
    assert [d.address for d in made] == [MAC, f"{MAC}-2", f"{MAC}-3"]
    assert made[1].name == "Desk - Channel 2"
    for d in made:
        assert d.pluginProps["SupportsColor"] is False and d.pluginProps["SupportsRGB"] is False

    report = {"POWER1": "ON", "Channel1": 40, "POWER2": "OFF", "Channel2": 0,
              "POWER3": "ON", "Channel3": 75, "Color": "66004000BF"}
    p._process_message("tele/board/STATE", json.dumps(report).encode())
    assert [(d.states["onOffState"], d.states["brightnessLevel"]) for d in made] == [
        (True, 40), (False, 0), (True, 75)]

    bright = MagicMock()
    bright.deviceAction = plugin_mod.indigo.kDeviceAction.SetBrightness
    bright.actionValue  = 20
    p.actionControlDevice(bright, made[2])
    assert p.mqtt_client.published[-1] == ("cmnd/board/Channel3", "20")


# ═════════════════════════════════════════════════════════════════════════════
# 6. Rediscovery writes props only when something really changed
# ═════════════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("key, stored, wanted, same", [
    ("WhiteTemperatureMin", "2000", 2000, True),
    ("WhiteTemperatureMin", "2632", 2000, False),
    ("SupportsRGB", True, True, True),
    ("SupportsRGB", "true", True, True),
    ("SupportsRGB", False, True, False),
    ("topicPrefixes", '["cmnd","stat","tele"]', '["cmnd", "stat", "tele"]', True),
    ("topicPrefixes", '["cmnd","stat","tele"]', '["c", "stat", "tele"]', False),
    ("fullTopic", None, "%prefix%/%topic%/", False),
])
def test_same_prop(plugin_mod, key, stored, wanted, same):
    assert plugin_mod.same_prop(key, stored, wanted) is same


def test_rediscovery_of_an_unchanged_light_writes_nothing(make):
    light = Dev("tasmotaLight", address=MAC, channel="1", topic="board")
    p = make([light])
    config = _light_config(lt_st=5, rl=[2, 0, 0, 0, 0, 0, 0, 0], ft="%prefix%/%topic%/",
                           tp=["cmnd", "stat", "tele"], so={"82": 1})
    p._refresh_device_props(light, config, {})
    # What a dialog save leaves: numbers as text, prefixes as compact JSON,
    # checkboxes as real bools.
    light.pluginProps = {k: (v if isinstance(v, bool) else str(v)) for k, v in light.pluginProps.items()}
    light.pluginProps["topicPrefixes"] = '["cmnd","stat","tele"]'
    writes = []
    light.replacePluginPropsOnServer = lambda props: writes.append(props)
    p._refresh_device_props(light, config, {})
    assert writes == []


# ═════════════════════════════════════════════════════════════════════════════
# 7. Acknowledgements and the known limit
# ═════════════════════════════════════════════════════════════════════════════

def test_readme_acknowledges_hatasmota():
    text = (REPO / "README.md").read_text(encoding="utf-8")
    ack = text[text.index("## Acknowledgements"):text.index("## Authors & licence")]
    assert "hatasmota" in ack and "MIT" in ack and "Copyright (c) 2020 Erik Montnemery" in ack


def test_guide_names_the_hostname_limit():
    text = (REPO / "docs" / "devices.md").read_text(encoding="utf-8")
    assert "%hostname%" in text and "Ethernet" in text
