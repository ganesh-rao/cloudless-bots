# Cloudless Bots

This App lets Home Assistant control your Dreame robot on your home network.
The robot talks to Home Assistant instead of the Dreame cloud.

This App works with a Dreame L10s Ultra Gen 2. These model codes work:
`dreame.vacuum.r2469a`, `dreame.vacuum.r2469x`, and `dreame.vacuum.r5020a`.
Other Dreame models are untested.

## Install

1. Pair the robot with the Dreame app once, so it is on your home Wi-Fi.
2. Install and start this App.
3. Open the App. The setup page shows the one thing to do next.
4. If the page asks you to restart Home Assistant, tap that button, wait a
   minute, then come back.
5. Do the network step on that page.
6. Block the robot from the internet in your router. Leave home Wi-Fi on.
7. Turn the robot off and on, then wait until the page says it is ready.

The App adds Cloudless Bots to Home Assistant for you.

## Network step

The robot looks up Dreame names to find the cloud. Those names need to point
at Home Assistant instead. The setup page shows the right path for your home:

- If this App can answer those names, copy the Home Assistant address from
  the page. On your Wi-Fi router, find the DNS setting and set it to that
  address.
- If AdGuard Home is already running, tap **Point the robot here**. If
  AdGuard Home asks you to sign in, the page shows the rules to add there.
- If another DNS server is already running, the page shows the rules to add
  on that server.

Some robots ignore the DNS setting from the router. Blocking the robot from
the internet stops it from reaching the Dreame cloud.

## After setup

The vacuum appears in Home Assistant. Open **Cloudless Map** in the sidebar to
clean a room, rename rooms, draw keep-out areas, and edit schedules.

## If something is stuck

Leave this App running, open the setup page, and do the highlighted step.
If the robot never connects, check the network step, block the robot from the
internet, and turn the robot off and on.
