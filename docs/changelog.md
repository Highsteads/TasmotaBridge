---
title: Version history
nav_order: 10
---

# Version history

The newest version is at the top.

## 0.9.0 — 7 December 2026

A feature release, found by comparing this plugin with Home Assistant's Tasmota support: full colour control for lights, devices with their own topic layout, and boards that carry a light and relays together.

- **Indigo's own colour controls work on a Tasmota light.** The light told Indigo it could show colour, but picking one did nothing. Now a colour, a shade of white and a white level each reach the light, and the colour picker shows the colour the light reports back. Indigo is told exactly what each kind of light can do, including the range of whites it offers, so it shows the right controls.
- **A device with its own Full Topic or prefixes works.** The plugin used to assume Tasmota's usual layout, so such a device was never heard and could not be switched. Now it reads the layout each device announces and follows it, and follows a new one when the device restarts.
- A device whose **Topic** is changed on the device itself now carries on working, because the plugin picks up the new topic when the device announces itself again.
- On a board with two relays that measures power, the power readings always reach the first relay's device. Before, they could land on the second, which has nowhere to put them.
- A light's reply that comes on its own command topic, as it does with `SetOption4 1`, is read like any other.
- When the plugin first makes a device of a kind nobody has yet reported working, it says so in the Event Log and asks for a report.
- A device whose words for on and off have been changed with `StateText1` and `StateText2` is read correctly. Before, anything but ON read as off.
- A device built with other words for online and offline is understood, and an empty announcement, which clears an old one from the broker, no longer marks a device Offline.
- A light on a board that also has relays is switched on its own channel, and the relays get devices of their own. Before, switching the light switched the first relay. This applies to new devices only: a light that already exists is moved to its own channel, but it is not given relays, so delete it and its siblings and let the plugin make them again to get them. Deleting a device also deletes the triggers watching it, and deleting only the main device makes the plugin create a second copy of its siblings, so delete the siblings too.
- A light whose colour and white have been split with `SetOption37 128` becomes two Indigo devices, one for the colour and one for the white. Before, switching the white off could show the whole light as off. This too applies to new devices only: an existing light is not given a white half on upgrade.
- A device whose Topic contains a `/` is heard, and so is a device made by hand with only a topic, whatever its layout.
- A light whose colour and white have been split keeps its colour when its white is up, where before the colour read as off.
- A device set with `SetOption4 1` or `SetOption90 1`, which reports a switch as `{"POWER":"ON"}`, is read correctly. Before, it read as off.
- A new layout is followed even when the plugin is set not to create devices by itself.
- A device that is disabled or deleted is no longer listened for.
- A light run as separate channels with `SetOption68 1` becomes one dimmer per channel, with no colour picker that would never change.
- The plugin no longer rewrites a device's settings each time the device announces itself, when nothing has changed.
- If a board's layout changes after its light devices were made, for example a relay is added, the plugin leaves each light as it is rather than turning it into a different part, and says once in the Event Log which device to delete and make again.

All of these were built from Tasmota's documents and have not yet been tried on a real light, a board with a light and relays, or a device with a changed layout or changed words.

## 0.8.0 — 27 September 2026

Writing the guide turned up a handful of things that did not do what they said, and this puts them right.

- A button press reaches Indigo in the form Tasmota actually sends it, so the **Action** box on the **Tasmota Button Pressed** trigger and the `lastAction` state both work. A button has to be set to report presses with `SetOption73 1`, and the guide now says so.
- **Request Status Update** brings a device's readings up to date from its reply. Before, it asked and never listened to the answer.
- Every **Log Level** choice works, and takes effect when you click **Save**. Before, only **Debug** did anything, and only after a restart.
- A light's `colorMode` state says whether it is showing a colour or white. It had always been there, and always empty.
- Lights, buttons, sensors and shutters now show the Wi-Fi signal, how long the device has been running and when it last reported, like the plugs always did.
- Changing the broker's port, user name, password or TLS setting reconnects as soon as you save, and an address in `IndigoSecrets.py` still wins over the Configure box afterwards, as it does when the plugin starts.
- **Upgrade Tasmota Firmware...** picks the right firmware for each kind of ESP32 chip, such as the C3 and S3, and refuses a chip it does not know rather than guess. The ESP32 download it used before no longer exists, so ESP32 upgrades had stopped working altogether.
- The end of the firmware check now points to **Upgrade Tasmota Firmware...**, a menu item that exists, rather than one that never did.
- **Force-enable Tasmota discovery on each device** has gone from **Configure**. It never did anything, and could not have, because the plugin only hears from devices that already announce themselves.

