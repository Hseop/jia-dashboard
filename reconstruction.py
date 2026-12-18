"""Historical KST marks. Nothing here writes to observed valuations or the confirmed ledger."""
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal as D
import json

import daily
import ledger
import kis_history
import trade_performance as tp

DAY = timedelta(days=1)
ZERO = D(0)


def coverage(db, pid, broker):
    result = {}
    for a,b,status in db.execute("""SELECT start,end,status FROM batch WHERE profile=? AND source=?
                          AND start!='' ORDER BY id""",(pid,broker)):
        d, stop = date.fromisoformat(a),date.fromisoformat(b)
        while d<=stop:
            result[str(d)]=status=='complete'
            d+=DAY
    return result


def price_series(history, pid):
    prices=defaultdict(dict)
    sessions=defaultdict(set)
    for c,s,d,v in history.execute('SELECT currency,symbol,day,value FROM historical_close WHERE profile=?',(pid,)):
        prices[c,s][d]=D(v)
        sessions[c].add(d)
    return prices,sessions


def last_known(series,day,sessions):
    # Only roll across days without another observed session in this market.
    for n in range(8):
        key=str(day-n*DAY)
        if key in series:
            return series[key]
        if key in sessions:
            return None
    return None


def stock_days(rows, prices, sessions, fx, window, splits, end, official=None):
    """Transfer dates affect shares, never cash. Match split factors on their effective date."""
    events=defaultdict(list)
    official=official or {}
    for r in rows:
        if r['day'] and r['source']!='toss_pending' and (r['kind'] in tp.TRADES or r['kind'].startswith('SECURITIES_')):
            events[r['day']].append(r)
    if not events:
        return {}
    actions=defaultdict(list)
    uncertain=set()
    for (c,s,d),(old,new,effective) in splits.items():
        if effective<=end:
            actions[d].append(((c,s),old,new))
            # Settlement and price-adjustment dates can differ. Do not value
            # shares in inconsistent units or double-apply a corporate action.
            day=date.fromisoformat(min(effective,d))
            while str(day)<max(effective,d):
                uncertain.add(str(day))
                day+=DAY
    invalid=False
    qty=defaultdict(D)
    output={}
    day=date.fromisoformat(min(events))
    while str(day)<=end:
        stamp=str(day)
        buys=sells=ZERO
        rate=last_known(fx,day,set())
        blocked=False
        for key,old,new in actions[stamp]:
            if qty[key]!=old:
                uncertain.add(stamp)
            qty[key]+=new-old
        reported=set()
        for r in events[stamp]:
            k,c,s=r['kind'],r['currency'],r['symbol']
            if r['source']=='kis' and (stamp,s) in official:
                if s not in reported:
                    _,buy,_,sell,_,fee,tax,interest=official[stamp,s]
                    buys+=buy
                    sells+=sell-fee-tax-interest
                    reported.add(s)
                qty[c,s]+=r['qty']*(1 if k=='BUY' else -1)
                continue
            if r['problem']=='transfer' and (c,s,stamp) in splits:
                continue
            if r['problem']=='transfer':
                blocked=True
            elif r['problem']:
                blocked=True
                if r['problem'] in ('duplicate','settlement','identity'):
                    invalid=True
            elif c=='USD' and not rate:
                blocked=True
            else:
                v=r['net']*(rate if c=='USD' else 1)
                if k=='BUY':
                    buys-=v
                else:
                    sells+=v
            qty[c,s]+=r['qty']*(1 if k in ('BUY','SECURITIES_TRANSFER_IN') else -1)
        if any(q<0 for q in qty.values()):
            uncertain.add(stamp)
        if not window.get(stamp):
            invalid=True
        value=ZERO
        for (c,s),q in list(qty.items()):
            if not q:
                del qty[c,s]
                continue
            px=last_known(prices.get((c,s),{}),day,sessions[c])
            if px is None or c=='USD' and not rate:
                value=None
                break
            value+=q*px*(rate if c=='USD' else 1)
        output[stamp]=(None if invalid or stamp in uncertain else value,buys,sells,blocked or invalid)
        day+=DAY
    return output


def cash_path(rows, checkpoints, window, end):
    """Only bridge cash between two independent matched checkpoints, never assume zero."""
    if len(checkpoints)<2:
        return {}
    changes=defaultdict(list)
    for r in rows:
        changes[r['day']].append(r)
    result={}
    for (left,opening),(right,closing_cash) in zip(checkpoints,checkpoints[1:]):
        if left>=right or left.date()==right.date():
            continue
        cash=dict(opening)
        valid=True
        path={}
        exchange=defaultdict(int)
        day=left.date()
        while day<=right.date():
            stamp=str(day)
            if not window.get(stamp):
                valid=False
                break
            for r in changes[stamp]:
                at=r['time']
                if not at or str(at.date())!=stamp:
                    valid=False
                    break
                if not left<at<=right:
                    continue
                if r['source']!='toss' or r['problem'] or r['kind'] not in tp.CASH:
                    valid=False
                    break
                if r['kind'] in tp.FX:
                    exchange[r['kind'],r['currency']]+=1
                cash[r['currency']]+=r['net']
            if not valid or any(exchange['EXCHANGE_IN',c]!=exchange['EXCHANGE_OUT',other]
                                for c,other in (('KRW','USD'),('USD','KRW'))):
                valid=False
                break
            if day<right.date() and stamp<=end:
                path[stamp]=dict(cash)
            day+=DAY
        if valid and cash==closing_cash:
            result.update(path)
    return result


