"""Portfolio's local transaction actions."""
import ledger_audit
import ledger_snapshot
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
import re
from threading import Lock

import app
import ledger
from ledger_reconcile import KST, run, timestamp

gate = Lock()


def guard_identity(profile):
    import daily
    if (app.HOME / "history.sqlite3").exists():
        with daily.storage(app.HOME) as history:
            if history.execute("SELECT 1 FROM member WHERE profile=?", (profile,)).fetchone():
                raise app.LabError("일별 기록이 있는 계좌는 새 프로필로 등록하세요")
    with closing(ledger.connect()) as db:
        for table in ("batch", "opening", "opening_cash_at", "opening_position", "baseline"):
            if db.execute(f"SELECT 1 FROM {table} WHERE profile=?", (profile,)).fetchone():
                raise app.LabError("원장이 있는 계좌의 연결 변경은 새 프로필로 등록하세요")


def save(db, pid, data):
    at = timestamp(data["at"])
    if at > datetime.now(KST) or data.get("complete") is not True:
        raise ValueError
    positions = data["positions"]
    if not isinstance(positions, list):
        raise ValueError
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM retired_profile WHERE digest=?",
                      (ledger.sha256(pid.encode()).hexdigest(),)).fetchone():
            raise ValueError
        for currency in ("KRW", "USD"):
            amount = ledger.decimal(data[currency])
            if amount is None:
                raise ValueError
            db.execute("INSERT OR REPLACE INTO opening_cash_at VALUES(?,?,?,?)",
                       (pid, at.isoformat(), currency, amount))
        ledger.invalidate_manual(db,pid)
        db.execute("DELETE FROM opening_position WHERE profile=? AND at=?", (pid, at.isoformat()))
        for item in positions:
            symbol, currency = item["symbol"].strip().upper(), item["currency"]
            qty, cost = ledger.decimal(item["quantity"]), ledger.decimal(item["cost"])
            if (not re.fullmatch(r"[A-Z0-9.-]{1,32}", symbol) or currency not in ("KRW", "USD")
                    or not qty or not cost or Decimal(qty) <= 0 or Decimal(cost) < 0):
                raise ValueError
            db.execute("INSERT INTO opening_position VALUES(?,?,?,?,?,?)",
                       (pid, at.isoformat(), currency, symbol, qty, cost))
        db.execute("INSERT OR REPLACE INTO baseline VALUES(?,?,?)", (pid, at.isoformat(), len(positions)))


def execution_rows(profile, start, end):
    """Order summaries are display-only and never joined to settlement rows."""
    if profile["broker"] != "toss" or profile["mode"] != "api" or profile["environment"] != "real":
        raise app.LabError("토스 실전 계좌를 선택하세요")
    end = end or datetime.now(KST).date()
    start = start or end - timedelta(days=6)
    if start > end or (end - start).days > 89:
        raise app.LabError("주문일 기준 최대 90일을 선택하세요")
    secret = {key: app.keychain("get", profile["id"], key) for key in ("key", "secret", "account")}
    rows = []

    def collect(page):
        for order in page:
            execution = order.get("execution") or {}
            if execution.get("filledAt"):
                rows.append(dict(trade=timestamp(execution["filledAt"]).date().isoformat(),
                                 settlement=execution.get("settlementDate"), kind=order["side"],
                                 symbol=order["symbol"], quantity=execution.get("filledQuantity"),
                                 amount=execution.get("filledAmount"), currency=order["currency"],
                                 state=order["status"], source="종료 주문"))

    result = ledger.p1_probe.walk_toss(secret, "/api/v1/orders",
        {"status": "CLOSED", "from": str(start), "to": str(end), "limit": 100},
        max_pages=100, on_page=collect)
    if result["status"] != "complete":
        raise app.LabError("종료 주문 조회 미완료 · 기간을 줄여 주세요")
    return rows


