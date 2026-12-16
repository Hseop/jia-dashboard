"""Portfolio's local transaction actions."""
from argparse import Namespace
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


def handle(data):
    pid = data["profile"]
    profile = next((p for p in app.all_profiles() if p["id"] == pid and p["authorized"]), None)
    if not profile:
        raise app.LabError("계좌와 조회 권한을 확인하세요")
    with closing(ledger.connect()) as db:
        action = data["action"]
        start, end = (date.fromisoformat(data[k]) if data.get(k) else None for k in ("start", "end"))
        if start and end and start > end:
            raise app.LabError("조회 기간을 확인하세요")
        if action == "sync":
            end = end or datetime.now(KST).date()
            start = start or end - timedelta(days=6)
            if (end-start).days > 366 or not ledger.sync(db, profile, start, end):
                raise app.LabError("동기화 미완료 · 계좌 연결과 기간(최대 1년)을 확인하고 재시도하세요")
        elif action == "csv":
            ledger.import_data(db, pid, data["csv"].encode())
        elif action == "opening":
            save(db, pid, data)
        baseline = db.execute("SELECT at FROM baseline WHERE profile=? ORDER BY at DESC LIMIT 1", (pid,)).fetchone()
        result = None
        if action == "compare":
            if not baseline or profile["mode"] != "api":
                raise app.LabError("API 계좌에 기초잔고를 먼저 등록하세요")
            result = run(db, profile, baseline[0])
        args = Namespace(profile=pid, history=False, owner=None, broker=None, account=None,
                         symbol=None, kind=None, currency=None, start=str(start or ""), end=str(end or ""))
        rows = [{k: row[k] for k in ("day","kind","symbol","quantity","currency","amount","state","source")}
                for row in ledger.entries(db, {pid: profile}, args)]
        return dict(rows=rows, baseline=baseline[0] if baseline else None, result=result)
