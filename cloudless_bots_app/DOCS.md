# Cloudless Bots

This App runs Cloudless Bots on the Home Assistant machine. The robot
talks to Home Assistant on your network.

## Install

1. Pair the robot with the Dreame app once, so it is on your home Wi-Fi.
2. Install and start this App.
3. Open the App page.
4. Follow the next step on that page.
5. Restart the robot.

The App installs the **Cloudless Bots** integration into Home Assistant. If the
setup page asks you to restart Home Assistant, do that once.

## DNS

The robot must resolve Dreame hostnames to this Home Assistant machine.

- If this App can use port 53, set your router DNS server to the Home Assistant
  address shown on the setup page.
- If AdGuard Home already uses port 53, open the setup page and
  add the Dreame DNS rules. If AdGuard Home requires a login, the setup page
  shows the rewrites to add in AdGuard Home.
- If another DNS server already uses port 53, the setup page shows the
  Dreame DNS rules to add on that server.

Also block the robot from the internet, and leave LAN access open. Some robots
ignore the DNS server from DHCP and query a public resolver directly.

## After setup

The vacuum appears in Home Assistant. Open **Cloudless Map** in the sidebar to
clean rooms, edit no-go zones and virtual walls, and manage schedules.