def linked(days):
    """Calendar products only for continuous valid intervals, including current partial periods."""
    out={}
    for name in ('day','week','month','year'):
        buckets={}
        for stamp,pair in days.items():
            d=date.fromisoformat(stamp)
            start={'day':d,'week':d-timedelta(days=d.weekday()),'month':d.replace(day=1),
                   'year':d.replace(month=1,day=1)}[name]
            if start not in buckets:
                buckets[start]=[stamp,ZERO,D(1),d==start]
            b=buckets[start]
            if pair is None or (stamp!=b[0] and date.fromisoformat(b[0])+DAY!=d):
                b[3]=False
            elif pair:
                b[1]+=pair[0]
                b[2]*=1+pair[1]
            b[0]=stamp
        out[name]=[dict(end=end,change=str(gain),rate=str(factor-1)) for end,gain,factor,ok in buckets.values() if ok]
    return out


def combine(paths,nav,attested,end):
    """Gross capital convention for the stock sleeve: buys at open, sale proceeds at close."""
    begin=min([min(p) for p in paths if p]+list(nav) or [end])
    points=[]
    gains={}
    returns={}
    prev=None
    day=date.fromisoformat(begin)
    while str(day)<=end:
        stamp=str(day)
        rows=[p[stamp] for p in paths if stamp in p]
        value=sum((r[0] for r in rows),ZERO) if rows and all(r[0] is not None for r in rows) else None
        points.append([stamp,str(value) if value is not None else None,nav.get(stamp)])
        gains[stamp]=None
        if prev is not None and value is not None and not any(r[3] for r in rows):
            basis=prev+sum(r[1] for r in rows)
            profit=value+sum(r[2] for r in rows)-basis
            if basis>0:
                gains[stamp]=(profit,profit/basis)
        returns[stamp]=attested.get(stamp)
        prev=value
        day+=DAY
    return dict(points=points,stocks=linked(gains),nav=linked(returns))


def restored_returns(nav, events):
    """Daily Modified Dietz over matched, end-of-day reconstructed cash windows only."""
    flows=defaultdict(list)
    for rows in events.values():
        for r in rows:
            if r['kind'] in tp.EXTERNAL:
                flows[r['day']].append(r)
    returns={}
    for day,value in nav.items():
        prior=str(date.fromisoformat(day)-DAY)
        if prior not in nav:
            continue
        net=weighted=ZERO
        for r in flows[day]:
            at=r['time']
            if not at or r['problem'] or r['kind'].startswith('TRANSFER_'):
                break
            amount=r['net']
            if r['currency']=='USD':
                if not r.get('rate') or r['rate']<=0:
                    break
                amount*=r['rate']
            net+=amount
            midnight=datetime.combine(at.date()+DAY,datetime.min.time(),daily.KST)
            weighted+=amount*D(str((midnight-at).total_seconds()))/86400
        else:
            basis=D(nav[prior])+weighted
            profit=D(value)-D(nav[prior])-net
            if basis>0 and profit>=-basis:
                returns[day]=(profit,profit/basis)
    return returns


def build(app,scope):
    profiles=[p for p in app.all_profiles() if p['authorized'] and (not scope or scope==p['id'])]
    end=str(datetime.now(daily.KST).date()-DAY)
    paths=[]
    observed={}
    attested={}
    cash=[]
    events={}
    selected={p['id'] for p in profiles}
    with closing(ledger.connect()) as db,daily.storage(app.HOME) as history:
        db.execute('BEGIN')
        history.execute('BEGIN')
        fx={d:D(v) for d,v in history.execute('SELECT day,value FROM kmb_fx')}
        snaps=[]
        for day,at,nav,flow,rate,detail in history.execute("""SELECT day,at,nav,flow,fx,detail FROM valuation
                LEFT JOIN flows USING(day) WHERE day<=? ORDER BY day""",(end,)):
            accounts=json.loads(detail)
            marks={pid:tp.balances(accounts.get(pid,{})) for pid in selected}
            if selected and set(accounts)==selected and nav is not None:
                observed[day]=nav
                prev=str(date.fromisoformat(day)-DAY)
                if prev in observed and flow is not None and D(observed[prev])>0:
                    profit=D(nav)-D(observed[prev])-D(flow)
                    attested[day]=(profit,profit/D(observed[prev]))
            elif scope and marks.get(scope) and rate:
                values=marks[scope][2]
                observed[day]=str(values['KRW']+values['USD']*D(rate))
            snaps.append((tp.timestamp(at),marks))
        for p in profiles:
            if p['mode']!='api':
                continue
            pid=p['id']
            rows=events[pid]=list(tp.movements(db,p))
            check,bad=tp.history_check(db,pid,rows)
            if not check or bad:
                continue
            window=coverage(db,pid,p['broker'])
            prices,sessions=price_series(history,pid)
            splits=tp.recover_splits(app.HOME,pid,rows)
            official=kis_history.confirmed(app.HOME,pid,rows) if p['broker']=='kis' else {}
            path=stock_days(rows,prices,sessions,fx,window,splits,end,official)
            if path:
                paths.append(path)
                checkpoints=[(at,a[pid][0]) for at,a in snaps if a[pid]]
                cash.append(cash_path(rows,checkpoints,window,end) if p['broker']=='toss' else {})
    restored={}
    if paths and len(paths)==len(profiles):
        for stamp in set.intersection(*(set(c) for c in cash)):
            if stamp in observed or not all(stamp in path and path[stamp][0] is not None and not path[stamp][3] for path in paths):
                continue
            rate=last_known(fx,date.fromisoformat(stamp),set())
            if not rate:
                continue
            restored[stamp]=str(sum(path[stamp][0] for path in paths)+sum(
                c[stamp]['KRW']+c[stamp]['USD']*rate for c in cash))
    attested.update(restored_returns(restored,events))
    result=combine(paths,{**restored,**observed},attested,end)
    result.update(included=len(paths),selected=len(selected),restored=list(restored),observed=len(observed))
    return result
