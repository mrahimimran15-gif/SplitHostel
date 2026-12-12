# SplitHostel

A web portal that splits shared hostel electricity and utility bills fairly between roommates. It replaces equal splits with
tariff-aware maths, so a roommate who runs a heater does not push everyone else into a more expensive slab.

**Live site:** _add your deployed URL here_  |  **API docs:** `/docs` on the live site

## Features
- Sign up and log in (email and password, JWT), emoji profile with colour and bio
- Rooms with a 6-character invite code. Roles: **ADMIN** (creator, can change room settings and delete any bill) and **MEMBER**
- Devices from a dropdown (or custom), daily use in **hours and minutes**, start time, and **shared devices** (AC, fan) split equally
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
Tables: `users`, `rooms`, `appliances`, `usage`, `bills`, `settlements`.
`users.room_id -> rooms.id`, `appliances.user_id -> users.id`, `usage.appliance_id -> appliances.id`, `bills.room_id -> rooms.id`.

## The maths
- Device energy per log: `kWh = watts x quantity x minutes / 60 / 1000`; a log is spread over the hours it covers (also past midnight)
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

## Demo script (two accounts)
Open the live URL in two browser windows. Sign up as two roommates, create a room in one, join with the code in the other.
Add a shared AC and a personal heater, log some days, add an electricity bill with its units and a Wi-Fi bill, then open Crew and Settle.

## Known limitations
Login attempt limits are kept in memory (one process). Roommates see each other's changes within about 8 seconds, not instantly.
Email addresses are not verified. Rupee amounts are rounded per transfer, so a transfer total can differ by a rupee or two.
Leaving a room deletes that person's logs and shared devices. The combined billing method is a simplified model, check it against your bill.
