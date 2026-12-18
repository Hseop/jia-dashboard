"""Local KST valuation history. Never infer flows from changes in NAV."""
from contextlib import contextmanager, closing
from datetime import datetime, timezone, timedelta
import json
import sqlite3

KST = timezone(timedelta(hours=9))


@contextmanager
def storage(home):
    path = home / "history.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        path.chmod(0o600)
        db.execute("PRAGMA secure_delete=ON")
        db.execute("""CREATE TABLE IF NOT EXISTS valuation(
            day TEXT PRIMARY KEY, at TEXT, nav TEXT, stocks TEXT, fx TEXT, detail TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS member(
            profile TEXT, day TEXT, PRIMARY KEY(profile,day))""")
        db.execute("""CREATE TABLE IF NOT EXISTS flows(
            day TEXT PRIMARY KEY, prior TEXT, flow TEXT NOT NULL)""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS invalidate AFTER DELETE ON valuation
            BEGIN DELETE FROM flows WHERE day=OLD.day OR prior=OLD.day; END""")
        db.execute("CREATE TABLE IF NOT EXISTS observed_stock(day TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("""CREATE TRIGGER IF NOT EXISTS remove_observed AFTER DELETE ON valuation
            BEGIN DELETE FROM observed_stock WHERE day=OLD.day; END""")
        db.execute("""CREATE TABLE IF NOT EXISTS prices (
            slot INTEGER, profile TEXT, currency TEXT, symbol TEXT, at TEXT, price TEXT,
            PRIMARY KEY(slot,profile,currency,symbol))""")
        db.execute("""CREATE TABLE IF NOT EXISTS historical_close (
            profile TEXT, currency TEXT, symbol TEXT, day TEXT, value TEXT NOT NULL,
            PRIMARY KEY(profile,currency,symbol,day))""")
        db.execute("""CREATE TABLE IF NOT EXISTS action_check (
            profile TEXT, currency TEXT, symbol TEXT, day TEXT, value TEXT NOT NULL,
            PRIMARY KEY(profile,currency,symbol,day))""")
        db.execute("CREATE TABLE IF NOT EXISTS kmb_fx(day TEXT PRIMARY KEY,value TEXT NOT NULL)")
        db.execute("""CREATE TABLE IF NOT EXISTS kis_result(
            profile TEXT,day TEXT,symbol TEXT,bq TEXT,ba TEXT,sq TEXT,sa TEXT,
            gain TEXT,fee TEXT,tax TEXT,interest TEXT,PRIMARY KEY(profile,day,symbol))""")
        yield db


def purge(home, pid):
    if not (home / "history.sqlite3").exists():
        return
    with storage(home) as db:
        db.execute("DELETE FROM kis_result WHERE profile=?", (pid,))
        db.execute("DELETE FROM action_check WHERE profile=?", (pid,))
        db.execute("DELETE FROM historical_close WHERE profile=?", (pid,))
        db.execute("DELETE FROM prices WHERE profile=?", (pid,))
        db.execute("DELETE FROM valuation WHERE day IN (SELECT day FROM member WHERE profile=?)", (pid,))
        db.execute("DELETE FROM member WHERE day NOT IN (SELECT day FROM valuation)")


def record(home, data):
    at, totals = data["as_of"], data["totals"]
    day = datetime.fromisoformat(at.replace("Z","+00:00")).astimezone(KST).date().isoformat()
    accounts = data["accounts"]
    if not accounts or any(a.get("stale") for a in accounts):
        return False
    ids = {a["profile_id"] for a in accounts}
    if any(e["profile_id"] and e["profile_id"] not in ids for e in data["errors"]):
        return False
    nav = totals["equity_krw"] if totals["status"] == "calculated" else None
    stocks = totals["observed_securities_krw"]
    partial = None
    if stocks is None and data.get("positions") and totals["fx_rate"]:
        from monitor import exposure
        scope = exposure(data)
        if not scope["excluded"]:
            partial = scope["stock"]
    detail = {a["profile_id"]: {k:a.get(k) for k in ("as_of","cash","securities","positions","status")} for a in accounts}
    with storage(home) as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT at,nav,COALESCE(stocks,value) FROM valuation LEFT JOIN observed_stock USING(day) WHERE day=?", (day,)).fetchone()
        if old and (old[0] >= at or (old[1] is not None and nav is None) or (old[2] is not None and stocks is None and partial is None)):
            return False
        db.execute("DELETE FROM valuation WHERE day=?", (day,))
        db.execute("INSERT INTO valuation VALUES(?,?,?,?,?,?)",
                   (day, at, nav, stocks, totals["fx_rate"], json.dumps(detail)))
        if partial is not None:
            db.execute("INSERT INTO observed_stock VALUES(?,?)",(day,partial))
        db.execute("DELETE FROM member WHERE day=?", (day,))
        db.executemany("INSERT INTO member VALUES(?,?)", [(pid,day) for pid in ids])
    return True


def history(home):
    with storage(home) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute("SELECT day,at,nav,stocks,fx,flow,value AS partial_stock FROM valuation LEFT JOIN flows USING(day) LEFT JOIN observed_stock USING(day) ORDER BY day")]


def attest(home, data):
    """Two immutable dated snapshots. All flows must be at the closing valuation."""
    import re
    day, flow = data["day"], data["flow"]
    if data.get("checked") is not True or not re.fullmatch(r"-?\d{1,16}(?:\.\d{1,6})?", flow):
        raise ValueError
    with storage(home) as db:
        db.execute("BEGIN IMMEDIATE")
        pair = db.execute("SELECT day,at,nav,detail FROM valuation WHERE day<=? ORDER BY day DESC LIMIT 2",(day,)).fetchall()
        if len(pair)!=2 or any(r[2] is None for r in pair):
            raise ValueError
        current, prior = pair
        if (day != current[0] or day >= datetime.now(KST).date().isoformat()
                or current[1] != data["at"] or prior[1] != data["prior"]
                or (datetime.fromisoformat(day)-datetime.fromisoformat(prior[0])).days != 1
                or json.loads(current[3]).keys() != json.loads(prior[3]).keys()):
            raise ValueError
        db.execute("INSERT OR REPLACE INTO flows VALUES(?,?,?)",(day,prior[0],flow))

def save_prices(home, data):
    """One latest quote per ten-minute slot. Never persist stale reference prices."""
    from decimal import Decimal
    at = data["as_of"]
    slot = int(datetime.fromisoformat(at.replace("Z","+00:00")).timestamp())//600
    rows = []
    for p in data["positions"]:
        if (p.get("stale") or p.get("balance_status")=="needs_confirmation"
                or p.get("market_value") is None or not p.get("last_price") or Decimal(p["last_price"])<=0):
            continue
        rows.append((slot,p["profile_id"],p["currency"],p["symbol"],at,p["last_price"]))
    with storage(home) as db:
        db.execute("DELETE FROM prices WHERE slot<=?",(slot-144,))
        db.executemany("INSERT OR REPLACE INTO prices VALUES(?,?,?,?,?,?)",rows)


def prices(home):
    slot = int(datetime.now(timezone.utc).timestamp())//600
    with storage(home) as db:
        return list(db.execute("""SELECT profile,currency,symbol,at,price FROM prices
            WHERE slot>? AND slot<=? ORDER BY slot,at""",(slot-144,slot)))
