# Cloudless Bots

Fully local control for a Dreame robot in Home Assistant. The robot talks to
this service on your network. Home Assistant exposes the vacuum, map, rooms,
schedules, and station controls. Apple Home can use the vacuum entity through
the HomeKit Bridge.

The day-one install is the **Cloudless Bots** Home Assistant App.

## Supported robot

| Model | Product | Status |
| --- | --- | --- |
| `dreame.vacuum.r2469a` | Dreame L10s Ultra Gen 2 | Supported |

Other Dreame models are untested. Live camera streaming and firmware updates
still use the vendor path and are not part of this local service.

## What you get

- Start, pause, stop, dock, and locate
- Suction, water, wetness, and cleaning mode
- Room cleaning from the saved map
- Station wash, dry, and auto-empty
- Consumables and reset buttons
- Do Not Disturb, carpet, child lock, and other robot settings
- Live map camera after the robot uploads a map
- Map editing in the **Cloudless Map** sidebar: rooms, no-go zones, no-mop zones,
  and virtual walls
- Schedule editing and cleaning history

Apple Home uses the vacuum entity for start, stop, and dock. Room cleaning
stays in Home Assistant.

## Install as a Home Assistant App

1. Pair the robot with the Dreame app once, so it is on your home Wi-Fi.
2. In Home Assistant, open **Settings > Apps > Install app**.
3. Add this repository, then install **Cloudless Bots**.
4. Start the App and open its setup page.
5. Follow the next step on that page, then restart the robot.

The App installs the **Cloudless Bots** integration. If the setup page asks you
to restart Home Assistant, do that once.

The robot must resolve Dreame hostnames to the Home Assistant machine.

- If the App can use port 53, set the router DNS server to the address shown
  on the setup page.
- If AdGuard Home already uses port 53, open the setup page and
  add the Dreame DNS rules. If AdGuard Home requires a login, the setup page
  shows the rewrites to add in AdGuard Home.
- If another DNS server already uses port 53, the setup page shows the
  Dreame DNS rules to add on that server.

Also block the robot from the internet, and leave LAN access open. Some robots
ignore DHCP DNS and query a public resolver directly.

## After setup

Open the vacuum in Home Assistant for day-to-day cleaning. Open **Cloudless Map**
in the sidebar to edit rooms, restricted areas, schedules, and history.

## Apple Home

1. Enable the HomeKit Bridge.
2. Include `vacuum.dreame`.
3. Pair the bridge in Apple Home.

Siri can then start, stop, or dock the vacuum.

## Manual install

Use this path when Home Assistant Apps are unavailable.

1. Copy this repository to the Home Assistant machine.
2. Install and start the service:

```bash
sudo ./deploy/install.sh
```

3. Point DNS for the robot at that machine.
4. Block the robot from the internet, while leaving LAN access open.
5. Restart the robot.
6. In Home Assistant, add the **Cloudless Bots** integration.
   Use host `127.0.0.1` if Home Assistant and this service share a host network.
7. Add `deploy/homekit.yaml` to `configuration.yaml`, restart Home Assistant,
   and pair the HomeKit Bridge in Apple Home.

## Check that it is alive

```bash
curl http://127.0.0.1:8787/health
curl http://127.0.0.1:8787/status
```

`online: true` means the robot has connected to the local broker.
The map appears at `/map.png` after the robot uploads one.

## Tests

The service itself needs only the Python standard library. The test suite also
uses `coverage`.

```bash
python3 -m coverage run -m unittest discover -s tests -q
python3 -m coverage report
```

The report fails if line coverage or branch coverage is below 100%.

## Hardware note

This service is a small Python process with no third-party packages. Home
Assistant still needs enough storage and RAM. A thin client with 2 GB RAM and
4 GB eMMC is tight for Home Assistant itself, usually needing a USB disk.

## Privacy

The robot stays on the local network. Maps, history, and device details stay
on the Home Assistant machine.

## License

MIT. See [LICENSE](LICENSE).
