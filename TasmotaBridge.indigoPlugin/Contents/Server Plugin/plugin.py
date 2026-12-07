#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    plugin.py
# Description: Indigo bridge for Tasmota MQTT devices (Sonoff, Athom, ESP-based).
#              Auto-discovery via tasmota/discovery/<MAC>/{config,sensors}.
# Author:      CliveS & Claude Opus 5.5
# Date:        07-12-2026 23:59
# Version:     0.9.0
#
# v0.9.0 (07-12-2026): Indigo's colour controls drive a Tasmota light, its
# colour shows in the picker, and every topic is built from the FullTopic and
# prefixes the device announces. The device's own words for on/off (StateText)
# and online/offline (LWT) are read; a light takes its own POWER channel from
# "rl", with its relays made beside it, and a split light becomes two devices;
# a Topic holding "/" and a device with no MAC are heard on any layout.
# From the review of the first commit: an unlinked light keeps its colour when
# its white is up; SetOption4/90 JSON POWER replies are read; a new layout is
# followed with auto-create off; stopped or disabled devices are not listened
# for; SetOption68 lights are one dimmer per channel; rediscovery rewrites
# props only when a value really changed. Built from the documents, not yet
# proven.
#
# v0.8.0 (27-09-2026): faults found writing the guide - both button payload shapes,
# every Log Level applied at start and on save, colorMode filled, report states
# declared on every type, ESP32 firmware by chip (and .bin, not the 404 .bin.gz),
# the Status reply read, any broker change reconnects, dead setting removed.
#
# v0.7.7 (08-08-2026): REQUIRED Info.plist KEY. `CFBundleURLTypes` was MISSING,
# so the plugin had no support URL for its "About" menu item — one of the SIX
# keys the official Developer's Guide lists as required. Found by an estate
# check. No plugin logic changed.
#
# v0.7.3 (23-05-2026): Millisecond timestamp [HH:MM:SS.mmm] prefix on every
# log line via plugin_utils.install_timestamp_filter() — matches Device
# Activity Monitor convention. Module-level log() helper bumped to ms.
# New "Toggle Timestamps in Log" menu item.

try:
    import indigo
except ImportError:
    pass

import colorsys
import json
import logging
import os
import sys
import threading
import time
from datetime import datetime

sys.path.insert(0, os.getcwd())
try:
    from plugin_utils import log_startup_banner
except ImportError:
    log_startup_banner = None
try:
    from plugin_utils import install_timestamp_filter
except ImportError:
    install_timestamp_filter = None

sys.path.insert(0, "/Library/Application Support/Perceptive Automation")
try:
    from IndigoSecrets import MQTT_BROKER
except ImportError:
    MQTT_BROKER = ""
try:
    from IndigoSecrets import MQTT_PORT
except ImportError:
    MQTT_PORT = 1883
try:
    from IndigoSecrets import MQTT_USERNAME
except ImportError:
    MQTT_USERNAME = ""
try:
    from IndigoSecrets import MQTT_PASSWORD
except ImportError:
    MQTT_PASSWORD = ""

import paho.mqtt.client as mqtt


# ============================================================
# Constants
# ============================================================

PLUGIN_ID       = "com.clives.indigoplugin.tasmotabridge"
PLUGIN_VERSION  = "0.9.0"


def _as_int(value, default):
    """Coerce to int, returning default on blank/non-numeric (config + action props)."""
    try:
        return int(str(value).strip())
    except (ValueError, TypeError):
        return default


def _as_bool(value, default=False):
    """A checkbox pref is a real bool once saved, but a value can also arrive
    as the strings "true"/"false" - and bool("false") is True."""
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in ("true", "1", "yes", "on")


def resolve_broker(prefs):
    """The broker settings, in the one order used at start AND after a
    Configure save: IndigoSecrets.py first for host, user name and password,
    the Configure box first for the port, and TLS from the Configure box.

    Before 0.8.0 the save path had its own copy with the order reversed for the
    host, so after a save the dialog's address beat IndigoSecrets.py until the
    next restart."""
    prefs = prefs or {}
    return {
        "host":     MQTT_BROKER   or prefs.get("mqttHost", "") or "",
        "port":     _as_int(prefs.get("mqttPort"), 0) or _as_int(MQTT_PORT, 0) or 1883,
        "username": MQTT_USERNAME or prefs.get("mqttUsername", "") or "",
        "password": MQTT_PASSWORD or prefs.get("mqttPassword", "") or "",
        "tls":      _as_bool(prefs.get("mqttTLS"), False),
    }


def log_level_for(value):
    """Map the Log Level menu value to a logging level; anything unknown is INFO."""
    return _LOG_LEVELS.get(str(value or "").strip().upper(), logging.INFO)


def parse_button_events(data):
    """Return [(button_number, ACTION), ...] from a stat/<topic>/RESULT payload.

    Tasmota sends a button press in two shapes. With SetOption73 1 (buttons
    detached from the relays) it is {"Button1":{"Action":"SINGLE"}}, which is
    what the Tasmota docs show. A flat {"Button1":"SINGLE"} is also accepted,
    as a rule can publish one. Anything else is ignored."""
    events = []
    if not isinstance(data, dict):
        return events
    for key, val in data.items():
        if not (isinstance(key, str) and key.startswith("Button") and key[6:].isdigit()):
            continue
        if isinstance(val, dict):
            val = val.get("Action")
        if not isinstance(val, str) or not val.strip():
            continue
        events.append((int(key[6:]), val.strip().upper()))
    return events


def light_colour_mode(light_subtype, data, linked=True):
    """The mode a Tasmota light is in, from its subtype (lt_st) and a report.

    Tasmota has no mode field. A light with only one kind of output is always
    in that mode. A linked light with both colour and white (4 = RGBW,
    5 = RGBCW) runs one or the other, and its White value says which: 0 means
    colour. An unlinked one (SetOption37 128) runs both at once, so no single
    mode fits it. Returns None when the report cannot tell."""
    subtype = _as_int(light_subtype, 0)
    if subtype in (4, 5) and not linked:
        return None
    if subtype == 1:
        return "dimmer"
    if subtype == 2:
        return "ct"
    if subtype == 3:
        return "rgb"
    if subtype in (4, 5):
        white = data.get("White") if isinstance(data, dict) else None
        if white is None:
            return None
        if _as_int(white, 0) == 0:
            return "rgb"
        return "white" if subtype == 4 else "ct"
    return None


# ============================================================
# Light colour: Indigo's colour controls <-> Tasmota's commands
# ============================================================
# Built from Tasmota's documents (Commands: Color, White, CT, SetOption17,
# SetOption37, SetOption82) and the light report Tasmota sends (xdrv_04_light
# ResponseLightState: Color for every light above a plain dimmer, HSBColor from
# subtype 3, White for subtypes 2, 4 and 5, CT for subtypes 2 and 5). The CT
# ranges and the "=" suffix for an unlinked colour light follow Home
# Assistant's hatasmota (MIT, light.py). Not yet proven on a real light.

CT_MIREDS_DEFAULT = (153, 500)   # Tasmota's CT range, coolest to warmest
CT_MIREDS_REDUCED = (200, 380)   # with SetOption82 1 (the Alexa range)

# Report keys that only a light's own colour state carries.
_LIGHT_KEYS = ("Dimmer", "CT", "HSBColor", "Color", "White")


def _setoption(setoptions, number):
    """One SetOption from discovery's "so" map, as an int (0 when absent)."""
    if not isinstance(setoptions, dict):
        return 0
    return _as_int(setoptions.get(str(number)), 0)


def light_mired_range(setoptions=None):
    """The (coolest, warmest) colour temperatures a light offers, in mireds."""
    return CT_MIREDS_REDUCED if _setoption(setoptions, 82) else CT_MIREDS_DEFAULT


def light_capability_props(light_subtype, setoptions=None, linked=True):
    """Indigo's colour props for a Tasmota light, from its subtype (lt_st).

    1 is a plain dimmer, 2 adjustable white, 3 colour, 4 colour and white,
    5 colour with warm and cool white. Indigo nests the props: SupportsRGB and
    SupportsWhite need SupportsColor, and SupportsWhiteTemperature needs
    SupportsWhite. A linked colour-and-white light (the usual case) shows
    either a colour or white, never both; one split with SetOption37 128
    (discovery "lk" 0) drives them separately.
    """
    subtype = _as_int(light_subtype, 0)
    rgb   = subtype >= 3
    white = subtype in (2, 4, 5)
    temp  = subtype in (2, 5)
    props = {
        "SupportsColor":                     rgb or white,
        "SupportsRGB":                       rgb,
        "SupportsWhite":                     white,
        "SupportsTwoWhiteLevels":            False,
        "SupportsWhiteTemperature":          temp,
        "SupportsRGBandWhiteSimultaneously": rgb and white and not linked,
    }
    if temp:
        coolest, warmest = light_mired_range(setoptions)
        props["WhiteTemperatureMin"] = int(round(1_000_000 / warmest))
        props["WhiteTemperatureMax"] = int(round(1_000_000 / coolest))
    return props


def _level(values, key, default=None):
    """A 0-100 level from an Indigo colour dict, or default when absent or bad."""
    try:
        if key in values:
            return float(values[key])
    except (TypeError, ValueError):
        pass
    return default


def _byte(level):
    """Indigo's 0-100 colour level as Tasmota's 0-255 channel value."""
    return max(0, min(255, int(round(level * 255.0 / 100.0))))


def light_colour_commands(light_subtype, action_value, cached_states=None, linked=True,
                          keep_white=False):
    """Tasmota commands for Indigo's Set Color Levels, as [(command, value)].

    Every key in action_value is optional. A partial colour change takes the
    other two channels from the device's current levels. Colour goes as
    Color2 r,g,b, which keeps the light's brightness; a colour temperature as
    CT in mireds (clamped to Tasmota's 153-500); a white level as White.

    A linked colour-and-white light shows a colour or white, not both, so a
    white level above 0 means white: CT and White are sent and the colour is
    not. A colour with no white level above 0 means colour, and Color2 turns
    the white channels off itself. A split light (linked False) takes both,
    and Color2 carries "=" so it leaves the white channels alone. keep_white
    asks for the "=" on its own: the colour half of a split light, which is
    its own Indigo device, must never touch the white half.
    """
    subtype = _as_int(light_subtype, 0)
    values  = action_value if action_value is not None else {}
    cached  = cached_states if cached_states is not None else {}

    rgb_keys  = ("redLevel", "greenLevel", "blueLevel")
    rgb_given = subtype >= 3 and any(k in values for k in rgb_keys)
    white     = _level(values, "whiteLevel") if subtype in (2, 4, 5) else None
    kelvin    = _level(values, "whiteTemperature") if subtype in (2, 5) else None
    together  = not linked and subtype >= 4

    white_wanted = subtype == 2 or together or not rgb_given or (white is not None and white > 0)
    colour_wanted = rgb_given and (together or white is None or white <= 0)

    commands = []
    if colour_wanted:
        rgb = [
            max(0.0, min(100.0, _level(values, k, _level(cached, k, 0.0))))
            for k in rgb_keys
        ]
        suffix = "=" if (together or keep_white) else ""
        commands.append(("Color2", ",".join(str(_byte(v)) for v in rgb) + suffix))
    if white_wanted:
        if kelvin is not None and kelvin > 0:
            mireds = int(round(1_000_000 / kelvin))
            mireds = max(CT_MIREDS_DEFAULT[0], min(CT_MIREDS_DEFAULT[1], mireds))
            commands.append(("CT", str(mireds)))
        if white is not None:
            commands.append(("White", str(max(0, min(100, int(round(white)))))))
    return commands


def backlog_payload(commands):
    """One MQTT command for several Tasmota commands, as Home Assistant's
    hatasmota sends them (mqtt.py send_commands, MIT): Backlog with NoDelay
    before each, so they run in order without Tasmota's 200 ms gaps.
    Returns (command, payload); a single command goes as itself."""
    if len(commands) == 1:
        return commands[0]
    return ("Backlog", ";".join(f"NoDelay;{cmd} {arg}" for cmd, arg in commands))


def _rgb_from_hsb(text):
    """(r, g, b) levels 0-100 from Tasmota's HSBColor "h,s,b", at full value,
    or None. The brightness part is the Dimmer's business, not the colour's."""
    if not isinstance(text, str):
        return None
    parts = text.split(",")
    if len(parts) < 2:
        return None
    try:
        hue = float(parts[0]) % 360.0
        sat = max(0.0, min(100.0, float(parts[1])))
    except ValueError:
        return None
    r, g, b = colorsys.hsv_to_rgb(hue / 360.0, sat / 100.0, 1.0)
    return tuple(int(round(c * 100)) for c in (r, g, b))


def _rgb_from_color(text):
    """(r, g, b) levels 0-100 from Tasmota's Color, or None.

    Color is hex ("FF8000", "FF800000AA", with or without "#") or, with
    SetOption17 1, decimal ("255,128,0"); white channels follow the first
    three. The channels carry the brightness, so they are scaled up until the
    brightest is 100, to match the full-value colour HSBColor gives."""
    if not isinstance(text, str) or not text.strip():
        return None
    text = text.strip().lstrip("#")
    try:
        if "," in text:
            chans = [int(float(p)) for p in text.split(",")[:3]]
        else:
            if len(text) < 6:
                return None
            chans = [int(text[i:i + 2], 16) for i in (0, 2, 4)]
    except ValueError:
        return None
    if len(chans) < 3:
        return None
    top = max(chans)
    if top <= 0:
        return (0, 0, 0)
    return tuple(int(round(c * 100.0 / top)) for c in chans)


