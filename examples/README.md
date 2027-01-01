# Examples

- [`water_softener_package.yaml`](water_softener_package.yaml): a Home Assistant package with phone alerts:
  - the softener stopped responding (with a separate message when the API key was rejected), and when it is back;
  - a reminder when the Bluetooth connection switch was left off for 30 minutes, with a *Reconnect HA* button;
  - salt low (10 lb or less), once per refill.
- [`dashboard.yaml`](dashboard.yaml): a sections dashboard with connection, water, regeneration, salt and history cards.

## Entity IDs

Both files assume entity IDs that start with `water_softener_`. The integration names the device after its
valve type, so after setup rename the device to **Water Softener** (Settings > Devices & services > the device >
pencil icon) and accept the offer to rename its entity IDs.

## Setup

1. Package: copy `water_softener_package.yaml` to `/config/packages/`, and enable packages if you have not:

   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```

   Replace `notify.mobile_app_your_phone` with your phone's notify action, then restart Home Assistant.
2. Dashboard: create a dashboard with the URL `dashboard-water-softener` (the alerts open it when tapped), open
   *Edit dashboard > three dots > Raw configuration editor*, and paste `dashboard.yaml` in.
