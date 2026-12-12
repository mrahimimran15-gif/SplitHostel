# SplitHostel

A web portal that splits shared hostel electricity and utility bills fairly between roommates. It replaces equal splits with
tariff-aware maths, so a roommate who runs a heater does not push everyone else into a more expensive slab.

**Live site:** _add your deployed URL here_  |  **API docs:** `/docs` on the live site

## Features
- Sign up and log in (email and password, JWT), emoji profile with colour and bio
- Rooms with a 6-character invite code. Roles: **ADMIN** (creator, can change room settings and delete any bill) and **MEMBER**
- Devices from a dropdown (or custom), daily use in **hours and minutes**, start time, and **custom appliance sharing groups** (select exactly which roommates share each device)
- Usage is **logged per day**. Only logged days count, nothing is projected forward
- Billing methods: **slabs**, **peak / off-peak**, or **slabs plus a peak extra**. 1-phase or 3-phase meter with a load warning
- Bills: electricity, gas, Wi-Fi, water, groceries, maintenance, other (several payers allowed)
- Everyone's usage page, hourly usage chart, settle-up with the fewest transfers (at most N-1), PENDING / PAID toggles, CSV export

## Architecture
```
Browser (HTML, CSS, vanilla JS)  --JSON over HTTPS-->  FastAPI (Python)  --SQL-->  SQLite
   static/index.html                 main.py: auth, validation,             splithostel.db
                                     tariff engine, debt simplifier
```
Tables: `users`, `rooms`, `appliances`, `appliance_members`, `usage`, `bills`, `settlements`, `app_meta`.
`users.room_id -> rooms.id`, `appliances.user_id -> users.id`, `usage.appliance_id -> appliances.id`, `bills.room_id -> rooms.id`.

## The maths
- Device energy per log: `kWh = watts x quantity x minutes / 60 / 1000`; a log is spread over the hours it covers (also past midnight). Personal usage is assigned to its owner; shared usage is divided equally among the appliance's selected members.
- Slabs: `baseline = meter units - logged units` is split equally and priced at the lowest slabs; the extra cost of the higher slabs
  (`slab(T) - slab(baseline)`) is shared in proportion to each person's logged kWh
- Peak / off-peak: each person pays for their own peak and off-peak units, baseline is split equally at the off-peak rate
- Both: slab shares plus `peak extra x peak units`
- Shares are scaled so they add up to the real bill. Settle-up nets `paid - owed` and matches the biggest debtor with the biggest creditor
- Worked example (Rs 19,800, 420 kWh, 4 roommates): A 9,700, B 5,900, C 2,100, D 2,100. It is an automated test.

## API (all under `/api`, JSON, `Authorization: Bearer <token>` except signup, login, health)
| Method and path | Purpose |
|---|---|
| POST `/signup`, `/login` | create account, get token (login is rate limited) |
| GET, PUT `/me` | read or edit own profile |
| POST `/rooms`, `/rooms/join`, `/rooms/leave` | create, join or leave a room |
| PUT `/room` | room settings (**admin only**) |
| GET, POST `/appliances`, DELETE `/appliances/{id}` | devices (own and shared) |
| GET, POST `/usage`, DELETE `/usage/{id}` | daily usage logs |
| POST `/bills`, DELETE `/bills/{id}` | bills (delete: payer or admin) |
| GET `/summary?month=YYYY-MM` | engine output: shares, balances, transfers, charts |
| POST `/settle/{key}` | toggle a transfer between PENDING and PAID |
| GET `/health` | health check |

## Run locally
```
pip install -r requirements.txt
python -m uvicorn main:app --reload      # open http://127.0.0.1:8000  (not Live Server)
```
## Tests
```
pip install -r requirements-dev.txt
python -m pytest -q
```
## Deploy (Render)
1. Push this folder to GitHub. 2. On Render choose New, Blueprint (it reads `render.yaml`), or create a Web Service with build
`pip install -r requirements.txt` and start `uvicorn main:app --host 0.0.0.0 --port $PORT`. 3. Set `SECRET_KEY` to a long random value.
Free plans can reset the SQLite file on restart. For lasting data use a persistent disk (set `DB_PATH` to it) or move to PostgreSQL.

