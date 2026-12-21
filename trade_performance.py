"""Local, read-only ledger replay. Never post a computed result to confirmed."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal as D
import json

import daily
import kis_history
import ledger
import ledger_audit
from ledger_reconcile import timestamp

CURRENCIES = ('KRW', 'USD')
TRADES = {'BUY', 'SELL'}
EXTERNAL = {'DEPOSIT', 'WITHDRAWAL', 'TRANSFER_IN', 'TRANSFER_OUT'}
FX = {'EXCHANGE_IN', 'EXCHANGE_OUT'}
OUT = {'BUY','WITHDRAWAL','TRANSFER_OUT','EXCHANGE_OUT','FEE','TAX'}
CASH = TRADES | EXTERNAL | FX | {'INTEREST','DIVIDEND','FEE','TAX'}
ZERO = D(0)


def recover_splits(home,pid,rows):
    """Match whole-position exchanges to independently observed split factors."""
    candidates=defaultdict(list)
    for r in rows:
        if r['problem']=='transfer':
            candidates[r['currency'],r['symbol'],r['day']].append(r)
    if not candidates:
        return {}
    with daily.storage(home) as db:
        marks=defaultdict(list)
        for c,s,d,raw,adj in db.execute("""SELECT c.currency,c.symbol,c.day,c.value,a.value
                FROM historical_close c JOIN action_check a USING(profile,currency,symbol,day)
                WHERE c.profile=? ORDER BY c.day""",(pid,)):
            marks[c,s].append((date.fromisoformat(d),D(raw)/D(adj)))
    used=set()
    result={}
    for (c,s,d),group in candidates.items():
        ins=[r for r in group if r['kind']=='SECURITIES_TRANSFER_IN']
        outs=[r for r in group if r['kind']=='SECURITIES_TRANSFER_OUT']
        if len(ins)!=1 or len(outs)!=1 or not s or min(ins[0]['qty'],outs[0]['qty'])<=0:
            continue
        ratio=ins[0]['qty']/outs[0]['qty']
        if abs(ratio-1)<D('.05'):
            continue
        seq=marks[c,s]
        matches=[b for (a,x),(b,y) in zip(seq,seq[1:]) if (b-a).days<=7
                 and abs((b-date.fromisoformat(d)).days)<=7 and abs(x/y/ratio-1)<=D('.001')]
        if len(matches)!=1 or (c,s,matches[0]) in used:
            continue
        used.add((c,s,matches[0]))
        result[c,s,d]=(outs[0]['qty'],ins[0]['qty'],str(matches[0]))
    return result


def corrected_order(row, payload, parents, ambiguous):
    """Keep only full replacements of an unfilled original. Never add parent fills."""
    order=payload[row['id']]
    links=parents.get((row['day'],order.get('ord_gno_brno'),order.get('orgn_odno')),[])
    if len(links)!=1:
        return False
    parent=links[0]
    return (parent['id'] not in ambiguous and parent['source_key'] and parent['kind']==row['kind']
            and parent['symbol']==row['symbol'] and parent['quantity'] is not None
            and D(parent['quantity'])==0 and row['qty']==D(order.get('ord_qty') or 0)
            and D(order.get('rmn_qty') or 0)==0 and D(order.get('cncl_cfrm_qty') or 0)==0
            and row['amount'] is not None and D(row['amount'])==row['qty']*D(order.get('avg_prvs') or 0))


def movements(db, profile, manual=()):
    """One active observation, including every independently reproduced occurrence."""
    pid = profile['id']
    rows = ledger_audit.active(db, profile)
    payload = {r[0]:json.loads(r[1]) for r in db.execute(
        'SELECT c.id,c.payload FROM collected c JOIN batch b ON c.batch=b.id WHERE b.profile=? AND b.status="complete"', (pid,))}
    verified = {tuple(r) for r in db.execute("SELECT batch,day FROM repeat_check WHERE outcome='reproduced'")}
    ambiguous = set()
    for group in ledger_audit.repeats(rows):
        r = group[0]
        if r['source'] != 'toss' or (r['batch'],r['day']) not in verified:
            ambiguous.update(x['id'] for x in group)
    for x in manual:
        if x['profile_id']!=pid or profile['mode']!='manual':
            continue
        qty=D(x['quantity'])
        value=qty*D(x['price'])*(1 if x['side']=='SELL' else -1)-D(x['fee'])
        key=-x['sequence']
        rows.append(dict(id=key,day=x['trade_date'],currency=x['currency'],kind=x['side'],
                         quantity=x['quantity'],amount=str(value),symbol=x['symbol'],source='manual',
                         digest=str(key),confirmed_at=None))
        payload[key]={}
    symbols=defaultdict(set)
    for r in rows:
        isin=payload[r['id']].get('isinCode')
        if isin and r['symbol']:
            symbols[isin].add(r['symbol'])
    for r in rows:
        isin=payload[r['id']].get('isinCode')
        if not r['symbol'] and isin and r['kind'] in TRADES:
            r['symbol']=next(iter(symbols[isin])) if len(symbols[isin])==1 else 'ISIN '+isin
    parents=defaultdict(list)
    for r in rows:
        if r['source']=='kis':
            x=payload[r['id']]
            parents[r['day'],x.get('ord_gno_brno'),x.get('odno')].append(r)
    groups = defaultdict(list)
    for r in rows:
        groups[r['day'],r['kind'],r['currency'],r['symbol'] or ''].append(r)
    for group in groups.values():
        if len(group)>1 and any(r['source'] in ('csv','manual') for r in group) and not all(r['confirmed_at'] or r['id']<0 for r in group):
            ambiguous.update(r['id'] for r in group)
    for r in rows:
        x = payload[r['id']]
        r['problem'] = None
        r['time'] = None
        r['rate'] = None
        r['qty'] = D(r['quantity'] or 0)
        kind, source = r['kind'],r['source']
        if source == 'kis' and not r['qty']:
            continue
        if source in ('toss','toss_pending'):
            try:
                r['time'] = timestamp(x['transactionTime'].replace('Z','+00:00'))
            except (KeyError,ValueError,AttributeError):
                pass
            if x.get('exchangeRate'):
                r['rate'] = D(str(x['exchangeRate']))
        replacement=source=='kis' and bool(str(x.get('orgn_odno') or '0').strip('0 '))
        r['recovered']=replacement and corrected_order(r,payload,parents,ambiguous)
        if r['id'] in ambiguous:
            r['problem'] = 'duplicate'
        elif source=='toss_pending' or source=='toss' and r['state']!='settled':
            r['problem'] = 'settlement'
        elif source=='kis' and (not r['source_key'] or r['state']=='canceled' or
                                (replacement and not r['recovered'])):
            r['problem'] = 'order'
        elif not r['day'] or r['currency'] not in CURRENCIES or kind not in CASH:
            r['problem'] = 'transfer' if kind.startswith('SECURITIES_') else 'unsupported'
        elif kind in TRADES and (not r['symbol'] or r['qty']<=0):
            r['problem'] = 'identity'
        elif r['amount'] is None:
            r['problem'] = 'amount'
        else:
            v = D(r['amount'])
            if source in ('toss','kis') and kind in OUT:
                v = -v
            if (v>=0 if kind in OUT else v<=0):
                r['problem'] = 'amount'
            r['net'] = v
        yield r


def apply_trade(book, symbol, qty, cash):
    """Fee-inclusive moving average; release residual precision on the final sale."""
    held, cost = book.get(symbol, (ZERO,ZERO))
    if cash<0:
        book[symbol] = (held+qty,cost-cash if cost is not None else None)
        return None
    if held<qty:
        book[symbol] = (held-qty,None)
        return None
    released = None if cost is None else cost if held==qty else cost*qty/held
    if held==qty:
        del book[symbol]
    else:
        book[symbol] = (held-qty,cost-released if cost is not None else None)
    return (cash-released,released) if released is not None else None


def opening(db, pid, start):
    if not start:
        return None,{},Counter()
    marker = db.execute('''SELECT b.at,b.positions,a.boundary FROM baseline b LEFT JOIN api_opening a
             USING(profile,at) WHERE profile=? AND substr(b.at,1,10)<=? ORDER BY b.at DESC''',(pid,start))
    for at,count,boundary in marker:
        stamp = timestamp(at)
        if str(stamp.date())==start and any((stamp.hour,stamp.minute,stamp.second,stamp.microsecond)):
            continue
        book = {(c,s):(D(q),D(v) if v is not None else None) for c,s,q,v in db.execute(
            'SELECT currency,symbol,quantity,cost FROM opening_position WHERE profile=? AND at=?',(pid,at))}
        if len(book)==count:
            return stamp,book,Counter(json.loads(boundary or '{}'))
    return None,{},Counter()


def history_check(db,pid,rows):
    """Test a zero opening against the first broker snapshot, including share transfers."""
    anchor=db.execute("SELECT at,boundary FROM api_opening WHERE profile=? ORDER BY at LIMIT 1",(pid,)).fetchone()
    if not anchor:
        return None, set()
    at,raw=anchor
    boundary=Counter(json.loads(raw))
    target={(c,s):D(q) for c,s,q in db.execute(
        'SELECT currency,symbol,quantity FROM opening_position WHERE profile=? AND at=?',(pid,at))}
    actual=defaultdict(D)
    for r in rows:
        if r['day']==at[:10] and boundary[r['digest']]:
            boundary[r['digest']]-=1
        elif not r['day'] or r['day']>=at[:10]:
            continue
        if r['kind'] in TRADES or r['problem']=='transfer':
            actual[r['currency'],r['symbol']]+=r['qty']*(1 if r['kind'] in ('BUY','SECURITIES_TRANSFER_IN') else -1)
    keys=actual.keys()|target.keys()
    bad={k for k in keys if not k[1] or actual[k]!=target.get(k,ZERO)}
    if any(boundary.values()):
        bad=keys
    return dict(checked=len(keys),mismatch=len(bad)),bad


def replay(rows, start, end, anchor=None, initial=None, boundary=None, blocked=(), splits=None):
    book=dict(initial or {})
    boundary=Counter(boundary or {})
    errors=Counter()
    splits=splits or {}
    amounts=defaultdict(lambda:defaultdict(D))
    sales=defaultdict(lambda:defaultdict(D))
    days=defaultdict(lambda:defaultdict(D))
    grouped=defaultdict(list)
    for r in rows:
        d,c,s,k=r['day'],r['currency'],r['symbol'],r['kind']
        if not d or d>end:
            if r['source']=='toss_pending':
                errors['settlement']+=1
            continue
        if anchor and d<str(anchor.date()):
            continue
        if anchor and d==str(anchor.date()) and boundary[r['digest']]:
            boundary[r['digest']]-=1
            continue
        if r['problem']:
            errors[r['problem']]+=1
        elif not start or start<=d:
            amounts[c][k]+=r['net']
        if k in TRADES or k.startswith('SECURITIES_'):
            grouped[c,s].append(r)
    if any(boundary.values()):
        errors['boundary']+=1
        return amounts,sales,days,errors

    def record(key,profit,basis,count,day=None):
        c,s=key
        buckets=[amounts[c],sales[key]]
        if day:
            buckets.append(days[day,c])
        else:
            amounts[c]['pooled']+=count
        for group in buckets:
            group['realized']+=profit
            group['basis']+=basis
            group['count']+=count

    for key,items in grouped.items():
        by_day=defaultdict(list)
        for r in items:
            by_day[r['day']].append(r)
        held,cost=book.get(key,(ZERO,ZERO))
        unknown=cost is None
        pooled=None
        skipped=sum(r['kind']=='SELL' and (not start or r['day']>=start) for r in items)
        for d,batch in sorted(by_day.items()):
            inside=not start or d>=start
            sells=[x for x in batch if x['kind']=='SELL']
            buys=[x for x in batch if x['kind']=='BUY']

            split=splits.get((*key,d))
            if (split and len(batch)==2 and held==split[0] and key not in blocked
                    and all(x['problem']=='transfer' for x in batch) and not unknown):
                held=split[1]
                if pooled is None:
                    book[key]=(held,cost)
                errors['transfer']-=2
                if not errors['transfer']:
                    del errors['transfer']
                errors['split']+=1
                continue
            if key in blocked or any(x['problem'] for x in batch):
                unknown=True
            new=held+sum(x['qty']*(1 if x['kind'] in ('BUY','SECURITIES_TRANSFER_IN') else -1) for x in batch)
            if any(x['problem']=='duplicate' for x in batch) or new<0:
                break
            if not unknown:
                if buys and sells and not all(x['confirmed_at'] or x['id']<0 for x in batch) and pooled is None:
                    pooled=[cost,ZERO,0,inside]
                if pooled is not None:
                    pooled[0]-=sum(x['net'] for x in buys)
                    pooled[1]+=sum(x['net'] for x in sells)
                    pooled[2]+=len(sells)
                    if not new and pooled[3]:
                        record(key,pooled[1]-pooled[0],pooled[0],pooled[2])
                        skipped-=pooled[2]
                else:
                    for x in sorted(batch,key=lambda r:abs(r['id'])):
                        result=apply_trade(book,key,x['qty'],x['net'])
                        if result and inside:
                            record(key,*result,1,d)
                            skipped-=1
                    cost=book.get(key,(ZERO,ZERO))[1]
            held=new
            if not held:
                cost=ZERO
                unknown=False
                pooled=None
                book.pop(key,None)
        if skipped:
            errors['basis']+=skipped
    return amounts,sales,days,errors


def balances(a):
    if a.get('status') not in ('complete','calculated') or a.get('stale') or not isinstance(a.get('positions'),list):
        return None
    cash={}
    for c in CURRENCIES:
        item=(a.get('cash') or {}).get(c) or {}
        if item.get('status') not in ('entered','reported') or item.get('amount') is None:
            return None
        cash[c]=D(item['amount'])
    units=defaultdict(D)
    values=defaultdict(D,cash)
    for p in a.get('positions') or []:
        if (p.get('currency') not in CURRENCIES or p.get('stale') or p.get('balance_status')=='needs_confirmation'
                or p.get('market_value') is None or p.get('quantity') is None or not p.get('symbol')):
            return None
        units[p['currency'],p['symbol']]+=D(p['quantity'])
        values[p['currency']]+=D(p['market_value'])
    return cash,units,values


def interval(prior, current, profiles, events, covered):
    """Reconcile the cash and units of each account before linking any returns."""
    t0,t1=prior['at'],current['at']
    if t1<=t0:
        return None,'time'
    begin=finish=net=weighted=ZERO
    for p in profiles:
        pid=p['id']
        a=balances(prior['accounts'].get(pid,{}))
        b=balances(current['accounts'].get(pid,{}))
        if not a or not b:
            return None,'nav'
        if p['mode']!='api' or p['broker']!='toss' or not covered(pid,t0,t1):
            return None,'coverage'
        for snapshot,bal in ((prior,a),(current,b)):
            if bal[2]['USD'] and (not snapshot['fx'] or snapshot['fx']<=0):
                return None,'fx'
        begin+=a[2]['KRW']+a[2]['USD']*(prior['fx'] or ZERO)
        finish+=b[2]['KRW']+b[2]['USD']*(current['fx'] or ZERO)
        cash,units,_=a
        exchanges=Counter()
        for r in events[pid]:
            if r['source']=='toss_pending' or not r['day']:
                return None,'review'
            if not str(t0.date())<=r['day']<=str(t1.date()):
                continue
            at=r['time']
            if at and str(at.date())!=r['day']:
                return None,'time'
            if at and not t0<at<=t1:
                continue
            if r['problem'] or r['source']=='kis' or (r['source']!='toss' and not r['confirmed_at']):
                return None,'review'
            if not at and r['day'] in (str(t0.date()),str(t1.date())):
                return None,'time'
            k,c,v=r['kind'],r['currency'],r['net']
            cash[c]+=v
            if k in TRADES:
                units[c,r['symbol']]+=r['qty']*(1 if k=='BUY' else -1)
            if k in FX:
                exchanges[k,c]+=1
            if k in EXTERNAL:
                if not at:
                    return None,'time'
                if c=='USD':
                    if not r['rate'] or r['rate']<=0:
                        return None,'fx'
                    v*=r['rate']
                net+=v
                weighted+=v*D(str((t1-at).total_seconds()))/D(str((t1-t0).total_seconds()))
        if any(exchanges['EXCHANGE_IN',c]!=exchanges['EXCHANGE_OUT',other]
               for c,other in [('KRW','USD'),('USD','KRW')]):
            return None,'exchange'
        if cash!=b[0] or any(units[k]!=b[1][k] for k in units.keys()|b[1].keys()):
            return None,'mismatch'
    if begin+weighted<=0:
        return None,'capital'
    profit=finish-begin-net
    return (profit,profit/(begin+weighted),net),None


def calendar_result(home,db,profiles,events,start,end):
    import performance
    if not start:
        start=min((r['day'] for rows in events.values() for r in rows if r['day'] and r['day']<=end),default=None)
    if not start:
        return dict(reason='history')
    periods={}
    with daily.storage(home) as history:
        for day,at,fx,detail,nav,flow in history.execute(
                """SELECT day,at,fx,detail,nav,flow FROM valuation LEFT JOIN flows USING(day)
                WHERE day<=? AND day>=? ORDER BY day""",
                (end,str(date.fromisoformat(start)-timedelta(days=1)))):
            periods[day]=dict(day=day,at=timestamp(at),fx=D(fx) if fx else None,accounts=json.loads(detail),nav=nav,flow=flow)
    if not periods:
        return dict(reason='history')
    left=str(date.fromisoformat(start)-timedelta(days=1))
    if left not in periods or end not in periods:
        return dict(reason='history')
    if all(set(v['accounts'])=={p['id'] for p in profiles} for v in periods.values()):
        attested=performance.returns(list(periods.values()))
        if attested:
            return dict(method='attested',profit=attested['profit'],rate=attested['twr'],flow=attested['net'])
    windows=defaultdict(list)
    for pid,a,b,status,at in db.execute("""SELECT profile,start,end,status,at FROM batch
               WHERE source='toss' AND end>=? AND start<=? ORDER BY id DESC""",(left,end)):
        windows[pid].append((a,b,status,at))

    def covered(pid,t0,t1):
        for stamp in [str(t0.date()),str(t1.date())]:
            row=next((x for x in windows[pid] if x[0]<=stamp<=x[1]),None)
            if not row or row[2]!='complete' or timestamp(row[3])<t1:
                return False
        return True

    factor,change,net=D(1),ZERO,ZERO
    while left<end:
        right=str(date.fromisoformat(left)+timedelta(days=1))
        if right not in periods:
            return dict(reason='history')
        value,issue=interval(periods[left],periods[right],profiles,events,covered)
        if issue:
            return dict(reason=issue)
        gain,rate,flow=value
        change+=gain
        factor*=1+rate
        net+=flow
        left=right
    return dict(profit=str(change),rate=str(factor-1),flow=str(net),method='dietz')


def metrics(values):
    out={k:str(v) for k,v in values.items()}
    if values.get('basis',0)>0:
        out['rate']=str(values['realized']/values['basis'])
    return out


def report(app,query):
    today=datetime.now(daily.KST).date()
    end=str(date.fromisoformat(query['end']) if query.get('end') else today)
    start=str(date.fromisoformat(query['start'])) if query.get('start') else None
    if end>str(today) or (start and (start>end or start<'1900-01-02')):
        raise ValueError
    from performance import selected_profiles
    profiles = selected_profiles(app.all_profiles(), query.get('profile'))
    if not profiles or not all(p['authorized'] for p in profiles):
        return dict(accounts=[],period=dict(reason='history'))
    accounts=[]
    events={}
    manual=app.all_trades()
    with closing(ledger.connect()) as db:
        db.execute('BEGIN')
        for p in profiles:
            pid=p['id']
            rows=events[pid]=list(movements(db,p,manual))
            first=min((r['day'] for r in rows if r['day']),default=None)
            anchor,book,boundary=opening(db,pid,start or first)
            check,blocked=history_check(db,pid,rows)
            splits=recover_splits(app.HOME,pid,rows)
            amounts,sales,days,errors=replay(rows,start,end,anchor,book,boundary,blocked if not anchor else (),splits)
            recovered=sum(bool(r.get('recovered')) for r in rows if r['day'] and (not start or r['day']>=start) and r['day']<=end)
            if recovered:
                errors['corrected']=recovered
            if not anchor:
                errors['opening']+=1
            if p['mode']=='api':
                if p['broker']=='kis':
                    errors['gross']+=1
                else:
                    errors['settlementDate']+=1
                if db.execute("""SELECT 1 FROM batch b WHERE b.profile=? AND b.source=? AND b.start<=?
                     AND b.end>=? AND b.status!='complete' AND NOT EXISTS (SELECT 1 FROM batch n
                     WHERE n.profile=b.profile AND n.source=b.source AND n.id>b.id AND n.status='complete'
                     AND n.start<=b.start AND n.end>=b.end)""",(pid,p['broker'],end,start or '')).fetchone():
                    errors['coverage']+=1
            if any(not r['confirmed_at'] and r['source'] in ('csv','manual') for r in rows):
                errors['statement']+=1
            verified=bool(anchor and amounts and not errors and p['mode']=='manual'
                          and all(r['confirmed_at'] for r in rows if str(anchor.date())<=r['day']<=end))
            cash_summary=defaultdict(lambda:defaultdict(D))
            for c,values in amounts.items():
                for kind,value in values.items():
                    if kind in EXTERNAL:
                        cash_summary[c]['external']+=value
                    if kind in FX:
                        cash_summary[c]['exchange']+=value
            official=False
            if p['broker']=='kis' and p['mode']=='api':
                checked=kis_history.confirmed(app.HOME,pid,rows)
                required={(r['day'],r['symbol']) for r in rows if r['source']=='kis' and r['day']
                          and (not start or start<=r['day']) and r['day']<=end}
                if required and required<=checked.keys() and not errors['coverage']:
                    # One source for the whole selected interval. KIS includes buy-only fees.
                    official=True
                    for key in ('gross','corrected','basis','opening','order'):
                        errors.pop(key,None)
                    for k in ('BUY','SELL','realized','basis','count','pooled'):
                        amounts['KRW'].pop(k,None)
                    for k in list(sales):
                        if k[0]=='KRW':
                            del sales[k]
                    for k in list(days):
                        if k[1]=='KRW':
                            del days[k]
                    for d,s in sorted(required):
                        _,buy,_,sell,gain,fee,tax,interest=checked[d,s]
                        amounts['KRW']['BUY']-=buy
                        amounts['KRW']['SELL']+=sell
                        amounts['KRW']['expenses']+=fee+tax+interest
                        for group in (amounts['KRW'],sales['KRW',s],days[d,'KRW']):
                            group['realized']+=gain
                            group['count']+=1
            accounts.append(dict(profile=pid,check=check,official=official,verified=verified,issues=dict(errors),first=first,
                                 flows={c:metrics(v) for c,v in cash_summary.items()},
                                 totals={c:metrics(t) for c,t in amounts.items()},
                                 sales=[[c,s,metrics(t)] for (c,s),t in sorted(sales.items())],
                                 days=[[d,c,metrics(t)] for (d,c),t in sorted(days.items(),reverse=True)]))
        period=calendar_result(app.HOME,db,profiles,events,start,end)
    return dict(accounts=accounts,period=period)
