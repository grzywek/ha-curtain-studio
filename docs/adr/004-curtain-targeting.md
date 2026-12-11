# 004: A service call without a curtain goes to every curtain

Date: 2026-12-11. Status: accepted.

## Context

Up to and including 2.3.0, a service call without `curtain` went to the curtain that was set up first. That was fine with one curtain. With two, say one at home and one in the garage, an automation that leaves out `curtain` would hit whichever one Home Assistant loaded first. This record changes that for the release after 2.3.0.

## Decision

- `curtain` accepts a Bluetooth address, a device id, any entity of the curtain's device, a list of those, or `all`.
- Without `curtain`, the call goes to every curtain. With one curtain, nothing changes.
- Exception: `speed_test` measures the Bluetooth link to one curtain. When there are several curtains and none is named, or `all` is given, it refuses with "Pick one curtain".
- Schedule rules keep their optional `curtain`. Empty means every curtain.
- Each curtain has its own *Schedule* switch and its own fallback (what it shows when no rule applies). A curtain without its own fallback uses the schedule's fallback for every curtain.

## Rejected options

- **Keep "first curtain"**: the result depends on load order.
- **Refuse calls without a curtain when there are several**: existing automations would break as soon as a second curtain is added. Also, a whole-house action usually means "all".
