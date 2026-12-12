"""API tests. Run from the project folder with: python -m pytest -q"""
import os, sys, tempfile
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["SECRET_KEY"] = "test-only-secret-key-at-least-32-bytes-long"
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest
from fastapi.testclient import TestClient
import main

@pytest.fixture(scope="module")
def c():
    with TestClient(main.app) as client: yield client

def signup(c, n):
    r = c.post("/api/signup", json={"email": f"{n}@mail.com", "password": "secret1", "name": n})
    assert r.status_code == 200; return {"Authorization": "Bearer " + r.json()["token"]}

def make_room(c, names):
    H = {n: signup(c, n) for n in names}
    code = c.post("/api/rooms", json={"name": "Room"}, headers=H[names[0]]).json()["code"]
    for n in names[1:]: assert c.post("/api/rooms/join", json={"code": code}, headers=H[n]).status_code == 200
    return H

def summ(c, h, month="2026-12"): return c.get(f"/api/summary?month={month}", headers=h).json()
def ids(c, h): return {m["name"]: m["id"] for m in summ(c, h)["members"]}

def test_signup_rules(c):
    for e in ["abc", "a@b", "x@y.c", "no at.com"]:
        assert c.post("/api/signup", json={"email": e, "password": "secret1", "name": "N"}).status_code == 400
    assert c.post("/api/signup", json={"email": "ok@mail.com", "password": "123", "name": "N"}).status_code == 400
    signup(c, "dup")
    assert c.post("/api/signup", json={"email": "DUP@mail.com", "password": "secret1", "name": "N"}).status_code == 400

