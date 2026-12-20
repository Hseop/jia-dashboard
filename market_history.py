"""Local, read-only backfill of unadjusted closes and KMB USD/KRW. No broker order routes."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
import re
import time

import daily
import lab
import ledger
import trade_performance as tp

DAY = timedelta(days=1)


def client(app, profile):
    broker = profile['broker']
    key,secret = (app.keychain('get',profile['id'],k) for k in ('key','secret'))
    def get(params):
        token = lab.token_for(broker,'real',key,secret)['access_token']
        if broker=='toss':
            host,path = lab.TOSS,'/api/v1/candles'
            headers = {'Authorization':'Bearer '+token}
        else:
            host,path = lab.KIS['real'],'/uapi/overseas-price/v1/quotations/inquire-daily-chartprice'
            headers = dict(authorization='Bearer '+token,appkey=key,appsecret=secret,
                           custtype='P',tr_id='FHKST03030100')
        time.sleep(.22)
        return lab.authorized_get(broker,'real',key,secret,host,path,headers,params)[2]
    return get


def positive(value):
    n=Decimal(str(value))
    if not n.is_finite() or n<=0:
        raise ValueError
    return str(n)


def candles(get,c,s,lo,hi,adjusted=False):
    before=str(hi)+'T23:59:59+09:00'
    seen=set()
    while before and before not in seen:
        seen.add(before)
        page=get(dict(symbol=s,count=32 if adjusted else 200,interval='1d',adjusted=str(adjusted).lower(),before=before))['result']
        points=[]
        for bar in page['candles']:
            stamp=tp.timestamp(bar['timestamp'].replace('Z','+00:00'))
            if bar['currency']!=c:
                raise ValueError
            # A US trading day's close is observable the following KST morning.
            day=stamp.date()+(DAY if c=='USD' else timedelta())
            if lo<=day<=hi:
                points.append((str(day),positive(bar['closePrice'])))
        if points:
            yield points
        if not page['candles'] or stamp.date()<lo-DAY:
            return
        before=page.get('nextBefore')


def fx_pages(get,lo,hi):
    while hi>=lo:
        a=max(lo,hi-89*DAY)
        result=get(dict(FID_COND_MRKT_DIV_CODE='X',FID_INPUT_ISCD='FX@KRW',
                        FID_INPUT_DATE_1=a.strftime('%Y%m%d'),FID_INPUT_DATE_2=hi.strftime('%Y%m%d'),
                        FID_PERIOD_DIV_CODE='D'))
        if result.get('rt_cd')!='0' or '원/달러' not in result['output1']['hts_kor_isnm']:
            raise ValueError
        points=[]
        for r in result['output2']:
            if not r.get('stck_bsop_date'):
                continue
            day=datetime.strptime(r['stck_bsop_date'],'%Y%m%d').date()
            if a<=day<=hi:
                points.append((str(day),positive(r['ovrs_nmix_prpr'])))
        yield points
        hi=a-DAY


def ranges(rows,end):
    by_key=defaultdict(list)
    for r in rows:
        if r['day'] and r['source']!='toss_pending' and r['symbol'] and r['kind'] in tp.TRADES|{'SECURITIES_TRANSFER_IN','SECURITIES_TRANSFER_OUT'}:
            by_key[r['currency'],r['symbol']].append(r)
    for (c,s),items in by_key.items():
        if c not in tp.CURRENCIES or not re.fullmatch(r'[A-Z0-9.-]{1,20}',s):
            continue
        qty=sum(x['qty']*(1 if x['kind'] in ('BUY','SECURITIES_TRANSFER_IN') else -1) for x in items)
        days=[date.fromisoformat(x['day']) for x in items]
        yield c,s,min(days)-7*DAY,end if qty else min(end,max(days)+DAY)


def manual_jobs(app,end):
    allowed={p['id'] for p in app.all_profiles() if p['authorized'] and p['mode']=='manual'}
    with closing(app.connect()) as db:
        for pid,c,s,at in db.execute("""SELECT h.profile_id,h.currency,h.symbol,
                COALESCE(min(l.deposited),h.as_of) FROM manual_holdings h
                LEFT JOIN esop_lots l USING(profile_id,symbol)
                GROUP BY h.profile_id,h.currency,h.symbol"""):
            if pid in allowed and re.fullmatch(r'[A-Z0-9.-]{1,20}',s):
                yield pid,c,s,date.fromisoformat(at[:10])-7*DAY,end


def backfill(app, recent=False):
    profiles=[p for p in app.all_profiles() if p['mode']=='api' and p['authorized'] and p['environment']=='real']
    get={p['broker']:client(app,p) for p in profiles if p['broker'] in ('toss','kis')}
    end=datetime.now(daily.KST).date()-DAY
    jobs=[]
    result=Counter()
    with closing(ledger.connect()) as db:
        for p in profiles:
            jobs.extend((p['id'],*job) for job in ranges(tp.movements(db,p),end))
    jobs.extend(manual_jobs(app,end))
    if not jobs:
        return result
    if 'kis' in get:
        with daily.storage(app.HOME) as db:
            last=db.execute('SELECT max(day) FROM kmb_fx').fetchone()[0]
        lo=min(x[3] for x in jobs) if not last else date.fromisoformat(last)+DAY
        if recent:
            lo=max(lo,end-7*DAY)
        for points in fx_pages(get['kis'],lo,end):
            with daily.storage(app.HOME) as db:
                db.executemany('INSERT OR REPLACE INTO kmb_fx VALUES(?,?)',points)
            result['fx']+=len(points)
    if 'toss' not in get:
        return result
    for pid,c,s,lo,hi in sorted(jobs,key=lambda x:x[-1],reverse=True):
        with daily.storage(app.HOME) as db:
            first,last=db.execute('SELECT min(day),max(day) FROM historical_close WHERE profile=? AND currency=? AND symbol=?',
                                  (pid,c,s)).fetchone()
        if recent:
            if hi<end-7*DAY:
                continue
            lo=max(lo,end-7*DAY)
        if first and date.fromisoformat(first)<=lo+7*DAY:
            lo=date.fromisoformat(last)+DAY
        if lo>hi:
            continue
        try:
            for points in candles(get['toss'],c,s,lo,hi):
                with daily.storage(app.HOME) as db:
                    db.executemany('INSERT OR REPLACE INTO historical_close VALUES(?,?,?,?,?)',
                                   [(pid,c,s,d,v) for d,v in points])
                result['closes']+=len(points)
        except (lab.LabError, ValueError, KeyError, TypeError, ArithmeticError):
            result['failed']+=1
    return result


def action_checks(app, recent=False):
    profile=next((p for p in app.all_profiles() if p['broker']=='toss' and p['authorized']
                  and p['environment']=='real' and p['mode']=='api'),None)
    if not profile:
        return 0
    pid=profile['id']
    with closing(ledger.connect()) as db:
        dates={(r['currency'],r['symbol'],date.fromisoformat(r['day'])) for r in tp.movements(db,profile)
               if r['problem']=='transfer' and r['symbol'] and r['day']}
    get=client(app,profile)
    count=0
    for c,s,day in sorted(dates):
        if recent and day<datetime.now(daily.KST).date()-10*DAY:
            continue
        if not re.fullmatch(r'[A-Z0-9.-]{1,20}',s):
            continue
        try:
            for points in candles(get,c,s,day-12*DAY,day+7*DAY,True):
                with daily.storage(app.HOME) as db:
                    db.executemany('INSERT OR REPLACE INTO action_check VALUES(?,?,?,?,?)',
                                   [(pid,c,s,d,v) for d,v in points])
                count+=len(points)
        except (lab.LabError,ValueError,TypeError,KeyError,ArithmeticError):
            continue
    return count


if __name__=='__main__':
    import app
    print(dict(backfill(app)))
    print("adjusted",action_checks(app))
