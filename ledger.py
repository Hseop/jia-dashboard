"""Local transaction ledger, independent of portfolio accounting."""
import argparse
from collections import Counter
import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import os
import sqlite3

import app
import lab
import p1_probe

KINDS = set("BUY SELL DEPOSIT WITHDRAWAL DIVIDEND INTEREST FEE TAX EXCHANGE_IN EXCHANGE_OUT SECURITIES_TRANSFER_IN SECURITIES_TRANSFER_OUT TRANSFER_IN TRANSFER_OUT".split())
TOSS_FIELDS = frozenset("transactionType currency symbol isinCode marketCountry assetClass quantity filledPrice amount netAmount commission tax exchangeRate settlementDate transactionTime settled isCancellation".split())
COLUMNS = ("day", "kind", "currency", "symbol", "quantity", "amount")


def connect():
    app.HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = app.HOME / "ledger.sqlite3"
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    os.fchmod(fd, 0o600)
    os.close(fd)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA secure_delete=ON")
    with db:
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            for sql in (
                """CREATE TABLE batch(id INTEGER PRIMARY KEY, profile TEXT, source TEXT,
                   start TEXT, end TEXT, at TEXT, status TEXT, pages INTEGER, digest TEXT,
                   prior INTEGER REFERENCES batch, added INTEGER, missing INTEGER)""",
                """CREATE TABLE collected(id INTEGER PRIMARY KEY, batch INTEGER REFERENCES batch,
                   page INTEGER, payload TEXT, digest TEXT)""",
                """CREATE TABLE normalized(id INTEGER PRIMARY KEY REFERENCES collected,
                   day TEXT, kind TEXT, currency TEXT, symbol TEXT, quantity TEXT, amount TEXT,
                   grain TEXT, state TEXT, source_key TEXT)""",
                """CREATE TABLE review(id INTEGER PRIMARY KEY REFERENCES normalized, reason TEXT)""",
                """CREATE TABLE confirmed(id INTEGER PRIMARY KEY REFERENCES normalized,
                   at TEXT, evidence TEXT)""",
                """CREATE TABLE opening(profile TEXT, day TEXT, currency TEXT, amount TEXT,
                   PRIMARY KEY(profile, day, currency))""",
                "CREATE INDEX batch_scope ON batch(profile,source,start,end,id)",
                "CREATE UNIQUE INDEX file_identity ON batch(profile,digest) WHERE source='csv'",
                "PRAGMA user_version=1",
            ):
                db.execute(sql)
        if version in (0, 1):
            db.execute("""CREATE TABLE opening_position(profile TEXT, at TEXT, currency TEXT,
                       symbol TEXT, quantity TEXT, cost TEXT, PRIMARY KEY(profile,at,currency,symbol))""")
            for row in db.execute("""SELECT c.id,c.payload FROM collected c JOIN batch b
                                      ON b.id=c.batch WHERE b.source='toss'""").fetchall():
                payload, digest = encode("toss", json.loads(row["payload"]))
                db.execute("UPDATE collected SET payload=?,digest=? WHERE id=?",
                           (payload, digest, row["id"]))
            db.execute("PRAGMA user_version=2")
        elif version not in (2, 3, 4, 5, 6, 7):
            raise ValueError("지원하지 않는 원장 DB 버전")
        if version < 3:
            db.execute("""CREATE TABLE opening_cash_at(profile TEXT, at TEXT, currency TEXT,
                       amount TEXT, PRIMARY KEY(profile,at,currency))""")
            db.execute("PRAGMA user_version=3")
        if version < 4:
            db.execute("CREATE TABLE retired_profile(digest TEXT PRIMARY KEY)")
            db.execute("PRAGMA user_version=4")
        if version < 5:
            db.execute("CREATE TABLE baseline(profile TEXT, at TEXT, positions INTEGER, PRIMARY KEY(profile,at))")
            db.execute("PRAGMA user_version=5")
        if version < 6:
            db.execute("""CREATE TABLE repeat_check(batch INTEGER REFERENCES batch ON DELETE CASCADE,
                       day TEXT, outcome TEXT, checked_at TEXT, PRIMARY KEY(batch,day))""")
            db.execute("CREATE INDEX collected_digest ON collected(digest,batch)")
            db.execute("PRAGMA user_version=6")
        if version < 7:
            db.execute("""CREATE TABLE api_opening(profile TEXT, at TEXT, boundary TEXT NOT NULL,
                       PRIMARY KEY(profile,at), FOREIGN KEY(profile,at) REFERENCES baseline(profile,at)
                       ON DELETE CASCADE)""")
            db.execute("PRAGMA user_version=7")
    return db


