"""Capture fresh read-only balances independently of portfolio estimates."""
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
import json

import app
import ledger
import ledger_audit
from ledger_reconcile import KST, timestamp


def fresh(profile):
    if profile["mode"] != "api" or not profile["authorized"] or profile["environment"] != "real":
        raise app.LabError("권한을 확인한 실전 계좌를 선택하세요")
    pid = profile["id"]
    secret = {k: app.keychain("get", pid, k) for k in ("key", "secret", "account")}
    if profile["broker"] == "toss":
        raw = app._toss(profile, secret, "holdings", "", 1)[0][0]
        if raw.get("result", {}).get("hasNext"):
            raise app.LabError("보유종목 조회가 완료되지 않았습니다")
        return app.toss_snapshot(pid, raw, at=datetime.now(KST).isoformat())
    if profile["broker"] != "kis":
        raise app.LabError("지원하지 않는 증권사입니다")
    raw = app._kis(profile, secret, "holdings", "", 20)[0][0]
    if any(not isinstance(raw[k].get("output1"), list) for k in ("domestic", "us")):
        raise app.LabError("보유종목 응답이 불완전합니다")
    try:
        margin = app.kis_foreign_margin(profile, secret)
    except app.LabError:
        margin = None
    return app.kis_snapshot(pid, raw, margin, datetime.now(KST).isoformat())


def capture(db, profile):
    pid = profile["id"]
    today = datetime.now(KST).date()
    if not ledger.sync(db, profile, today, today):
        raise app.LabError("기준일 거래 동기화 미완료")
    snapshot = fresh(profile)
    at = snapshot["as_of"]
    if timestamp(at).date() != today:
        raise app.LabError("기준일이 변경됐습니다. 다시 시도하세요")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM retired_profile WHERE digest=?",
                      (ledger.sha256(pid.encode()).hexdigest(),)).fetchone():
            raise app.LabError("삭제된 계좌입니다")
        boundary = Counter(r["digest"] for r in ledger_audit.active(db, profile)
                           if r["day"] == str(today) or r["source"] == "toss_pending")
        for row in snapshot["positions"]:
            qty = Decimal(row["quantity"])
            price = row.get("average_price")
            cost = str(qty * Decimal(price)) if price is not None else None
            db.execute("INSERT INTO opening_position VALUES(?,?,?,?,?,?)",
                       (pid, at, row["currency"], row["symbol"], str(qty), cost))
        for currency in ("KRW", "USD"):
            item = snapshot["cash"].get(currency, {})
            amount = ledger.decimal(item.get("amount")) if item.get("status") == "reported" else None
            db.execute("INSERT INTO opening_cash_at VALUES(?,?,?,?)", (pid, at, currency, amount))
        db.execute("INSERT INTO baseline VALUES(?,?,?)", (pid, at, len(snapshot["positions"])))
        db.execute("INSERT INTO api_opening VALUES(?,?,?)", (pid, at, json.dumps(boundary)))
    return at


def automatic(db, profile, at, start=None, end=None):
    from ledger_reconcile import run
    observed = fresh(profile)
    today = timestamp(observed["as_of"]).date()
    first = timestamp(at).date()
    # A later successful window must not skip a failed or missing earlier one.
    days = {}
    for left, right, status in db.execute("""SELECT start,end,status FROM batch
            WHERE profile=? AND source=? AND end>=? ORDER BY id""",
            (profile["id"], profile["broker"], str(first))):
        day = max(first, date.fromisoformat(left))
        while day <= date.fromisoformat(right):
            days[day] = status
            day += timedelta(days=1)
    cursor = first
    while cursor < today and days.get(cursor) == "complete":
        cursor += timedelta(days=1)
    start = min(start or today, cursor, max(first, today - timedelta(days=6)))
    if not ledger.sync(db, profile, start, end or today):
        raise app.LabError("거래 동기화 미완료 · 재시도하세요")
    return run(db, profile, at, observed)