def light_colour_levels(light_subtype, data, linked=True):
    """Indigo's native colour states from a light's report, as {state: value}.

    Only what the report says is returned. A linked colour-and-white light
    with White above 0 is showing white, so its colour levels are 0 (an
    unlinked one, SetOption37 128, shows both, so its colour stands); otherwise
    the colour comes from HSBColor, or from Color when there is no HSBColor.
    A light below subtype 3 has no colour, whatever Color says (Tasmota sends
    Color for an adjustable-white light too: its two white channels)."""
    out = {}
    if not isinstance(data, dict):
        return out
    subtype = _as_int(light_subtype, 0)
    white = _as_int(data.get("White"), None) if "White" in data else None
    if subtype in (2, 4, 5) and white is not None:
        out["whiteLevel"] = max(0, min(100, white))
    if subtype in (2, 5) and "CT" in data:
        ct = _as_int(data.get("CT"), 0)
        if ct > 0:
            out["whiteTemperature"] = int(round(1_000_000 / ct))
    if subtype >= 3:
        if subtype in (4, 5) and linked and white is not None and white > 0:
            rgb = (0, 0, 0)
        else:
            rgb = _rgb_from_hsb(data.get("HSBColor"))
            if rgb is None:
                rgb = _rgb_from_color(data.get("Color"))
        if rgb is not None:
            out.update({"redLevel": rgb[0], "greenLevel": rgb[1], "blueLevel": rgb[2]})
    return out


# ============================================================
# Which POWER channel is which: discovery's relay list ("rl")
# ============================================================
# Tasmota's discovery (xdrv_12_discovery.ino) lists every power channel in
# "rl": 1 a relay, 2 a light, 3 a shutter. A light takes the last channel, or
# the last two when SetOption37 128 splits its colour from its white (lk 0):
# then the first is the colour (POWERn, Dimmer1) and the second the white
# (POWERn+1, Dimmer2), each reported on its own (xdrv_04_light.ino
# ResponseLightState). Home Assistant's hatasmota (MIT, discovery.py
# get_light_entities, light.py) makes a light per "rl" 2 and a switch per
# "rl" 1 the same way. Not yet proven on a real device.

RL_RELAY = 1
RL_LIGHT = 2


def _rl(config):
    rl = (config or {}).get("rl") or []
    return [_as_int(v, 0) for v in rl] if isinstance(rl, (list, tuple)) else []


def relay_channels_of(config, kinds=(RL_RELAY,)):
    """The POWER channel numbers (1-based) whose "rl" entry is one of kinds."""
    return [i + 1 for i, v in enumerate(_rl(config)) if v in kinds]


def light_layout(config):
    """The Indigo lights a Tasmota light becomes: [(channel, part, subtype)].

    part is "whole" for an ordinary light, "rgb" and "white" for the two
    halves of a split one, or "channel" for each output of a light run as
    separate channels with SetOption68 1. subtype is what each Indigo device
    offers: the colour half is a colour light (3), the white half a plain
    dimmer (1) or an adjustable white (2), and each SetOption68 channel a
    plain dimmer, because Tasmota then reports each one as POWERn and
    Channeln with no HSBColor (ResponseLightState), so a colour picker on it
    would never follow the light. Without an "rl" light entry (older
    firmware) the light is taken to be on channel 1, as before 0.9.0."""
    config  = config or {}
    subtype = _as_int(config.get("lt_st"), 0)
    if subtype <= 0:
        return []
    lights = relay_channels_of(config, (RL_LIGHT,))
    if _setoption(config.get("so"), 68):
        return [(ch, "channel", 1) for ch in (lights or range(1, subtype + 1))]
    if not lights:
        return [(1, "whole", subtype)]
    split = _as_int(config.get("lk"), 1) == 0 and subtype >= 4 and len(lights) >= 2
    if split:
        return [(lights[0], "rgb", 3), (lights[1], "white", 2 if subtype == 5 else 1)]
    return [(lights[0], "whole", subtype)]


def light_entry_for(config, props, suffix):
    """The light_layout entry an existing light device still matches, or None.

    A device never changes kind on rediscovery. One made by 0.9.0 carries its
    lightPart and channel, and matches only the entry with both. One made
    before that has neither and counts as a whole light, matching the first
    entry when that is a whole light. suffix is the part of the address after
    the MAC, or None for the bare-MAC device (the first light on the board)."""
    layout = light_layout(config)
    part = props.get("lightPart")
    if not part:
        return layout[0] if suffix is None and layout and layout[0][1] == "whole" else None
    channel = _as_int(props.get("channel"), -1)
    for i, entry in enumerate(layout):
        if entry[1] != part or entry[0] != channel:
            continue
        if (suffix is None) == (i == 0) and (suffix is None or _as_int(suffix, -1) == entry[0]):
            return entry
    return None


def light_dimmer_key(part, channel=None, light_subtype=None, linked=True):
    """The command, and the report key, for a light's brightness: Dimmer1
    and Dimmer2 for the halves of a split light, Channeln for a SetOption68
    channel, and Dimmer otherwise. A whole light that is unlinked (one made
    before the halves existed) has no Dimmer in its report, only Dimmer1 for
    its colour."""
    if part == "rgb":
        return "Dimmer1"
    if part == "white":
        return "Dimmer2"
    if part == "channel":
        return f"Channel{_as_int(channel, 1)}"
    if not linked and _as_int(light_subtype, 0) >= 4:
        return "Dimmer1"
    return "Dimmer"


def light_props_dimmer_key(props):
    """light_dimmer_key for a device, from its props."""
    props = props or {}
    return light_dimmer_key(props.get("lightPart"), props.get("channel"),
                            props.get("lightSubtype"), _as_bool(props.get("lightLinked"), True))


# ============================================================
# The device's own words for on, off, online and offline
# ============================================================
# StateText1-2 change the text Tasmota reports for off and on ("state" in
# discovery, OFF and ON by default); the LWT payloads are "ofln" and "onln"
# (Offline and Online unless the firmware was built otherwise). Home
# Assistant's hatasmota (MIT, utils.py config_get_state_power_on and
# config_get_state_online) reads them from the same keys.

DEFAULT_TEXTS = {"stateOff": "OFF", "stateOn": "ON",
                 "lwtOffline": "Offline", "lwtOnline": "Online"}


def text_props(config):
    """A device's off/on and offline/online words, from its discovery config."""
    config = config or {}
    state  = config.get("state") if isinstance(config.get("state"), (list, tuple)) else []

    def _text(value, default):
        return value.strip() if isinstance(value, str) and value.strip() else default

    return {
        "stateOff":   _text(state[0] if len(state) > 0 else None, DEFAULT_TEXTS["stateOff"]),
        "stateOn":    _text(state[1] if len(state) > 1 else None, DEFAULT_TEXTS["stateOn"]),
        "lwtOffline": _text(config.get("ofln"), DEFAULT_TEXTS["lwtOffline"]),
        "lwtOnline":  _text(config.get("onln"), DEFAULT_TEXTS["lwtOnline"]),
    }


def _same_word(a, b):
    return isinstance(a, str) and isinstance(b, str) and a.strip().casefold() == b.strip().casefold()


def power_state(value, props=None):
    """True for on, False for off, None when the text is neither. The device's
    own words come first; plain ON and OFF are always understood."""
    if not isinstance(value, str):
        return None
    props = props or {}
    on  = props.get("stateOn")  or DEFAULT_TEXTS["stateOn"]
    off = props.get("stateOff") or DEFAULT_TEXTS["stateOff"]
    if _same_word(value, on):
        return True
    if _same_word(value, off):
        return False
    if _same_word(value, "ON"):
        return True
    if _same_word(value, "OFF"):
        return False
    return None


def lwt_state(payload, props=None):
    """"Online", "Offline" or None for an LWT payload, in the device's words
    first and Tasmota's defaults second."""
    props = props or {}
    for key in ("lwtOnline", "lwtOffline"):
        word = DEFAULT_TEXTS[key]
        if _same_word(payload, props.get(key) or word) or _same_word(payload, word):
            return word
    return None


# ============================================================
# Topics: built from the FullTopic and prefixes each device announces
# ============================================================
# Tasmota builds every topic from its FullTopic (default "%prefix%/%topic%/")
# and three prefixes (Prefix1-3, default cmnd, stat, tele); discovery carries
# them as "ft" and "tp". The rules below are Tasmota's own, from its MQTT
# documents and GetTopic_P: %prefix%, %topic%, %hostname% and %id% (the MAC,
# which discovery also sends as "mac") are filled in, a FullTopic without
# %prefix% gets "/%prefix%" added for commands only, "#" is dropped, "//"
# becomes "/", and the result ends in "/". Home Assistant's hatasmota (MIT,
# utils.py _get_topic) does the same substitution, except that it fills %id%
# with the last six characters of the MAC, where current Tasmota uses all of
# it. Not yet proven on a real device.

DEFAULT_FULLTOPIC = "%prefix%/%topic%/"
DEFAULT_PREFIXES  = ("cmnd", "stat", "tele")

# Telemetry reports. Where a FullTopic has no %prefix%, status and telemetry
# share one base, and these names say which a message is.
TELE_KINDS = frozenset({"STATE", "SENSOR", "LWT"})


def topic_prefixes(value):
    """The command, status and telemetry prefixes, from discovery's "tp" list
    or the JSON text kept in a device's topicPrefixes prop. A missing or blank
    one is Tasmota's default, as Tasmota itself fills it."""
    if isinstance(value, str):
        try:
            value = json.loads(value) if value.strip() else None
        except ValueError:
            value = None
    out = []
    for i, default in enumerate(DEFAULT_PREFIXES):
        p = value[i] if isinstance(value, (list, tuple)) and i < len(value) else None
        out.append(p.strip() if isinstance(p, str) and p.strip() else default)
    return tuple(out)


def build_topic_base(full_topic, prefix_index, prefixes, topic, hostname="", mac=""):
    """The topic a device uses for one prefix (0 command, 1 status,
    2 telemetry), ending in "/", ready for POWER, STATE and the like."""
    ft = full_topic if isinstance(full_topic, str) and full_topic.strip() else DEFAULT_FULLTOPIC
    if prefix_index == 0 and "%prefix%" not in ft:
        ft = ft + "/%prefix%"
    ft = ft.replace("%prefix%", prefixes[prefix_index])
    ft = ft.replace("%topic%", topic or "")
    ft = ft.replace("%hostname%", hostname or "")
    ft = ft.replace("%id%", mac or "")
    ft = ft.replace("#", "").replace("//", "/")
    if not ft.endswith("/"):
        ft += "/"
    return ft


def same_prop(key, stored, wanted):
    """True when a stored prop already holds the wanted value. A dialog save
    turns numbers into text ("2000") and Indigo keeps a checkbox as a bool,
    so values are compared as what they mean, not as Python objects; the
    prefixes are compared as the three prefixes, not as JSON text."""
    if key == "topicPrefixes":
        return topic_prefixes(stored) == topic_prefixes(wanted)
    if isinstance(stored, bool) or isinstance(wanted, bool):
        return _as_bool(stored, None) == _as_bool(wanted, None)
    if stored is None:
        return wanted is None
    return str(stored).strip() == str(wanted).strip()


def topic_props(config):
    """The props that let a device's topics be rebuilt after a restart, from
    its discovery config."""
    config = config or {}
    ft = config.get("ft")
    return {
        "fullTopic":     ft if isinstance(ft, str) and ft.strip() else DEFAULT_FULLTOPIC,
        "topicPrefixes": json.dumps(list(topic_prefixes(config.get("tp")))),
        "hostname":      str(config.get("hn") or ""),
    }


def device_topic_bases(props):
    """{"cmnd", "stat", "tele"} topic bases for a device, from its props.
    A device made before 0.9.0 has no fullTopic prop and gets the defaults,
    which is what it always used."""
    props    = props or {}
    prefixes = topic_prefixes(props.get("topicPrefixes"))
    mac      = normalise_mac((props.get("address") or "").split("-")[0])
    args     = (props.get("fullTopic"), prefixes, props.get("topic", ""),
                props.get("hostname", ""), mac)
    return {
        "cmnd": build_topic_base(args[0], 0, *args[1:]),
        "stat": build_topic_base(args[0], 1, *args[1:]),
        "tele": build_topic_base(args[0], 2, *args[1:]),
    }


def is_default_layout(props):
    """True when a device's topics are Tasmota's defaults: cmnd/stat/tele
    then its topic. Such a device is already heard through tele/# and stat/#."""
    props = props or {}
    ft = props.get("fullTopic")
    return ((not isinstance(ft, str) or not ft.strip() or ft == DEFAULT_FULLTOPIC)
            and topic_prefixes(props.get("topicPrefixes")) == DEFAULT_PREFIXES)


