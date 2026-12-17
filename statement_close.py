"""Explicit, statement-only manual periods [start midnight, end midnight)."""
from collections import defaultdict
from decimal import Decimal as D
from hashlib import sha256
import json

import app
import ledger


def checkpoint(db, pid, day):
    at = day.isoformat()+"T00:00:00+09:00"
    marker = db.execute("SELECT positions FROM baseline WHERE profile=? AND at=?", (pid,at)).fetchone()
    positions = {(c,s):[D(q),D(cost)] for c,s,q,cost in db.execute(
        "SELECT currency,symbol,quantity,cost FROM opening_position WHERE profile=? AND at=?",(pid,at))}
    cash = {c:D(v) for c,v in db.execute(
        "SELECT currency,amount FROM opening_cash_at WHERE profile=? AND at=? AND amount IS NOT NULL",(pid,at))}
    if not marker or len(positions)!=marker[0] or set(cash)!={"KRW","USD"}:
        raise app.LabError("시작일 및 종료일 자정의 기초잔고가 모두 필요합니다")
    return positions,cash


def verify(db, profile, start, end, proof=None):
    if profile["mode"]!="manual" or not start or not end or start>=end:
        raise app.LabError("수동 계좌의 시작일과 종료일을 선택하세요")
    pid = profile["id"]
    with db:
        db.execute("BEGIN IMMEDIATE")
        holdings,cash = checkpoint(db,pid,start)
        target,balance = checkpoint(db,pid,end)
        batches = db.execute("""SELECT id,source,status FROM batch WHERE profile=?
                           AND (start IS NULL OR end IS NULL OR (start<? AND end>=?))""",(pid,str(end),str(start))).fetchall()
        if len(batches)!=1 or tuple(batches[0])[1:]!=("csv","complete"):
            raise app.LabError("해당 기간에 겹치지 않는 단일 명세서가 필요합니다")
        rows = db.execute("""SELECT n.*,c.digest FROM normalized n JOIN collected c USING(id)
                     WHERE batch=? AND day>=? AND day<? ORDER BY day,id""",
                     (batches[0][0],str(start),str(end))).fetchall()
        if not rows or len({r["digest"] for r in rows})!=len(rows):
            raise app.LabError("거래가 없거나 반복 거래가 있어 확인이 필요합니다")
        evidence = json.dumps([pid,str(start),str(end),repr(holdings),repr(cash),repr(target),repr(balance),
                               [dict(r) for r in rows]])
        digest = sha256(evidence.encode()).hexdigest()
        totals = {c:defaultdict(D) for c in cash}
        signs = {"BUY":-1,"SELL":1,"DEPOSIT":1,"WITHDRAWAL":-1,"DIVIDEND":1,"INTEREST":1,"FEE":-1,"TAX":-1}
        for r in rows:
            kind,c,s = r["kind"],r["currency"],r["symbol"]
            v = D(r["amount"])
            if c not in cash or kind not in signs or v*signs[kind]<=0:
                raise app.LabError("미지원 거래 또는 현금 부호 오류")
            cash[c]+=v
            totals[c][kind]+=v
            if kind not in ("BUY","SELL"):
                continue
            q = D(r["quantity"])
            old,cost = holdings.get((c,s),(D(0),D(0)))
            if kind=="BUY":
                holdings[c,s]=[old+q,cost-v]
            else:
                if old<q:
                    raise app.LabError("보유수량 초과 매도")
                sold = cost if old==q else cost*q/old
                totals[c]["sold_cost"]+=sold
                totals[c]["realized"]+=v-sold
                if old==q:
                    del holdings[c,s]
                else:
                    holdings[c,s]=[old-q,cost-sold]
        if holdings!=target or cash!=balance:
            raise app.LabError("종료 잔고의 현금·수량·총 취득원가와 불일치합니다")
        existing = {row[0]:row[1] for row in db.execute("""SELECT id,evidence FROM confirmed
            JOIN normalized USING(id) JOIN collected USING(id) WHERE batch=? AND day>=? AND day<?""",
            (batches[0][0],str(start),str(end)))}
        if any(v!=digest for v in existing.values()):
            raise app.LabError("이전 확인 구간과 겹칩니다")
        if proof is not None:
            if proof!=digest:
                raise app.LabError("검산 이후 자료가 변경되었습니다")
            db.executemany("INSERT OR IGNORE INTO confirmed VALUES(?,?,?)",[(r["id"],ledger.now(),digest) for r in rows])
            db.execute("DELETE FROM review WHERE id IN (SELECT id FROM confirmed)")
        return dict(proof=digest,confirmed=proof is not None or len(existing)==len(rows),
                    totals={c:{k:str(v) for k,v in t.items()} for c,t in totals.items()})
