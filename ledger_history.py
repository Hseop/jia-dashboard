"""Verified history backfill. Only structural status is printed."""
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta
import time

import app
import ledger
import p1_probe
from ledger_reconcile import KST


def windows(today):
    # The archive accepts calendar years including leap years. Split around
    # the recent-query boundary used by the broker adapter.
    end = today
    cutoff = today - timedelta(days=90)
    while end.year >= 1900:
        start = max(date(end.year, 1, 1), cutoff) if end >= cutoff else date(end.year, 1, 1)
        yield start, end
        end = start - timedelta(days=1)


def fetch(profile, secret, start, end, limit=100):
    pages = []
    source = profile["broker"]
    if source == "toss":
        params = {"limit": limit, "to": str(end)}
        if start:
            params["from"] = str(start)
        result = p1_probe.walk_toss(secret, "/api/v1/transactions", params,
                                    max_pages=2000, on_page=pages.append)
    else:
        result = p1_probe.walk_kis(profile, secret, False, start.strftime("%Y%m%d"),
                                   end.strftime("%Y%m%d"), max_pages=500, on_page=pages.append)
    if result["status"] != "complete":
        raise ValueError("pagination")
    for page in pages:
        for row in page:
            if source == "toss" and not isinstance(row.get("settled"), bool):
                raise ValueError("settlement")
            day = date.fromisoformat(ledger.normalize(source, row)[0])
            if day > end or (start and day < start):
                raise ValueError("range")
    return pages


def signature(source, pages):
    return Counter(ledger.encode(source, row)[1] for page in pages for row in page)


def verify(profile, secret, start, end):
    source = profile["broker"]
    pages = fetch(profile, secret, start, end)
    if source == "toss":
        check = fetch(profile, secret, start, end, 83)
    else:
        mid = start + (end - start) // 2
        check = fetch(profile, secret, start, mid)
        if mid < end:
            check.extend(fetch(profile, secret, mid + timedelta(days=1), end))
    if signature(source, pages) != signature(source, check):
        raise ValueError("changed")
    return pages


def backfill(db, profile):
    source, pid = profile["broker"], profile["id"]
    if (source not in ("kis", "toss") or profile["environment"] != "real"
            or profile["mode"] != "api" or not profile["authorized"]):
        raise ValueError("profile")
    secret = {k: app.keychain("get", pid, k) for k in ("account", "key", "secret")}
    today = datetime.now(KST).date()
    end = today - timedelta(days=1)
    ranges = [(None, end)] if source == "toss" else windows(today)
    duplicate = False
    for start, stop in ranges:
        if source == "kis":
            stop = min(stop, end)
            if start > stop:
                continue
        for attempt in range(3):
            try:
                pages = verify(profile, secret, start, stop)
                break
            except (ValueError, app.LabError, OSError):
                if attempt == 2:
                    ledger.record(db, pid, source, str(start or stop), str(stop), [], "failed")
                    raise
                time.sleep(1 + attempt)
        if source == "toss":
            pages = [[row for row in page if row["settled"]] for page in pages]
            start = min((date.fromisoformat(row["settlementDate"]) for page in pages
                         for row in page), default=stop)
        counts = signature(source, pages)
        if source == "kis":
            counts = Counter(ledger.normalize(source, row)[-1] for page in pages for row in page)
        duplicate |= any(n > 1 for n in counts.values())
        # Avoid replacing a previously observed day with an empty archive response.
        previous = db.execute("""SELECT n.day,c.digest FROM normalized n JOIN collected c USING(id)
            JOIN batch b ON b.id=c.batch WHERE b.profile=? AND b.source=? AND b.status='complete'
            AND n.day BETWEEN ? AND ? AND NOT EXISTS (SELECT 1 FROM batch newer WHERE
            newer.profile=b.profile AND newer.source=b.source AND newer.id>b.id
            AND newer.status='complete' AND n.day BETWEEN newer.start AND newer.end)""",
            (pid, source, str(start), str(stop))).fetchall()
        missing = Counter(r["digest"] for r in previous) - signature(source, pages)
        if missing:
            ledger.record(db, pid, source, str(start), str(stop), pages, "review")
            raise ValueError("previous mismatch")
        ledger.record(db, pid, source, str(start), str(stop), pages, "complete")
        time.sleep(0.18)
    if not ledger.sync(db, profile, today, today):
        raise ValueError("today")
    return duplicate


if __name__ == "__main__":
    failed = False
    with closing(ledger.connect()) as db:
        for profile in app.all_profiles():
            if profile["mode"] != "api" or not profile["authorized"]:
                continue
            try:
                print(profile["broker"], "starting", flush=True)
                candidates = backfill(db, profile)
                print(profile["broker"], "verified", "duplicate candidates", candidates, flush=True)
            except Exception as exc:
                failed = True
                print(profile["broker"], type(exc).__name__,
                      str(exc) if type(exc) == ValueError and str(exc) in
                      ("range","changed","previous mismatch","today","pagination") else "incomplete", flush=True)
    raise SystemExit(int(failed))
