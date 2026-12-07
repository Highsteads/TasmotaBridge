---
title: Your devices
nav_order: 3
---

# Your devices

The plugin looks at what each Tasmota device says it has, and picks the Indigo device type to match. You do not choose the type yourself. It checks in this order and takes the first that fits:

1. The device drives a shutter or blind — **Tasmota Shutter**.
2. The device has a light — **Tasmota Light**.
3. The device has one or more relays — **Tasmota Energy Plug** if it also measures power, otherwise **Tasmota Relay**.
4. The device has buttons and nothing above — **Tasmota Button**.
5. Anything else — **Tasmota Sensor**.

Each device is named with the name Tasmota gives it, or its host name if it has none, and its line in Indigo's device list shows its network address and model.

Each type below says whether it has been seen working. **Proven here** means I have used it on my own hardware. **Built from the documents, not yet proven** means it was written from Tasmota's own documents and passes the plugin's tests, but nobody has yet reported it working on a real device. When the plugin first makes a device of an unproven type, it says so in the Event Log and asks for a report on the [issues page](https://github.com/Highsteads/TasmotaBridge/issues).

## Readings every device type shows

Every device type carries the same set of readings about the device itself. The table lists them with the names Indigo shows under the device's states.

| State | What it means |
|---|---|
| `availability` | **Online** or **Offline** — whether the device is connected to the broker. It turns to Offline when the device says it has gone, or when the plugin has heard nothing from it for 10 minutes. A device built to announce itself in other words still shows Online or Offline here. |
| `rssi` | How strong the device's Wi-Fi signal is, as Tasmota gives it, from 0 to 100. Higher is better. |
| `signal` | The same Wi-Fi signal in the units radio people use, dBm, such as -60. Nearer to zero is better. |
| `uptime` | How long the device has been running since it last started. |
| `lastSeen` | The time of the device's last regular report. |
| `restartReason` | Why the device last started, such as a power cut or a software restart. |
| `firmwareStatus` | **up-to-date**, **update available:** followed by the newest version, or **unknown**. The [Firmware updates](firmware.md) page explains it. |

Tasmota sends these every five minutes unless you have changed its **TelePeriod** setting.

## Tasmota Relay

For a plug, switch or relay board that switches something on and off, such as a Sonoff Basic.

**Status:** built from the documents, not yet proven.

You control it with Indigo's usual **Turn On**, **Turn Off** and **Toggle**, from the device list, a control page, a schedule, a trigger or an action group. Indigo shows the change as soon as the device reports it, whether Indigo, the device's own button or anything else switched it.

It carries all the readings in the table above.

## Tasmota Energy Plug

For a plug or relay that also measures the power going through it, such as an Athom plug or a Sonoff POW. It switches exactly like a Tasmota Relay, and Indigo shows its power and energy alongside on and off.

**Status:** proven here, on two single-relay Athom plugs.

| State | What it means |
|---|---|
| `curEnergyLevel` | The power being drawn right now, in watts. |
| `accumEnergyTotal` | The total energy used since the device started counting, in kWh. |
| `energyToday` | The energy used so far today, in kWh. |
| `energyYesterday` | The energy used yesterday, in kWh. |
| `voltage` | The mains voltage. |
| `current` | The current being drawn, in amps. |
| `apparentPower` | Apparent power, in VA. |
| `reactivePower` | Reactive power, in VAR. |
| `powerFactor` | The power factor, from 0 to 1. |

It also carries all the readings in the first table.

## Boards with more than one relay

**Status:** built from the documents, not yet proven.

A board with several relays, such as a Sonoff 4CH, becomes one Indigo device per relay, each switched on its own. They are named with the device's name followed by **- Ch 1**, **- Ch 2** and so on.

The first relay's device is a Tasmota Energy Plug if the board measures power, because Tasmota measures power for the whole board rather than for each relay. The others are always Tasmota Relays.

When the board goes offline, every one of its Indigo devices shows Offline together.

## Tasmota Light

For a bulb, LED strip or dimmer. You switch it and set its brightness with Indigo's usual controls.

**Status:** built from the documents, not yet proven.

The device's **Light Subtype** setting shows which kind of light Tasmota reported: 1 for a plain dimmer, 2 for adjustable white, 3 for colour, 4 for colour with white, and 5 for colour with both warm and cool white. For each half of a split light and each channel of a light run with `SetOption68 1`, it shows the subtype of that part instead: 3 for the colour half, 1 or 2 for the white half, and 1 for each channel. The plugin tells Indigo what each kind can do, so Indigo shows the right colour controls for it: a colour picker from 3 upwards, a white level for 2, 4 and 5, and a slider for the shade of white for 2 and 5.

Indigo's colour controls, and its **Set Color Levels** action, work as you would expect:

- **A colour** is sent to the light at its present brightness, so picking a colour does not make the light brighter or dimmer.
- **A shade of white** goes to the light as Tasmota's colour temperature. The slider runs from 2000 K, the warmest Tasmota offers, to 6536 K, the coolest, or from 2632 K to 5000 K if the light is set to the narrower range with `SetOption82 1`.
- **A white level** sets how bright the white is.
- A light with colour and white shows one or the other, not both. So a white level above 0 switches it to white, and a colour with the white level at 0 switches it to colour.

Indigo's colour states, `redLevel`, `greenLevel`, `blueLevel`, `whiteLevel` and `whiteTemperature`, follow what the light reports back, so the colour picker shows the colour the light is really showing, however it was set. The colour levels show the colour at full strength, and brightness stays on the brightness slider.

**A light whose colour and white have been split** with `SetOption37 128` becomes two Indigo devices, as Tasmota itself treats it: the light's own name for the colour, and the name followed by **- White** for the white. Each has its own on and off and its own brightness, so the white can stay on while the colour is off.

**A light run as separate channels** with `SetOption68 1` becomes one Indigo dimmer per channel, named with the device's name followed by **- Channel 2**, **- Channel 3** and so on. Tasmota reports such a light channel by channel, with no colour, so the plugin offers no colour picker for it.

**A light on a board that also has relays** is switched on its own channel, and each relay becomes a Tasmota Relay named with the device's name followed by **- Relay 1**, **- Relay 2** and so on. Before 0.9.0 the light was switched on the first channel, which on such a board belonged to a relay. A light made by an older version moves to its own channel the next time the device announces itself, but its relays and a split light's white half are only made when the plugin first finds the device, so delete the light and let the plugin make it again to get them. Deleting a device also deletes every trigger that watches it, so note those first. On a board with a light and relays, delete the relays and any white half as well as the light: if you delete only the main device, the plugin makes a second copy of the siblings when it finds the board again. A device is never changed from one kind of light part to another, so if you change a board's layout, for instance by adding a relay before a split light, the plugin leaves the existing devices as they are, writes one warning in the Event Log naming each, and you delete them all and let it make them again.

The **Set HSB Color** and **Set Colour Temperature** actions on the [Actions and triggers](actions-and-triggers.md) page still work too.

| State | What it means |
|---|---|
| `colorMode` | What the light is showing: **rgb** for a colour, **ct** for adjustable white, **white** for the plain white of a colour-and-white light, or **dimmer** for a light with only brightness. |
| `colorTemp` | The shade of white, in mireds — 153 is the coolest, bluest white and 500 the warmest. |
| `hsbColor` | The last colour the light reported, as Tasmota's hue, saturation and brightness, such as `30,100,50`. |

It also carries all the readings in the first table.

## Tasmota Sensor

For a device with no relay or light, only sensors — a temperature probe, or a sensor for temperature, humidity and air pressure.

**Status:** built from the documents, not yet proven.

You do not need to tell the plugin what sensors are attached. Every reading the device sends becomes a state on the Indigo device, named after the sensor and the reading, so a BME280 sensor gives `bme280Temperature`, `bme280Humidity` and `bme280Pressure`. A new reading appears the first time the device sends it. The device's **Sensors** setting lists the sensors it found when it created the device.

A plug or switch with a sensor attached gets the same extra states on its own device.

It also carries all the readings in the first table.

## Tasmota Button

For a device that only has buttons, such as a wall switch set up with no relay. The plugin records each press, and the **Tasmota Button Pressed** trigger lets you act on it.

**Status:** built from the documents, not yet proven.

| State | What it means |
|---|---|
| `lastButton` | Which button was pressed last, from 1 to 8. |
| `lastAction` | What kind of press it was, as Tasmota reports it, such as a single press, a double press or a long hold. |
| `pressCount` | How many presses the plugin has counted. It goes up by one on every press, so a trigger can tell two identical presses apart. |

It also carries all the readings in the first table.

The button has to be set to report its presses, with the Tasmota command `SetOption73 1`, as the [Actions and triggers](actions-and-triggers.md) page explains.

## Tasmota Shutter

For a blind, curtain or roller shutter. Indigo treats it like a dimmer, where 0% is fully closed and 100% fully open.

**Status:** built from the documents, not yet proven.

- **Turn On** opens it fully and **Turn Off** closes it fully.
- The brightness slider moves it to that position.
- The **Open Shutter**, **Close Shutter** and **Stop Shutter** actions do what they say.

| State | What it means |
|---|---|
| `direction` | **opening**, **closing** or **stopped**. |

It also carries all the readings in the first table.

## A device with its own topic layout

Tasmota lets you change a device's **Full Topic** and the three prefixes it puts in front of its messages. The plugin reads the layout each device announces and uses it for every command it sends and every report it listens for, so such a device works like any other. If the layout changes, the device announces the new one when it restarts, and the plugin follows it.

**Status:** built from the documents, not yet proven. When the plugin first makes a device with a changed layout, it says so in the Event Log.

The plugin follows a new layout whether or not it is set to create devices by itself. That setting only decides whether it makes new ones.

**A known limit:** an ESP32 connected by Ethernet announces its Ethernet host name, but Tasmota puts its Wi-Fi host name in its topics. So a Full Topic that uses `%hostname%` will not work on such a device. Use `%topic%` in its Full Topic instead.