def test_auth_required_and_login(c):
    assert c.get("/api/me").status_code == 401
    assert c.get("/api/me", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    assert c.post("/api/login", json={"email": "dup@mail.com", "password": "wrong"}).status_code == 400
    assert c.post("/api/login", json={"email": "dup@mail.com", "password": "secret1"}).status_code == 200

def test_login_rate_limit(c):
    signup(c, "brute")
    codes = [c.post("/api/login", json={"email": "brute@mail.com", "password": "x"}).status_code for _ in range(6)]
    assert codes[-1] == 429
    assert c.post("/api/login", json={"email": "brute@mail.com", "password": "secret1"}).status_code == 429

def test_profile_edit(c):
    h = signup(c, "prof")
    assert c.put("/api/me", json={"name": "Z", "emoji": "🔥", "color": "#FF7AB6", "bio": "hi"}, headers=h).status_code == 200
    assert c.get("/api/me", headers=h).json()["emoji"] == "🔥"
    assert c.put("/api/me", json={"name": "Z", "emoji": "🔥", "color": "red", "bio": ""}, headers=h).status_code == 422

def test_settings_authorization_and_validation(c):
    H = make_room(c, ["adm", "mem"])
    body = {"name": "R", "phase": 3, "mode": "both", "off_rate": 30, "peak_rate": 45, "ps": 17, "pe": 21, "slabs": "100:16,9999:30", "days": 30, "peak_extra": 5}
    assert c.put("/api/room", json=body, headers=H["mem"]).status_code == 403
    assert c.put("/api/room", json=body, headers=H["adm"]).status_code == 200
    for bad in [{"phase": 2}, {"ps": 5, "pe": 5}, {"slabs": "200:16,100:30"}]:
        assert c.put("/api/room", json={**body, **bad}, headers=H["adm"]).status_code == 400

def test_usage_validation_and_ownership(c):
    H = make_room(c, ["u1", "u2"])
    c.post("/api/appliances", json={"name": "PC", "watts": 400, "qty": 1, "hours": 1}, headers=H["u1"])
    a = c.get("/api/appliances", headers=H["u1"]).json()[0]["id"]
    ok = {"appliance_id": a, "day": "2026-12-01", "hours": 1}
    assert c.post("/api/usage", json=ok, headers=H["u1"]).status_code == 200
    assert c.post("/api/usage", json=ok, headers=H["u2"]).status_code == 404          # not their private device
    assert c.post("/api/usage", json={**ok, "day": "2026-13-45"}, headers=H["u1"]).status_code == 400
    assert c.post("/api/usage", json={**ok, "start": "25:99"}, headers=H["u1"]).status_code == 400
    assert c.post("/api/usage", json={**ok, "hours": 0}, headers=H["u1"]).status_code == 400
    assert c.get("/api/appliances", headers=H["u2"]).json() == []

def test_worked_example_matches_project_report(c):
    """4 roommates, 420 kWh, Rs 19,800: A pays 9,700, B 5,900, C and D 2,100 each (before Wi-Fi)."""
    H = make_room(c, ["A", "B", "C", "D"]); i = ids(c, H["A"])
    c.put("/api/room", json={"name": "R", "phase": 1, "mode": "slab", "off_rate": 30, "peak_rate": 45, "ps": 17, "pe": 21, "slabs": "240:35,9999:63.333333", "days": 30, "peak_extra": 0}, headers=H["A"])
    for n, w in (("A", 1500), ("B", 400)):
        c.post("/api/appliances", json={"name": "Dev", "watts": w, "qty": 1, "hours": 1}, headers=H[n])
        dev = c.get("/api/appliances", headers=H[n]).json()[0]["id"]
        hrs = 80 if n == "A" else 150
        for k in range(hrs // 10 if n == "A" else hrs // 15):
            per = 10 if n == "A" else 15
            assert c.post("/api/usage", json={"appliance_id": dev, "day": f"2026-12-{k+1:02d}", "hours": per, "start": "08:00"}, headers=H[n]).status_code == 200
    assert c.post("/api/bills", json={"type": "Electricity", "amount": 19800, "units": 420, "paid_by": i["A"], "month": "2026-12"}, headers=H["A"]).status_code == 200
    s = summ(c, H["A"]); owed = {m["name"]: m["owed"] for m in s["members"]}
    assert round(s["T"]) == 420 and s["base"] == pytest.approx(240)
    for n, want in (("A", 9700), ("B", 5900), ("C", 2100), ("D", 2100)): assert owed[n] == pytest.approx(want, abs=1)
    assert sum(owed.values()) == pytest.approx(19800, abs=0.5)
    # add a Wi-Fi bill paid by C: ledger must still balance and need at most N-1 transfers
    c.post("/api/bills", json={"type": "Wi-Fi", "amount": 4000, "paid_by": i["C"], "month": "2026-12"}, headers=H["C"])
    s = summ(c, H["A"]); assert sum(m["paid"] - m["owed"] for m in s["members"]) == pytest.approx(0, abs=0.5)
    assert 0 < len(s["transfers"]) <= 3
    assert sum(t["amt"] for t in s["transfers"]) == pytest.approx(sum(m["paid"] - m["owed"] for m in s["members"] if m["paid"] > m["owed"]), abs=3)

def test_two_electricity_bills_are_added(c):
    H = make_room(c, ["e1", "e2"]); i = ids(c, H["e1"])
    for amt in (1000, 500): c.post("/api/bills", json={"type": "Electricity", "amount": amt, "units": 50, "paid_by": i["e1"], "month": "2026-11"}, headers=H["e1"])
    s = summ(c, H["e1"], "2026-11")
    assert sum(m["owed"] for m in s["members"]) == pytest.approx(1500) and sum(m["paid"] for m in s["members"]) == pytest.approx(1500)

def test_bill_rules_and_deletion_rights(c):
    H = make_room(c, ["b1", "b2", "b3"]); i = ids(c, H["b1"])
    base = {"type": "Gas", "amount": 900, "paid_by": i["b2"], "month": "2026-12"}
    assert c.post("/api/bills", json={**base, "type": "Pizza"}, headers=H["b1"]).status_code == 400
    assert c.post("/api/bills", json={**base, "month": "12-2026"}, headers=H["b1"]).status_code == 400
    assert c.post("/api/bills", json={**base, "paid_by": 999999}, headers=H["b1"]).status_code == 400
    assert c.post("/api/bills", json={**base, "type": "Electricity"}, headers=H["b1"]).status_code == 400   # units missing
    assert c.post("/api/bills", json=base, headers=H["b1"]).status_code == 200
    bid = summ(c, H["b1"])["bills"][0]["id"]
    c.delete(f"/api/bills/{bid}", headers=H["b3"]); assert len(summ(c, H["b1"])["bills"]) == 1   # neither payer nor admin
    c.delete(f"/api/bills/{bid}", headers=H["b1"]); assert len(summ(c, H["b1"])["bills"]) == 0   # admin may delete

def test_shared_device_is_split_equally(c):
    H = make_room(c, ["s1", "s2"])
    c.post("/api/appliances", json={"name": "AC", "watts": 1000, "qty": 1, "hours": 1, "shared": True}, headers=H["s1"])
    ac = c.get("/api/appliances", headers=H["s2"]).json()[0]
    assert ac["shared"] == 1
    assert c.post("/api/usage", json={"appliance_id": ac["id"], "day": "2026-12-02", "hours": 4}, headers=H["s2"]).status_code == 200
    s = summ(c, H["s1"])
    assert [m["kwh"] for m in s["members"]] == [pytest.approx(2.0), pytest.approx(2.0)]
    assert s["shared"][0]["kwh"] == pytest.approx(4.0)
    assert c.delete(f"/api/appliances/{ac['id']}", headers=H["s2"]).status_code == 200      # not the owner: ignored
    assert len(c.get("/api/appliances", headers=H["s1"]).json()) == 1

def test_peak_hours_and_combined_mode(c):
    H = make_room(c, ["p1", "p2"]); i = ids(c, H["p1"])
    for n, st in (("p1", "18:00"), ("p2", "09:00")):
        c.post("/api/appliances", json={"name": "Heater", "watts": 1500, "qty": 1, "hours": 1, "start": st}, headers=H[n])
        d = c.get("/api/appliances", headers=H[n]).json()[0]["id"]
        c.post("/api/usage", json={"appliance_id": d, "day": "2026-12-03", "hours": 3, "start": st}, headers=H[n])
    c.post("/api/bills", json={"type": "Electricity", "amount": 5000, "units": 150, "paid_by": i["p1"], "month": "2026-12"}, headers=H["p1"])
    put = lambda mode: c.put("/api/room", json={"name": "R", "phase": 1, "mode": mode, "off_rate": 30, "peak_rate": 45, "ps": 17, "pe": 21, "slabs": "100:16,9999:30", "days": 30, "peak_extra": 10}, headers=H["p1"])
    put("slab"); a = {m["name"]: m["owed"] for m in summ(c, H["p1"])["members"]}
    assert a["p1"] == pytest.approx(a["p2"])
    put("both"); b = {m["name"]: m["owed"] for m in summ(c, H["p1"])["members"]}
    assert b["p1"] > b["p2"] and sum(b.values()) == pytest.approx(5000)

def test_leaving_room_hands_over_admin(c):
    H = make_room(c, ["l1", "l2"])
    c.post("/api/rooms/leave", headers=H["l1"])
    assert summ(c, H["l2"])["room"]["is_admin"] is True
    c.post("/api/rooms/leave", headers=H["l2"])
    assert c.get("/api/summary?month=2026-12", headers=H["l2"]).status_code == 400


def test_builtin_demo_room_has_three_users_and_30_days(c):
    credentials = [
        ("demo1@splithostel.demo", "Ayaan"),
        ("demo2@splithostel.demo", "Mina"),
        ("demo3@splithostel.demo", "Zain"),
    ]
    headers = []
    for email, _ in credentials:
        r = c.post("/api/login", json={"email": email, "password": "DemoRoom2026!"})
        assert r.status_code == 200
        headers.append({"Authorization": "Bearer " + r.json()["token"]})
    s = c.get("/api/summary?month=" + __import__("datetime").date.today().strftime("%Y-%m"), headers=headers[0]).json()
    assert s["room"]["code"] == "DEMO3R"
    assert {m["name"] for m in s["members"]} == {"Ayaan", "Mina", "Zain"}
    assert len(c.get("/api/appliances", headers=headers[1]).json()) >= 3
    db = main.sqlite3.connect(main.DB)
    try:
        days = db.execute("SELECT COUNT(DISTINCT day) FROM usage WHERE user_id IN (SELECT id FROM users WHERE room_id=(SELECT id FROM rooms WHERE code='DEMO3R'))").fetchone()[0]
    finally:
        db.close()
    assert days == 30


def test_shared_appliance_selected_members_only_and_billing(c):
    H = make_room(c, ["owner", "roommate", "excluded"])
    member_ids = ids(c, H["owner"])
    payload = {"name": "Shared AC", "watts": 1000, "qty": 1, "hours": 1,
               "shared": True, "member_ids": [member_ids["roommate"]]}
    assert c.post("/api/appliances", json=payload, headers=H["owner"]).status_code == 200
    owner_apps = c.get("/api/appliances", headers=H["owner"]).json()
    roommate_apps = c.get("/api/appliances", headers=H["roommate"]).json()
    excluded_apps = c.get("/api/appliances", headers=H["excluded"]).json()
    ac = owner_apps[0]
    assert set(ac["member_ids"]) == {member_ids["owner"], member_ids["roommate"]}
    assert len(roommate_apps) == 1
    assert excluded_apps == []

    log = {"appliance_id": ac["id"], "day": "2026-12-05", "hours": 6, "start": "18:00"}
    assert c.post("/api/usage", json=log, headers=H["owner"]).status_code == 200
    assert c.post("/api/usage", json=log, headers=H["roommate"]).status_code == 200
    assert c.post("/api/usage", json=log, headers=H["excluded"]).status_code == 404

    # 12 kWh total logged (both users logged 6h); 6 kWh allocated to each selected member.
    s = summ(c, H["owner"])
    kwh = {m["name"]: m["kwh"] for m in s["members"]}
    assert kwh["owner"] == pytest.approx(6.0)
    assert kwh["roommate"] == pytest.approx(6.0)
    assert kwh["excluded"] == pytest.approx(0.0)

    ids_by_name = {m["name"]: m["id"] for m in s["members"]}
    assert c.post("/api/bills", json={"type": "Electricity", "amount": 600,
        "units": 12, "paid_by": ids_by_name["owner"], "month": "2026-12"}, headers=H["owner"]).status_code == 200
    billed = summ(c, H["owner"])
    owed = {m["name"]: m["owed"] for m in billed["members"]}
    assert owed["owner"] == pytest.approx(300.0)
    assert owed["roommate"] == pytest.approx(300.0)
    assert owed["excluded"] == pytest.approx(0.0)
    assert sum(owed.values()) == pytest.approx(600.0)


def test_shared_member_ids_reject_other_room_users(c):
    H = make_room(c, ["group_owner", "group_member"])
    outsider = signup(c, "outside")
    assert c.post("/api/appliances", json={"name": "AC", "watts": 1000, "qty": 1,
        "hours": 1, "shared": True, "member_ids": [999999]}, headers=H["group_owner"]).status_code == 400
    # A real user ID from another room is rejected as well.
    outsider_id = c.get("/api/me", headers=outsider).json()["id"]
    assert c.post("/api/appliances", json={"name": "AC", "watts": 1000, "qty": 1,
        "hours": 1, "shared": True, "member_ids": [outsider_id]}, headers=H["group_owner"]).status_code == 400


@pytest.mark.parametrize("mode", ["slab", "tou", "both"])
def test_selected_sharing_group_billing_balances_in_all_tariff_modes(c, mode):
    H = make_room(c, [f"{mode}_owner", f"{mode}_partner", f"{mode}_outsider"])
    i = ids(c, H[f"{mode}_owner"])
    assert c.post("/api/appliances", json={"name": "Pair AC", "watts": 1000, "qty": 1,
        "hours": 1, "shared": True, "member_ids": [i[f"{mode}_partner"]]}, headers=H[f"{mode}_owner"]).status_code == 200
    aid = c.get("/api/appliances", headers=H[f"{mode}_owner"]).json()[0]["id"]
    assert c.post("/api/usage", json={"appliance_id": aid, "day": "2026-12-06", "hours": 2,
        "start": "18:00"}, headers=H[f"{mode}_owner"]).status_code == 200
    config = {"name": "R", "phase": 1, "mode": mode, "off_rate": 20, "peak_rate": 40,
              "ps": 17, "pe": 21, "slabs": "100:20,9999:40", "days": 30, "peak_extra": 7}
    assert c.put("/api/room", json=config, headers=H[f"{mode}_owner"]).status_code == 200
    assert c.post("/api/bills", json={"type": "Electricity", "amount": 200, "units": 2,
        "paid_by": i[f"{mode}_owner"], "month": "2026-12"}, headers=H[f"{mode}_owner"]).status_code == 200
    s = summ(c, H[f"{mode}_owner"])
    owed = {m["name"]: m["owed"] for m in s["members"]}
    assert owed[f"{mode}_owner"] == pytest.approx(100)
    assert owed[f"{mode}_partner"] == pytest.approx(100)
    assert owed[f"{mode}_outsider"] == pytest.approx(0)
    assert sum(owed.values()) == pytest.approx(200)


def test_selected_shared_member_leaving_room_removes_their_access(c):
    H = make_room(c, ["leaver_owner", "leaver_member", "leaver_other"])
    i = ids(c, H["leaver_owner"])
    c.post("/api/appliances", json={"name": "Pair fan", "watts": 75, "qty": 1,
        "hours": 1, "shared": True, "member_ids": [i["leaver_member"]]}, headers=H["leaver_owner"])
    aid = c.get("/api/appliances", headers=H["leaver_owner"]).json()[0]["id"]
    assert len(c.get("/api/appliances", headers=H["leaver_member"]).json()) == 1
    c.post("/api/rooms/leave", headers=H["leaver_member"])
    assert c.get("/api/appliances", headers=H["leaver_other"]).json() == []
    assert c.get("/api/appliances", headers=H["leaver_owner"]).json()[0]["shared"] == 0
    assert c.post("/api/usage", json={"appliance_id": aid, "day": "2026-12-07", "hours": 1},
                  headers=H["leaver_other"]).status_code == 404
