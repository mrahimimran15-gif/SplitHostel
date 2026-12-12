"""SplitHostel API: FastAPI + SQLite. Run with: python -m uvicorn main:app --reload"""
import os, re, sqlite3, hashlib, secrets, time, random
from datetime import datetime, timedelta, date
from contextlib import asynccontextmanager
from pathlib import Path
import jwt
from fastapi import FastAPI, HTTPException, Depends, Header
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

DB = os.getenv("DB_PATH", "splithostel.db")
KEY = os.getenv("SECRET_KEY", "dev-only-change-me")
if KEY == "dev-only-change-me": print("WARNING: SECRET_KEY is not set. Set it before deploying.")
BILL_TYPES = ["Electricity", "Gas", "Wi-Fi", "Water", "Groceries", "Maintenance", "Other"]

DEMO_ENABLED = os.getenv("DEMO_MODE", "true").strip().lower() in ("1", "true", "yes", "on")
DEMO_PASSWORD = "DemoRoom2026!"  # Public demo credential; not for private accounts
DEMO_USERS = [("demo1@splithostel.demo", "Ayaan", "😎", "#FFE94A"), ("demo2@splithostel.demo", "Mina", "🪩", "#FF7AB6"), ("demo3@splithostel.demo", "Zain", "🎧", "#6CF2C2")]

SCHEMA = """
CREATE TABLE IF NOT EXISTS rooms(id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, admin_id INT,
 phase INT DEFAULT 1, mode TEXT DEFAULT 'slab', off_rate REAL DEFAULT 30, peak_rate REAL DEFAULT 45,
 ps INT DEFAULT 17, pe INT DEFAULT 21, slabs TEXT DEFAULT '100:16,200:22,300:28,9999:36', days INT DEFAULT 30, peak_extra REAL DEFAULT 5);
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, email TEXT UNIQUE, pw TEXT, salt TEXT, name TEXT,
 emoji TEXT DEFAULT '😎', color TEXT DEFAULT '#FFE94A', bio TEXT DEFAULT '', room_id INT REFERENCES rooms(id));
CREATE TABLE IF NOT EXISTS appliances(id INTEGER PRIMARY KEY, user_id INT REFERENCES users(id), name TEXT,
 watts REAL, qty INT, mins INT, start_min INT, shared INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS appliance_members(appliance_id INT REFERENCES appliances(id) ON DELETE CASCADE, user_id INT REFERENCES users(id) ON DELETE CASCADE, PRIMARY KEY(appliance_id,user_id));
CREATE TABLE IF NOT EXISTS usage(id INTEGER PRIMARY KEY, user_id INT REFERENCES users(id), appliance_id INT REFERENCES appliances(id), day TEXT, mins INT, start_min INT);
CREATE TABLE IF NOT EXISTS bills(id INTEGER PRIMARY KEY, room_id INT REFERENCES rooms(id), type TEXT, amount REAL,
 units REAL DEFAULT 0, paid_by INT, mode TEXT, month TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS settlements(room_id INT, k TEXT, PRIMARY KEY(room_id, k));
CREATE TABLE IF NOT EXISTS app_meta(k TEXT PRIMARY KEY, v TEXT);
CREATE INDEX IF NOT EXISTS i_usage ON usage(user_id, day);
CREATE INDEX IF NOT EXISTS i_bills ON bills(room_id, month);
"""

@asynccontextmanager
async def lifespan(_):
    c = sqlite3.connect(DB); c.executescript(SCHEMA)
    for stmt in ("ALTER TABLE appliances ADD COLUMN shared INT DEFAULT 0", "ALTER TABLE rooms ADD COLUMN peak_extra REAL DEFAULT 5"):  # upgrade older databases
        try: c.execute(stmt)
        except sqlite3.OperationalError: pass
    c.execute("""INSERT OR IGNORE INTO appliance_members(appliance_id,user_id)
                 SELECT a.id,u.id FROM appliances a JOIN users owner ON owner.id=a.user_id
                 JOIN users u ON u.room_id=owner.room_id WHERE a.shared=1""")
    c.commit(); c.close()
    if DEMO_ENABLED:
        seed_demo()
    yield

