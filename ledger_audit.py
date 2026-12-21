"""Local comparison of snapshot multiplicities, never transaction identity inference."""
from argparse import Namespace
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

import app
import ledger
import p1_probe


def active(db, profile):
    args = Namespace(profile=profile["id"], history=False, owner=None, broker=None,
                     account=None, symbol=None, kind=None, currency=None, start=None, end=None)
    return list(ledger.entries(db, {profile["id"]: profile}, args))


def repeats(rows):
    groups = defaultdict(list)
    for row in rows:
        if row["source"] in ("toss", "toss_pending", "kis"):
            key = row["source_key"] or row["digest"]
            groups[row["source"], row["day"], key].append(row)
    return [group for group in groups.values() if len(group) > 1]


def verify_repeats(db, profile):
    if (profile["broker"] != "toss" or profile["mode"] != "api"
            or not profile["authorized"] or profile["environment"] != "real"):
        raise ValueError("토스 실전 계좌 필요")
    rows = active(db, profile)
    days = {group[0]["day"] for group in repeats(rows) if group[0]["source"] == "toss"}
    secret = {k: app.keychain("get", profile["id"], k) for k in ("account", "key", "secret")}
    for day in sorted(days):
        original = [r for r in rows if r["source"] == "toss" and r["day"] == day]
        expected = Counter(r["digest"] for r in original)
        observations = []
        for size in (37, 97):
            observed = Counter()

            def collect(page):
                for item in page:
                    if item.get("settlementDate") != day or not isinstance(item.get("settled"), bool):
                        raise ValueError("결제일 또는 상태 미확인")
                    if item["settled"]:
                        observed[ledger.encode("toss", item)[1]] += 1

            result = p1_probe.walk_toss(secret, "/api/v1/transactions",
                {"from": day, "to": day, "limit": size}, max_pages=200, on_page=collect)
            if result["status"] != "complete":
                raise ValueError("재조회 미완료")
            observations.append(observed)
        outcome = "reproduced" if all(obs == expected for obs in observations) else "changed"
        with db:
            db.execute("INSERT OR REPLACE INTO repeat_check VALUES(?,?,?,?)",
                       (original[0]["batch"], day, outcome, ledger.now()))


def mark_repeats(db, profile, rows):
    pid = profile["id"]
    checks = {(r["batch"], r["day"]): r["outcome"] for r in db.execute(
        "SELECT x.* FROM repeat_check x JOIN batch b ON x.batch=b.id WHERE b.profile=?", (pid,))}
    repeated = candidates = 0
    for group in repeats(rows):
        first = group[0]
        reproduced = checks.get((first["batch"], first["day"])) == "reproduced"
        if reproduced:
            repeated += 1
        else:
            candidates += 1
        for row in group:
            row["reason"] = "reproduced" if reproduced else "duplicate_candidate"

    return repeated, candidates


def summary(db, profile, rows, baseline):
    pid, broker = profile["id"], profile["broker"]
    repeated, candidates = mark_repeats(db, profile, rows)
    dates = [r["day"] for r in rows if r["day"] and r["source"] != "toss_pending"
             and (r["source"] == broker or profile["mode"] == "manual")]
    windows = db.execute("""SELECT start,end,status,id FROM batch WHERE profile=? AND source=?
                            AND start!='' ORDER BY id""", (pid, broker)).fetchall()
    coverage = {}
    latest = {}
    prior = {}
    for start, end, state, batch in windows:
        day, stop = date.fromisoformat(start), date.fromisoformat(end)
        while day <= stop:
            coverage[day] = state
            if state == "complete":
                prior[day] = latest.get(day)
                latest[day] = batch
            day += timedelta(days=1)
    successful = [d for d, state in coverage.items() if state == "complete"]
    missing = (max(coverage)-min(coverage)).days + 1 - len(coverage) if coverage else 0
    if successful and profile["mode"] == "api":
        missing += max(0, (datetime.now(timezone(timedelta(hours=9))).date() - max(coverage)).days)
    current = Counter((r["day"], r["digest"]) for r in rows if r["source"] == broker)
    old = Counter()
    archived = 0
    for day, digest, batch in db.execute("""SELECT n.day,c.digest,b.id FROM collected c
            JOIN normalized n ON n.id=c.id JOIN batch b ON b.id=c.batch
            WHERE b.profile=? AND b.source=? AND b.status='complete'""", (pid, broker)):
        if not day:
            continue
        key = day, digest
        when = date.fromisoformat(day)
        if prior.get(when) == batch:
            old[key] += 1
        if latest.get(when) != batch and key in current:
            archived += 1
    disappeared = sum((old - current).values())
    reasons = []
    if not baseline:
        reasons.append("기초잔고 미입력")
    if profile["mode"] == "manual":
        reasons.append("수동 계좌 · 명세서 대조 필요" if rows else "수동 계좌 · 원장 명세서 미등록")
    elif not successful:
        reasons.append("API 동기화 기록 없음")
    if missing or len(coverage) != len(successful):
        reasons.append("수집 구간 확인 필요")
    if disappeared:
        reasons.append("직전 조회 대비 사라진 행 확인 필요")
    if candidates:
        reasons.append("중복 후보 확인 필요")
    if repeated:
        reasons.append("반복 행의 개별 거래 식별자 미제공")
    if broker == "kis":
        reasons.append("현금성 거래 명세 대조 필요")
    return dict(first=min(dates, default=None), last=max(dates, default=None),
                start=str(min(successful)) if successful else None,
                end=str(max(successful)) if successful else None,
                gaps=missing, disappeared=disappeared, failed=len(coverage)-len(successful), archived=archived,
                repeated=repeated, candidates=candidates, reasons=reasons or ["잔고 대조 필요"])