## Demo script (three accounts)
Open the live URL in three separate browser profiles or devices and log in as Ayaan, Mina, and Zain. The login page intentionally has no one-click demo-login banner; use the credentials listed below. Add a shared AC, uncheck one roommate in the sharing dropdown, and verify that only the selected pair can see/log it and share its usage cost. Then add a personal device, log several days, add an electricity bill and Wi-Fi bill, and inspect Home, Crew, Bills, and Settle.

## Known limitations
Login attempt limits are kept in memory (one process). Roommates see each other's changes within about 8 seconds, not instantly.
Email addresses are not verified. Rupee amounts are rounded per transfer, so a transfer total can differ by a rupee or two.
Leaving a room deletes that person's logs and shared devices. The combined billing method is a simplified model, check it against your bill.


## Built-in three-person demo room

The app seeds a ready-to-use room automatically on first startup when `DEMO_MODE=true` (the default). It creates three demo users, a shared AC and fans, personal devices, 30 rolling days of dated usage logs, and sample electricity/Wi-Fi/gas bills. The seed is idempotent: restarting the app does not duplicate the room or its history. If the database is wiped by the host, the demo room is rebuilt on the next startup.

**Demo room code:** `DEMO3R`  
**Shared password:** `DemoRoom2026!`

| Roommate | Login email | Password |
|---|---|---|
| Ayaan 😎 | `demo1@splithostel.demo` | `DemoRoom2026!` |
| Mina 🪩 | `demo2@splithostel.demo` | `DemoRoom2026!` |
| Zain 🎧 | `demo3@splithostel.demo` | `DemoRoom2026!` |

Open each account in a separate browser profile or device (or separate tabs; sessions are stored per tab). Changes to profiles, appliances, usage, and bills are picked up by other open sessions within about four seconds when the page is visible. This is polling, not instant WebSocket push.

### Environment variables

Set these in your host's Environment Variables panel:

| Key | Value | Purpose |
|---|---|---|
| `SECRET_KEY` | A long random secret (at least 32 characters) | Signs login tokens. Never commit it to GitHub. |
| `DEMO_MODE` | `true` | Seeds the three-person demo room. Set `false` to disable seeding on fresh databases. |
| `PYTHON_VERSION` | `3.12.7` | Keeps the Render Python runtime consistent with the project. |
| `DB_PATH` | `/var/data/splithostel.db` (only if a persistent disk is mounted at `/var/data`) | Places SQLite on persistent storage. |

**Important hosting note:** `DB_PATH` alone does not create persistent storage. On a host with an ephemeral filesystem, real changes can disappear after a restart/redeploy. The demo room and its sample month will be recreated, but any changes made to the demo data since seeding may be lost. For durable real-user data, attach persistent storage or migrate to managed PostgreSQL.

The demo credentials are intentionally public and are not suitable for private information. Anyone with the URL can log in to these shared demo accounts and change their data. Keep real users in their own accounts and do not enter real personal or billing information in the demo room.

## Appliance sharing groups

A room member can create a shared appliance and choose the other roommates who share it. The creator is always included automatically. Only selected members can see the appliance, log usage against it, and receive its allocated kWh/cost. The appliance's logged consumption is divided equally among its selected members, not the whole room. Unselected roommates receive no share of that appliance's logged consumption. Unlogged meter baseline remains distributed equally across the room. Existing legacy shared appliances are migrated as shared with all current room members. The UI preselects all other room members when enabling sharing; uncheck anyone who is not part of the sharing group. A legacy API request with `shared=true` and no `member_ids` continues to mean all room members for backwards compatibility.
