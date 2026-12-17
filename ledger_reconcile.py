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
    api = db.execute("SELECT boundary FROM api_opening WHERE profile=? AND at=?",
                     (profile_id, baseline.isoformat())).fetchone()
    original = Counter(json.loads(api[0])) if api else Counter()
    cash = {r["currency"]: Decimal(r["amount"]) for r in db.execute(
        "SELECT currency,amount FROM opening WHERE profile=? AND day=?",
        (profile_id, baseline.date().isoformat()))} if not api and baseline.hour == baseline.minute == baseline.second == baseline.microsecond == 0 else {}
    cash.update({r["currency"]: Decimal(r["amount"]) for r in db.execute(
        "SELECT currency,amount FROM opening_cash_at WHERE profile=? AND at=? AND amount IS NOT NULL",
        (profile_id, baseline.isoformat()))})
    holdings = defaultdict(Decimal)
    for row in db.execute("SELECT * FROM opening_position WHERE profile=? AND at=?",
                          (profile_id, baseline.isoformat())):
        holdings[row["currency"], row["symbol"]] = Decimal(row["quantity"])
    issues = Counter()
    if profile.get("broker") in ("kis", "toss"):
        windows = db.execute("""SELECT start,end,status,at FROM batch WHERE profile=? AND source=?
                              AND end>=? AND start<=? ORDER BY id""",
                             (profile_id, profile["broker"], str(baseline.date()), str(cutoff.date()))).fetchall()
        days = {}
        for window in windows:
            day = max(baseline.date(), datetime.fromisoformat(window["start"]).date())
            while day <= min(cutoff.date(), datetime.fromisoformat(window["end"]).date()):
                days[day] = window
                day += timedelta(days=1)
        day = baseline.date()
        while day <= cutoff.date():
            window = days.get(day)
            if not window:
                issues["missing_days"] += 1
            elif window["status"] != "complete":
                issues["failed_days"] += 1
            elif timestamp(window["at"]) < min(cutoff, datetime.combine(day + timedelta(days=1), datetime.min.time(), KST)):
                issues["unverified_days"] += 1
            day += timedelta(days=1)
        if profile["broker"] == "kis":
            issues["kis_cash_and_overseas_unverified"] += 1
        else:
            pending = db.execute("SELECT status,at FROM batch WHERE profile=? AND source='toss_pending' ORDER BY id DESC LIMIT 1", (profile_id,)).fetchone()
            if not pending or pending[0] != "complete" or timestamp(pending[1]) < cutoff:
                issues["pending_scan_unverified"] += 1
    files = db.execute("""SELECT start,end FROM batch WHERE profile=? AND source='csv'
                          AND end>=? AND start<=? ORDER BY start""", (profile_id, str(baseline.date()), str(cutoff.date())))
    latest_end = ""
    for start, end in files:
        if start <= latest_end:
            issues["overlapping_csv_periods"] += 1
        latest_end = max(latest_end, end)
    args = Namespace(profile=profile_id, history=False, owner=None, broker=None, account=None,
                     symbol=None, kind=None, currency=None, start=None, end=None)
    rows = list(ledger.entries(db, {profile_id: profile}, args))
    if api:
        issues["cash_unavailable"] = 2 - len(cash)
        if not issues["cash_unavailable"]:
            del issues["cash_unavailable"]
        later = []
        for row in rows:
            if row["source"] != "toss_pending" and not str(baseline.date()) <= (row["day"] or "") <= str(cutoff.date()):
                continue
            if original[row["digest"]]:
                original[row["digest"]] -= 1
            else:
                later.append(row)
        rows = later
        if sum(original.values()):
            issues["opening_activity_changed"] = sum(original.values())
    candidates = defaultdict(list)
    for row in rows:
        key = tuple(row[k] or "" for k in ("day", "kind", "currency", "symbol"))
        candidates[key].append(row)
    unknown_positions = set()
    seen_orders = Counter(r["source_key"] for r in rows if r["grain"] == "order_cumulative")
    for row in rows:
        day, kind, currency, symbol = (row[k] or "" for k in ("day", "kind", "currency", "symbol"))
        if row["source"] == "toss_pending":
            issues["pending_or_canceled"] += 1
            continue
        if kind.startswith(("TRANSFER", "EXCHANGE")):
            issues["transfer_pair_unverified"] += 1
        if not day or day < str(baseline.date()) or day > str(cutoff.date()):
            continue
        if day == str(baseline.date()) or (not api and day == str(cutoff.date())):
            if api and symbol:
                unknown_positions.add((currency, symbol))
            if api:
                cash.pop(currency, None)
            issues["boundary_day_unverified"] += 1
            continue
        matches = candidates[day, kind, currency, symbol or ""]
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
        if row["source"] == "toss" and symbol and kind in ("BUY", "SELL"):
            unknown_positions.add((currency, symbol))
            issues["trade_date_unverified"] += 1
            symbol = None
        if cumulative:
            issues["partial_or_correction_unverified"] += 1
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
        "positions": [dict(currency=c, symbol=s, **difference(None if (c, s) in unknown_positions else holdings[c, s], actual[c, s]))
                      for c, s in sorted(holdings.keys() | actual.keys() | unknown_positions)],
        "cash": {c: difference(cash.get(c), Decimal(data["amount"])
                               if data.get("status") == "reported" and data.get("amount") is not None else None)
                 for c, data in snapshot["cash"].items()},
    }


def run(db, profile, baseline, snapshot=None):
    marker = db.execute("SELECT positions FROM baseline WHERE profile=? AND at=?", (profile["id"], baseline)).fetchone()
    cash = db.execute("SELECT currency FROM opening_cash_at WHERE profile=? AND at=?", (profile["id"], baseline))
    count = db.execute("SELECT count(*) FROM opening_position WHERE profile=? AND at=?", (profile["id"], baseline)).fetchone()[0]
    if not marker or marker[0] != count or {r[0] for r in cash} != {"KRW", "USD"}:
        raise app.LabError("기초잔고 전체 등록을 확인하세요")
    if snapshot is None:
        snapshot = cached_snapshot(profile)
    return checked_snapshot(db, profile, baseline, snapshot)


def cached_snapshot(profile):
    with app.connect() as profiles:
        row = profiles.execute("SELECT data_json FROM account_snapshots WHERE profile_id=?",
                               (profile["id"],)).fetchone()
    if row is None:
        raise app.LabError("포트폴리오에서 증권사 잔고를 먼저 갱신하세요")
    return json.loads(row["data_json"])


def checked_snapshot(db, profile, baseline, snapshot):
    age = datetime.now(KST) - timestamp(snapshot["as_of"])
    if (snapshot.get("stale") or snapshot.get("source") != "api" or snapshot.get("profile_id") != profile["id"]
            or snapshot.get("broker") != profile["broker"] or not timedelta(0) <= age <= timedelta(minutes=10)):
        raise app.LabError("포트폴리오에서 최근 10분 이내 API 잔고로 갱신하세요")
    return compare(db, profile, baseline, snapshot)
