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


def scope_groups(profiles):
    """Membership follows the registry, including accounts whose latest fetch failed."""
    groups = {}
    for p in profiles:
        owner = p.get("owner_label") or ("본인" if p.get("relation") == "self" else p["id"])
        for level, key in (("owner", owner), ("broker", p.get("broker"))):
            if key:
                groups.setdefault(level + ":" + key, []).append(p["id"])
    return groups


def selected_profiles(profiles, scope):
    if not scope:
        return profiles
    ids = scope_groups(profiles).get(scope, [scope])
    return [p for p in profiles if p["id"] in ids]


def chart_series(home, groups=None):
    """Calendar buckets in KST. Keep point-in-time marks apart from flow-adjusted gains."""
    import daily
    import json
    from datetime import timedelta
    from collections import defaultdict
    periods = {k:{} for k in ("day","week","month","quarter","year")}
    prev = None
    previous_snapshot = None
    pending = {}
    def finish(key):
        if key in pending:
            point, snapshot, anchor = pending[key]
            comparison = point["comparison"] = _comparison_totals(snapshot, anchor)
            for name, ids in (groups or {}).items():
                for field in ("assets", "stocks", "costs"):
                    values = point[field]
                    if all(pid in values for pid in ids):
                        values[name] = str(sum(D(values[pid]) for pid in ids))
                if all(pid in comparison for pid in ids):
                    comparison[name] = dict(
                        change=str(sum(D(comparison[i]["change"]) for i in ids)),
                        basis=str(sum(D(comparison[i]["basis"]) for i in ids)),
                        partial=any(comparison[i]["partial"] for i in ids))

    with daily.storage(home) as db:
        for stamp,nav,flow,fx,detail in db.execute("""SELECT day,nav,flow,fx,detail FROM valuation
                LEFT JOIN flows USING(day) ORDER BY day"""):
            day = date.fromisoformat(stamp)
            accounts = json.loads(detail)
            assets, costs = _asset_totals(accounts, fx)
            snapshot = dict(positions=[dict(p, profile_id=pid) for pid,a in accounts.items()
                                       for p in a.get("positions") or [] if p.get("symbol")],
                            accounts=[dict(a, profile_id=pid) for pid,a in accounts.items()],
                            totals=dict(fx_rate=fx))
            marks = {}
            stocks = defaultdict(list)
            amounts = defaultdict(list)
            for pid,account in accounts.items():
                for row in account.get("positions") or []:
                    rate = D(1) if row["currency"]=="KRW" else D(fx) if fx and row["currency"]=="USD" else None
                    pl = row.get("unrealized_pl")
                    if row.get("stale") or row.get("balance_status")=="needs_confirmation":
                        continue
                    if rate and row.get("market_value") is not None:
                        stocks[pid].append(D(row["market_value"])*rate)
                        stocks["all"].append(D(row["market_value"])*rate)
                    if rate and row.get("market_value") is not None and pl is not None:
                        amounts[pid].append(D(pl)*rate)
                        amounts["all"].append(D(pl)*rate)
            for key,values in amounts.items():
                marks[key]=str(sum(values))
            current=dict(day=stamp,nav=nav,flow=flow)
            verified = (prev is not None and nav is not None and flow is not None
                        and prev["nav"] is not None and D(prev["nav"]) > 0
                        and D(nav) >= 0 and D(nav)-D(flow) >= 0
                        and (day-date.fromisoformat(prev["day"])).days == 1)
            for key,start in (("day",day),("week",day-timedelta(days=day.weekday())),
                              ("month",day.replace(day=1)),("quarter",day.replace(day=1,month=1+3*((day.month-1)//3))),("year",day.replace(day=1,month=1))):
                if str(start) not in periods[key]:
                    finish(key)
                    anchor = previous_snapshot if prev and prev["day"] == str(start-timedelta(days=1)) else None
                    point = periods[key][str(start)] = dict(start=stamp, profit="0", factor=D(1))
                else:
                    point, _, anchor = pending[key]
                pending[key] = (point, snapshot, anchor)
                point.update(end=stamp,marks=marks,nav=nav,assets=assets,costs=costs,
                             stocks={pid:str(sum(items)) for pid,items in stocks.items()})
                if prev is None:
                    continue
                if not verified or point["profit"] is None:
                    point.update(profit=None,factor=None)
                else:
                    point["profit"]=str(D(point["profit"])+D(nav)-D(prev["nav"])-D(flow))
                    point["has_interval"]=True
                    point["factor"]*= (D(nav)-D(flow))/D(prev["nav"])
            prev=current
            previous_snapshot=(stamp,fx,accounts)
    for key,buckets in periods.items():
        finish(key)
        periods[key]=list(buckets.values())
        for p in periods[key]:
            factor=p.pop("factor")
            if not p.pop("has_interval",False):
                p["profit"]=None
                factor=None
            p["twr"]=float(factor-1) if factor is not None else None
    return periods

def dividends(db, profiles, today):
    """Only confirmed positive receipts enter the monthly subtotals."""
    from collections import defaultdict
    amounts = defaultdict(D)
    pending = defaultdict(int)
    for row in db.execute("""SELECT b.profile,n.day,n.currency,n.amount,c.at
            FROM normalized n JOIN collected s USING(id) JOIN batch b ON b.id=s.batch
            LEFT JOIN confirmed c ON c.id=n.id
            WHERE n.kind='DIVIDEND' AND b.status='complete' AND b.source IN ('csv','manual','toss','kis')
            AND (b.source NOT IN ('toss','kis') OR NOT EXISTS
              (SELECT 1 FROM batch newer WHERE newer.profile=b.profile AND newer.source=b.source
               AND newer.status='complete' AND newer.id>b.id AND n.day BETWEEN newer.start AND newer.end))"""):
        pid,day,currency,amount,confirmed=row
        if pid not in profiles or not day or day>today:
            continue
        if not confirmed or currency not in ('KRW','USD') or not amount or D(amount)<=0:
            pending[pid]+=1
            continue
        amounts[pid,day[:7],currency]+=D(amount)
    return dict(months=[[pid,month,c,str(value)] for (pid,month,c),value in sorted(amounts.items())],
                pending=dict(pending))


def period_marks(home, data):
    """Only use the exact calendar boundary. Do not backfill missing prices."""
    import daily
    import json
    from datetime import datetime, timedelta
    today = datetime.fromisoformat(data["as_of"].replace("Z", "+00:00")).astimezone(daily.KST).date()
    starts = dict(day=today, week=today-timedelta(days=today.weekday()), month=today.replace(day=1),
                  quarter=today.replace(day=1, month=1+3*((today.month-1)//3)), year=today.replace(month=1, day=1))
    days = {key:str(start-timedelta(days=1)) for key,start in starts.items()}
    with daily.storage(home) as db:
        records = db.execute("SELECT day,at,fx,detail FROM valuation WHERE day IN (?,?,?,?,?)",
                             tuple(days.values())).fetchall()
    result = {stamp:_compare(data, at, fx, json.loads(detail)) for stamp,at,fx,detail in records}
    return {key:result.get(day) for key,day in days.items()}


def daily_marks(home, data):
    return period_marks(home, data)["day"]


def _compare(data, at, fx, previous):
    from collections import Counter, defaultdict
    prices = defaultdict(list)
    for pid, account in previous.items():
        if not account.get("stale"):
            for x in account.get("positions") or []:
                prices[pid,x.get("currency"),x.get("symbol")].append(x)
    def key(p):
        return p["profile_id"], p["currency"], p["symbol"]
    counts = Counter(map(key, data["positions"]))
    stale = {a["profile_id"] for a in data["accounts"] if a.get("stale")}
    out = []
    for p in data["positions"]:
        pid, c, symbol = key(p)
        if pid in stale or counts[key(p)] != 1 or c not in ("USD", "KRW"):
            continue
        matches = prices[pid,c,symbol]
        if len(matches) != 1:
            continue
        old = matches[0]
        if any(x.get("stale") or x.get("balance_status") == "needs_confirmation"
               or x.get("market_value") is None for x in (p, old)):
            continue
        q, q0, price, base, rate, prior = (D(str(v or 0)) for v in (
            p.get("quantity"), old.get("quantity"), p.get("last_price"), old.get("last_price"),
            data["totals"]["fx_rate"] if c == "USD" else 1, fx if c == "USD" else 1))
        if q != q0 or min(q, price, base, rate, prior) <= 0:
            continue
        out.append(dict(profile=pid, currency=c, symbol=symbol, basis=str(q*base*prior),
                        change=str(q*(price*rate-base*prior)), local=float(price/base-1)))
    return dict(at=at, rows=out)

def _asset_totals(accounts, fx):
    """Observed market value and corresponding acquisition cost, both including known cash."""
    from collections import defaultdict
    assets, costs, missing = defaultdict(D), defaultdict(D), set()
    rates = {"KRW": D(1), "USD": D(fx) if fx else None}
    for pid,a in accounts.items():
        if a.get("stale"):
            continue
        for p in a.get("positions") or []:
            rate = rates.get(p.get("currency"))
            if not rate or p.get("market_value") is None or p.get("stale") or p.get("balance_status")=="needs_confirmation":
                continue
            assets[pid] += D(p["market_value"])*rate
            if p.get("cost") is not None:
                costs[pid] += D(p["cost"])*rate
            elif p.get("average_price") is not None and p.get("quantity") is not None:
                costs[pid] += D(p["average_price"])*D(p["quantity"])*rate
            else:
                missing.add(pid)
        for c,item in (a.get("cash") or {}).items():
            if rates.get(c) and item.get("amount") is not None and item.get("status") in ("entered","reported"):
                cash = D(item["amount"])*rates[c]
                assets[pid] += cash
                costs[pid] += cash
    if assets:
        assets["all"] = sum(assets.values())
        if not missing:
            costs["all"] = sum(costs.values())
    return ({k:str(v) for k,v in assets.items()}, {k:str(v) for k,v in costs.items() if k not in missing})


def _comparison_totals(snapshot, anchor):
    from collections import Counter, defaultdict
    if not anchor:
        return {}
    grouped = defaultdict(list)
    counts = Counter(p["profile_id"] for p in snapshot["positions"])
    counts["all"] = len(snapshot["positions"])
    for row in _compare(snapshot, *anchor)["rows"]:
        grouped[row["profile"]].append(row)
        grouped["all"].append(row)
    return {pid:dict(change=str(sum(D(x["change"]) for x in rows)),
                     basis=str(sum(D(x["basis"]) for x in rows)), partial=len(rows)!=counts[pid])
            for pid,rows in grouped.items()}
