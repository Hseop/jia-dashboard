"""Provisional reconciliation against the latest local broker snapshot."""
from argparse import Namespace
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json

import app
import ledger

KST = timezone(timedelta(hours=9))


def timestamp(value):
    at = datetime.fromisoformat(value)
    if at.utcoffset() is None:
        raise ValueError("기준 시각에 시간대가 필요합니다")
    return at.astimezone(KST)


def compare(db, profile, baseline, snapshot):
    baseline = timestamp(baseline)
    cutoff = timestamp(snapshot["as_of"])
    if cutoff <= baseline:
        raise ValueError("증권사 잔고가 기초잔고보다 최신이어야 합니다")
    profile_id = profile["id"]
    cash = {r["currency"]: Decimal(r["amount"]) for r in db.execute(
        "SELECT currency,amount FROM opening WHERE profile=? AND day=?",
        (profile_id, baseline.date().isoformat()))} if baseline.hour == baseline.minute == baseline.second == baseline.microsecond == 0 else {}
    cash.update({r["currency"]: Decimal(r["amount"]) for r in db.execute(
        "SELECT currency,amount FROM opening_cash_at WHERE profile=? AND at=?",
        (profile_id, baseline.isoformat()))})
    holdings = defaultdict(Decimal)
    for row in db.execute("SELECT * FROM opening_position WHERE profile=? AND at=?",
                          (profile_id, baseline.isoformat())):
        holdings[row["currency"], row["symbol"]] = Decimal(row["quantity"])
    issues = Counter()
    files = db.execute("""SELECT start,end FROM batch WHERE profile=? AND source='csv'
                          AND start IS NOT NULL ORDER BY start""", (profile_id,))
    latest_end = ""
    for start, end in files:
        if start <= latest_end:
            issues["overlapping_csv_periods"] += 1
        latest_end = max(latest_end, end)
    args = Namespace(profile=profile_id, history=False, owner=None, broker=None, account=None,
                     symbol=None, kind=None, currency=None, start=None, end=None)
    rows = list(ledger.entries(db, {profile_id: profile}, args))
    candidates = defaultdict(list)
    for row in rows:
        key = tuple(row[k] for k in ("day", "kind", "currency", "symbol"))
        candidates[key].append(row)
    seen_orders = Counter(r["source_key"] for r in rows if r["grain"] == "order_cumulative")
    for row in rows:
        day, kind, currency, symbol = (row[k] for k in ("day", "kind", "currency", "symbol"))
        if not day or day < str(baseline.date()) or day > str(cutoff.date()):
            continue
        if day in (str(baseline.date()), str(cutoff.date())):
            issues["boundary_day_unverified"] += 1
            continue
        matches = candidates[day, kind, currency, symbol]
        if len(matches) > 1 and any(r["source"] in ("manual", "csv") for r in matches):
            issues["possible_import_overlap"] += 1
            continue
        if row["state"] in ("canceled", "pending") or row["source"] == "toss_pending":
            issues["pending_or_canceled"] += 1
            continue
        cumulative = row["grain"] == "order_cumulative"
        if cumulative and (not row["source_key"] or seen_orders[row["source_key"]] != 1):
            issues["ambiguous_cumulative_order"] += 1
            continue
        if row["source"] == "toss" and row["state"] != "settled":
            issues["unknown_settlement"] += 1
            continue
        if symbol and row["quantity"] is not None and kind in (
            "BUY", "SELL", "SECURITIES_TRANSFER_IN", "SECURITIES_TRANSFER_OUT"
        ):
            direction = -1 if kind in ("SELL", "SECURITIES_TRANSFER_OUT") else 1
            holdings[currency, symbol] += Decimal(row["quantity"]) * direction
        if cumulative:
            issues["order_amount_not_settled_cash"] += 1
        elif currency in cash and row["amount"] is not None and kind in ledger.KINDS - {
            "SECURITIES_TRANSFER_IN", "SECURITIES_TRANSFER_OUT"
        }:
            value = Decimal(row["amount"])
            if row["source"] == "toss" and kind in (
                "BUY", "WITHDRAWAL", "EXCHANGE_OUT", "FEE", "TAX"
            ):
                value = -value
            cash[currency] += value
    actual = defaultdict(Decimal)
    for row in snapshot["positions"]:
        actual[row["currency"], row["symbol"]] += Decimal(row["quantity"])

    def difference(expected, observed):
        return dict(expected=str(expected) if expected is not None else None,
                    observed=str(observed) if observed is not None else None,
                    difference=str(expected - observed) if None not in (expected, observed) else None)

    return {
        "status": "provisional", "baseline": baseline.isoformat(), "observed_at": cutoff.isoformat(),
        "excluded": dict(issues),
        "positions": [dict(currency=c, symbol=s, **difference(holdings[c, s], actual[c, s]))
                      for c, s in sorted(holdings.keys() | actual.keys())],
        "cash": {c: difference(cash.get(c), Decimal(data["amount"])
                               if data.get("status") == "reported" and data.get("amount") is not None else None)
                 for c, data in snapshot["cash"].items()},
    }


def run(db, profile, baseline):
    with app.connect() as profiles:
        row = profiles.execute("SELECT data_json FROM account_snapshots WHERE profile_id=?",
                               (profile["id"],)).fetchone()
    if row is None:
        raise ValueError("포트폴리오에서 증권사 잔고를 먼저 갱신하세요")
    return compare(db, profile, baseline, json.loads(row["data_json"]))