app = FastAPI(title="SplitHostel API", lifespan=lifespan)

def q(sql, a=()):
    """Run one SQL statement. SELECT returns a list of dicts, anything else returns the last row id."""
    c = sqlite3.connect(DB); c.row_factory = sqlite3.Row
    cur = c.execute(sql, a); rows = [dict(r) for r in cur.fetchall()]; c.commit(); lid = cur.lastrowid; c.close()
    return rows if sql.lstrip().upper().startswith("SELECT") else lid

def seed_demo():
    """Create a stable three-person demo room with a rolling 30-day usage history."""
    if q("SELECT 1 FROM app_meta WHERE k='demo_seed_v1'"):
        return
    # The reserved .demo addresses are intentionally public demo identities.
    room = q("SELECT id FROM rooms WHERE code='DEMO3R'")
    if room:
        rid = room[0]["id"]
    else:
        rid = q("INSERT INTO rooms(code,name,admin_id,phase,mode,off_rate,peak_rate,ps,pe,slabs,days,peak_extra) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                ("DEMO3R", "Demo Room · 3 roommates", 0, 1, "both", 30, 45, 17, 21, "100:16,200:22,300:28,9999:36", 30, 5))
    ids = []
    for email, name, emoji, color in DEMO_USERS:
        existing = q("SELECT id FROM users WHERE email=?", (email,))
        if existing:
            uid = existing[0]["id"]
            salt = secrets.token_hex(16)
            q("UPDATE users SET pw=?,salt=?,name=?,emoji=?,color=?,bio=?,room_id=? WHERE id=?",
              (hash_pw(DEMO_PASSWORD, salt), salt, name, emoji, color, "Demo roommate · sample activity", rid, uid))
        else:
            salt = secrets.token_hex(16)
            uid = q("INSERT INTO users(email,pw,salt,name,emoji,color,bio,room_id) VALUES(?,?,?,?,?,?,?,?)",
                    (email, hash_pw(DEMO_PASSWORD, salt), salt, name, emoji, color, "Demo roommate · sample activity", rid))
        ids.append(uid)
    q("UPDATE rooms SET admin_id=? WHERE id=?", (ids[0], rid))
    # Seed devices once; each has realistic wattage and clear shared/private ownership.
    app_ids = {}
    devices = [
        (ids[0], "Shared AC", 1500, 1, 180, 18*60, 1, "ac"),
        (ids[0], "Shared ceiling fan", 75, 2, 360, 22*60, 1, "fan"),
        (ids[0], "Laptop", 65, 1, 180, 20*60, 0, "laptop1"),
        (ids[1], "Gaming PC", 400, 1, 150, 19*60, 0, "pc2"),
        (ids[1], "Phone + laptop charging", 45, 1, 120, 21*60, 0, "charge2"),
        (ids[2], "Laptop", 65, 1, 210, 17*60, 0, "laptop3"),
        (ids[2], "Desk lamp", 12, 2, 240, 20*60, 0, "lamp3"),
    ]
    for uid, name, watts, qty, mins, start, shared, key in devices:
        found = q("SELECT id FROM appliances WHERE user_id=? AND name=?", (uid, name))
        aid = found[0]["id"] if found else q("INSERT INTO appliances(user_id,name,watts,qty,mins,start_min,shared) VALUES(?,?,?,?,?,?,?)", (uid,name,watts,qty,mins,start,shared))
        app_ids[key] = aid
        if shared:
            for member_id in ids:
                q("INSERT OR IGNORE INTO appliance_members(appliance_id,user_id) VALUES(?,?)", (aid, member_id))
        else:
            q("INSERT OR IGNORE INTO appliance_members(appliance_id,user_id) VALUES(?,?)", (aid, uid))
    # Last 30 calendar days, including today; deterministic variations make the charts useful.
    today = date.today()
    for offset in range(29, -1, -1):
        day = (today - timedelta(days=offset)).isoformat()
        n = 29 - offset
        # Shared appliance logs are entered by the first roommate and divided across all 3.
        ac_hours = [0, 2, 3, 4, 1, 5, 2][n % 7]
        fan_hours = [5, 7, 8, 6, 9, 4, 7][n % 7]
        if ac_hours:
            q("INSERT INTO usage(user_id,appliance_id,day,mins,start_min) VALUES(?,?,?,?,?)", (ids[0],app_ids["ac"],day,ac_hours*60,18*60))
        q("INSERT INTO usage(user_id,appliance_id,day,mins,start_min) VALUES(?,?,?,?,?)", (ids[0],app_ids["fan"],day,fan_hours*60,22*60))
        private = [(ids[0],"laptop1",[2,3,4,1,3][n%5],20*60), (ids[1],"pc2",[1,2,3,4,2,0][n%6],19*60), (ids[1],"charge2",[1,2,2,3][n%4],21*60), (ids[2],"laptop3",[2,3,4,3,5][n%5],17*60), (ids[2],"lamp3",[2,3,4,1][n%4],20*60)]
        for uid, key, hours, start in private:
            if hours:
                q("INSERT INTO usage(user_id,appliance_id,day,mins,start_min) VALUES(?,?,?,?,?)", (uid,app_ids[key],day,hours*60,start))
    # Add bills for each month represented in the 30-day sample so month switching works.
    months = sorted({(today - timedelta(days=o)).strftime("%Y-%m") for o in range(30)})
    for month in months:
        rows = q("SELECT l.mins,a.watts,a.qty FROM usage l JOIN appliances a ON a.id=l.appliance_id WHERE substr(l.day,1,7)=? AND l.user_id IN (SELECT id FROM users WHERE room_id=?)", (month,rid))
        logged = sum(x["mins"] * x["watts"] * x["qty"] / 60_000 for x in rows)
        units = round(logged * 1.18 + 18, 1)
        amount = round(units * 38)
        if not q("SELECT 1 FROM bills WHERE room_id=? AND month=? AND type='Electricity'", (rid,month)):
            q("INSERT INTO bills(room_id,type,amount,units,paid_by,mode,month,ts) VALUES(?,?,?,?,?,?,?,?)", (rid,"Electricity",amount,units,ids[0],"SLAB",month,time.time()))
        if not q("SELECT 1 FROM bills WHERE room_id=? AND month=? AND type='Wi-Fi'", (rid,month)):
            q("INSERT INTO bills(room_id,type,amount,units,paid_by,mode,month,ts) VALUES(?,?,?,?,?,?,?,?)", (rid,"Wi-Fi",3000,0,ids[1],"EQUAL",month,time.time()))
        if not q("SELECT 1 FROM bills WHERE room_id=? AND month=? AND type='Gas'", (rid,month)):
            q("INSERT INTO bills(room_id,type,amount,units,paid_by,mode,month,ts) VALUES(?,?,?,?,?,?,?,?)", (rid,"Gas",4200,0,ids[2],"EQUAL",month,time.time()))
    q("INSERT OR REPLACE INTO app_meta(k,v) VALUES('demo_seed_v1',?)", (today.isoformat(),))

def bad(msg, code=400): raise HTTPException(code, msg)

# ---------- authentication ----------
FAILS = {}  # email -> times of recent failed logins (in memory, per process)
def hash_pw(pw, salt): return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex()
def token(uid): return jwt.encode({"sub": str(uid), "exp": time.time() + 60 * 86400}, KEY, "HS256")

def user(authorization: str = Header(None)):
    try: uid = int(jwt.decode((authorization or "").split(" ")[-1], KEY, ["HS256"])["sub"])
    except Exception: bad("Please log in again", 401)
    u = q("SELECT * FROM users WHERE id=?", (uid,))
    if not u: bad("Please log in again", 401)
    return u[0]

def room_of(u):
    if not u["room_id"]: bad("Join or create a room first")
    return q("SELECT * FROM rooms WHERE id=?", (u["room_id"],))[0]

def detach(u):
    """Take a user out of their room and clean up what only made sense inside it."""
    rid = u["room_id"]
    if not rid: return
    q("DELETE FROM usage WHERE user_id=? OR appliance_id IN (SELECT id FROM appliances WHERE user_id=? AND shared=1)", (u["id"], u["id"]))
    q("DELETE FROM appliance_members WHERE user_id=?", (u["id"],))
    q("DELETE FROM appliance_members WHERE appliance_id IN (SELECT id FROM appliances WHERE user_id=? AND shared=1)", (u["id"],))
    q("DELETE FROM appliances WHERE user_id=? AND shared=1", (u["id"],))
    q("UPDATE appliances SET shared=(SELECT CASE WHEN COUNT(*)>1 THEN 1 ELSE 0 END FROM appliance_members WHERE appliance_id=appliances.id) WHERE user_id!=?", (u["id"],))
    q("UPDATE users SET room_id=NULL WHERE id=?", (u["id"],))
    rest = q("SELECT id FROM users WHERE room_id=?", (rid,))
    if not rest:
        q("DELETE FROM bills WHERE room_id=?", (rid,)); q("DELETE FROM settlements WHERE room_id=?", (rid,)); q("DELETE FROM rooms WHERE id=?", (rid,))
    else: q("UPDATE rooms SET admin_id=? WHERE id=? AND admin_id=?", (rest[0]["id"], rid, u["id"]))  # admin leaves, someone else takes over

class Signup(BaseModel): email: str; password: str; name: str; emoji: str = "😎"
class Login(BaseModel): email: str; password: str
class Profile(BaseModel):
    name: str = Field(min_length=1, max_length=30); emoji: str = Field(max_length=8)
    color: str = Field(pattern=r"^#[0-9A-Fa-f]{6}$"); bio: str = Field("", max_length=80)
class RoomIn(BaseModel): name: str = Field(min_length=1, max_length=40)
class Join(BaseModel): code: str
class Settings(BaseModel):
    name: str = Field(min_length=1, max_length=40); phase: int; mode: str = Field(pattern="^(slab|tou|both)$"); peak_extra: float = Field(0, ge=0)
    off_rate: float = Field(ge=0); peak_rate: float = Field(ge=0); ps: int = Field(ge=0, le=23); pe: int = Field(ge=0, le=23)
    slabs: str = Field(pattern=r"^\d+:\d+(\.\d+)?(,\d+:\d+(\.\d+)?)*$"); days: int = Field(ge=1, le=31)
class Appliance(BaseModel):
    name: str = Field(min_length=1, max_length=40); watts: float = Field(gt=0, le=10000); qty: int = Field(ge=1, le=20)
    hours: int = Field(0, ge=0, le=24); minutes: int = Field(0, ge=0, le=59); start: str = "18:00"; shared: bool = False; member_ids: list[int] = Field(default_factory=list, max_length=20)
class Use(BaseModel):
    appliance_id: int; day: str; hours: int = Field(0, ge=0, le=24); minutes: int = Field(0, ge=0, le=59); start: str = "18:00"
class Bill(BaseModel):
    type: str; amount: float = Field(gt=0, le=10_000_000); units: float = Field(0, ge=0, le=100_000); paid_by: int; month: str

@app.get("/api/health")
def health(): return {"ok": True}

@app.post("/api/signup")
def signup(b: Signup):
    b.email, b.name = b.email.strip().lower(), b.name.strip()[:30]
    if len(b.email) > 120 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", b.email): bad("Enter a valid email address")
    if not 6 <= len(b.password) <= 100: bad("Password needs 6 to 100 characters")
    if not b.name: bad("Enter your name")
    if len(b.emoji) > 8: b.emoji = "😎"
    if q("SELECT 1 FROM users WHERE email=?", (b.email,)): bad("That email already has an account")
    salt = secrets.token_hex(16)
    return {"token": token(q("INSERT INTO users(email,pw,salt,name,emoji) VALUES(?,?,?,?,?)", (b.email, hash_pw(b.password, salt), salt, b.name, b.emoji)))}

@app.post("/api/login")
def login(b: Login):
    e = b.email.strip().lower()
    FAILS[e] = [t for t in FAILS.get(e, []) if time.time() - t < 300]
    if len(FAILS[e]) >= 5: bad("Too many wrong attempts. Try again in 5 minutes.", 429)
    u = q("SELECT * FROM users WHERE email=?", (e,))
    if not u or hash_pw(b.password, u[0]["salt"]) != u[0]["pw"]: FAILS[e].append(time.time()); bad("Wrong email or password")
    FAILS.pop(e, None); return {"token": token(u[0]["id"])}

@app.get("/api/me")
def me(u=Depends(user)): return {k: u[k] for k in ("id", "email", "name", "emoji", "color", "bio", "room_id")}

@app.put("/api/me")
def edit_me(p: Profile, u=Depends(user)):
    q("UPDATE users SET name=?,emoji=?,color=?,bio=? WHERE id=?", (p.name.strip() or u["name"], p.emoji, p.color, p.bio, u["id"])); return {"ok": 1}

# ---------- rooms and roles (the creator is ADMIN, everyone else MEMBER) ----------
@app.post("/api/rooms")
def new_room(r: RoomIn, u=Depends(user)):
    detach(u)
    for _ in range(20):
        code = "".join(random.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
        if not q("SELECT 1 FROM rooms WHERE code=?", (code,)): break
    rid = q("INSERT INTO rooms(code,name,admin_id) VALUES(?,?,?)", (code, r.name.strip(), u["id"]))
    q("UPDATE users SET room_id=? WHERE id=?", (rid, u["id"])); return {"code": code}

@app.post("/api/rooms/join")
def join(j: Join, u=Depends(user)):
    r = q("SELECT id FROM rooms WHERE code=?", (j.code.strip().upper(),))
    if not r: bad("No room with that code", 404)
    if r[0]["id"] != u["room_id"]:
        detach(u); q("UPDATE users SET room_id=? WHERE id=?", (r[0]["id"], u["id"]))
    return {"ok": 1}

@app.post("/api/rooms/leave")
def leave(u=Depends(user)): detach(u); return {"ok": 1}

@app.put("/api/room")
def settings(s: Settings, u=Depends(user)):
    r = room_of(u)
    if r["admin_id"] != u["id"]: bad("Only the room admin can change this", 403)
    ups = [int(p.split(":")[0]) for p in s.slabs.split(",")]
    if s.phase not in (1, 3): bad("Meter must be single phase or three phase")
    if s.ps == s.pe: bad("Peak start and end must be different hours")
    if ups != sorted(set(ups)): bad("Slab limits must go up, like 100:16,200:22,9999:36")
    q("UPDATE rooms SET name=?,phase=?,mode=?,off_rate=?,peak_rate=?,ps=?,pe=?,slabs=?,days=?,peak_extra=? WHERE id=?",
      (s.name.strip(), s.phase, s.mode, s.off_rate, s.peak_rate, s.ps, s.pe, s.slabs, s.days, s.peak_extra, r["id"])); return {"ok": 1}

# ---------- devices and daily usage logs ----------
def start_min(s):
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", s.strip())
    if not m or int(m[1]) > 23 or int(m[2]) > 59: bad("Start time must look like 18:30")
    return int(m[1]) * 60 + int(m[2])

def appliance_members(aid):
    rows = q("SELECT user_id FROM appliance_members WHERE appliance_id=? ORDER BY user_id", (aid,))
    if rows: return [x["user_id"] for x in rows]
    # Backward compatibility for old shared rows not yet migrated.
    a = q("SELECT * FROM appliances WHERE id=?", (aid,))
    if not a: return []
    if a[0]["shared"]:
        return [x["id"] for x in q("SELECT id FROM users WHERE room_id=(SELECT room_id FROM users WHERE id=?)", (a[0]["user_id"],))]
    return [a[0]["user_id"]]

def my_device(i, u):
    a = q("SELECT id FROM appliances WHERE id=?", (i,))
    return bool(a and u["id"] in appliance_members(i))

@app.get("/api/appliances")
def my_apps(u=Depends(user)):
    rows = q("SELECT * FROM appliances WHERE user_id=? OR id IN (SELECT appliance_id FROM appliance_members WHERE user_id=?)", (u["id"], u["id"]))
    for a in rows:
        a["member_ids"] = appliance_members(a["id"])
        a["shared"] = int(len(a["member_ids"]) > 1)
    return rows

@app.post("/api/appliances")
def add_app(a: Appliance, u=Depends(user)):
    mins = min(1440, a.hours * 60 + a.minutes)
    if mins < 1: bad("Add at least 1 minute of daily use")
    room = room_of(u)
    members = {x["id"] for x in q("SELECT id FROM users WHERE room_id=?", (room["id"],))}
    requested = set(a.member_ids)
    if not a.shared:
        requested = set()
    elif not requested:  # legacy clients that only send shared=true still mean the whole room
        requested = members - {u["id"]}
    invalid = requested - members
    if invalid: bad("Choose only members of your current room")
    participants = {u["id"]} | requested
    aid = q("INSERT INTO appliances(user_id,name,watts,qty,mins,start_min,shared) VALUES(?,?,?,?,?,?,?)",
            (u["id"], a.name.strip(), a.watts, a.qty, mins, start_min(a.start), int(len(participants) > 1)))
    for uid in participants:
        q("INSERT INTO appliance_members(appliance_id,user_id) VALUES(?,?)", (aid, uid))
    return {"ok": 1, "id": aid, "member_ids": sorted(participants)}

@app.delete("/api/appliances/{i}")
def del_app(i: int, u=Depends(user)):
    if q("SELECT 1 FROM appliances WHERE id=? AND user_id=?", (i, u["id"])):  # only whoever added a device can remove it
        q("DELETE FROM usage WHERE appliance_id=?", (i,)); q("DELETE FROM appliance_members WHERE appliance_id=?", (i,)); q("DELETE FROM appliances WHERE id=?", (i,))
    return {"ok": 1}

@app.get("/api/usage")
def my_usage(month: str, u=Depends(user)):
    return q("SELECT l.id, l.user_id, l.day, l.mins, l.start_min, a.name, a.watts, a.qty, a.shared, a.id appliance_id FROM usage l JOIN appliances a ON a.id=l.appliance_id WHERE l.user_id=? AND substr(l.day,1,7)=? ORDER BY l.day DESC, l.id DESC", (u["id"], month))

@app.post("/api/usage")
def log_usage(b: Use, u=Depends(user)):
    try: datetime.strptime(b.day, "%Y-%m-%d")
    except ValueError: bad("Pick a real date")
    if not my_device(b.appliance_id, u): bad("Device not found", 404)
    mins = min(1440, b.hours * 60 + b.minutes)
    if mins < 1: bad("Add at least 1 minute of use")
    q("INSERT INTO usage(user_id,appliance_id,day,mins,start_min) VALUES(?,?,?,?,?)", (u["id"], b.appliance_id, b.day, mins, start_min(b.start))); return {"ok": 1}

@app.delete("/api/usage/{i}")
def del_usage(i: int, u=Depends(user)):
    q("DELETE FROM usage WHERE id=? AND (user_id=? OR appliance_id IN (SELECT id FROM appliances WHERE user_id=?))", (i, u["id"], u["id"])); return {"ok": 1}

# ---------- bills and settlements ----------
@app.post("/api/bills")
def add_bill(b: Bill, u=Depends(user)):
    r = room_of(u)
    if b.type not in BILL_TYPES: bad("Unknown bill type")
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", b.month): bad("Month must look like 2026-12")
    if not q("SELECT 1 FROM users WHERE id=? AND room_id=?", (b.paid_by, r["id"])): bad("The payer must be in this room")
    if b.type == "Electricity" and b.units <= 0: bad("Enter the units (kWh) printed on the electricity bill")
    q("INSERT INTO bills(room_id,type,amount,units,paid_by,mode,month,ts) VALUES(?,?,?,?,?,?,?,?)",
      (r["id"], b.type, b.amount, b.units, b.paid_by, "SLAB" if b.type == "Electricity" else "EQUAL", b.month, time.time())); return {"ok": 1}

@app.delete("/api/bills/{i}")
def del_bill(i: int, u=Depends(user)):
    r = room_of(u)  # only the person who paid it, or the room admin, can delete a bill
    q("DELETE FROM bills WHERE id=? AND room_id=? AND (paid_by=? OR ?=?)", (i, r["id"], u["id"], r["admin_id"], u["id"])); return {"ok": 1}

@app.post("/api/settle/{k}")
def toggle(k: str, u=Depends(user)):
    rid = room_of(u)["id"]
    if not re.fullmatch(r"[\w-]{1,60}", k): bad("Bad key")
    if q("SELECT 1 FROM settlements WHERE room_id=? AND k=?", (rid, k)): q("DELETE FROM settlements WHERE room_id=? AND k=?", (rid, k))
    else: q("INSERT INTO settlements VALUES(?,?)", (rid, k))
    return {"ok": 1}

# ---------- marginal tariff-slab attribution engine ----------
def slab_cost(slabs, x):
    """Progressive cost of x units: each slab 'upto:rate' charges only the units inside its range."""
    cost, lo, rate = 0.0, 0, 0.0
    for part in slabs.split(","):
        hi, rate = part.split(":"); hi, rate = int(hi), float(rate)
        if x > lo: cost += (min(x, hi) - lo) * rate
        lo = hi
    return cost + max(0, x - lo) * rate  # units past the last slab keep the last rate

def minutes_per_hour(a):
    """Spread one usage log over the 24 hours of the day (a log may run past midnight)."""
    f, t, left = [0] * 24, a["start_min"], a["mins"]
    while left > 0:
        take = min(left, 60 - t % 60); f[(t // 60) % 24] += take; left -= take; t += take
    return f

def in_peak(r, h): return r["ps"] <= h < r["pe"] if r["ps"] < r["pe"] else (h >= r["ps"] or h < r["pe"])

@app.get("/api/summary")
def summary(month: str, u=Depends(user)):
    r = room_of(u); N_members = q("SELECT id,name,emoji,color,bio FROM users WHERE room_id=?", (r["id"],)); N = len(N_members)
    apps = q("SELECT * FROM appliances WHERE user_id IN (SELECT id FROM users WHERE room_id=?)", (r["id"],))
    for app_row in apps:
        app_row["member_ids"] = appliance_members(app_row["id"])
    # Only usage that was actually logged in this month counts. Nothing is projected forward.
    logs = q("SELECT l.*, a.watts, a.qty, a.shared, a.name FROM usage l JOIN appliances a ON a.id=l.appliance_id WHERE l.user_id IN (SELECT id FROM users WHERE room_id=?) AND substr(l.day,1,7)=?", (r["id"], month))
    load, sh = {}, {}
    for a in logs:  # kW drawn by the whole room in each (day, hour), used for the phase check
        kw = a["watts"] * a["qty"] / 1000
        for h, mn in enumerate(minutes_per_hour(a)): load[(a["day"], h)] = load.get((a["day"], h), 0) + kw * mn / 60
        if len(appliance_members(a["appliance_id"])) > 1: sh[a["appliance_id"]] = sh.get(a["appliance_id"], 0) + kw * a["mins"] / 60
    for m in N_members:
        m["H"], m["apps"] = [0.0] * 24, [x for x in apps if x["user_id"] == m["id"] and m["id"] in x["member_ids"] and len(x["member_ids"]) == 1]
        for a in logs:
            participants = appliance_members(a["appliance_id"])
            if m["id"] in participants:
                kw = a["watts"] * a["qty"] / 1000 / max(len(participants), 1)
                for h, mn in enumerate(minutes_per_hour(a)): m["H"][h] += kw * mn / 60
        m["days"] = len({x["day"] for x in logs if m["id"] in appliance_members(x["appliance_id"])})
        m["kwh"] = sum(m["H"]); m["peak"] = sum(x for h, x in enumerate(m["H"]) if in_peak(r, h)); m["off"] = m["kwh"] - m["peak"]
    bills = q("SELECT * FROM bills WHERE room_id=? AND month=? ORDER BY ts DESC", (r["id"], month))
    els = [b for b in bills if b["mode"] == "SLAB"]  # several electricity bills in a month are added together
    el = {"amount": sum(b["amount"] for b in els), "units": sum(b["units"] for b in els)} if els else None
    S = sum(m["kwh"] for m in N_members); T = max(el["units"] if el else 0, S); base = T - S
    if r["mode"] != "tou":
        bc, tot = slab_cost(r["slabs"], base), slab_cost(r["slabs"], T)
        for m in N_members: m["own"] = bc / max(N, 1) + ((tot - bc) * m["kwh"] / S if S else 0)
        if r["mode"] == "both":  # slab price, plus an extra charge on every unit used in the peak window
            for m in N_members: m["own"] += r["peak_extra"] * m["peak"]
            tot += r["peak_extra"] * sum(m["peak"] for m in N_members)
    else:
        for m in N_members: m["own"] = base * r["off_rate"] / max(N, 1) + m["off"] * r["off_rate"] + m["peak"] * r["peak_rate"]
        tot = sum(m["own"] for m in N_members)
    k = el["amount"] / tot if el and tot else 1  # scale so the shares add up to the real bill
    for m in N_members:
        m["own"] *= k; m["owed"] = m["own"] if el else 0; m["paid"] = 0
    byid = {m["id"]: m for m in N_members}
    for b in bills:
        if b["mode"] == "EQUAL":
            for m in N_members: m["owed"] += b["amount"] / N
        if b["paid_by"] in byid: byid[b["paid_by"]]["paid"] += b["amount"]
    cr = sorted([[m["id"], m["paid"] - m["owed"]] for m in N_members if m["paid"] - m["owed"] > .5], key=lambda x: -x[1])
    de = sorted([[m["id"], m["paid"] - m["owed"]] for m in N_members if m["paid"] - m["owed"] < -.5], key=lambda x: x[1])
    done = {x["k"] for x in q("SELECT k FROM settlements WHERE room_id=?", (r["id"],))}; tr = []
    while cr and de:  # greedy: biggest debtor pays biggest creditor, at most N-1 transfers
        a = min(cr[0][1], -de[0][1]); key = f"{month}_{de[0][0]}_{cr[0][0]}_{round(a)}"
        tr.append({"from": de[0][0], "to": cr[0][0], "amt": round(a), "key": key, "done": key in done})
        cr[0][1] -= a; de[0][1] += a
        if cr[0][1] < .5: cr.pop(0)
        if de[0][1] > -.5: de.pop(0)
    lo, ladder = 0, []
    for part in r["slabs"].split(","):
        hi, rate = part.split(":"); hi = int(hi)
        ladder.append({"lo": lo + 1, "hi": hi, "rate": float(rate), "used": max(0, min(T, hi) - lo)}); lo = hi
    return {"room": {**r, "is_admin": r["admin_id"] == u["id"]}, "me": u["id"], "members": N_members, "bills": bills, "T": T, "base": base,
            "has_bill": bool(el), "shared": [{"name": a["name"], "kwh": sh.get(a["id"], 0), "member_ids": a["member_ids"], "members": [m["name"] for m in N_members if m["id"] in a["member_ids"]]} for a in apps if len(a["member_ids"]) > 1],
            "hourly": [sum(m["H"][h] for m in N_members) for h in range(24)], "max_kw": max(load.values(), default=0),
            "cap_kw": 20 if r["phase"] == 3 else 6.9, "transfers": tr, "ladder": ladder}

@app.get("/")
def home(): return FileResponse(Path(__file__).parent / "static" / "index.html")