## 0.7.9 — 21 September 2026

The list of which device types are relays was written out in three places in the plugin, and now it is written once, with a check that it agrees with the device definitions. The example addresses in the device settings help are now made-up values. Nothing about how the plugin behaves has changed.

## 0.7.8 — 11 September 2026

The plugin carries a note of where its code lives on GitHub in the same form as other Indigo plugins. Nothing else changed.

## 0.7.7 — 8 August 2026

- The **About** item in the Plugins menu opens this project's page. It went nowhere before.
- The plugin comes with `IndigoSecrets_example.py`, the blank copy of the shared settings file that the [Settings](settings.md) page tells you to copy.

## 0.7.6 — 10 June 2026

A tidy-up of the plugin's code with no change to how it behaves.

## 0.7.5 — 5 June 2026

- **Send Status Request** on a sensor or button device no longer logs an error.
- A **Broker Port** that is not a number no longer stops the plugin from starting, and the colour actions cope with an empty box.

## 0.7.4 — 25 May 2026

A device only restarts its connection when you change a setting that decides which messages belong to it — its topic, relay channel or shutter index — and not when the plugin updates its model, firmware or network address.

## 0.7.3 — 23 May 2026

Every log line starts with the time to the thousandth of a second, with a menu item to turn that off.

## 0.7.2 — 20 May 2026

Lights and shutters answer Indigo's brightness controls. Before, the brightness slider did nothing on a light. A shutter also answers **Turn On** and **Turn Off** by opening and closing fully.

## 0.7.1 — 19 May 2026

The first public beta.

- Every Indigo device belonging to a board with several relays goes offline and comes back together.
- A sensor device's MAC address no longer has a stray **-0** on the end.
- The first reading from a new sensor is kept. Before, it was lost and only the second one appeared.

## 0.7.0 — 19 May 2026

- Boards with several relays become one Indigo device per relay.
- Sensor devices record every reading the device sends, whatever the sensor.
- A new **Tasmota Button** device type and **Tasmota Button Pressed** trigger.
- A new **Reboot Device** action, and a `restartReason` state on every device.

## 0.6.0 to 0.6.2 — 19 May 2026

- **Upgrade Tasmota Firmware...** in the Plugins menu, and an **Upgrade Firmware (one-click)** action, upgrade a device to the latest official firmware.
- **Open Tasmota Device Web UI...** opens a device's own web page straight away, without asking which page.
- The upgrade no longer asks you to tick a box to confirm.

## 0.5.0 and 0.5.1 — 19 May 2026

Each device has a `firmwareStatus` state, filled in when the plugin starts, and the Event Log has a short list of devices with a newer firmware available. The **Check Firmware Updates** menu item went, because the check now runs by itself.

## 0.4 — 19 May 2026

The plugin checks each device's firmware against the latest Tasmota release when it starts.

## 0.3.0 — 19 May 2026

The **Scan Network for Tasmota Devices** menu item went. The plugin can only use devices that talk to the broker, and those announce themselves, so the scan found nothing it could use.

## 0.2.0 to 0.2.3 — 19 May 2026

- New devices go in a folder called **Tasmota**.
- Each device's line in the device list shows its network address and model.
- A **Scan Network for Tasmota Devices** menu item, removed again in 0.3.0.

## 0.1.0 — 19 May 2026

The first version: devices found through the broker, energy-monitoring plugs with their readings, switching on and off, online and offline tracking, the plugin's own actions and triggers, and the broker details read from `IndigoSecrets.py`.
