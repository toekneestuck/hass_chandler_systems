# Chandler Systems for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)

A [Home Assistant](https://www.home-assistant.io/) custom component for monitoring and controlling [Chandler Systems](https://www.chandlersystemsinc.com/) Signature-series water treatment devices over Bluetooth Low Energy (BLE).

## Features

- **Fully local** — no cloud dependency; communicates directly with your device over BLE
- **Auto-discovery** — devices are automatically detected via BLE advertisements
- **Active polling** — establishes an active Bluetooth connection on a polling interval to send and receive data from the device
- **40+ sensors** — battery level, flow rates, water usage, regeneration status, salt levels, diagnostics, and more
- **7 binary sensors** — regeneration state, motor status, aeration mode, and others
- **Device-type aware** — entities are dynamically filtered based on your device type (softener, aeration filter, etc.)

## Supported Devices

Chandler Systems Signature-series water treatment devices, including:

- Metered and timeclock softeners
- Backwashing filters
- Aeration filters
- HydroxR, ReactR, and Ultra filters

Across valve series 2–6 (D12, D15, CS125, CS150, CS121).

## Requirements

- Home Assistant 2024.12 or newer
- A Bluetooth adapter accessible to Home Assistant (built-in, USB dongle, or ESPHome Bluetooth proxy)
- Your device's API key (UUID format, provided by Chandler Systems)

## Installation

### HACS (Recommended)

1. Open HACS in Home Assistant
2. Click the three-dot menu in the top right and select **Custom repositories**
3. Add this repository URL and select **Integration** as the category
4. Search for **Chandler Systems** and install it
5. Restart Home Assistant

### Manual

1. Copy the `custom_components/hass_chandler_systems` directory into your Home Assistant `config/custom_components/` directory
2. Restart Home Assistant

## Configuration

1. Ensure Bluetooth is available in Home Assistant
2. Your device should be auto-discovered — look for a notification in **Settings > Devices & Services**
3. If not auto-discovered, click **Add Integration**, search for **Chandler Systems**, and enter your device's Bluetooth address manually
4. Enter your API key when prompted
5. The integration will connect, authenticate, and begin receiving data

## Sensors

### Dashboard

| Sensor | Unit | Description |
|--------|------|-------------|
| Battery Level | mV | Device battery voltage |
| Total Gallons Remaining | gal | Estimated gallons until regeneration |
| Peak Flow Daily | GPM | Highest flow rate recorded today |
| Water Hardness | gpg | Configured water hardness |
| Water Used Today | gal | Total water consumed today |
| Average Water Used | gal | Daily average water usage |
| Salt Tank Capacity | lbs | Total salt tank capacity |
| Salt Tank Remaining | lbs | Estimated salt remaining |

### Flow & Valve

| Sensor | Unit | Description |
|--------|------|-------------|
| Present Flow | GPM | Current water flow rate |
| Valve Status | — | Current valve position |
| Regeneration State | — | Current regeneration phase (idle, backwash, brine draw, etc.) |
| Valve Error | — | Error state if any (lost home, encoder error, motor timeout, etc.) |

### History & Diagnostics

| Sensor | Unit | Description |
|--------|------|-------------|
| Days in Operation | days | Total days the device has been running |
| Days Since Regeneration | days | Days since last regeneration cycle |
| Gallons Since Regeneration | gal | Water used since last regeneration |
| Regeneration Counter | — | Total regeneration cycles |
| Total Gallons | gal | Lifetime water usage |
| Serial Number | — | Device serial number |
| Firmware Version | — | Current firmware version |

### Binary Sensors

| Sensor | Description |
|--------|-------------|
| Regeneration Active | Whether a regeneration cycle is in progress |
| Regeneration Motor in Progress | Whether the valve motor is currently running |
| Regeneration in Aeration | Whether the device is in aeration mode |
| Regeneration Soak Mode | Whether the device is in soak mode |
| Prefill Enabled | Whether prefill is enabled |
| Auto Reserve Mode | Whether auto reserve capacity is enabled |
| Display Off | Whether the device display is turned off |

## Connection Control & Health

The controller's Bluetooth firmware can stop responding until it is power cycled.
Chandler's guide says so too. This integration is built to avoid triggering that and to notice when it happens:

- **One continuous session.** Like the vendor app, it stays connected and answers the device's keep-alives.
  It reconnects hourly, or when the device drops the link, rather than connecting every minute.
- **Discovery and setup never connect.** The first connection is the authenticated session after you submit the key.
  An unattended connect that dropped the link before authenticating hung a device during testing.
- **Bluetooth connection switch** (configuration). Turn it off before using the Legacy View app: the device should
  never have two clients. Off drops HA's session at once, and the setting survives restarts.
- **Responding** (binary sensor). On if the device answered within an authenticated session in the last 5 minutes.
  Off while the switch is on means the device stopped responding.
- **Connection status** (connected, connecting, idle, failed, auth_failed, not_seen, disabled), with
  `consecutive_failures` and `last_error` attributes, plus a **Last data received** timestamp.
- **Rejected API key.** The key changes whenever the API is re-enabled in the app. HA then stops connecting (no retry
  loop), shows "API key rejected" and asks for the new key. You can also change it any time with **Reconfigure**.
- If the device does not answer during startup, the entry still loads from the device information cached from
  the last session.

### Example alerts and dashboard

[`examples/`](examples/) has a package with phone alerts (not responding, rejected key, connection left off,
salt low) and a ready-made dashboard.

## Troubleshooting

- **Device not discovered**: Ensure your Bluetooth adapter is working and the device is powered on and within range. ESPHome Bluetooth proxies can extend range.
- **Authentication failed**: Verify your API key is correct. It should be a UUID (32 hex characters, with or without dashes).
- **Reconnects about every hour**: The device drops the link roughly hourly and HA reconnects within a minute or two. This is normal.
- **Device stops responding until power cycled**: Make sure the Legacy View app and HA are never connected at the same time (turn the Bluetooth connection switch off first). Then power cycle the softener (unplug it for 10 seconds).
- **Reporting a hang**: before you power cycle, download the diagnostics (Settings → Devices & services → Chandler Systems → ⋮ → **Download diagnostics**). The file has the last 100 connection attempts: which proxy was used, how far the handshake got, the packet timeline and why each session ended. It survives restarts. The API key, Bluetooth address and serial numbers are redacted, and it contains no readings. Do not turn on ESPHome or `aioesphomeapi` debug logging for a report: at debug level that library logs the bytes written to the device, and one of those writes is the API key.
- **Missing sensors**: Some sensors only appear for specific device types. Softener-specific sensors (salt, hardness, brine) won't appear for filter-only devices.

## Contributing

Contributions are welcome! Please open an issue or pull request on [GitHub](https://github.com/toekneestuck/hass_chandler_systems).

## License

See [LICENSE](LICENSE) for details.
