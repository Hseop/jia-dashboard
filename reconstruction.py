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
    for name in ('day','week','month','quarter','year'):
        buckets={}
        for stamp,pair in days.items():
            d=date.fromisoformat(stamp)
            start={'day':d,'week':d-timedelta(days=d.weekday()),'month':d.replace(day=1),
                   'quarter':d.replace(month=1+3*((d.month-1)//3),day=1), 'year':d.replace(month=1,day=1)}[name]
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
        value=sum((r[0] for r in rows),ZERO) if paths and len(rows)==len(paths) and all(r[0] is not None for r in rows) else None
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


def cash_estimate(rows, days, anchors, official):
    """End-of-day scenario. A minimum opening is conditional on no borrowing and complete flows."""
    if not days:
        return {},[]
    changes=defaultdict(lambda: defaultdict(D))
    exchange=defaultdict(int)
    seen=set()
    for r in rows:
        d,c,k=r['day'],r['currency'],r['kind']
        if not d or d<days[0]:
            return {},[]
        if d>days[-1] or r['source']=='toss_pending' or r['problem']=='transfer':
            continue
        key=d,r['symbol']
        if r['source']=='kis' and key in official and c=='KRW' and k in tp.TRADES:
            if key not in seen:
                _,buy,_,sell,_,fee,tax,interest=official[key]
                changes[d][c]+=sell-buy-fee-tax-interest
                seen.add(key)
        elif r['problem'] or k not in tp.CASH or c not in tp.CURRENCIES:
            return {},[]
        else:
            changes[d][c]+=r['net']
            if k in tp.FX:
                exchange[d,k,c]+=1
    # A midnight FX pair may span two dates. Do not publish the open leg.
    gaps=set()
    for c,other in (('USD','KRW'),('KRW','USD')):
        unmatched=0
        for d in days:
            before=unmatched
            unmatched+=exchange[d,'EXCHANGE_IN',c]-exchange[d,'EXCHANGE_OUT',other]
            if before and unmatched:
                return {},[]
            if unmatched:
                gaps.add(d)
    result={d:{} for d in days}
    assumed=[]
    for c in tp.CURRENCIES:
        value=low=ZERO
        for d in days:
            value+=changes[d][c]
            low=min(low,value)
        if c in anchors:
            at,balance=anchors[c]
            value=balance+sum(changes[d][c] for d in days if d>at)
        else:
            assumed.append(c)
            value-=low
        for d in reversed(days):
            result[d][c]=value
            value-=changes[d][c]
    return {d:v for d,v in result.items() if d not in gaps},assumed


def manual_path(db,pid,prices,sessions,fx,end):
    holdings=list(db.execute('SELECT currency,symbol,quantity,as_of FROM manual_holdings WHERE profile_id=?',(pid,)))
    balances=list(db.execute('SELECT currency,amount,as_of FROM manual_cash WHERE profile_id=?',(pid,)))
    if (not holdings and not balances) or db.execute('SELECT 1 FROM manual_trades WHERE profile_id=?',(pid,)).fetchone():
        return {}
    positions=[]
    def local_day(at):
        return str(tp.timestamp(at).date()) if 'T' in at else at
    starts=[local_day(at) for _,_,at in balances]
    for c,s,q,at in holdings:
        lots=list(db.execute('SELECT deposited,quantity FROM esop_lots WHERE profile_id=? AND symbol=?',(pid,s)))
        if lots and sum(D(n) for _,n in lots)!=D(q):
            return {}
        lots=lots or [(local_day(at),q)]
        starts.append(min(d for d,n in lots))
        positions.extend((d,c,s,D(n)) for d,n in lots)
    cash={c:D(v) for c,v,_ in balances}
    result={}
    day=date.fromisoformat(max(starts))
    while str(day)<=end:
        stamp=str(day)
        value=ZERO
        rate=last_known(fx,day,set())
        for d,c,s,n in positions:
            if d>stamp:
                continue
            px=last_known(prices[c,s],day,sessions[c])
            if px is None or c=='USD' and not rate:
                break
            value+=n*px*(rate if c=='USD' else 1)
        else:
            result[stamp]=(value,cash,any(d==stamp for d,_,_,_ in positions))
        day+=DAY
    return result


def scenario(paths,profiles,fx,events):
    points=[]
    amounts={}
    blocked=set()
    if profiles and len(paths)==len(profiles) and all(paths):
        day=date.fromisoformat(max(min(p) for p in paths))
        stop=min(max(p) for p in paths)
        while str(day)<=stop:
            d=str(day)
            day+=DAY
            rate=last_known(fx,date.fromisoformat(d),set())
            rows=[p.get(d) for p in paths]
            if any(not r for r in rows):
                points.append([d,None,None,None,None])
                continue
            krw,usd=(sum(r[1].get(c,ZERO) for r in rows) for c in tp.CURRENCIES)
            if any(r[0] is None for r in rows):
                points.append([d,None,None,str(krw),str(usd)])
                continue
            stock=sum(r[0] for r in rows)
            if usd and not rate:
                points.append([d,str(stock),None,str(krw),str(usd)])
                continue
            amounts[d]=str(stock+krw+usd*(rate or ZERO))
            points.append([d,str(stock),amounts[d],str(krw),str(usd)])
            if any(r[2] for r in rows):
                blocked.add(d)
    returns=restored_returns(amounts,events)
    return dict(estimatedPoints=points,estimate=linked({d:returns.get(d) if d not in blocked else None
                                                       for d,*_ in points}))


def transfer_costs(rows,splits,prices,sessions,anchor,targets):
    """Solve an isolated unknown from remaining moving-average cost, never post to ledger."""
    grouped=defaultdict(list)
    result=[]
    for r in rows:
        if r['kind'] in tp.TRADES or r['problem']=='transfer':
            grouped[r['currency'],r['symbol']].append(r)
    for (c,s),items in grouped.items():
        held=known=weight=ZERO
        missing=[]
        valid=True
        by_day=defaultdict(list)
        for r in items:
            by_day[r['day']].append(r)
        for d,batch in sorted(by_day.items()):
            split=splits.get((c,s,d))
            if split and held==split[0] and len(batch)==2 and d<anchor:
                held=split[1]
                continue
            if (len(batch)==2 and all(r['problem']=='transfer' for r in batch)
                    and len({r['kind'] for r in batch})==2 and held>=batch[0]['qty']==batch[1]['qty']>0):
                result.append(dict(day=d,currency=c,symbol=s,quantity=str(batch[0]['qty']),method='carry',
                                   cost=str(known*batch[0]['qty']/held) if valid and not missing else None))
                continue
            if len({r['kind'] for r in batch})>1:
                if all(r['time'] for r in batch) and len({r['time'] for r in batch})==len(batch):
                    batch=sorted(batch,key=lambda r:r['time'])
                elif all(r['kind'] in tp.TRADES for r in batch):
                    # Explicit pooled-cost scenario when fill ordering is unavailable.
                    batch=sorted(batch,key=lambda r:r['kind']!='BUY')
                else:
                    valid=False
            if d>=anchor:
                valid=False
            for r in batch:
                n=r['qty']
                if r['kind']=='SECURITIES_TRANSFER_IN' and n>0:
                    px=last_known(prices.get((c,s),{}),date.fromisoformat(d),sessions[c])
                    entry=dict(day=d,currency=c,symbol=s,quantity=str(n),method='close' if px else 'unknown',
                               cost=str(px*n) if px else None)
                    result.append(entry)
                    missing.append(entry)
                    weight+=n
                    held+=n
                elif r['kind']=='BUY' and not r['problem']:
                    held+=n
                    known-=r['net']
                elif r['kind'] in ('SELL','SECURITIES_TRANSFER_OUT') and held>=n>0:
                    weight*=(held-n)/held
                    known*=(held-n)/held
                    held-=n
                else:
                    valid=False
                if held==0:
                    valid=True
                    missing=[]
                    known=weight=ZERO
        qty,cost=targets.get((c,s),(None,None))
        if valid and held==qty and weight>0 and len(missing)>1 and cost and cost>known:
            result.append(dict(day=anchor,currency=c,symbol=s,quantity=str(weight),method='pool',cost=str(cost-known)))
        if valid and held==qty and weight>0 and len(missing)==1 and cost and cost>known:
            entry=missing[0]
            entry.update(method='reverse',cost=str((cost-known)*D(entry['quantity'])/weight))
    return result


def build(app,scope):
    from performance import selected_profiles
    profiles = selected_profiles(app.all_profiles(), scope)
    if not profiles or not all(p['authorized'] for p in profiles):
        raise ValueError("계좌 권한 확인 필요")
    end=str(datetime.now(daily.KST).date()-DAY)
    estimates=[]
    transfers=[]
    notes=[]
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
            elif scope and selected and all(marks.values()) and rate:
                observed[day] = str(sum(m[2]['KRW'] + m[2]['USD']*D(rate) for m in marks.values()))
            snaps.append((tp.timestamp(at),marks))
        for p in profiles:
            pid=p['id']
            if p['mode']!='api':
                with closing(app.connect()) as manual:
                    currencies = {r[0] for r in manual.execute(
                        'SELECT currency FROM manual_cash WHERE profile_id=? AND amount IS NOT NULL', (pid,))}
                    import manual_book
                    if manual_book.entries(manual, pid):
                        estimates.append({})
                        notes.append('수동 거래가 있는 계좌는 고정 잔고 기반 추정 보류')
                    elif currencies != {'KRW','USD'}:
                        estimates.append({})
                        notes.append('수동 계좌 예수금 미입력으로 추정 순자산 보류')
                    else:
                        estimates.append(manual_path(manual,pid,*price_series(history,pid),fx,end))
                        notes.append('수동 계좌는 등록·예탁일부터 수량과 입력 현금 유지 가정')
                continue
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
                first=min([d for d in window if window[d]] or [min(path)])
                days=sorted(d for d in window if first<=d<=end)
                anchors={}
                for at,c,v in db.execute('SELECT at,currency,amount FROM opening_cash_at WHERE profile=? AND amount IS NOT NULL ORDER BY at',(pid,)):
                    if at[:10] in days and not any(r['day']==at[:10] and r['currency']==c and r['kind'] in tp.CASH for r in rows):
                        anchors[c]=(at[:10],D(v))
                if p['broker']=='toss':
                    at=db.execute('SELECT max(at) FROM api_opening WHERE profile=?',(pid,)).fetchone()[0]
                    targets={(c,s):(D(q),D(v)) for c,s,q,v in db.execute(
                        'SELECT currency,symbol,quantity,cost FROM opening_position WHERE profile=? AND at=? AND cost IS NOT NULL',(pid,at))}
                    transfers.extend(transfer_costs(rows,splits,prices,sessions,at[:10],targets))
                if days and days[-1]==end and len(days)==(date.fromisoformat(days[-1])-date.fromisoformat(first)).days+1 and all(window[d] for d in days):
                    balances,assumed=cash_estimate(rows,days,anchors,official)
                    if p['broker']=='toss':
                        notes.append('토스 결제일 기준 · '+('/'.join(assumed)+' 일말 잔액이 음수가 되지 않는 최소 시작금 가정' if assumed else '기초 현금 기준'))
                    elif assumed:
                        balances={}
                    else:
                        notes.append('한투 기초 현금 이후 주문일 기준 · 미제공 입출금 없음 가정')
                    estimates.append({d:(v,balances[d],blocked) for d,(v,_,_,blocked) in path.items()
                                      if d in balances and (p['broker']=='toss' or d>=max(x[0] for x in anchors.values()))})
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
    result.update(scenario(estimates,profiles,fx,events),estimationNotes=list(dict.fromkeys(notes)),transferCosts=transfers)
    result.update(included=len(paths),selected=len(selected),restored=list(restored),observed=len(observed))
    return result
