# Changelog

## 0.7.5

- Untested Dreame models are forwarded to the Dreame cloud so the official app keeps working, and Cloudless Bots records the traffic.
- Supported L10s Ultra Gen 2 models stay on the local control path.
- The setup page can keep a full capture for an untested robot, including encrypted and plain traffic. Nothing is stripped yet.

## 0.7.4

- Cloudless Bots now supports the L10s Ultra Gen 2 models `dreame.vacuum.r2469a`, `dreame.vacuum.r2469x`, and `dreame.vacuum.r5020a`.
- The README lists those models in a Supported models section.

## 0.7.3

- Live integration tests now start the local service, DNS, setup page, a fake robot, and the Home Assistant client together.

## 0.7.2

- The setup page shows one next step, a short progress list, and plainer language.
- Setup docs, App options, and the map panel use the same novice-friendly wording.
- The network step stays current until this machine looks up the robot names at Home Assistant, or until the robot connects.

## 0.7.1

- Property updates skip malformed items instead of crashing.
- HTTP error responses from Home Assistant, Supervisor, and AdGuard Home are closed after use.
- The test suite now requires 100% line coverage and 100% branch coverage.

## 0.7.0

- If AdGuard Home already uses port 53, the setup page can add the Dreame DNS
  rules in one click.
- If AdGuard Home requires a login, the setup page shows the rewrites to add.
- If another DNS server already uses port 53, the setup page shows the Dreame
  DNS rules to add on that server.
- The App uses the Home Assistant Supervisor role, so it can still restart Home Assistant.
- The App includes a custom AppArmor profile.
- After Home Assistant restarts, the setup page creates the Cloudless Bots
  config entry.

## 0.6.0

- The product name is Cloudless Bots.
- The Home Assistant App, integration, setup page, and map panel use that name.

## 0.5.0

- Setup page now walks through service, Home Assistant, DNS, and robot checks.
- Map panel follows the Home Assistant theme and works on a narrow screen.
- Rooms can be cleaned, renamed, merged, and split from the map.
- Schedules use room and day pickers instead of typed IDs.
- Public repository files, license, and supported-model notes are in place.
- Room cards show each room name once, and merge controls stay on one row.
- Cleaning history formats totals and omits missing session duration or area.

## 0.4.0

- Home Assistant App packaging, integration auto-install, and ingress setup page.