def display_row(row):
    values = {k: row[k] for k in ("kind","symbol","quantity","currency","amount","state","source")}
    if row.get("confirmed_at"):
        values["state"] = "명세서 대조 완료"
    toss = row["source"] in ("toss", "toss_pending")
    values["duplicate"] = row.get("reason") == "duplicate_candidate"
    values["repeated"] = row.get("reason") == "reproduced"
    values["trade"] = None if toss else row["day"]
    values["settlement"] = row["day"] if toss else None
    return values


def list_scope(data):
    from performance import selected_profiles
    profiles = selected_profiles(app.all_profiles(), data.get("profile"))
    start, end = (date.fromisoformat(data[k]) if data.get(k) else None for k in ("start", "end"))
    if start and end and start > end:
        raise app.LabError("조회 기간을 확인하세요")
    rows = []
    skipped = 0
    with closing(ledger.connect()) as db:
        db.execute("BEGIN")
        for profile in profiles:
            if not profile["authorized"]:
                skipped += 1
                continue
            active_rows = ledger_audit.active(db, profile)
            # Use the same repeated-transaction flags as the individual statement.
            ledger_audit.mark_repeats(db, profile, active_rows)
            for row in active_rows:
                if start and (not row["day"] or row["day"] < str(start)):
                    continue
                if end and (not row["day"] or row["day"] > str(end)):
                    continue
                rows.append(dict(display_row(row), profile=profile["id"]))
    return dict(rows=rows, skipped=skipped)


def handle(data):
    if data["action"] == "list_scope":
        return list_scope(data)
    pid = data["profile"]
    profile = next((p for p in app.all_profiles() if p["id"] == pid and p["authorized"]), None)
    if not profile:
        raise app.LabError("계좌와 조회 권한을 확인하세요")
    with closing(ledger.connect()) as db:
        action = data["action"]
        start, end = (date.fromisoformat(data[k]) if data.get(k) else None for k in ("start", "end"))
        if start and end and start > end:
            raise app.LabError("조회 기간을 확인하세요")
        statement = None
        if action in ("preview","approve"):
            from statement_close import verify
            statement = verify(db,profile,start,end,data["proof"] or "invalid" if action=="approve" else None)
        if action == "snapshot":
            ledger_snapshot.capture(db, profile)
        elif action == "csv":
            ledger.import_data(db, pid, data["csv"].encode())
        elif action == "opening":
            save(db, pid, data)
        baseline = db.execute("""SELECT b.at, a.at IS NOT NULL AS api FROM baseline b
            LEFT JOIN api_opening a USING(profile,at) WHERE b.profile=? ORDER BY b.at DESC LIMIT 1""",
            (pid,)).fetchone()
        automatic = bool(baseline and baseline["api"])
        unknown = [r[0] for r in db.execute("""SELECT currency FROM opening_cash_at
            WHERE profile=? AND at=? AND amount IS NULL""", (pid, baseline[0]))] if baseline else []
        result = None
        if action == "sync":
            end = end or datetime.now(KST).date()
            if start and (end-start).days > 366:
                raise app.LabError("한 번에 최대 1년을 선택하세요")
            if automatic and end == datetime.now(KST).date():
                result = ledger_snapshot.automatic(db, profile, baseline[0], start, end)
            elif not ledger.sync(db, profile, start or end - timedelta(days=6), end):
                raise app.LabError("동기화 미완료 · 재시도하세요")
        elif action == "compare":
            if not baseline or profile["mode"] != "api":
                raise app.LabError("API 계좌에 기초잔고를 먼저 등록하세요")
            result = (ledger_snapshot.automatic(db, profile, baseline[0]) if automatic
                      else run(db, profile, baseline[0]))
        if action == "audit":
            ledger_audit.verify_repeats(db, profile)
        db.execute("BEGIN")
        current = ledger_audit.active(db, profile)
        overview = ledger_audit.summary(db, profile, current, baseline)
        if action == "executions":
            rows = execution_rows(profile, start, end)
        else:
            rows = [display_row(row) for row in current
                    if (not start or (row["day"] and row["day"] >= str(start)))
                    and (not end or (row["day"] and row["day"] <= str(end)))]
        return dict(rows=rows, statement=statement, baseline=baseline[0] if baseline else None, result=result, overview=overview,
                    automatic=automatic, unknown=unknown)