def now():
    return datetime.now(timezone.utc).isoformat()


def decimal(value):
    if value in ("", None):
        return None
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("잘못된 숫자")
    return str(result)


def normalize(source, row):
    if source.startswith("toss"):
        state = "canceled" if row.get("isCancellation") is True else {
            True: "settled", False: "pending"
        }.get(row.get("settled"), "unknown")
        return (row.get("settlementDate"), row["transactionType"], row.get("currency"),
                row.get("symbol"), decimal(row.get("quantity")), decimal(row.get("netAmount")),
                "transaction_group", state, None)
    if source == "kis":
        day = datetime.strptime(row["ord_dt"], "%Y%m%d").date().isoformat()
        key = [row.get(field) for field in ("ord_dt", "ord_gno_brno", "odno")]
        return (day, {"01": "SELL", "02": "BUY"}.get(row.get("sll_buy_dvsn_cd"), "UNKNOWN"),
                "KRW", row.get("pdno"), decimal(row.get("tot_ccld_qty")),
                decimal(row.get("tot_ccld_amt")), "order_cumulative",
                "canceled" if row.get("cncl_yn") == "Y" else "unknown",
                json.dumps(key) if all(key) else None)
    day, kind, currency, symbol, qty, amount = (row[k] for k in COLUMNS)
    date.fromisoformat(day)
    if kind not in KINDS or len(currency) != 3 or not currency.isascii() or not currency.isalpha() or currency.upper() != currency:
        raise ValueError("거래 유형 또는 통화 오류")
    if kind in ("BUY", "SELL") and (not symbol or not qty or Decimal(qty) <= 0):
        raise ValueError("매매에는 종목과 양수 수량이 필요합니다")
    if decimal(amount) is None:
        raise ValueError("금액이 필요합니다")
    return day, kind, currency, symbol, decimal(qty), decimal(amount), "statement", "unknown", None


def encode(source, row):
    if source == "kis":
        row = {k: row[k] for k in ("ord_dt", "ord_gno_brno", "odno", "orgn_odno",
               "sll_buy_dvsn_cd", "pdno", "tot_ccld_qty", "tot_ccld_amt", "ord_qty",
               "rmn_qty", "cncl_yn", "cncl_cfrm_qty", "avg_prvs") if k in row}
    if source.startswith("toss"):
        row = {key: value for key, value in row.items() if key in TOSS_FIELDS}
    payload = json.dumps(row, sort_keys=True, ensure_ascii=False)
    return payload, sha256(payload.encode()).hexdigest()


def purge_profile(profile):
    from contextlib import closing
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT OR IGNORE INTO retired_profile VALUES(?)",
                   (sha256(profile.encode()).hexdigest(),))
        ids = "SELECT c.id FROM collected c JOIN batch b ON b.id=c.batch WHERE b.profile=?"
        for table in ("confirmed", "review", "normalized", "collected"):
            db.execute(f"DELETE FROM {table} WHERE id IN ({ids})", (profile,))
        db.execute("UPDATE batch SET prior=NULL WHERE profile=?", (profile,))
        for table in ("batch", "opening", "opening_position", "opening_cash_at", "baseline"):
            db.execute(f"DELETE FROM {table} WHERE profile=?", (profile,))


def invalidate_manual(db, profile):
    # Any later statement or changed checkpoint may invalidate prior evidence.
    ids = """SELECT id FROM confirmed JOIN collected USING(id)
             WHERE batch IN (SELECT id FROM batch WHERE profile=?)"""
    db.execute("INSERT OR REPLACE INTO review SELECT id,'reconcile' FROM confirmed WHERE id IN ("+ids+")",(profile,))
    db.execute("DELETE FROM confirmed WHERE id IN ("+ids+")",(profile,))


