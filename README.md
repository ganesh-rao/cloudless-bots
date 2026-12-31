# Cloudless Bots

Control a robot vacuum from Home Assistant, operating locally your home network. The robot
talks to Home Assistant instead of the manufacturer's cloud. You can start a clean,
send the robot home, edit rooms, and set schedules. You can also use Apple Home to start,
stop, and dock the vacuum through the HomeKit Bridge.

You can install **Cloudless Bots** as an Home Assistant App.

At the moment, only select Dreame robots are supported. I'm keen to add support for other robot vaccums and manufacturers. See unsupported models below.

## Before you start

- The robot is already on your home Wi-Fi. Use the manufacturer's (Dreame) app once to do that.
- Home Assistant, with **Settings → Apps** available

## Supported models

- Dreame L10s Ultra Gen 2
  - `dreame.vacuum.r2469a`
  - `dreame.vacuum.r2469x`
  - `dreame.vacuum.r5020a`

Other Dreame models are untested. If an untested robot connects, Cloudless
Bots forwards its traffic to the Dreame cloud so the official app keeps
working, and the setup page can keep a full capture. Nothing is stripped
from that capture yet. Leave an untested robot on the internet.

Live camera streaming and firmware updates still use the Dreame cloud.

## What you can do fully locally

- Start, pause, stop, dock, and find the robot
- Change suction, water, and cleaning mode
- Clean selected rooms
- Wash and dry the mops, and empty the dustbin
- See battery, errors, and replacement reminders
- Open the map, rename rooms, and draw keep-out areas
- Set cleaning schedules and look at cleaning history

Apple Home can start, stop, and dock the vacuum. Room cleaning stays in
Home Assistant.

## Install

1. In Home Assistant, open **Settings → Apps → Install app**.
2. Add this repository: `https://github.com/ganesh-rao/cloudless-bots`
3. Install **Cloudless Bots**, then start it.
4. Open the App. The setup page tells you the one thing to do next.
5. If the page asks you to restart Home Assistant, tap that button, wait a
   minute, then come back.
6. Do the network step on that page. This is the important one: the robot
   must find Home Assistant instead of the Dreame cloud.
7. Follow the setup page. If it asks you to block the robot from the internet, do that and leave home Wi-Fi on. If it says to keep using the official Dreame app, leave the robot on the internet.
8. Turn the robot off and on, then wait until the setup page says it is ready.

The App adds Cloudless Bots to Home Assistant for you. You do not need to
fill in an address or port.

### The network step

The robot looks up Dreame names to find the cloud. Those names need to point
at Home Assistant instead. The setup page shows the right path for your home:

- If this App can answer those names, copy the Home Assistant address from
  the page. On your Wi-Fi router, find the DNS setting and set it to that
  address.
- If AdGuard Home is already running, tap **Point the robot here**. If
  AdGuard Home asks you to sign in, the page shows the rules to add there.
- If another DNS server is already running, the page shows the rules to add
  on that server.

Some supported robots ignore the DNS setting from the router and still try
the internet. Blocking those robots from the internet stops that. Leave an
untested robot on the internet so the official Dreame app keeps working.

## After setup

Open the vacuum in Home Assistant for everyday cleaning. Open **Cloudless Map**
in the sidebar to clean a room, rename rooms, draw keep-out areas, and edit
schedules.

On the map:

- **Keep out** marks a place the robot should avoid
- **Don't mop** marks a place the robot should vacuum, but not mop
- **Wall** draws a line the robot should not cross
- Tap a room to rename it, clean it, split it, or merge it with another room

## Apple Home

1. Turn on the HomeKit Bridge in Home Assistant.
2. Include the Cloudless Bots vacuum.
3. Pair the bridge in Apple Home.

Siri can then start, stop, or dock the vacuum.

## If something is stuck

- Leave the Cloudless Bots App running.
- Open the App setup page and do the highlighted step.
- After a Home Assistant restart, wait a minute, then open the setup page again.
- If the robot never connects, check the network step and turn the robot
  off and on.

## Manual install

Use this only if Home Assistant Apps are not available.

1. Copy this repository to the Home Assistant machine.
2. Install and start the service:

```bash
sudo ./deploy/install.sh
```

3. Point the robot at that machine, as the setup page describes.
4. Follow the setup page. Leave an untested robot on the internet.
5. Turn the robot off and on.
6. In Home Assistant, add the **Cloudless Bots** integration.
   Leave the address as `127.0.0.1` if Home Assistant and this service are
   on the same machine.
7. Add `deploy/homekit.yaml` to `configuration.yaml`, restart Home Assistant,
   and pair the HomeKit Bridge in Apple Home.

## Check that it is running

```bash
curl http://127.0.0.1:8787/health
curl http://127.0.0.1:8787/status
```

`online: true` means the robot has connected.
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

The robot stays on your home network. Maps, history, and device details stay
on the Home Assistant machine.

## License

MIT. See [LICENSE](LICENSE).
