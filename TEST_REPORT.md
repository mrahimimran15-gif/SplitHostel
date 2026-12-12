# SplitHostel verification report

## Automated checks

Executed on the packaged source with Python and the project's test dependencies:

- `python -m pytest -q` — **19 passed**.
- `python -m compileall -q main.py tests` — passed.
- Extracted inline JavaScript and ran `node --check` — passed.

## Covered behavior

- Signup validation, duplicate accounts, login, authentication, and login attempt limiting.
- Profile updates and room-admin authorization.
- Appliance creation, private-device access restrictions, usage validation, and cross-midnight time handling.
- Custom sharing groups: creator auto-included; selected roommates can view/log; unselected roommates cannot view or log; cross-room user IDs are rejected.
- Shared appliance kWh is divided only among selected members. Three-person test confirms a two-person appliance group leaves the third roommate with zero appliance kWh.
- Electricity bill allocation tested in slab, peak/off-peak, and combined tariff modes; selected-member shares add up to the recorded bill and excluded roommates do not pay for the selected group's logged usage.
- Multiple electricity bills, equal utility bills, settlement balancing, and the worked project example.
- Leaving a room removes membership access and recalculates whether a device remains shared.
- Built-in three-person demo room, rolling 30-day usage history, and seeded demo accounts.

## Manual checks still required before grading

Automated tests do not replace a real browser/deployment check. On the deployed URL, use three separate browser profiles/devices and verify:

1. Login as each demo user and confirm all three sessions remain independent.
2. Create an appliance shared by exactly two roommates; uncheck the third in the sharing dropdown.
3. Confirm the third roommate cannot see the appliance or submit a usage log for it.
4. Log usage from both selected accounts and verify the Home/Crew allocation.
5. Add a real/sample electricity bill and a Wi-Fi bill; verify the totals and settlement transfers.
6. Refresh each browser and confirm the changes are still present.

## Known limitations

- Background updates use four-second polling, not WebSockets.
- Unlogged meter baseline is split equally across the whole room; only logged appliance consumption follows the selected sharing group.
- The combined slab-plus-peak method is a simplified configurable model and must be checked against the actual utility tariff.
- Demo credentials are public and must not be used for private data.
- Persistence depends on the host's disk/database configuration. A temporary local SQLite filesystem can lose data on restart/redeploy.