def record(db, profile, source, start, end, pages, status, digest=None):
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM retired_profile WHERE digest=?",
                      (sha256(profile.encode()).hexdigest(),)).fetchone():
            raise ValueError("삭제된 계좌입니다")
        if source in ("csv","manual"):
            invalidate_manual(db,profile)
        prior = db.execute("""SELECT id FROM batch WHERE profile=? AND source=? AND start=?
            AND end=? AND status='complete' ORDER BY id DESC LIMIT 1""",
                           (profile, source, start, end)).fetchone() if source in ("kis", "toss", "toss_pending") else None
        previous = Counter(r[0] for r in db.execute(
            "SELECT digest FROM collected WHERE batch=?", (prior[0],))) if prior else Counter()
        batch = db.execute("""INSERT INTO batch(profile,source,start,end,at,status,pages,digest,prior)
                              VALUES(?,?,?,?,?,?,?,?,?)""",
                           (profile, source, start, end, now(), status, len(pages), digest,
                            prior[0] if prior else None)).lastrowid
        current = Counter()
        for page, rows in enumerate(pages, 1):
            for row in rows:
                # Retain only transaction fields, excluding KIS contact and network metadata.
                payload, fingerprint = encode(source, row)
                current[fingerprint] += 1
                entry = db.execute("INSERT INTO collected(batch,page,payload,digest) VALUES(?,?,?,?)",
                                   (batch, page, payload, fingerprint)).lastrowid
                try:
                    normalized = normalize(source, row)
                except (KeyError, ValueError, TypeError, InvalidOperation):
                    if source in ("csv", "manual"):
                        raise ValueError("입력 거래 형식 오류") from None
                    db.execute("UPDATE batch SET status='invalid' WHERE id=?", (batch,))
                    continue
                db.execute("INSERT INTO normalized VALUES(?,?,?,?,?,?,?,?,?,?)", (entry, *normalized))
                db.execute("INSERT INTO review VALUES(?,?)",
                           (entry, "duplicate_candidate" if current[fingerprint] > 1 else "reconcile"))
        if prior and status == "complete":
            db.execute("UPDATE batch SET added=?,missing=? WHERE id=?",
                       (sum((current - previous).values()), sum((previous - current).values()), batch))
    return batch


def sync(db, profile, start, end):
    source = profile["broker"]
    if source not in ("toss", "kis") or profile["mode"] != "api" or not profile["authorized"] or profile["environment"] != "real":
        raise ValueError("권한을 확인한 실전 API 계좌만 동기화할 수 있습니다")
    if start > end:
        raise ValueError("조회 기간 오류")
    secrets = {key: app.keychain("get", profile["id"], key) for key in ("key", "secret", "account")}
    today = datetime.now(timezone(timedelta(hours=9))).date()
    if end > today:
        raise ValueError("미래 조회 구간")
    # Stable weekly windows allow comparison of successive snapshots.
    while start <= end:
        stop = min(end, start + timedelta(days=6 - start.weekday()))
        cutoff = today - timedelta(days=90)
        if source == "kis" and start < cutoff <= stop:
            stop = cutoff - timedelta(days=1)
        query_end = stop
        pages = []
        status = "failed"
        try:
            if source == "toss":
                result = p1_probe.walk_toss(secrets, "/api/v1/transactions",
                    {"limit": 100, "from": str(start), "to": str(stop)},
                    on_page=lambda rows: pages.append([r for r in rows if r.get("settled") is not False]))
            else:
                result = p1_probe.walk_kis(profile, secrets, False,
                    start.strftime("%Y%m%d"), query_end.strftime("%Y%m%d"), on_page=pages.append)
            status = result["status"]
        except (lab.LabError, OSError, ValueError, KeyError):
            pass
        batch = record(db, profile["id"], source, str(start), str(stop), pages, status)
        status = db.execute("SELECT status FROM batch WHERE id=?", (batch,)).fetchone()[0]
        if status != "complete":
            return False
        start = stop + timedelta(days=1)
    if source == "toss":
        pages = []
        status = "failed"
        try:
            result = p1_probe.walk_toss(secrets, "/api/v1/transactions", {"limit": 100},
                on_page=pages.append, stop_after=lambda rows: any(row.get("settled") is True for row in rows))
            status = result["status"]
        except (lab.LabError, OSError, ValueError, KeyError):
            pass
        pending = [[row for row in page if row.get("settled") is False] for page in pages]
        batch = record(db, profile["id"], "toss_pending", "", "", pending, status)
        return db.execute("SELECT status FROM batch WHERE id=?", (batch,)).fetchone()[0] == "complete"
    return True


