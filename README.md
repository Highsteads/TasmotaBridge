# Tasmota Bridge for Indigo

**Brings your Tasmota plugs, switches, lights and sensors into Indigo, through your own MQTT broker.**

**Version:** 0.9.0 | **Author:** CliveS & Claude | **Needs:** Indigo 2025.2 or later, and an MQTT broker on your network

**[Read the full guide](https://highsteads.github.io/TasmotaBridge/)** — setting up, what everything means, and what to do when something goes wrong.

---

## What it does

This plugin lets [Indigo](https://www.indigodomo.com) control devices that run [Tasmota](https://tasmota.github.io/docs/), the free firmware many people put on Wi-Fi plugs, switches and bulbs in place of the maker's own. The devices and the plugin pass their messages through an **MQTT broker** on your home network, such as Mosquitto, so there is no cloud account involved.

- **Finds your devices by itself.** Each Tasmota device announces what it is to the broker, and the plugin creates the matching Indigo device in a folder called **Tasmota**.
- **Switches plugs and relays** from Indigo, a control page, a schedule or a trigger, and shows the change as soon as the device reports it, however it was switched.
- **Reads energy-monitoring plugs** — the power being drawn now, today's and yesterday's use, the running total, the voltage and more.
- **Dims lights and sets their colour** with Indigo's own colour controls, and moves blinds and shutters to a position.
- **Records every reading from a sensor**, even from sensors the plugin has never been told about.
- **Makes one Indigo device per relay** on a board with several relays.
- **Follows each device's own topic layout**, so a device whose **Full Topic** or prefixes have been changed works the same as one left as it came.
- **Tells you when a device goes offline**, and can run a trigger when it does or when it comes back.
- **Checks each device's firmware** against the latest Tasmota release when the plugin starts, and can upgrade a device for you.

**This is a beta.** I tested switching and the energy readings on two Athom plugs. Everything else was built from Tasmota's own documents and passes the plugin's own tests, but has not yet been tried on real hardware, and the plugin says so in the Event Log when it first makes such a device. Reports from anyone who has one are very welcome on the [issues page](https://github.com/Highsteads/TasmotaBridge/issues).

## What it works with

Any device running Tasmota that is connected to the same MQTT broker as the plugin. The plugin picks the Indigo device type from what the device reports:

| In Indigo | Your device | Status |
|---|---|---|
| **Tasmota Relay** | A plug, switch or relay, such as a Sonoff Basic | Built from the documents, not yet proven |
| **Tasmota Energy Plug** | A plug or relay that measures power, such as an Athom plug or a Sonoff POW | Proven here (single-relay Athom plugs) |
| **Tasmota Light** | A dimmer, bulb or LED strip, white or colour | Built from the documents, not yet proven |
| **Tasmota Sensor** | A device with sensors only, such as a temperature probe | Built from the documents, not yet proven |
| **Tasmota Button** | A device with buttons only, such as a wall switch with no relay | Built from the documents, not yet proven |
| **Tasmota Shutter** | A blind, curtain or roller shutter controller | Built from the documents, not yet proven |

A device with its own **Full Topic** or prefixes is also built from the documents, not yet proven.

## Installing

1. Go to the [Releases page](https://github.com/Highsteads/TasmotaBridge/releases/latest) and download `TasmotaBridge.indigoPlugin.zip`
2. Unzip the downloaded file — you will get `TasmotaBridge.indigoPlugin`
3. Double-click `TasmotaBridge.indigoPlugin` — Indigo will install it automatically

## Setting it up

1. Open **Plugins → Tasmota Bridge → Configure**, fill in **Broker Host** with your broker's network address — the four numbers, such as `192.168.1.20` — and the **Username** and **Password** if your broker has them, and click **Save**.
2. On each Tasmota device's own web page, choose **Configuration → Configure MQTT**, point it at the same broker, give it a **Topic** no other device uses, and click **Save**.
3. When the device restarts, it appears in Indigo's **Tasmota** folder within a few seconds.

The [full guide](https://highsteads.github.io/TasmotaBridge/) goes through each step, explains every setting, and covers what to do if something does not work.

## What's new

**v0.9.0** — Indigo's own colour controls now set a Tasmota light's colour and shade of white, and the colour picker shows the colour the light reports. A device whose **Full Topic** or prefixes have been changed now works, where before it was never heard and could not be switched. A light on a board with relays is switched on its own channel, a split colour-and-white light becomes two devices, and a device's own words for on, off, online and offline are understood. Replies in `SetOption4` and `SetOption90` form are read, and a light run as separate channels becomes one dimmer per channel. All of it was built from Tasmota's documents and has not yet been tried on a real device.

**v0.8.0** — Button presses, **Request Status Update**, the colour mode of a light and every **Log Level** choice now work, a change to any broker setting reconnects straight away, and each kind of ESP32 chip gets its own firmware. A setting that never did anything has gone.

**v0.7.9** — The list of which device types are relays is written once inside the plugin, with a check that it agrees with the device definitions. The example addresses in the device settings help are now made-up values. Nothing about how the plugin behaves has changed.

Every version is listed in the [version history](https://highsteads.github.io/TasmotaBridge/changelog.html).

## Acknowledgements

The way the plugin sends several Tasmota commands as one `Backlog`, the colour temperature ranges and the `=` that keeps a split light's white alone follow Home Assistant's [hatasmota](https://github.com/emontnemery/hatasmota), MIT licence, Copyright (c) 2020 Erik Montnemery.

## Authors & licence

Vibed into existence by **CliveS**, who knew what he wanted, argued until he got it, and tested it on a real house. Typed at inhuman speed by **Claude** (Anthropic), who mostly did as it was told.

© 2026 CliveS · [MIT licence](LICENSE) — copy it, fork it, bend it, break it, fix it, ship it. If it breaks, you get to keep both pieces.
