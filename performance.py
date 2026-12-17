"""Returns between consecutive observations with verified end-of-period flows."""
from datetime import date
from decimal import Decimal as D
import math
from statistics import stdev


def xirr(flows):
    # Only solve a conventional series with a unique sign change.
    values = [(day, float(value)) for day, value in flows if value]
    if not values or values[0][1] >= 0 or values[-1][1] <= 0:
        return None
    if any(a > 0 > b for (_, a), (_, b) in zip(values, values[1:])):
        return None
    def npv(log_rate):
        origin = values[0 if log_rate >= 0 else -1][0]
        return math.fsum(v * math.exp(-log_rate * (day-origin).days / 365) for day, v in values)
    low, high = -30., 30.
    if npv(low) < 0 or npv(high) > 0:
        return None
    for _ in range(100):
        mid = (low + high) / 2
        if npv(mid) > 0:
            low = mid
        else:
            high = mid
    return math.expm1(mid)


def returns(rows):
    if len(rows) < 2 or any(r["nav"] is None for r in rows):
        return None
    start = date.fromisoformat(rows[0]["day"])
    initial = previous = D(rows[0]["nav"])
    flows = [(start, -initial)]
    linked = peak = D(1)
    drawdown = net = D(0)
    changes = []
    for index, row in enumerate(rows[1:], 1):
        day = date.fromisoformat(row["day"])
        if previous <= 0 or row.get("flow") is None or (day-start).days != index:
            return None
        nav, flow = D(row["nav"]), D(row["flow"])
        factor = (nav-flow)/previous
        if factor < 0 or nav < 0:
            return None
        changes.append(float(factor-1))
        linked *= factor
        peak = max(peak, linked)
        drawdown = min(drawdown, linked/peak-1)
        flows.append((day, -flow))
        net += flow
        previous = nav
    flows[-1] = (day, nav-flow)
    days = (day-start).days
    return dict(start=str(start), end=str(day), net=str(net), profit=str(nav-initial-net),
                twr=float(linked-1), mdd=float(drawdown), xirr=xirr(flows),
                annual=float(linked)**(365/days)-1 if days >= 365 else None,
                daily_vol=stdev(changes) if days > 1 else None)


def periods(rows):
    # Never bridge gaps. A partial current day must not erase prior results.
    end = next((i for i in range(len(rows)-1,0,-1) if rows[i]["flow"] is not None),0)
    start = end
    while start and rows[start]["flow"] is not None:
        start -= 1
    return {label:returns(rows[max(start,end-n):end+1]) if end-start >= n else None
            for label,n in [("1일",1),("7일",7),("30일",30),("365일",365),("연속 확인 기간",end-start)]}


def attribution(home):
    """Constant opening units. Price and FX sensitivity, never actual trading P&L."""
    import daily
    import json
    with daily.storage(home) as db:
        pair = db.execute("SELECT day,fx,detail FROM valuation ORDER BY day DESC LIMIT 2").fetchall()
    if len(pair)!=2:
        return None
    (end,fx1,new),(start,fx0,old) = pair
    if (date.fromisoformat(end)-date.fromisoformat(start)).days!=1:
        return None
    now,then = json.loads(new),json.loads(old)
    if now.keys()!=then.keys():
        return None
    result=[]
    for pid,account in then.items():
        prices = {(p["currency"],p["symbol"]):p for p in now[pid]["positions"]}
        for prior in account["positions"]:
            c,s = prior["currency"],prior["symbol"]
            current = prices.get((c,s))
            if not current or any(not item.get("last_price") or item.get("market_value") is None
                                  or item.get("balance_status")=="needs_confirmation" for item in (prior,current)):
                continue
            if c=="USD" and not (fx0 and fx1):
                continue
            r0,r1 = (D(fx0),D(fx1)) if c=="USD" else (D(1),D(1))
            p0,p1,q = D(prior["last_price"]),D(current["last_price"]),D(prior["quantity"])
            if min(p0,p1,q)<=0:
                continue
            result.append(dict(profile=pid,symbol=s,currency=c,local=float(p1/p0-1),krw=float(p1*r1/(p0*r0)-1),
                               price=str((p1-p0)*q*r0),fx=str(p1*q*(r1-r0))))
    return dict(start=start,end=end,rows=result)