def import_csv(db, profile, path):

    with open(path, "rb") as file:
        data = file.read(5_000_001)
    return import_data(db, profile, data)


def import_data(db, profile, data):
    import io
    if len(data) > 5_000_000:
        raise ValueError("CSV 크기 한도 초과")
    from statement_csv import convert
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = data.decode("cp949")
    reader = csv.DictReader(io.StringIO(content, newline=""), strict=True)
    fields = reader.fieldnames or []
    reader.fieldnames = [key.strip() for key in fields]
    if len(set(reader.fieldnames)) != len(fields):
        raise ValueError("중복 열")
    rows = list(reader)
    if not rows or any(None in row or None in row.values() for row in rows):
        raise ValueError("CSV 행 형식 오류")
    if reader.fieldnames != list(COLUMNS):
        rows = [convert(row) for row in rows]
    try:
        days = [date.fromisoformat(row["day"]).isoformat() for row in rows]
        return record(db, profile, "csv", min(days), max(days), [rows], "complete", sha256(data).hexdigest())
    except sqlite3.IntegrityError:
        raise ValueError("이미 가져온 CSV입니다") from None


def entries(db, profiles, args):
    # Show one snapshot per coverage window, keeping superseded observations in history.
    sql = """SELECT n.*, s.digest, b.profile,b.source,b.status,b.id AS batch,r.reason,
                    c.at AS confirmed_at
             FROM normalized n JOIN collected s USING(id) JOIN batch b ON b.id=s.batch
             LEFT JOIN review r ON r.id=n.id LEFT JOIN confirmed c ON c.id=n.id
             WHERE b.status='complete'"""
    if not args.history:
        sql += """ AND (b.source NOT IN ('toss','kis') OR NOT EXISTS (
                  SELECT 1 FROM batch newer WHERE newer.profile=b.profile
                  AND newer.source=b.source AND newer.id>b.id AND newer.status='complete'
                  AND COALESCE(n.day,b.start) BETWEEN newer.start AND newer.end))
                  AND (b.source!='toss_pending' OR b.id=(SELECT max(id) FROM batch
                       WHERE profile=b.profile AND source=b.source AND status='complete'))"""
    params = ()
    if args.profile:
        sql += " AND b.profile=?"
        params = (args.profile,)
    for row in db.execute(sql + " ORDER BY n.day DESC,n.id DESC",params):
        row = dict(row)
        profile = profiles.get(row["profile"])
        if profile is None:
            continue
        row.update(owner=profile.get("owner_label"), broker=profile.get("broker"),
                   account=profile.get("label"))
        if any(getattr(args, key) and getattr(args, key) != row[key]
               for key in ("owner", "broker", "account", "profile", "symbol", "kind", "currency")):
            continue
        day = row["day"]
        if (args.start and (not day or day < args.start)) or (args.end and (not day or day > args.end)):
            continue
        yield row


