"""Derive current balances from the registered opening rows, never mutate those rows."""
from decimal import Decimal, localcontext
import json

from accounting import text
from lab import LabError


def enabled(profile):
    return profile["mode"] == "manual" and profile["broker"] in ("samsung", "esop")


def entries(db, pid):
    records = db.execute("SELECT payload FROM manual_journal WHERE profile_id=? ORDER BY rowid", (pid,))
    rows = (json.loads(r[0]) for r in records)
    # Stable sort retains original entry order on a given trade day, including after edits.
    return sorted((r for r in rows if r.get("applied")), key=lambda r: r["trade"])


def balances(db, pid):
    """One SQLite read snapshot. Unknown opening cash stays unknown, with a separate delta."""
    with localcontext() as ctx:
        ctx.prec = 60
        return _calculate(db, pid)


def _calculate(db, pid):
    lots = {s: Decimal(cost) for s, cost in db.execute(
        "SELECT symbol,sum(quantity*unit_cost) FROM esop_lots WHERE profile_id=? GROUP BY symbol", (pid,))}
    positions = {}
    for record in db.execute("SELECT * FROM manual_holdings WHERE profile_id=?", (pid,)):
        row = dict(record)
        c, s = row["currency"], row["symbol"]
        cost = Decimal(row["quantity"]) * Decimal(row["average_price"])
        row["cost"] = text(lots.get(s, cost) if c == "KRW" else cost)
        positions[c, s] = row
    cash = {r["currency"]: dict(r) for r in db.execute("SELECT * FROM manual_cash WHERE profile_id=?", (pid,))}
    for row in cash.values():
        row.update(opening=row["amount"], change="0")
    for entry in entries(db, pid):
        unit, symbol, kind = entry["currency"], entry["symbol"], entry["kind"]
        balance = cash.setdefault(unit, dict(profile_id=pid, currency=unit, amount=None, opening=None,
                                             as_of=None, change="0"))
        change = Decimal(balance["change"]) + Decimal(entry["amount"])
        balance["change"] = text(change)
        balance["last_trade"] = entry["trade"]
        if balance["opening"] is not None:
            current = Decimal(balance["opening"]) + change
            if current < 0:
                raise LabError(entry["trade"] + " " + unit + " 예수금이 부족합니다. 시작 잔액과 거래 순서를 확인하세요.")
            balance["amount"] = text(current)
        if kind not in ("BUY", "SELL"):
            continue
        key = (unit, symbol)
        pos = positions.get(key, {"quantity": "0", "cost": "0"})
        held, cost, qty = Decimal(pos["quantity"]), Decimal(pos["cost"]), Decimal(entry["quantity"])
        if kind == "BUY":
            held += qty
            cost -= Decimal(entry["amount"])  # Net outflow includes purchase fees.
        else:
            if qty > held:
                raise LabError(entry["trade"] + " " + symbol + " 매도 수량이 당시 보유 수량을 넘습니다.")
            if qty == held:
                del positions[key]
                continue
            cost = cost * (held - qty) / held
            held -= qty
        positions[key] = dict(profile_id=pid, currency=unit, symbol=symbol, quantity=text(held),
                              cost=text(cost), average_price=text(round(cost / held, 8)),
                              as_of=entry["updated_at"])
    return list(positions.values()), list(cash.values())
