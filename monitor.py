"""Scope risk to available observations. Research is local text, never executable."""
from decimal import Decimal as D
from collections import defaultdict
import json
import re
import time

from daily import storage

SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9.-]{0,19}")


def exposure(data):
    totals = data["totals"]
    rates = {"KRW": D(1), "USD": D(totals["fx_rate"]) if totals["fx_rate"] else None}
    values = defaultdict(D)
    slices = []
    excluded = 0
    profit = D(0)
    profit_count = 0
    cash_values = []
    for account in data.get("accounts",[]):
        if account.get("stale"):
            continue
        for currency,item in account.get("cash",{}).items():
            rate = rates.get(currency)
            if rate and item.get("status") in ("entered","reported") and item.get("amount") is not None:
                cash_values.append(D(item["amount"])*rate)
    for p in data["positions"]:
        rate = rates.get(p["currency"])
        if p.get("stale") or p.get("balance_status") == "needs_confirmation" or p["market_value"] is None or not rate:
            excluded += 1
            continue
        value = D(p["market_value"])*rate
        values[p["currency"], p["symbol"]] += value
        if p.get("unrealized_pl") is not None:
            profit += D(p["unrealized_pl"])*rate
            profit_count += 1
        slices.append(dict(profile=p.get("profile_id"),symbol=p["symbol"],currency=p["currency"],value=str(value)))
    total = sum(values.values(), D(0))
    usd = sum((v for (c,_),v in values.items() if c=="USD"), D(0))
    ranked = [dict(symbol=s,currency=c,value=str(v),weight=float(v/total) if total else None)
              for (c,s),v in sorted(values.items(),key=lambda item:-item[1])]
    nav = D(totals["equity_krw"]) if totals["equity_krw"] else None
    cash = None
    if nav and rates["USD"] and None not in totals["cash"].values():
        cash = float((D(totals["cash"]["KRW"])+D(totals["cash"]["USD"])*rates["USD"])/nav)
    known_cash = sum(cash_values,D(0)) if cash_values else None
    subtotal = total+known_cash if known_cash is not None and ranked else None
    return dict(known_cash=str(known_cash) if known_cash is not None else None,
                subtotal=str(subtotal) if subtotal is not None else None,
                profit=str(profit) if profit_count else None, profit_count=profit_count,
                slices=slices, ranked=ranked, excluded=excluded, usd_share=float(usd/total) if total else None,
                stock=str(total) if ranked else None, usd=str(usd) if ranked else None, cash=cash)


def preferences(home, update=None):
    with storage(home) as db:
        db.execute("CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, payload TEXT)")
        if update is not None:
            watch, notes = update["watch"], update["notes"]
            if (not isinstance(watch,list) or len(watch)>40 or not all(SYMBOL.fullmatch(s) for s in watch)
                    or not isinstance(notes,dict) or len(notes)>60):
                raise ValueError
            for symbol, item in notes.items():
                if (not SYMBOL.fullmatch(symbol) or not isinstance(item,dict)
                        or item.keys()-{"thesis","risk","event","sector","country","basket","multiple","source","as_of"}
                        or any(not isinstance(v,str) or len(v)>500 for k,v in item.items() if k!="basket")):
                    raise ValueError
                validate_basket(item)
            db.execute("INSERT OR REPLACE INTO settings VALUES(1,?)",
                       (json.dumps(dict(watch=list(dict.fromkeys(watch)),notes=notes)),))
        row = db.execute("SELECT payload FROM settings WHERE id=1").fetchone()
        return json.loads(row[0]) if row else dict(watch=[],notes={})


def prices(app):
    symbols = list(dict.fromkeys(["SPY","QQQ","069500"]+preferences(app.HOME)["watch"]))
    profile = next((p for p in app.all_profiles() if p["broker"]=="toss" and p["mode"]=="api"
                    and p["authorized"] and p["environment"]=="real"),None)
    if not profile:
        raise app.LabError("토스 실전 조회 연결이 필요합니다")
    with storage(app.HOME) as db:
        db.execute("CREATE TABLE IF NOT EXISTS quote(symbol TEXT PRIMARY KEY, at REAL, payload TEXT)")
        now = time.time()
        quotes = {s:json.loads(row) for s,row in db.execute("SELECT symbol,payload FROM quote WHERE at BETWEEN ? AND ?",(now-60,now))}
        missing = [s for s in symbols if s not in quotes]
        if missing:
            key,secret = [app.keychain("get",profile["id"],k) for k in ("key","secret")]
            token = app.token_for("toss","real",key,secret)["access_token"]
            _,_,response = app.authorized_get("toss","real",key,secret,app.TOSS,"/api/v1/prices",
                    {"Authorization":"Bearer "+token},{"symbols":",".join(missing)})
            for item in response["result"]:
                s = item.get("symbol")
                if s not in missing or item.get("currency") not in ("USD","KRW"):
                    continue
                price = app.amount(item.get("lastPrice"))
                if not price or price<=0:
                    continue
                old = db.execute("SELECT payload FROM quote WHERE symbol=?",(s,)).fetchone()
                previous = json.loads(old[0]) if old else {}
                change = None
                if previous.get("currency")==item["currency"]:
                    change = float(price/D(previous["price"])-1)
                quotes[s] = dict(currency=item["currency"],price=str(price),at=item.get("timestamp"),
                                 received=app.received_at(),change=change,prior=previous.get("received"))
                db.execute("INSERT OR REPLACE INTO quote VALUES(?,?,?)",(s,now,json.dumps(quotes[s])))
        return {s:quotes.get(s) for s in symbols}


def look_through(risk, notes):
    """Only explicitly supplied reference baskets. Unclassified holdings stay unknown."""
    unknown = D(0)
    known = D(0)
    by_name = defaultdict(dict)
    for holding in risk["ranked"]:
        s = holding["symbol"]
        value = D(holding["value"])
        item = notes.get(s,{})
        if "basket" not in item:
            unknown += value
            continue
        multiplier = D(item["multiple"])
        known += value*abs(multiplier)
        for name,weight in item["basket"].items():
            by_name[name][holding["currency"]+" "+s] = str(value*multiplier*D(weight))
    return dict(gross=str(known) if by_name else None,unclassified=str(unknown),
                overlap={k:v for k,v in by_name.items() if len(v)>1})


def validate_basket(item):
    if not ({"basket","multiple"} & item.keys()):
        return
    basket = item["basket"]
    if not item.get("as_of") or not item.get("source") or not isinstance(basket,dict) or not 1<=len(basket)<=100:
        raise ValueError
    from datetime import datetime
    from daily import KST
    if datetime.strptime(item["as_of"],"%Y-%m-%d").date()>datetime.now(KST).date():
        raise ValueError
    if not re.fullmatch(r"-?\d(?:\.\d{1,4})?",item["multiple"]) or not D(item["multiple"]):
        raise ValueError
    if any(not SYMBOL.fullmatch(k) or not isinstance(w,str) or not re.fullmatch(r"[01](?:\.\d{1,10})?",w)
           or D(w)<=0 for k,w in basket.items()) or sum(map(D,basket.values()))!=1:
        raise ValueError