def listing(db, profiles, args):
    for row in entries(db, profiles, args):
        print(json.dumps(row, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description="Mac 로컬 거래 원장")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("sync", "manual", "import", "opening", "opening-position", "reconcile"):
        command = commands.add_parser(name)
        command.add_argument("profile")
        if name == "sync":
            command.add_argument("--from", dest="start", type=date.fromisoformat)
            command.add_argument("--to", dest="end", type=date.fromisoformat)
        elif name == "import":
            command.add_argument("path")
        else:
            keys = {
                "opening": ("day", "currency", "amount"),
                "opening-position": ("at", "currency", "symbol", "quantity", "cost"),
                "reconcile": ("at",),
            }.get(name, COLUMNS)
            for key in keys:
                command.add_argument(key)
    commands.add_parser("accounts")
    status = commands.add_parser("status")
    status.add_argument("profile")
    view = commands.add_parser("list")
    for key in ("owner", "broker", "account", "profile", "symbol", "kind", "currency", "start", "end"):
        view.add_argument("--" + key, type=(lambda value: date.fromisoformat(value).isoformat())
                          if key in ("start", "end") else str)
    view.add_argument("--history", action="store_true")
    args = parser.parse_args()
    try:
        profiles = {p["id"]: p for p in app.all_profiles()}
        with connect() as db:
            if args.command == "list":
                listing(db, profiles, args)
                return 0
            if args.command == "accounts":
                for profile in profiles.values():
                    print(*(profile[k] for k in ("id", "owner_label", "broker", "label")), sep="\t")
                return 0
            if args.profile not in profiles:
                raise ValueError("등록된 로컬 계좌 ID가 필요합니다")
            if args.command == "sync":
                profile = profiles[args.profile]
                today = datetime.now(timezone(timedelta(hours=9))).date()
                end = args.end or today
                windows = db.execute("""SELECT start,end,status FROM batch AS b WHERE profile=?
                    AND source=? AND id=(SELECT max(id) FROM batch WHERE profile=b.profile
                    AND source=b.source AND start=b.start) ORDER BY start""",
                    (args.profile, profile["broker"])).fetchall()
                start = args.start or end - timedelta(days=6)
                if args.start is None and windows:
                    start = next((date.fromisoformat(w["start"]) for w in windows
                                  if w["status"] != "complete"), None)
                    if start is None:
                        start = date.fromisoformat(windows[max(0, len(windows) - 2)]["start"])
                    covered = date.fromisoformat(windows[0]["end"])
                    for window in windows[1:]:
                        if date.fromisoformat(window["start"]) > covered + timedelta(days=1):
                            start = min(start, covered + timedelta(days=1))
                            break
                        covered = max(covered, date.fromisoformat(window["end"]))
                return 0 if sync(db, profile, start, end) else 1
            if args.command == "status":
                for row in db.execute("""SELECT id,source,start,end,at,status,pages,prior,added,missing,
                        (SELECT max(at) FROM batch WHERE profile=b.profile AND source=b.source
                         AND status='complete' AND id<=b.id) AS last_success
                        FROM batch b WHERE profile=? ORDER BY id DESC""", (args.profile,)):
                    print(json.dumps(dict(row)))
            elif args.command == "import":
                import_csv(db, args.profile, args.path)
            elif args.command == "manual":
                record(db, args.profile, "manual", None, None,
                       [[{key: getattr(args, key) for key in COLUMNS}]], "complete")
            elif args.command == "reconcile":
                from ledger_reconcile import run
                print(json.dumps(run(db, profiles[args.profile], args.at), ensure_ascii=False, indent=2))
            elif args.command == "opening-position":
                from ledger_reconcile import timestamp
                quantity, cost = decimal(args.quantity), decimal(args.cost)
                if quantity is None or cost is None or min(Decimal(quantity), Decimal(cost)) < 0:
                    raise ValueError("수량 또는 취득원가 오류")
                invalidate_manual(db,args.profile)
                db.execute("INSERT OR REPLACE INTO opening_position VALUES(?,?,?,?,?,?)",
                           (args.profile, timestamp(args.at).isoformat(), args.currency,
                            args.symbol, quantity, cost))
            elif args.command == "opening":
                from ledger_reconcile import KST, timestamp
                at = (timestamp(args.day) if "T" in args.day else
                      datetime.combine(date.fromisoformat(args.day), datetime.min.time(), KST))
                if decimal(args.amount) is None or args.currency not in ("KRW", "USD"):
                    raise ValueError("기초잔고 통화 또는 금액 오류")
                invalidate_manual(db,args.profile)
                db.execute("INSERT OR REPLACE INTO opening_cash_at VALUES(?,?,?,?)",
                           (args.profile, at.isoformat(), args.currency, decimal(args.amount)))
        return 0
    except (ValueError, OSError, sqlite3.Error, lab.LabError, InvalidOperation):
        parser.exit(1, "원장 작업 실패. 입력 형식, 계좌 연결 또는 status를 확인하세요.\n")


if __name__ == "__main__":
    raise SystemExit(main())