# What has been seen working on real hardware. Everything else was built from
# Tasmota's documents, and a device of that kind says so once, when it is made.
PROVEN_TYPES = frozenset({"tasmotaEnergyPlug"})   # two Athom plugs, May-Jul 2026
ISSUES_URL   = "https://github.com/Highsteads/TasmotaBridge/issues"

_TYPE_WORDS = {
    "tasmotaRelay":   "a Tasmota relay",
    "tasmotaLight":   "a Tasmota light",
    "tasmotaSensor":  "a Tasmota sensor",
    "tasmotaButton":  "a Tasmota button",
    "tasmotaShutter": "a Tasmota shutter",
}


def unproven_notes(name, type_id, props):
    """The log lines for a newly made device whose kind, or whose topic
    layout, has not yet been seen working on real hardware."""
    notes = []
    if type_id not in PROVEN_TYPES:
        what = _TYPE_WORDS.get(type_id, f"a '{type_id}' device")
        notes.append(
            f"{name} is {what}. This plugin's support for it was built from "
            "Tasmota's documents and has not yet been tried on a real one, so "
            f"please say how it gets on at {ISSUES_URL}"
        )
    if not is_default_layout(props):
        prefixes = topic_prefixes((props or {}).get("topicPrefixes"))
        notes.append(
            f"{name} uses its own MQTT topic layout (FullTopic "
            f"'{(props or {}).get('fullTopic', '')}', prefixes {prefixes[0]}, "
            f"{prefixes[1]} and {prefixes[2]}). The plugin follows it, but that "
            "was built from Tasmota's documents and has not yet been tried on a "
            f"real device, so please say how it gets on at {ISSUES_URL}"
        )
    return notes


# Official Tasmota OTA files by chip, from ota.tasmota.com. The ESP8266 build
# is served gzipped; the ESP32 builds are not (tasmota32.bin.gz is a 404).
_OTA_BASE_8266 = "http://ota.tasmota.com/tasmota/release"
_OTA_BASE_32   = "http://ota.tasmota.com/tasmota32/release"
OTA_URLS = {
    "ESP8266":     f"{_OTA_BASE_8266}/tasmota.bin.gz",
    "ESP32":       f"{_OTA_BASE_32}/tasmota32.bin",
    "ESP32-SOLO1": f"{_OTA_BASE_32}/tasmota32solo1.bin",
    "ESP32-S2":    f"{_OTA_BASE_32}/tasmota32s2.bin",
    "ESP32-S3":    f"{_OTA_BASE_32}/tasmota32s3.bin",
    "ESP32-C2":    f"{_OTA_BASE_32}/tasmota32c2.bin",
    "ESP32-C3":    f"{_OTA_BASE_32}/tasmota32c3.bin",
    "ESP32-C6":    f"{_OTA_BASE_32}/tasmota32c6.bin",
}


def chip_family(hardware):
    """Map Tasmota's Status 2 "Hardware" string to a key of OTA_URLS, or None.

    The strings are the ones Tasmota's GetDeviceHardware() returns, sometimes
    with a revision after them ("ESP32-C3 v0.4"). A chip this does not
    recognise returns None, and the plugin then refuses to upgrade rather than
    send the wrong firmware."""
    hw = (hardware or "").strip().upper()
    if not hw:
        return None
    if "ESP8266" in hw or "ESP8285" in hw:
        return "ESP8266"
    if hw.startswith(("ESP8685", "ESP8686")) or hw.startswith("ESP32-C3"):
        return "ESP32-C3"
    if hw.startswith(("ESP8684", "ESP32-C2")):
        return "ESP32-C2"
    for prefix in ("ESP32-S3", "ESP32-S2", "ESP32-C6"):
        if hw.startswith(prefix):
            return prefix
    # The original ESP32: single-core parts need the solo1 build.
    if hw.startswith(("ESP32-S0WD", "ESP32-U4WDH-S")):
        return "ESP32-SOLO1"
    if hw.split()[0] == "ESP32" or hw.startswith(("ESP32-D0WD", "ESP32-D2WD", "ESP32-PICO", "ESP32-U4WDH-D")):
        return "ESP32"
    return None

# Tasmota discovery topic root - the plugin's anchor.
DISCOVERY_ROOT  = "tasmota/discovery"

# Telemetry / command prefixes (defaults; per-device may override via discovery.ft)
PREFIX_CMND     = "cmnd"
PREFIX_STAT     = "stat"
PREFIX_TELE     = "tele"

# Light subtypes (lt_st in discovery config)
LIGHT_NONE      = 0
LIGHT_DIMMER    = 1
LIGHT_CT        = 2
LIGHT_RGB       = 3
LIGHT_RGBW      = 4
LIGHT_RGBCW     = 5

# Offline-after-N-seconds-without-LWT (LWT is retained but we also watch telemetry)
OFFLINE_TIMEOUT_SEC = 600

# Folder name for auto-created devices
DEVICE_FOLDER_NAME = "Tasmota"

# Device types whose output is a relay: switched on and off, one Indigo device
# per channel on a multi-relay board. ONE owner for the rule. It used to be
# written out as a literal tuple in three places -- creating the per-channel
# devices, writing onOffState, and handling TurnOn/TurnOff -- so a relay type
# added to one and missed in another would create devices that could not be
# switched, or switch devices that never report their state (21-09-2026).
RELAY_TYPES = frozenset({"tasmotaRelay", "tasmotaEnergyPlug"})


# ============================================================
# Helpers
# ============================================================

_LOG_LEVELS = {
    "DEBUG":    logging.DEBUG,
    "INFO":     logging.INFO,
    "WARNING":  logging.WARNING,
    "ERROR":    logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}


def _lvl(level):
    """Map a level NAME to a Python logging int.

    indigo.server.log(level=...) wants an int. A STRING is silently ignored
    and the line logs as plain Info, which hides every WARNING and ERROR.
    """
    if isinstance(level, int):
        return level
    return _LOG_LEVELS.get(str(level).upper(), logging.INFO)


def log(message, level="INFO"):
    indigo.server.log(f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]}] {message}", level=_lvl(level))


def normalise_mac(raw):
    """Convert any MAC representation to 12-char uppercase with no separators."""
    if not raw:
        return ""
    return "".join(c for c in raw.upper() if c in "0123456789ABCDEF")[:12]


def is_valid_state_id(key):
    """Indigo state IDs: ASCII alphanumeric only, must start with a letter.
    See feedback_indigo_state_id_naming_rules - underscores not allowed."""
    if not key or not key[0].isascii() or not key[0].isalpha():
        return False
    return all(c.isascii() and c.isalnum() for c in key)


def snake_to_camel(snake):
    """Convert tasmota_field_name or Tasmota-name -> tasmotaFieldName for
    Indigo state IDs. Indigo rejects underscores and hyphens in state IDs."""
    parts = snake.replace("-", "_").split("_")
    return parts[0].lower() + "".join(p.capitalize() for p in parts[1:])


def sensor_state_id(sensor_name, field_name):
    """Build a state ID for a sensor field. e.g. ('DS18B20-1','Temperature')
    -> 'ds18b201Temperature'. Validates the result is a legal Indigo state ID."""
    base = snake_to_camel(sensor_name)
    suffix = field_name[0].upper() + field_name[1:] if field_name else ""
    candidate = base + suffix
    return candidate if is_valid_state_id(candidate) else None


# ============================================================
# Plugin
# ============================================================

