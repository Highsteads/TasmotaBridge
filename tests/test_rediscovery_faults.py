#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_rediscovery_faults.py
# Description: 0.9.0 review findings: a light never changes kind when its
#              board is discovered again, a light's own channel never gets a
#              relay as well, and the MQTT connect callback never lets an
#              exception out. No broker, no hardware: the fakes of
#              test_colour_and_fulltopic.py and test_power_layout_and_texts.py.
#              The layouts are Tasmota's own ("rl" 2 is a light, 1 a relay,
#              see xdrv_12_discovery.ino); none is a capture from a device.
# Author:      CliveS & Claude Opus 5.5
# Date:        07-12-2026
# Version:     1.0

from __future__ import annotations

import test_colour_and_fulltopic as shared
import test_power_layout_and_texts as layout
from test_power_layout_and_texts import MAC, _discover, _light_config

make    = shared.make      # fixtures, found by pytest under these names
creator = layout.creator


# --- 1. a light never changes kind ------------------------------------------

def _split_board(creator):
    p, made = creator()
    _discover(p, _light_config(lt_st=5, lk=0, rl=[2, 2, 0, 0, 0, 0, 0, 0]))
    rgb, white = made
    assert (white.address, white.pluginProps["lightPart"]) == (f"{MAC}-2", "white")
    return p, made, rgb, white


def test_a_new_relay_before_a_split_light_does_not_rewrite_the_white_half(creator):
    p, made, rgb, white = _split_board(creator)
    before = (dict(rgb.pluginProps), dict(white.pluginProps))
    p._refresh_device_props(white, _light_config(lt_st=5, lk=0, rl=[1, 2, 2, 0, 0, 0, 0, 0]), {})
    assert white.pluginProps["lightPart"] == "white"
    assert white.pluginProps["channel"] == "2"
    assert white.pluginProps == before[1]
    p._refresh_device_props(rgb, _light_config(lt_st=5, lk=0, rl=[1, 2, 2, 0, 0, 0, 0, 0]), {})
    assert rgb.pluginProps == before[0]


def test_the_changed_layout_is_warned_once_per_device(creator):
    p, made, rgb, white = _split_board(creator)
    config = _light_config(lt_st=5, lk=0, rl=[1, 2, 2, 0, 0, 0, 0, 0])
    _discover(p, config)
    _discover(p, config)
    warnings = [c.args[0] for c in p.logger.warning.call_args_list]
    mine = [w for w in warnings if "Desk - White" in w]
    assert len(mine) == 1
    assert "layout has changed" in mine[0] and "Delete" in mine[0]
    assert [w for w in warnings if "Desk - White" not in w and "Desk:" in w]  # the main device too


def test_other_props_still_refresh_when_the_layout_changed(creator):
    p, made, rgb, white = _split_board(creator)
    _discover(p, _light_config(lt_st=5, lk=0, rl=[1, 2, 2, 0, 0, 0, 0, 0], sw="15.5.0"))
    assert white.pluginProps["firmware"] == "15.5.0"
    assert white.pluginProps["lightPart"] == "white"


def test_an_unchanged_layout_does_not_warn(creator):
    p, made, rgb, white = _split_board(creator)
    _discover(p, _light_config(lt_st=5, lk=0, rl=[2, 2, 0, 0, 0, 0, 0, 0]))
    p.logger.warning.assert_not_called()


def test_an_old_whole_light_is_not_turned_into_a_half(make):
    old = shared.Dev("tasmotaLight", address=MAC, channel="1", topic="board", lightSubtype="5")
    p = make([old])
    p._refresh_device_props(old, _light_config(lt_st=5, lk=0, rl=[2, 2, 0, 0, 0, 0, 0, 0]), {})
    assert "lightPart" not in old.pluginProps
    p.logger.warning.assert_called_once()


# --- 2. one device per channel ----------------------------------------------

def test_a_light_with_no_rl_entry_gets_no_relay_on_its_own_channel(creator):
    p, made = creator()
    _discover(p, _light_config(lt_st=3, rl=[1, 0, 0, 0, 0, 0, 0, 0]))
    assert [(d.deviceTypeId, d.pluginProps["channel"]) for d in made] == [("tasmotaLight", "1")]


def test_a_relay_on_another_channel_is_still_made(creator):
    p, made = creator()
    _discover(p, _light_config(lt_st=3, rl=[1, 1, 0, 0, 0, 0, 0, 0]))
    assert sorted((d.deviceTypeId, d.pluginProps["channel"]) for d in made) == [
        ("tasmotaLight", "1"), ("tasmotaRelay", "2")]


# --- 3. the connect callback lets nothing out --------------------------------

def test_one_devices_failed_subscribe_does_not_stop_the_rest(make, monkeypatch):
    p = make([])
    monkeypatch.setattr(p, "_wanted_subscriptions", lambda: {"a/+", "b/+"})
    client = shared.FakeClient()
    real = client.subscribe

    def subscribe(topic, qos=0):
        if topic == "a/+":
            raise RuntimeError("refused")
        real(topic, qos)

    client.subscribe = subscribe
    p._on_connect(client, None, {}, 0)
    p._on_connect(client, None, {}, 0)
    assert "b/+" in client.subscribed
    warnings = [c.args[0] for c in p.logger.warning.call_args_list if "a/+" in c.args[0]]
    assert len(warnings) == 1


def test_an_exception_in_the_connect_callback_does_not_escape(make, monkeypatch):
    p = make([])

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(p, "_rebuild_topic_routes", boom)
    p._on_connect(shared.FakeClient(), None, {}, 0)
    p.logger.exception.assert_called_once()