class Plugin(indigo.PluginBase):

    def __init__(self, pluginId, pluginDisplayName, pluginVersion, pluginPrefs):
        super().__init__(pluginId, pluginDisplayName, pluginVersion, pluginPrefs)

        # Log Level is applied in startup() and on every Configure save.
        self.log_raw = bool(pluginPrefs.get("logRawPayloads", False))
        self.timestamp_enabled = bool(pluginPrefs.get("timestampEnabled", True))

        if install_timestamp_filter:
            self._ts_filter = install_timestamp_filter(self, enabled=self.timestamp_enabled)
        else:
            self._ts_filter = None

        # Per-MAC discovery cache: {mac: {"config": {...}, "sensors": {...}}}
        self.discovery_cache = {}

        # Active Indigo devices keyed by MAC for fast routing
        self.devices_by_mac = {}    # {mac: indigo.Device}

        # Last-seen timestamps for availability tracking
        self.last_seen = {}         # {mac: epoch_ts}

        # Event trigger registry (for custom Events.xml events)
        self.event_triggers = {}    # {trigger.id: trigger}

        # MQTT client (configured in startup)
        self.mqtt_client = None
        self.mqtt_connected = False

        # Topics of devices whose FullTopic or prefixes are not Tasmota's
        # defaults: {topic base: {"stat": bare MAC, "tele": bare MAC}}, and
        # the extra subscriptions made for them. Rebuilt from the devices'
        # props whenever a device starts, stops or is rediscovered.
        self.topic_routes = {}
        self.extra_subscriptions = set()
        self._sub_lock = threading.Lock()

        # Resolve broker config - one owner of the order, shared with the
        # Configure-save path (see resolve_broker).
        self._set_broker(resolve_broker(pluginPrefs))

        self.auto_create   = bool(pluginPrefs.get("autoCreateDevices", True))

        # GitHub release cache for firmware update checks - {"tag": "15.0.1", "ts": epoch}
        self.gh_release_cache = {"tag": None, "ts": 0}

        # One-shot firmware check after devices are discovered (set in startup())
        self.initial_firmware_check_done = False
        self.startup_time = 0.0

        # Synchronous fetch of latest Tasmota release for the banner. Short
        # timeout so unreachable GitHub doesn't delay plugin startup.
        latest_tasmota = self._fetch_tasmota_latest(timeout=5)
        if latest_tasmota:
            self.gh_release_cache = {"tag": latest_tasmota, "ts": time.time()}

        # Startup banner moved to showPluginInfo on demand (revised 25-May-2026 per Jay).

    # --------------------------------------------------------
    # Lifecycle
    # --------------------------------------------------------

    def startup(self):
        self._apply_log_level(self.pluginPrefs.get("logLevel", "INFO"))
        if not self.mqtt_host:
            self.logger.error(
                "No MQTT broker configured. Set MQTT_BROKER in IndigoSecrets.py "
                "or fill Broker Host in Plugins -> Tasmota Bridge -> Configure..."
            )
            return
        self.startup_time = time.time()
        self._mqtt_connect()

    def shutdown(self):
        self._mqtt_disconnect()

    def _apply_log_level(self, value):
        """Apply the Log Level pref to the EVENT LOG handler only, so the
        plugin's own log file keeps its debug lines whatever is chosen.
        Before 0.8.0 only Debug was honoured, and only after a restart."""
        handler = getattr(self, "indigo_log_handler", None)
        if handler is None:
            return
        try:
            handler.setLevel(log_level_for(value))
        except Exception as exc:
            self.logger.debug(f"Could not set the log level: {exc}")

    def _broker(self):
        return {
            "host":     self.mqtt_host,
            "port":     self.mqtt_port,
            "username": self.mqtt_username,
            "password": self.mqtt_password,
            "tls":      self.mqtt_tls,
        }

    def _set_broker(self, broker):
        self.mqtt_host     = broker["host"]
        self.mqtt_port     = broker["port"]
        self.mqtt_username = broker["username"]
        self.mqtt_password = broker["password"]
        self.mqtt_tls      = broker["tls"]

    # --------------------------------------------------------
    # MQTT
    # --------------------------------------------------------

    def _mqtt_connect(self):
        client_id = f"indigo_tasmotabridge_{int(time.time())}"
        try:
            self.mqtt_client = mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                client_id=client_id,
            )
        except AttributeError:
            # paho-mqtt < 2.0 fallback
            self.mqtt_client = mqtt.Client(client_id=client_id)

        if self.mqtt_username:
            self.mqtt_client.username_pw_set(self.mqtt_username, self.mqtt_password)
        if self.mqtt_tls:
            self.mqtt_client.tls_set()

        self.mqtt_client.on_connect    = self._on_connect
        self.mqtt_client.on_disconnect = self._on_disconnect
        self.mqtt_client.on_message    = self._on_message

        self.logger.info(f"MQTT connecting to {self.mqtt_host}:{self.mqtt_port}")
        self.mqtt_client.connect_async(self.mqtt_host, self.mqtt_port, keepalive=60)
        self.mqtt_client.loop_start()

    def _mqtt_disconnect(self):
        if self.mqtt_client:
            try:
                self.mqtt_client.loop_stop()
                self.mqtt_client.disconnect()
            except Exception as exc:
                self.logger.debug(f"MQTT disconnect error: {exc}")
            self.mqtt_client = None
        self.mqtt_connected = False

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        # paho 2.1 re-raises an exception from this callback, which would end
        # the MQTT thread, so nothing here may escape.
        try:
            rc = reason_code if isinstance(reason_code, int) else getattr(reason_code, "value", 0)
            if rc != 0:
                self.logger.error(f"MQTT connect failed (reason_code={reason_code})")
                return
            self.mqtt_connected = True
            self.logger.info(f"MQTT connected to {self.mqtt_host}:{self.mqtt_port}")

            # Subscribe to the Tasmota universe.
            subs = [
                (f"{DISCOVERY_ROOT}/#", 0),     # discovery configs + sensors
                (f"{PREFIX_TELE}/#", 0),        # STATE / SENSOR / LWT
                (f"{PREFIX_STAT}/#", 0),        # RESULT / POWER (command responses)
            ]
            for topic, qos in subs:
                client.subscribe(topic, qos)
                self.logger.debug(f"MQTT subscribed: {topic}")

            # A device with its own FullTopic or prefixes is not under tele/ or
            # stat/, so it is listened to on its own topics. A new connection has
            # none of the old subscriptions, so they are all made again.
            self._rebuild_topic_routes()
            self._sync_subscriptions(client, reset=True)
        except Exception:
            self.logger.exception("MQTT connect handling failed")

    # --------------------------------------------------------
    # Per-device topics (custom FullTopic and prefixes)
    # --------------------------------------------------------

    def _rebuild_topic_routes(self, exclude_id=None):
        """Map every device's status and telemetry topic base to the device
        that owns it, so a message is routed to the device that sent it
        whatever its FullTopic. Each route holds (bare MAC, topic name): a
        device with a MAC is found by it, one without (made by hand with only
        a topic) by its topic. Before 0.9.0 a device with no
        MAC was left to the default-layout reading and never heard on any
        other layout."""
        routes = {}
        for dev in indigo.devices.iter("self"):
            # A disabled device, or one being stopped or deleted (exclude_id),
            # is not listened for, so its own subscriptions are dropped.
            if dev.id == exclude_id or not getattr(dev, "enabled", True):
                continue
            try:
                props = dev.pluginProps
                mac = self._bare_mac(dev)
                topic_name = props.get("topic", "") or ""
                if not mac and not topic_name:
                    continue
                owner = (mac, None) if mac else (None, topic_name)
                bases = device_topic_bases(props)
                for kind in ("stat", "tele"):
                    routes.setdefault(bases[kind], {}).setdefault(kind, owner)
            except Exception as exc:
                self._warn_once(f"route-{getattr(dev, 'id', '?')}-{exc}",
                                f"Could not work out the topics of {getattr(dev, 'name', dev)}: {exc}")
        self.topic_routes = routes

    def _wanted_subscriptions(self):
        """The topic filters needed for devices that tele/# and stat/# miss."""
        wanted = set()
        for base, kinds in getattr(self, "topic_routes", {}).items():
            first = base.split("/", 1)[0]
            if first in (PREFIX_TELE, PREFIX_STAT):
                # Already heard through tele/# or stat/#. Subscribing again
                # would make a broker that delivers once per matching
                # subscription send it twice, and fire button triggers twice.
                continue
            wanted.add(f"{base}+")
        return wanted

    def _warn_once(self, key, message):
        """Log a warning the first time key is seen, so a fault repeated on
        every connect does not fill the log."""
        seen = self.__dict__.setdefault("_warned_keys", set())
        if key in seen:
            return
        seen.add(key)
        self.logger.warning(message)

    def _sync_subscriptions(self, client=None, reset=False):
        """Subscribe to any per-device topic filter not yet subscribed, and
        drop any no longer wanted."""
        client = client or self.mqtt_client
        if client is None or not (self.mqtt_connected or reset):
            return
        lock = getattr(self, "_sub_lock", None) or threading.Lock()
        with lock:
            done = set() if reset else set(getattr(self, "extra_subscriptions", set()))
            wanted = self._wanted_subscriptions()
            for topic in sorted(wanted - done):
                try:
                    client.subscribe(topic, 0)
                    self.logger.debug(f"MQTT subscribed: {topic}")
                except Exception as exc:
                    self._warn_once(f"sub-{topic}-{exc}", f"Could not subscribe to {topic}: {exc}")
            for topic in sorted(done - wanted):
                try:
                    client.unsubscribe(topic)
                    self.logger.debug(f"MQTT unsubscribed: {topic}")
                except Exception as exc:
                    self._warn_once(f"unsub-{topic}-{exc}", f"Could not unsubscribe from {topic}: {exc}")
            self.extra_subscriptions = wanted

    def _route_topic(self, topic):
        """(bare MAC or None, topic name or None, "stat" or "tele", last
        level) for a message on a known device's topics, or None."""
        base, sep, suffix = topic.rpartition("/")
        if not sep or not suffix:
            return None
        kinds = getattr(self, "topic_routes", {}).get(base + "/")
        if not kinds:
            return None
        if "tele" in kinds and ("stat" not in kinds or suffix.upper() in TELE_KINDS):
            return (*kinds["tele"], "tele", suffix)
        return (*kinds["stat"], "stat", suffix)

    def _on_disconnect(self, client, userdata, *args, **kwargs):
        self.mqtt_connected = False
        self.logger.warning("MQTT disconnected (will auto-reconnect)")

    def _on_message(self, client, userdata, msg):
        try:
            self._process_message(msg.topic, msg.payload)
        except Exception:
            self.logger.exception(f"MQTT message handling failed for {msg.topic}")

    # --------------------------------------------------------
    # Topic dispatch
    # --------------------------------------------------------

    def _process_message(self, topic, payload_bytes):
        try:
            payload = payload_bytes.decode("utf-8")
        except UnicodeDecodeError:
            self.logger.debug(f"Non-UTF8 payload on {topic}, skipping")
            return

        if self.log_raw:
            self.logger.debug(f"MQTT << {topic}  {payload[:300]}")

        parts = topic.split("/")

        # Tasmota native discovery: tasmota/discovery/<MAC>/{config|sensors}
        if len(parts) == 4 and parts[0] == "tasmota" and parts[1] == "discovery":
            mac = normalise_mac(parts[2])
            kind = parts[3]
            self._handle_discovery(mac, kind, payload)
            return

        # A known device's own topics, whatever its FullTopic and prefixes.
        routed = self._route_topic(topic)
        if routed:
            mac, topic_name, kind, suffix = routed
            if kind == "tele":
                self._handle_tele(topic_name, suffix, payload, mac=mac)
            else:
                self._handle_stat(topic_name, suffix, payload, mac=mac)
            return

        # Not a known device's topic: read it as Tasmota's default layout,
        # <prefix>/<topic>/<kind>. Tasmota lets a Topic hold "/" (MakeValidMqtt
        # only replaces "+", "#" and spaces), so the topic is every level
        # between the prefix and the last one. Before 0.9.0 only the second
        # level was taken, so "tele/kitchen/plug/STATE" was read as a device
        # called "kitchen" sending "plug".
        if len(parts) >= 3 and parts[0] in (PREFIX_TELE, PREFIX_STAT) and parts[-1]:
            topic_name = "/".join(parts[1:-1])
            if parts[0] == PREFIX_TELE:
                self._handle_tele(topic_name, parts[-1], payload)
            else:
                self._handle_stat(topic_name, parts[-1], payload)
            return

    # --------------------------------------------------------
    # Discovery handling
    # --------------------------------------------------------

    def _handle_discovery(self, mac, kind, payload):
        if not mac:
            return
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            self.logger.warning(f"Discovery {kind} for {mac}: non-JSON payload")
            return

        entry = self.discovery_cache.setdefault(mac, {})
        first_config = "config" not in entry and kind == "config"
        entry[kind] = data

        if first_config:
            self.logger.info(
                f"Discovered Tasmota device {mac}: "
                f"{data.get('dn', '?')} ({data.get('md', '?')} fw {data.get('sw', '?')})"
            )
            if mac not in self.devices_by_mac:
                self._fire_event("newDeviceDiscovered", mac)

        # A device Indigo already has is refreshed whatever the auto-create
        # setting (a new topic or layout is followed); only making a new one
        # needs it. Before 0.9.0 the refresh sat behind it.
        if "config" in entry:
            self._auto_create_or_update_device(mac)

    def _detect_device_type(self, config, sensors):
        """Map discovery payload to Indigo deviceTypeId. Returns (type_id, channel).

        Single-channel devices return channel=1 (or the first non-zero rl[]).
        Multi-channel devices return type for the FIRST channel; the caller is
        responsible for spawning sibling devices for channels 2..N.
        """
        sht = config.get("sht", []) or []
        if any(sht):
            return ("tasmotaShutter", 1)

        lt_st = config.get("lt_st", 0)
        if lt_st >= LIGHT_DIMMER:
            return ("tasmotaLight", 1)

        rl = config.get("rl", []) or []
        relays_present = [i + 1 for i, v in enumerate(rl) if v]
        has_energy = bool(sensors and "sn" in sensors and "ENERGY" in sensors["sn"])

        if relays_present:
            # Only the first-channel device carries energy states. Sibling
            # channels created later are plain tasmotaRelay regardless of
            # whether the parent monitors energy.
            if has_energy:
                return ("tasmotaEnergyPlug", relays_present[0])
            return ("tasmotaRelay", relays_present[0])

        # No relays, no light - buttons-only or sensor-only
        btn = config.get("btn", []) or []
        if any(btn):
            return ("tasmotaButton", 1)

        return ("tasmotaSensor", 0)

    def _relay_channels(self, config):
        """Return list of channel numbers (1..N) that have an active relay."""
        rl = config.get("rl", []) or []
        return [i + 1 for i, v in enumerate(rl) if v]

    def _sibling_address(self, base_mac, channel):
        """Address scheme:
           - channel 0 (sensor-only) keeps the bare MAC
           - channel 1 (primary / single-relay) keeps the bare MAC
           - channels 2+ get MAC-N suffix to be unique per Indigo device
        """
        if channel <= 1:
            return base_mac
        return f"{base_mac}-{channel}"

    def _sibling_name(self, base_name, channel, total_channels):
        """Naming scheme for sibling devices."""
        if total_channels <= 1:
            return base_name
        return f"{base_name} - Ch {channel}"

    def _auto_create_or_update_device(self, mac):
        entry = self.discovery_cache.get(mac, {})
        config = entry.get("config")
        sensors = entry.get("sensors", {})
        if not config:
            return

        existing = self._find_device_by_address(mac)
        if existing:
            # IMPORTANT: do not touch folderId on existing devices. The folder
            # is the user's choice once they organise devices into rooms.
            # _refresh_device_props only updates model/firmware/ip/subModel.
            self.devices_by_mac[mac] = existing
            # Every channel of a multi-relay board shares the board's topics,
            # so each one is refreshed, not just channel 1.
            for dev in self._all_siblings_for_mac(mac) or [existing]:
                self._refresh_device_props(dev, config, sensors)
            self._rebuild_topic_routes()
            self._sync_subscriptions()
            return

        # Only auto-create once we have BOTH config and sensors - they arrive
        # back-to-back on broker connect but order isn't guaranteed, and the
        # sensors payload determines whether a relay becomes a tasmotaEnergyPlug.
        if not self.auto_create or "sensors" not in entry:
            return
        type_id, channel = self._detect_device_type(config, sensors)
        base_name = config.get("dn") or config.get("hn") or f"Tasmota {mac[-6:]}"
        if type_id == "tasmotaLight":
            self._create_light_devices(mac, base_name, config, sensors)
            return
        channels  = self._relay_channels(config) if type_id in RELAY_TYPES else [channel]
        total     = len(channels)

        for n in channels:
            # Channel 1 keeps the primary type (may be tasmotaEnergyPlug);
            # additional channels are always plain tasmotaRelay since
            # ENERGY metering is per-device not per-channel in Tasmota.
            ch_type    = type_id if n == channels[0] else "tasmotaRelay"
            ch_address = self._sibling_address(mac, n)
            ch_name    = self._sibling_name(base_name, n, total)
            self._create_one_device(
                mac=mac, address=ch_address, name=ch_name, channel=n,
                type_id=ch_type, config=config, sensors=sensors,
            )

    def _create_light_devices(self, mac, base_name, config, sensors):
        """A light and whatever shares its board. The light (or the colour
        half of a split one) keeps the bare MAC; the white half of a split
        light and every plain relay get MAC-N, N being their POWER channel.

        Before 0.9.0 a light was always made on channel 1 and
        sent plain POWER, which on a board with a relay before it switched
        the relay; the relay itself was never made, and a split light's white
        half had no device, so its POWER2 landed on the light's own on/off."""
        layout = light_layout(config) or [(1, "whole", _as_int(config.get("lt_st"), 1))]
        for i, (ch, part, _subtype) in enumerate(layout):
            if i == 0:
                address, name = mac, base_name
            elif part == "white":
                address, name = f"{mac}-{ch}", f"{base_name} - White"
            else:
                address, name = f"{mac}-{ch}", f"{base_name} - Channel {ch}"
            self._create_one_device(
                mac=mac, address=address, name=name, channel=ch,
                type_id="tasmotaLight", config=config, sensors=sensors,
            )
        owned = {ch for ch, _part, _subtype in layout}
        for ch in relay_channels_of(config):
            if ch in owned:
                continue   # the light's own channel: one device drives POWERn
            self._create_one_device(
                mac=mac, address=f"{mac}-{ch}", name=f"{base_name} - Relay {ch}",
                channel=ch, type_id="tasmotaRelay", config=config, sensors=sensors,
            )

    def _create_one_device(self, mac, address, name, channel, type_id, config, sensors):
        """Create a single Indigo device. mac is used as the routing key
        (always the bare MAC); address is what Indigo stores (MAC for ch1,
        MAC-N for siblings).
        """
        props = {
            "address":   address,
            "topic":     config.get("t", ""),
            "channel":   str(channel),
            "ip":        config.get("ip", ""),
            "model":     config.get("md", ""),
            "firmware":  config.get("sw", ""),
        }
        props.update(topic_props(config))
        props.update(text_props(config))
        if type_id == "tasmotaEnergyPlug":
            props["SupportsEnergyMeter"]         = True
            props["SupportsEnergyMeterCurPower"] = True
        if type_id == "tasmotaLight":
            layout = light_layout(config)
            entry  = next((e for e in layout if e[0] == _as_int(channel, -1)), None)
            props.update(self._light_props(config, entry if channel else (layout[0] if layout else None)))
        if type_id == "tasmotaSensor" and sensors.get("sn"):
            props["sensorTypes"] = ", ".join(k for k in sensors["sn"].keys() if k != "Time")

        try:
            folder_id = self._ensure_device_folder(DEVICE_FOLDER_NAME)
            dev = indigo.device.create(
                protocol=indigo.kProtocol.Plugin,
                pluginId=self.pluginId,
                address=address,
                name=name,
                deviceTypeId=type_id,
                props=props,
                folder=folder_id,
            )
            ip    = config.get("ip", "")
            model = config.get("md", "")
            sub   = f"{ip} - {model}" if ip and model else (ip or model)
            if sub:
                dev.subModel = sub
                dev.replaceOnServer()
            # Cache by bare MAC for routing - all sibling channels live under
            # the same MAC key; lookup-by-topic+channel happens in handlers.
            self.devices_by_mac.setdefault(mac, dev)
            self.logger.info(
                f"Created Indigo device: {dev.name} (type={type_id}, "
                f"address={address}, ch={channel}) in folder '{DEVICE_FOLDER_NAME}'"
            )
            for note in unproven_notes(dev.name, type_id, props):
                self.logger.info(note)
        except Exception:
            self.logger.exception(f"Failed to create Indigo device for address {address}")
            return
        self._rebuild_topic_routes()
        self._sync_subscriptions()

    @staticmethod
    def _light_props(config, entry):
        """A light's props from its discovery config: its POWER channel, which
        part of the light it is, its subtype, whether colour and white are
        linked, and Indigo's colour props. entry is the part's light_layout
        entry (channel, part, subtype); {} when it is None."""
        if entry is None:
            return {}
        ch, part, subtype = entry
        linked = _as_int(config.get("lk"), 1) != 0
        props = {"channel": str(ch), "lightPart": part,
                 "lightSubtype": str(subtype), "lightLinked": linked}
        props.update(light_capability_props(subtype, config.get("so"), linked))
        return props

    def _warn_layout_changed(self, dev):
        """One warning per device, per run, that its board's light layout no
        longer matches it."""
        warned = self.__dict__.setdefault("_layout_warned", set())
        if dev.id in warned:
            return
        warned.add(dev.id)
        self.logger.warning(
            f"{dev.name}: the board's light layout has changed, so this device "
            f"no longer matches it and has been left as it is. Delete it and "
            f"its siblings and let the plugin make them again.")

    def _refresh_device_props(self, dev, config, sensors):
        """Update props from the latest discovery: model, firmware and IP, the
        topic and the FullTopic, prefixes and host name its topics are built
        from, and a light's colour props. Keeps subModel (the line shown in
        the device list) in sync too.

        Before 0.9.0 the topic was never refreshed, so a device whose Topic was
        changed on the device itself stopped working in Indigo; and a light
        made by an older version never got the colour props it needed."""
        props = dict(dev.pluginProps)
        wanted = {}
        for src_key, prop_key in (("md", "model"), ("sw", "firmware"), ("ip", "ip"), ("t", "topic")):
            val = config.get(src_key, "")
            if val:
                wanted[prop_key] = val
        wanted.update(topic_props(config))
        wanted.update(text_props(config))
        if dev.deviceTypeId == "tasmotaLight":
            # The bare-MAC light is the first light on the board; a MAC-N one
            # is the light on channel N (the white half of a split light). A
            # device never changes kind here: when the board's layout no
            # longer has the part this device is, it is left as it is.
            address = props.get("address") or dev.address or ""
            suffix  = address.split("-", 1)[1] if "-" in address else None
            entry   = light_entry_for(config, props, suffix)
            if entry is None:
                self._warn_layout_changed(dev)
            else:
                wanted.update(self._light_props(config, entry))
        changed = False
        for key, val in wanted.items():
            if not same_prop(key, props.get(key), val):
                props[key] = val
                changed = True
        if changed:
            dev.replacePluginPropsOnServer(props)

        ip    = config.get("ip", "")
        model = config.get("md", "")
        sub   = f"{ip} - {model}" if ip and model else (ip or model)
        if sub and dev.subModel != sub:
            dev.subModel = sub
            dev.replaceOnServer()

    def _find_device_by_address(self, mac):
        for dev in indigo.devices.iter("self"):
            if dev.address == mac:
                return dev
        return None

    def _ensure_device_folder(self, name):
        """Return id of named device folder, creating it if absent."""
        for folder in indigo.devices.folders:
            if folder.name == name:
                return folder.id
        new_folder = indigo.devices.folder.create(name)
        self.logger.info(f"Created device folder: '{name}'")
        return new_folder.id

    # --------------------------------------------------------
    # Telemetry handling
    # --------------------------------------------------------

    def _handle_tele(self, topic_name, kind, payload, mac=None):
        """A telemetry report. mac is set when the topic was matched to a known
        device's own topics; otherwise the device is found by its topic name."""
        dev = self._primary_device(mac=mac, topic_name=topic_name)
        if not dev:
            return

        kind = kind.upper()
        if kind == "LWT":
            self._handle_lwt(dev, payload)
        elif kind == "STATE":
            self._handle_state(dev, payload)
        elif kind == "SENSOR":
            self._handle_sensor(dev, payload)

    def _handle_stat(self, topic_name, kind, payload, mac=None):
        """A status message: a relay's POWER, a command's RESULT or a Status
        reply. mac as for _handle_tele."""
        primary = self._primary_device(mac=mac, topic_name=topic_name)
        if not primary:
            return
        kind_u = kind.upper()
        if kind_u.startswith("POWER"):
            # Plain "ON"/"OFF" - relay state change. POWER (no number) is
            # channel 1; POWER1..POWER8 are explicit channel numbers.
            channel = 1
            suffix = kind_u[5:]
            if suffix and suffix.isdigit():
                channel = int(suffix)
            # With SetOption4 1 this topic first carries the JSON reply,
            # {"POWER":"ON"}, then (unless SetOption90 1) the plain word
            # (mqtt.ino MqttPublishPowerState). Before 0.9.0 the JSON read as
            # off, and with SetOption90 1 nothing else followed to correct it.
            if payload.lstrip().startswith("{"):
                try:
                    data = json.loads(payload)
                except json.JSONDecodeError:
                    data = None
                if isinstance(data, dict):
                    self._apply_power_keys(primary, data)
                    self._apply_to_lights(primary, data)
                return
            dev = self._sibling_for_channel(primary, channel)
            if dev:
                # In the device's own words (StateText): before 0.9.0's
                # second change anything but "ON" read as off.
                on = power_state(payload, dev.pluginProps)
                if on is None:
                    self.logger.debug(f"{dev.name}: {kind} '{payload.strip()}' is neither on nor off")
                else:
                    self._update_relay_state(dev, on)
            return

        # Non-POWER stat messages go to the primary (channel 1) device
        dev = primary
        if kind_u.startswith("STATUS"):
            # The reply to "Status 0" (Request Status Update). Current Tasmota
            # sends it as one STATUS0 message; older firmware sends STATUS,
            # STATUS1 .. STATUS11 separately. Either way the regular report's
            # contents are under StatusSTS and the sensor readings under
            # StatusSNS, so they go through the same code as tele/STATE and
            # tele/SENSOR. Before 0.8.0 the reply was never read.
            try:
                data = json.loads(payload)
            except json.JSONDecodeError:
                return
            if not isinstance(data, dict):
                return
            if isinstance(data.get("StatusSTS"), dict):
                self._apply_state(dev, data["StatusSTS"])
            if isinstance(data.get("StatusSNS"), dict):
                self._apply_sensor(dev, data["StatusSNS"])
            return

        # A command's reply. It comes on RESULT, or with SetOption4 1 on a
        # topic named after the command (stat/<topic>/COLOR2, .../DIMMER), so
        # any JSON object here is read the same way.
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            return
        if isinstance(data, dict):
            self._handle_result(dev, data)

    def _siblings(self, dev):
        """Every Indigo device for the same physical Tasmota device: by MAC
        where the device has one, else by topic."""
        bare_mac = self._bare_mac(dev)
        if bare_mac:
            return self._all_siblings_for_mac(bare_mac) or [dev]
        topic_name = dev.pluginProps.get("topic", "")
        return self._all_siblings_for_topic(topic_name) if topic_name else [dev]

    def _sibling_for_channel(self, dev, channel):
        """The sibling of dev that drives relay channel n, or None."""
        target_ch = str(channel)
        for sibling in self._siblings(dev):
            if sibling.pluginProps.get("channel", "1") == target_ch:
                return sibling
        return None

    def _primary_device(self, mac=None, topic_name=None):
        """The channel-1 (or only) Indigo device for a MAC or a topic name.

        Before 0.9.0 a topic lookup returned whichever sibling it met first,
        so on a two-relay board that measures power the energy readings could
        land on channel 2, a plain relay, and be dropped."""
        if mac:
            candidates = self._all_siblings_for_mac(mac)
        elif topic_name:
            candidates = self._all_siblings_for_topic(topic_name)
        else:
            return None
        for dev in candidates:
            if "-" not in (dev.pluginProps.get("address") or dev.address or ""):
                return dev
        return candidates[0] if candidates else None

    def _bare_mac(self, dev):
        """Return the bare MAC address with any '-N' sibling suffix stripped.
        Multi-relay siblings store addresses like 'MAC-2', 'MAC-3'; this gives
        the physical-device identifier shared across all siblings."""
        addr = dev.pluginProps.get("address", "") or (dev.address or "")
        return addr.split("-")[0]

    def _all_siblings_for_topic(self, topic_name):
        """Return every Indigo device that shares this Tasmota topic
        (channel-1 plus all multi-relay siblings)."""
        return [
            d for d in indigo.devices.iter("self")
            if d.pluginProps.get("topic") == topic_name
        ]

    def _all_siblings_for_mac(self, bare_mac):
        """Return every device whose bare MAC matches the given MAC."""
        if not bare_mac:
            return []
        return [
            d for d in indigo.devices.iter("self")
            if self._bare_mac(d) == bare_mac
        ]

    def _handle_lwt(self, dev, payload):
        """LWT messages affect the whole physical device. Update availability
        on every Indigo sibling that shares the same MQTT topic, and fire
        the trigger with the bare MAC so user filters match."""
        # In the device's own words (discovery ofln/onln), kept as Online or
        # Offline. Before 0.9.0 anything but "Online" read as
        # offline, including the empty payload that clears a retained LWT.
        availability = lwt_state(payload, dev.pluginProps)
        bare_mac     = self._bare_mac(dev)
        if availability is None:
            self.logger.debug(f"{dev.name}: LWT '{payload.strip()}' is neither online nor offline, ignored")
            return

        for sibling in self._siblings(dev):
            try:
                sibling.updateStateOnServer("availability", availability)
            except Exception as exc:
                self.logger.debug(f"availability write failed on {sibling.name}: {exc}")

        if bare_mac:
            if availability == "Online":
                self.last_seen[bare_mac] = time.time()
                self._fire_event("deviceOnline", bare_mac)
            else:
                self._fire_event("deviceOffline", bare_mac)

    def _handle_state(self, dev, payload):
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            return
        if isinstance(data, dict):
            self._apply_state(dev, data)

    def _apply_power_keys(self, dev, data):
        """POWER and POWER1..POWERn keys of a report, each to the device on
        that channel. For single-channel devices, the channel-1 sibling IS
        the primary so this just updates `dev` itself."""
        for key, val in data.items():
            if not key.startswith("POWER"):
                continue
            suffix = key[5:]
            channel = int(suffix) if suffix.isdigit() else 1
            # Only the device on that channel. Before 0.9.0 a
            # channel with no device of its own (a split light's white half)
            # fell back to dev and set the light's on/off.
            sibling = self._sibling_for_channel(dev, channel)
            if not sibling:
                self.logger.debug(f"{dev.name}: no device for {key}, ignored")
                continue
            on = power_state(val, sibling.pluginProps)
            if on is None:
                self.logger.debug(f"{sibling.name}: {key} '{val}' is neither on nor off")
                continue
            self._update_relay_state(sibling, on)

    def _apply_state(self, dev, data):
        """Apply a STATE report: tele/<topic>/STATE, or StatusSTS in a Status reply."""
        bare_mac = self._bare_mac(dev)
        if bare_mac:
            self.last_seen[bare_mac] = time.time()

        self._apply_power_keys(dev, data)

        # Wi-Fi diagnostics
        wifi = data.get("Wifi", {})
        if "RSSI" in wifi:
            dev.updateStateOnServer("rssi", int(wifi["RSSI"]))
        if "Signal" in wifi:
            dev.updateStateOnServer("signal", int(wifi["Signal"]))
        if "Uptime" in data:
            dev.updateStateOnServer("uptime", data["Uptime"])
        if "RestartReason" in data:
            dev.updateStateOnServer("restartReason", data["RestartReason"])
        dev.updateStateOnServer("lastSeen", data.get("Time", datetime.now().isoformat()))

        # A light's STATE carries its Dimmer / Color / CT / White too, for
        # every light on the board (both halves of a split one).
        self._apply_to_lights(dev, data)

    def _handle_sensor(self, dev, payload):
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            return
        if isinstance(data, dict):
            self._apply_sensor(dev, data)

    def _apply_sensor(self, dev, data):
        """Apply a SENSOR report: tele/<topic>/SENSOR, or StatusSNS in a Status reply."""
        bare_mac = self._bare_mac(dev)
        if bare_mac:
            self.last_seen[bare_mac] = time.time()

        energy = data.get("ENERGY")
        if energy and dev.deviceTypeId == "tasmotaEnergyPlug":
            updates = []
            if "Power" in energy:         updates.append({"key": "curEnergyLevel",   "value": float(energy["Power"]),         "uiValue": f"{energy['Power']} W"})
            if "Total" in energy:         updates.append({"key": "accumEnergyTotal", "value": float(energy["Total"]),         "uiValue": f"{energy['Total']:.3f} kWh"})
            if "Voltage" in energy:       updates.append({"key": "voltage",          "value": float(energy["Voltage"])})
            if "Current" in energy:       updates.append({"key": "current",          "value": float(energy["Current"])})
            if "ApparentPower" in energy: updates.append({"key": "apparentPower",    "value": float(energy["ApparentPower"])})
            if "ReactivePower" in energy: updates.append({"key": "reactivePower",    "value": float(energy["ReactivePower"])})
            if "Factor" in energy:        updates.append({"key": "powerFactor",      "value": float(energy["Factor"])})
            if "Today" in energy:         updates.append({"key": "energyToday",      "value": float(energy["Today"])})
            if "Yesterday" in energy:     updates.append({"key": "energyYesterday",  "value": float(energy["Yesterday"])})
            if updates:
                dev.updateStatesOnServer(updates)

        # Dynamic capture of any other sensors. Tasmota publishes sensor
        # readings under named keys at the top level of the SENSOR payload:
        #   "DS18B20-1": {"Id":"...", "Temperature": 21.4}
        #   "BME280":    {"Temperature": 22.1, "Humidity": 55, "Pressure": 1013}
        #   "AM2301":    {"Temperature": 21.0, "Humidity": 48, "DewPoint": 9.9}
        # We flatten each into camelCase state IDs (bme280Temperature,
        # bme280Humidity, etc.) and use a declare-then-write cycle so the
        # very first message's values land too.
        skip_top_level = {"Time", "TempUnit", "PressureUnit", "ENERGY"}
        pending = []      # [(state_id, value), ...]
        for sensor_name, sub_payload in data.items():
            if sensor_name in skip_top_level or not isinstance(sub_payload, dict):
                continue
            for field_name, val in sub_payload.items():
                if field_name in ("Id", "Type"):
                    continue
                state_id = sensor_state_id(sensor_name, field_name)
                if not state_id:
                    continue
                pending.append((state_id, val))

        # Declare-before-write: find unknown state IDs, register them via
        # stateListOrDisplayStateIdChanged, re-fetch device, then write.
        # Without this, the first message that introduces a state would lose
        # its values (write fails with 'state not defined', we'd then declare
        # but never retry the write).
        unknown = [sid for sid, _ in pending if sid not in dev.states]
        if unknown:
            self._refresh_state_list_for_new_states(dev, unknown)
            dev = indigo.devices[dev.id]   # re-fetch with updated state list

        for state_id, val in pending:
            self._capture_dynamic_state(dev, state_id, val, [])

    def _handle_result(self, dev, data):
        """Parse a stat/<topic>/RESULT JSON payload.

        Tasmota sends a wide variety of RESULT shapes here. We handle the
        main ones explicitly and let the rest fall through unhandled.
        """
        # Button events: {"Button1":{"Action":"SINGLE"}} (SetOption73 1), or
        # the flat {"Button1":"SINGLE"}. Before 0.8.0 only the flat shape was
        # read, so the documented one reached lastAction and the trigger's
        # Action filter as the text of a whole dictionary.
        for button_num, action in parse_button_events(data):
            self._fire_button_event(dev, button_num, action)

        # {"POWER":"ON"} - with SetOption90 1 the plain stat/<topic>/POWER
        # is never sent, so this is the only word of a switch from Indigo.
        self._apply_power_keys(dev, data)
        self._apply_to_lights(dev, data)

        # Shutter position: {"Shutter1":{"Position":50, "Direction":0, ...}}
        for k, v in data.items():
            if k.startswith("Shutter") and isinstance(v, dict) and dev.deviceTypeId == "tasmotaShutter":
                if "Position" in v:
                    try:
                        dev.updateStateOnServer("brightnessLevel", int(v["Position"]))
                    except (TypeError, ValueError):
                        pass
                if "Direction" in v:
                    direction_map = {-1: "closing", 0: "stopped", 1: "opening"}
                    try:
                        dev.updateStateOnServer("direction", direction_map.get(int(v["Direction"]), str(v["Direction"])))
                    except (TypeError, ValueError):
                        pass

    def _apply_to_lights(self, dev, data):
        """Light fields from a board's report to every light on the board."""
        for light in self._siblings(dev):
            if light.deviceTypeId == "tasmotaLight":
                self._apply_light_fields(light, data)

    def _apply_light_fields(self, dev, data):
        """Brightness, colour and colour mode from a light's RESULT or STATE.
        The halves of a split light read their own Dimmer1 or Dimmer2."""
        props  = dev.pluginProps
        part   = props.get("lightPart") or "whole"
        linked = _as_bool(props.get("lightLinked"), True)
        # Dimmer: {"POWER":"ON","Dimmer":50}; split: Dimmer1 and Dimmer2;
        # SetOption68: Channeln
        dimmer_key = light_props_dimmer_key(props)
        if dimmer_key in data:
            try:
                level = int(data[dimmer_key])
                dev.updateStateOnServer("brightnessLevel", max(0, min(100, level)))
            except (TypeError, ValueError):
                pass

        # CT (mireds): {"CT": 300}. Not the colour half's to show.
        if "CT" in data and part != "rgb":
            try:
                dev.updateStateOnServer("colorTemp", int(data["CT"]))
            except (TypeError, ValueError):
                pass

        # HSBColor: "0,100,100". Before 0.9.0 the Color value ("FF8000") was
        # written here too, so this state held two different kinds of text.
        if "HSBColor" in data and part != "white":
            dev.updateStateOnServer("hsbColor", str(data["HSBColor"]))

        # Colour mode, declared since the first version and never written
        # until 0.8.0. Only written when the report says something.
        if any(k in data for k in _LIGHT_KEYS):
            mode = light_colour_mode(props.get("lightSubtype"), data, linked)
            if mode:
                dev.updateStateOnServer("colorMode", mode)

        # Indigo's own colour states (redLevel ... whiteTemperature), which
        # its colour picker shows. Indigo gives a device only the ones its
        # Supports* props allow, so only those present are written.
        levels = light_colour_levels(props.get("lightSubtype"), data, linked)
        updates = [{"key": k, "value": v} for k, v in levels.items() if k in dev.states]
        if updates:
            dev.updateStatesOnServer(updates)

    def _fire_button_event(self, dev, button_num, action):
        """Update device button states and fire buttonPressed triggers.

        State writes (lastButton, lastAction, pressCount) only apply to
        tasmotaButton-type devices. For devices that have buttons in addition
        to a primary relay (e.g. Sonoff Basic), we skip the state writes
        since those states aren't declared, but still fire the trigger so
        user automation works.
        """
        if dev.deviceTypeId == "tasmotaButton":
            try:
                count = int(dev.states.get("pressCount", 0) or 0) + 1
            except (TypeError, ValueError):
                count = 1
            try:
                dev.updateStatesOnServer([
                    {"key": "lastButton",  "value": button_num},
                    {"key": "lastAction",  "value": action},
                    {"key": "pressCount",  "value": count},
                ])
            except Exception as exc:
                self.logger.debug(f"Button state write on {dev.name} failed: {exc}")
        self.logger.debug(f"{dev.name}: Button{button_num} {action}")

        # Fire matching triggers regardless of device type
        bare_mac = self._bare_mac(dev)
        for trigger in self.event_triggers.values():
            if trigger.pluginTypeId != "buttonPressed":
                continue
            tprops    = trigger.pluginProps
            t_mac     = (tprops.get("targetAddress") or "").strip()
            t_btn_str = (tprops.get("targetButton")  or "").strip()
            t_action  = (tprops.get("targetAction")  or "").strip()
            if t_mac and normalise_mac(t_mac) != bare_mac:
                continue
            if t_btn_str:
                try:
                    if int(t_btn_str) != button_num:
                        continue
                except ValueError:
                    continue
            if t_action and t_action.upper() != action:
                continue
            indigo.trigger.execute(trigger)

    def _update_relay_state(self, dev, on_state):
        if dev.deviceTypeId in RELAY_TYPES:
            dev.updateStateOnServer("onOffState", on_state)
        elif dev.deviceTypeId == "tasmotaLight":
            dev.updateStateOnServer("onOffState", on_state)

    # --------------------------------------------------------
    # Dynamic state declaration (z2mbridge v1.7 pattern)
    # --------------------------------------------------------
    # Any unhandled sensor field becomes a custom state on the device, so
    # exotic Tasmota sensor combinations work without code changes.

    def _capture_dynamic_state(self, dev, state_id, value, new_states):
        """Write a dynamic state. If state didn't exist before, append to
        new_states so the caller can refresh the device's state list."""
        seen_key = "seenDynamicKeys"
        seen = (dev.pluginProps.get(seen_key) or "").split(",")
        is_new = state_id not in dev.states and state_id not in seen
        try:
            if isinstance(value, bool):
                dev.updateStateOnServer(state_id, bool(value))
            elif isinstance(value, int):
                dev.updateStateOnServer(state_id, int(value))
            elif isinstance(value, float):
                dev.updateStateOnServer(state_id, float(value))
            elif isinstance(value, (dict, list)):
                dev.updateStateOnServer(state_id, json.dumps(value))
            elif value is None:
                dev.updateStateOnServer(state_id, "")
            else:
                dev.updateStateOnServer(state_id, str(value))
            if is_new:
                new_states.append(state_id)
        except Exception as exc:
            # State not declared yet - record so we can refresh state list
            if "not defined" in str(exc).lower():
                new_states.append(state_id)
            else:
                self.logger.debug(f"Failed to set {state_id}={value!r} on {dev.name}: {exc}")

    def _refresh_state_list_for_new_states(self, dev, new_states):
        """Persist newly-seen state IDs in pluginProps and ask Indigo to
        refresh the device's state list so they become visible."""
        seen_key = "seenDynamicKeys"
        existing = set((dev.pluginProps.get(seen_key) or "").split(","))
        existing.discard("")
        updated = existing | set(new_states)
        if updated == existing:
            return
        props = dict(dev.pluginProps)
        props[seen_key] = ",".join(sorted(updated))
        try:
            dev.replacePluginPropsOnServer(props)
            dev.stateListOrDisplayStateIdChanged()
        except Exception as exc:
            self.logger.debug(f"State-list refresh on {dev.name} failed: {exc}")

    def getDeviceStateList(self, dev):
        """Override to advertise dynamically-captured states to Indigo so
        they appear in the device's Custom States panel and trigger menus.

        IMPORTANT: PluginBase.getDeviceStateList returns a LIVE reference,
        not a copy - mutating it corrupts the parser cache. Always copy.
        """
        state_list = list(indigo.PluginBase.getDeviceStateList(self, dev) or [])
        seen = (dev.pluginProps.get("seenDynamicKeys") or "").split(",")
        already_declared = {s.get("Key") for s in state_list if isinstance(s, dict)}
        for state_id in seen:
            if not state_id or state_id in already_declared:
                continue
            # Default to String type - actual value coercion happens at write.
            # Number/Integer-typed states would be nicer for triggers but we
            # don't always know the type up front. String works for everything.
            state_list.append(
                self.getDeviceStateDictForStringType(state_id, state_id, state_id)
            )
        return state_list

    # --------------------------------------------------------
    # Outbound commands
    # --------------------------------------------------------

    def _publish_command(self, dev, command, payload=""):
        if not self.mqtt_connected or not self.mqtt_client:
            self.logger.warning(f"MQTT not connected - dropping cmd {command} for {dev.name}")
            return
        props = dev.pluginProps
        full_topic = props.get("fullTopic") or DEFAULT_FULLTOPIC
        if "%topic%" in full_topic and not props.get("topic", ""):
            self.logger.warning(f"No MQTT topic on {dev.name} - cannot send command")
            return
        # Built from the FullTopic and prefixes the device announced. Before
        # 0.9.0 this was always cmnd/<topic>/, so a device with its own
        # FullTopic or prefixes could never be switched.
        full = device_topic_bases(props)["cmnd"] + command
        self.mqtt_client.publish(full, payload)
        self.logger.debug(f"MQTT >> {full}  {payload}")

    # --------------------------------------------------------
    # Device lifecycle
    # --------------------------------------------------------

    def deviceStartComm(self, dev):
        mac = dev.pluginProps.get("address", "")
        if mac:
            self.devices_by_mac[mac] = dev
        # Force state-list refresh in case we added states retroactively
        dev.stateListOrDisplayStateIdChanged()
        self._rebuild_topic_routes()
        self._sync_subscriptions()
        self.logger.debug(f"deviceStartComm: {dev.name} (MAC {mac})")

    def deviceStopComm(self, dev):
        mac = dev.pluginProps.get("address", "")
        if mac and mac in self.devices_by_mac:
            del self.devices_by_mac[mac]
        # Indigo calls this when a device is disabled or deleted (after
        # deviceDeleted), when the device may still be listed as enabled.
        self._rebuild_topic_routes(exclude_id=dev.id)
        self._sync_subscriptions()
        self.logger.debug(f"deviceStopComm: {dev.name}")

    @staticmethod
    def didDeviceCommPropertyChange(oldDevice, newDevice):
        """Restart comm only for props that affect MQTT routing or action dispatch.

        `topic` is the device's MQTT topic root; `channel` selects which relay
        on multi-channel devices; `shutterIndex` picks the shutter on
        roller-shutter firmware. `address` (MAC), `ip`, `model`, `firmware`
        are display-only metadata refreshed from the discovery payload — not
        connection-defining, so cosmetic changes shouldn't cycle comm.
        """
        keys = ("topic", "channel", "shutterIndex")
        return any(oldDevice.pluginProps.get(k) != newDevice.pluginProps.get(k) for k in keys)

    # --------------------------------------------------------
    # Indigo native control callbacks (relay/dimmer)
    # --------------------------------------------------------

    def actionControlSensor(self, action, dev):
        # tasmotaSensor + tasmotaButton are type="sensor"; without this a Send Status Request
        # logs "plugin does not define method actionControlSensor" and drops the action.
        if action.sensorAction == indigo.kSensorAction.RequestStatus:
            self._publish_command(dev, "Status", "0")
        else:
            self.logger.warning(f"{dev.name}: unsupported sensor action {action.sensorAction}")

    def actionControlDevice(self, action, dev):
        """Single dispatcher for relay AND dimmer AND shutter actions.

        Indigo's canonical SDK uses ONE actionControlDevice method for all
        device-control callbacks (TurnOn / TurnOff / Toggle / SetBrightness /
        BrightenBy / DimBy). A separate `actionControlDimmer` method is NOT
        in the modern SDK and is silently ignored - we used to have one,
        which meant tasmotaLight dimmer commands no-op'd. Merged here.
        See feedback_indigo_action_control_device_single_dispatcher memory.
        """
        channel = dev.pluginProps.get("channel", "1")
        cmd_power = "POWER" if channel == "1" else f"POWER{channel}"
        da = action.deviceAction

        # ----- Relay / Energy plug -----
        if dev.deviceTypeId in RELAY_TYPES:
            if da == indigo.kDeviceAction.TurnOn:
                self._publish_command(dev, cmd_power, "ON")
            elif da == indigo.kDeviceAction.TurnOff:
                self._publish_command(dev, cmd_power, "OFF")
            elif da == indigo.kDeviceAction.Toggle:
                self._publish_command(dev, cmd_power, "TOGGLE")
            else:
                self.logger.debug(f"Unhandled relay action {da} on {dev.name}")
            return

        # ----- Light (dimmer / CT / RGB) -----
        if dev.deviceTypeId == "tasmotaLight":
            dimmer_cmd = light_props_dimmer_key(dev.pluginProps)
            if da == indigo.kDeviceAction.TurnOn:
                self._publish_command(dev, cmd_power, "ON")
            elif da == indigo.kDeviceAction.TurnOff:
                self._publish_command(dev, cmd_power, "OFF")
            elif da == indigo.kDeviceAction.Toggle:
                self._publish_command(dev, cmd_power, "TOGGLE")
            elif da == indigo.kDeviceAction.SetBrightness:
                level = int(action.actionValue)
                self._publish_command(dev, dimmer_cmd, str(level))
            elif da in (indigo.kDeviceAction.BrightenBy, indigo.kDeviceAction.DimBy):
                current = dev.brightness or 0
                delta = int(action.actionValue)
                if da == indigo.kDeviceAction.DimBy:
                    delta = -delta
                new_level = max(0, min(100, current + delta))
                self._publish_command(dev, dimmer_cmd, str(new_level))
            elif da == indigo.kDeviceAction.SetColorLevels:
                self._set_colour_levels(dev, action.actionValue)
            else:
                self.logger.debug(f"Unhandled light action {da} on {dev.name}")
            return

        # ----- Shutter -----
        # Indigo's dimmer slider on a tasmotaShutter sets the position 0-100.
        # TurnOn = fully open (ShutterOpenN), TurnOff = fully closed (ShutterCloseN).
        if dev.deviceTypeId == "tasmotaShutter":
            idx = dev.pluginProps.get("shutterIndex", "1")
            if da == indigo.kDeviceAction.TurnOn:
                self._publish_command(dev, f"ShutterOpen{idx}")
            elif da == indigo.kDeviceAction.TurnOff:
                self._publish_command(dev, f"ShutterClose{idx}")
            elif da == indigo.kDeviceAction.SetBrightness:
                level = int(action.actionValue)
                self._publish_command(dev, f"ShutterPosition{idx}", str(level))
            elif da in (indigo.kDeviceAction.BrightenBy, indigo.kDeviceAction.DimBy):
                current = dev.brightness or 0
                delta = int(action.actionValue)
                if da == indigo.kDeviceAction.DimBy:
                    delta = -delta
                new_level = max(0, min(100, current + delta))
                self._publish_command(dev, f"ShutterPosition{idx}", str(new_level))
            else:
                self.logger.debug(f"Unhandled shutter action {da} on {dev.name}")
            return

        self.logger.debug(f"actionControlDevice: no handler for type {dev.deviceTypeId} on {dev.name}")

    def _set_colour_levels(self, dev, action_value):
        """Indigo's colour picker and Set Color Levels action. Before 0.9.0 a
        light said it took colour but this action did nothing at all.

        Nothing is written to the states here: the light replies with its new
        colour, and that reply sets them, so Indigo shows what the light is
        really doing."""
        props = dev.pluginProps
        commands = light_colour_commands(
            props.get("lightSubtype"),
            action_value,
            dev.states,
            linked=_as_bool(props.get("lightLinked"), True),
            keep_white=props.get("lightPart") == "rgb",
        )
        if not commands:
            self.logger.warning(
                f"{dev.name}: this light cannot show the colour asked for "
                f"(Tasmota light subtype {props.get('lightSubtype') or 'unknown'})"
            )
            return
        command, payload = backlog_payload(commands)
        self._publish_command(dev, command, payload)
        self.logger.info(
            f"sent \"{dev.name}\" set colour: "
            + ", ".join(f"{cmd} {arg}" for cmd, arg in commands)
        )

    # --------------------------------------------------------
    # Custom action callbacks (Actions.xml)
    # --------------------------------------------------------

    def actionSendRawCommand(self, action, dev):
        raw = action.props.get("command", "").strip()
        if not raw:
            return
        # Split first word as the Tasmota command, rest as payload
        parts = raw.split(" ", 1)
        cmd = parts[0]
        payload = parts[1] if len(parts) > 1 else ""
        self._publish_command(dev, cmd, payload)

    def actionSetHSBColor(self, action, dev):
        h = _as_int(action.props.get("hue"), 0)
        s = _as_int(action.props.get("saturation"), 100)
        b = _as_int(action.props.get("brightness"), 100)
        self._publish_command(dev, "HSBColor", f"{h},{s},{b}")

    def actionSetColorTemp(self, action, dev):
        m = _as_int(action.props.get("mired"), 300)
        self._publish_command(dev, "CT", str(m))

    def actionShutterOpen(self, action, dev):
        idx = dev.pluginProps.get("shutterIndex", "1")
        self._publish_command(dev, f"ShutterOpen{idx}")

    def actionShutterClose(self, action, dev):
        idx = dev.pluginProps.get("shutterIndex", "1")
        self._publish_command(dev, f"ShutterClose{idx}")

    def actionShutterStop(self, action, dev):
        idx = dev.pluginProps.get("shutterIndex", "1")
        self._publish_command(dev, f"ShutterStop{idx}")

    def actionRequestStatus(self, action, dev):
        self._publish_command(dev, "Status", "0")

    def actionReboot(self, action, dev):
        """Publish cmnd/topic/Restart 1 - device reboots within a second.
        Reconnects to MQTT after ~5-10s. Useful for troubleshooting flaky
        devices or applying a setting change that requires a reboot."""
        self.logger.info(f"{dev.name}: rebooting (cmnd Restart 1)")
        self._publish_command(dev, "Restart", "1")

    # --------------------------------------------------------
    # One-click firmware upgrade
    # --------------------------------------------------------

    def _detect_device_architecture(self, dev):
        """Determine the device's chip family, a key of OTA_URLS ('ESP8266',
        'ESP32', 'ESP32-C3', 'ESP32-S3' ...), or None when the probe fails or
        the chip is not one we know the firmware for. Cached in the 'chip'
        prop so later upgrades skip the HTTP probe.

        Before 0.8.0 every ESP32 was cached as plain 'ESP32' in the 'arch'
        prop and sent the standard ESP32 firmware, which is wrong for a C3 or
        S3. That old cache is only trusted for 'ESP8266', which it got right;
        an old 'ESP32' is probed again.
        """
        cached = dev.pluginProps.get("chip", "")
        if cached in OTA_URLS:
            return cached
        if dev.pluginProps.get("arch", "") == "ESP8266":
            return "ESP8266"

        ip = dev.pluginProps.get("ip", "")
        if not ip:
            return None
        try:
            import requests
            resp = requests.get(
                f"http://{ip}/cm",
                params={"cmnd": "Status 2"},
                timeout=5,
            )
            if resp.status_code != 200:
                return None
            hw = resp.json().get("StatusFWR", {}).get("Hardware", "") or ""
        except Exception as exc:
            self.logger.debug(f"Architecture probe of {ip} failed: {exc}")
            return None
        chip = chip_family(hw)
        if not chip:
            self.logger.warning(
                f"{dev.name}: the device reports its chip as '{hw}', which this "
                "plugin does not know the Tasmota firmware for"
            )
            return None
        props = dict(dev.pluginProps)
        props["chip"] = chip
        dev.replacePluginPropsOnServer(props)
        return chip

    def actionUpgradeFirmware(self, action, dev):
        """Detect ESP architecture, set OTA URL to the matching official
        Tasmota release, and trigger Upgrade 1. The device reboots and
        reconnects to MQTT within ~30-60 seconds.
        """
        ip    = dev.pluginProps.get("ip", "")
        topic = dev.pluginProps.get("topic", "")
        if not topic:
            self.logger.warning(f"{dev.name}: no MQTT topic; cannot trigger upgrade")
            return
        if not ip:
            self.logger.warning(
                f"{dev.name}: no IP recorded; cannot probe architecture for OTA URL"
            )
            return

        arch = self._detect_device_architecture(dev)
        ota_url = OTA_URLS.get(arch or "")
        if not ota_url:
            self.logger.warning(
                f"{dev.name}: not upgraded - could not tell which Tasmota firmware "
                "this chip needs. Upgrade it from its own page with the "
                "Open Firmware Upgrade Page action."
            )
            return

        self.logger.info(
            f"{dev.name}: setting OTA URL to {ota_url} and triggering upgrade ({arch})"
        )
        # Backlog runs multiple commands in sequence. Tasmota will reboot
        # mid-Backlog after Upgrade 1 - that's fine, the OtaUrl was persisted
        # before reboot so it survives.
        self._publish_command(dev, "Backlog", f"OtaUrl {ota_url}; Upgrade 1")
        self.logger.info(
            f"{dev.name}: upgrade triggered. Device will reboot and reconnect to "
            "MQTT in ~30-60s. firmwareStatus will refresh on next plugin start."
        )

    # Menu picker - lists all Tasmota devices with firmware status in the label.
    # Multi-relay devices: only the channel-1 (primary) sibling is listed,
    # since firmware is per-physical-device, not per-channel. Picking ch 1
    # upgrades the device as a whole.
    def pickTasmotaDeviceWithStatus(self, filter="", valuesDict=None, typeId="", targetId=0):
        devs = sorted(
            (d for d in indigo.devices.iter("self")
             if d.pluginId == self.pluginId
             and "-" not in (d.pluginProps.get("address") or d.address or "")),
            key=lambda d: d.name,
        )
        out = []
        for d in devs:
            status = d.states.get("firmwareStatus", "") or "(not yet checked)"
            out.append((str(d.id), f"{d.name}   [{status}]"))
        return out

    def menuUpgradeFirmware(self, valuesDict=None, typeId=None):
        """Menu callback - resolves the picked device and delegates to
        actionUpgradeFirmware. Picking a device + clicking the Upgrade
        button is treated as intent, no extra confirm step.
        """
        try:
            devid = int(valuesDict.get("targetDevice", "0"))
        except (TypeError, ValueError):
            devid = 0
        if not devid or devid not in indigo.devices:
            self.logger.warning("Upgrade: no device selected")
            return False
        dev = indigo.devices[devid]

        # Wrap a minimal action-like object for the shared callback
        class _A: pass
        a = _A()
        a.props = {}
        self.actionUpgradeFirmware(a, dev)
        return True

    def _open_url_locally(self, url):
        """Open a URL in the default browser ON THE INDIGO MAC. For remote
        Indigo clients (Touch / reflector / different Mac) this opens on
        the server, not on the user's screen - in that case they should
        copy the URL from the log instead."""
        import webbrowser
        try:
            webbrowser.open(url, new=2)
            self.logger.info(f"Opened {url} in default browser on the Indigo Mac")
        except Exception as exc:
            self.logger.warning(f"Could not open {url}: {exc}")

    def actionOpenWebUI(self, action, dev):
        ip = dev.pluginProps.get("ip", "")
        if not ip:
            self.logger.warning(f"{dev.name}: no IP recorded; cannot open web UI")
            return
        self._open_url_locally(f"http://{ip}/")

    def actionOpenFirmwarePage(self, action, dev):
        ip = dev.pluginProps.get("ip", "")
        if not ip:
            self.logger.warning(f"{dev.name}: no IP recorded; cannot open firmware page")
            return
        self._open_url_locally(f"http://{ip}/up")

    # --------------------------------------------------------
    # Trigger lifecycle (for custom Events.xml events)
    # --------------------------------------------------------

    def triggerStartProcessing(self, trigger):
        self.event_triggers[trigger.id] = trigger

    def triggerStopProcessing(self, trigger):
        self.event_triggers.pop(trigger.id, None)

    def _fire_event(self, event_type, mac):
        for trigger in self.event_triggers.values():
            if trigger.pluginTypeId != event_type:
                continue
            target = trigger.pluginProps.get("targetAddress", "").strip()
            if target and normalise_mac(target) != mac:
                continue
            indigo.trigger.execute(trigger)

    # --------------------------------------------------------
    # runConcurrentThread - LWT timeout watcher
    # --------------------------------------------------------

    def runConcurrentThread(self):
        try:
            while True:
                now = time.time()

                # One-shot firmware check ~15s after startup, once devices
                # have appeared via MQTT discovery. Gives up at 60s if no
                # devices appear (e.g. fresh install with nothing yet on MQTT).
                if not self.initial_firmware_check_done and self.startup_time:
                    elapsed = now - self.startup_time
                    if elapsed >= 15 and self.devices_by_mac:
                        self.checkFirmwareUpdates()
                        self.initial_firmware_check_done = True
                    elif elapsed >= 60:
                        self.initial_firmware_check_done = True   # skip

                # LWT timeout watcher - mark all siblings offline together
                for bare_mac, ts in list(self.last_seen.items()):
                    if now - ts > OFFLINE_TIMEOUT_SEC:
                        siblings = self._all_siblings_for_mac(bare_mac)
                        changed = False
                        for dev in siblings:
                            if dev.states.get("availability") != "Offline":
                                dev.updateStateOnServer("availability", "Offline")
                                changed = True
                        if changed:
                            self._fire_event("deviceOffline", bare_mac)
                self.sleep(30)
        except self.StopThread:
            pass

    # --------------------------------------------------------
    # Plugin preferences
    # --------------------------------------------------------

    def closedPrefsConfigUi(self, valuesDict, userCancelled):
        if userCancelled:
            return
        # Re-read prefs that affect runtime behaviour
        self._apply_log_level(valuesDict.get("logLevel", "INFO"))
        self.log_raw   = bool(valuesDict.get("logRawPayloads", False))
        self.auto_create = bool(valuesDict.get("autoCreateDevices", True))

        # Reconnect on ANY broker change, resolved in the same order as at
        # start. Before 0.8.0 only a new host reconnected, and the save path
        # put the dialog's host ahead of IndigoSecrets.py.
        broker = resolve_broker(valuesDict)
        if broker == self._broker():
            return
        self.logger.info("Broker settings changed - reconnecting MQTT")
        self._mqtt_disconnect()
        self._set_broker(broker)
        if not self.mqtt_host:
            self.logger.error(
                "No MQTT broker configured. Set MQTT_BROKER in IndigoSecrets.py "
                "or fill Broker Host in Plugins -> Tasmota Bridge -> Configure..."
            )
            return
        if not self.startup_time:
            # startup() found no broker and never started the clock that the
            # one-shot firmware check waits on.
            self.startup_time = time.time()
        self._mqtt_connect()

    # --------------------------------------------------------
    # Menu handlers
    # --------------------------------------------------------

    def discoverDevices(self, valuesDict=None, typeId=None):
        """Re-request retained discovery messages by re-subscribing."""
        if not self.mqtt_connected:
            self.logger.warning("Not connected to MQTT - cannot trigger discovery refresh")
            return
        # Re-subscribe pulls retained messages again
        self.mqtt_client.unsubscribe(f"{DISCOVERY_ROOT}/#")
        self.mqtt_client.subscribe(f"{DISCOVERY_ROOT}/#", 0)
        self.logger.info("Re-subscribed to discovery topic - retained messages will replay")

    def listSeenDevices(self, valuesDict=None, typeId=None):
        if not self.discovery_cache:
            indigo.server.log("No Tasmota devices discovered yet")
            return
        for mac, entry in sorted(self.discovery_cache.items()):
            cfg = entry.get("config", {})
            sn  = entry.get("sensors", {}).get("sn", {})
            sensors_str = ", ".join(k for k in sn.keys() if k != "Time") or "none"
            indigo.server.log(
                f"  {mac}  {cfg.get('dn', '?'):<35}  "
                f"{cfg.get('md', '?'):<22}  fw {cfg.get('sw', '?'):<10}  "
                f"sensors={sensors_str}"
            )

    def dumpDiscoveryCache(self, valuesDict=None, typeId=None):
        indigo.server.log("=== Tasmota Discovery Cache ===")
        indigo.server.log(json.dumps(self.discovery_cache, indent=2, default=str))

    # --------------------------------------------------------
    # Open Device Page (Plugins menu, device picker)
    # --------------------------------------------------------

    def pickTasmotaDevice(self, filter="", valuesDict=None, typeId="", targetId=0):
        """List-method callback - dropdown source for the device picker."""
        devs = sorted(
            (d for d in indigo.devices.iter("self") if d.pluginId == self.pluginId),
            key=lambda d: d.name,
        )
        return [(str(d.id), d.name) for d in devs]

    def menuOpenDevicePage(self, valuesDict=None, typeId=None):
        """Menu callback - open the chosen device's main Tasmota web page
        in the default browser on the Indigo Mac. Firmware upgrade has its
        own dedicated menu, so this only opens the main page.
        """
        try:
            devid = int(valuesDict.get("targetDevice", "0"))
        except (TypeError, ValueError):
            devid = 0
        if not devid or devid not in indigo.devices:
            self.logger.warning("Open device page: no device selected")
            return False
        dev = indigo.devices[devid]
        ip  = dev.pluginProps.get("ip", "")
        if not ip:
            self.logger.warning(f"{dev.name}: no IP recorded; cannot open page")
            return False
        self._open_url_locally(f"http://{ip}/")
        return True

    # --------------------------------------------------------
    # Firmware update check
    # --------------------------------------------------------

    def _parse_version(self, s):
        """Parse a Tasmota version string into a tuple of ints for comparison.

        Accepts: '15.0.1(release-tasmota)', 'v15.0.1.4', '15.0.1', etc.
        Strips parenthetical suffix and leading 'v', then splits on dots.
        Returns None if no numeric components are parseable.
        """
        if not s:
            return None
        s = str(s).split("(")[0].strip().lstrip("v")
        parts = []
        for p in s.split("."):
            try:
                parts.append(int(p))
            except ValueError:
                break
        return tuple(parts) if parts else None

    @staticmethod
    def _fetch_tasmota_latest(timeout=10):
        """Fetch latest Tasmota tag from GitHub releases. Returns string or None.

        Standalone - no self.logger, no cache. Safe to call from __init__
        before the plugin is fully constructed. Callers handle caching.
        """
        try:
            import requests
            resp = requests.get(
                "https://api.github.com/repos/arendst/Tasmota/releases/latest",
                timeout=timeout,
                headers={
                    "Accept":     "application/vnd.github+json",
                    "User-Agent": "Indigo-TasmotaBridge",
                },
            )
            if resp.status_code != 200:
                return None
            tag = (resp.json().get("tag_name", "") or "").lstrip("v")
            return tag or None
        except Exception:
            return None

    def _get_tasmota_latest_release(self):
        """Return latest Tasmota tag, 24h-cached. Calls _fetch_tasmota_latest on miss."""
        now = time.time()
        if self.gh_release_cache["tag"] and (now - self.gh_release_cache["ts"]) < 86400:
            return self.gh_release_cache["tag"]
        tag = self._fetch_tasmota_latest()
        if tag:
            self.gh_release_cache = {"tag": tag, "ts": now}
        else:
            self.logger.warning("Could not retrieve latest Tasmota release from GitHub")
        return tag

    def checkFirmwareUpdates(self, valuesDict=None, typeId=None):
        """Menu callback - report each Tasmota device's firmware against the
        latest GitHub release. Bordered, sectioned output for readability.
        Also called once at startup by runConcurrentThread.
        """
        latest_str = self._get_tasmota_latest_release()
        if not latest_str:
            return
        latest = self._parse_version(latest_str)

        devices = [
            d for d in indigo.devices.iter("self")
            if d.pluginId == self.pluginId
        ]
        if not devices:
            indigo.server.log("Tasmota Firmware Check: no Tasmota devices in Indigo yet")
            return

        # Bucket each device by status AND write the persistent firmwareStatus
        # state so it shows in the device's Custom States panel.
        up_to_date  = []
        out_of_date = []
        unknown     = []
        for dev in sorted(devices, key=lambda d: d.name):
            cur_str = dev.pluginProps.get("firmware", "")
            ip      = dev.pluginProps.get("ip", "")
            cur     = self._parse_version(cur_str)
            if not cur or not latest:
                unknown.append((dev.name, cur_str))
                status = "unknown"
            elif cur >= latest:
                up_to_date.append((dev.name, cur_str))
                status = "up-to-date"
            else:
                out_of_date.append((dev.name, cur_str, ip))
                status = f"update available: {latest_str}"
            try:
                dev.updateStateOnServer("firmwareStatus", status)
            except Exception as exc:
                self.logger.debug(f"Could not write firmwareStatus on {dev.name}: {exc}")

        # ---- Render lean summary ----
        # Goal: 1-4 lines. Latest version was already announced in the
        # startup banner, so don't repeat it. Each device gets its
        # firmwareStatus state set (above) for persistent visibility.
        if out_of_date:
            self.logger.info(
                f"{len(out_of_date)} Tasmota device{'s' if len(out_of_date) != 1 else ''} "
                f"{'have' if len(out_of_date) != 1 else 'has'} updates available:"
            )
            for name, cur_str, _ in out_of_date:
                self.logger.info(f"  {name}  ({cur_str} -> {latest_str})")
            self.logger.info(
                "Use 'Plugins -> Tasmota Bridge -> Upgrade Tasmota Firmware...' "
                "to upgrade each one."
            )
        elif up_to_date and not unknown:
            self.logger.info(
                f"All {len(up_to_date)} Tasmota device{'s' if len(up_to_date) != 1 else ''} "
                f"on latest firmware ({latest_str})."
            )

        if unknown:
            self.logger.info(
                f"{len(unknown)} Tasmota device(s) with unparseable firmware version - "
                "check their pluginProps."
            )

    # --------------------------------------------------------
    # Show Plugin Info
    # --------------------------------------------------------

    def showPluginInfo(self, valuesDict=None, typeId=None):
        extras = [
            ("MQTT Broker:",        f"{self.mqtt_host}:{self.mqtt_port}"),
            ("MQTT Connected:",     "yes" if self.mqtt_connected else "no"),
            ("Devices discovered:", str(len(self.discovery_cache))),
            ("Devices in Indigo:",  str(len(self.devices_by_mac))),
            ("Timestamps in Log:",  "ON" if self.timestamp_enabled else "OFF"),
        ]
        if log_startup_banner:
            log_startup_banner(self.pluginId, self.pluginDisplayName, self.pluginVersion, extras=extras)
        else:
            indigo.server.log(f"{self.pluginDisplayName} v{self.pluginVersion}")
            for label, value in extras:
                indigo.server.log(f"  {label} {value}")

    def menuToggleTimestamps(self):
        self.timestamp_enabled = not self.timestamp_enabled
        self.pluginPrefs["timestampEnabled"] = self.timestamp_enabled
        if self._ts_filter:
            self._ts_filter.enabled = self.timestamp_enabled
        state = "ON" if self.timestamp_enabled else "OFF"
        indigo.server.log(f"[{self.pluginDisplayName}] Timestamps in Log -> {state}")
