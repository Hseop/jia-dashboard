"""KIS domestic realized P/L. Only accept complete, independently totalled responses."""
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal as D
import time

import daily
import lab
import ledger
import ledger_audit

FIELDS=('buy_qty','buy_amt','sll_qty','sll_amt','rlzt_pfls','fee','tl_tax','loan_int')
TOTALS=('buyqty_smtl','buy_tr_amt_smtl','sll_qty_smtl','sll_tr_amt_smtl','tot_rlzt_pfls')


def window(get,start,end):
    params=dict(SORT_DVSN='00',INQR_STRT_DT=start.strftime('%Y%m%d'),INQR_END_DT=end.strftime('%Y%m%d'),
                CBLC_DVSN='00',PDNO='',CTX_AREA_FK100='',CTX_AREA_NK100='')
    seen=set()
    rows={}
    for i in range(100):
        headers,res=get(params,i>0)
        if res.get('rt_cd')!='0' or not isinstance(res.get('output1'),list):
            raise ValueError
        if not i:
            totals=res['output2']
        for item in res['output1']:
            day=datetime.strptime(item['trad_dt'],'%Y%m%d').date()
            key=str(day),item['pdno']
            values=tuple(D(item[k]) for k in FIELDS)
            if (key in rows or not key[1] or not start<=day<=end or not all(x.is_finite() for x in values)
                    or min(values[:4])<0):
                raise ValueError
            rows[key]=values
        state={k.lower():v for k,v in headers.items()}.get('tr_cont','').strip()
        if state not in ('M','F'):
            if state not in ('','D','E'):
                raise ValueError
            for col,key in enumerate(TOTALS):
                if sum(v[col] for v in rows.values())!=D(totals[key]):
                    raise ValueError
            return rows
        cursor=res['ctx_area_fk100'],res['ctx_area_nk100']
        if not any(cursor) or cursor in seen:
            raise ValueError
        seen.add(cursor)
        params.update(CTX_AREA_FK100=cursor[0],CTX_AREA_NK100=cursor[1])
    raise ValueError


def fetch(app,p,start,end):
    pid=p['id']
    key,secret,account=(app.keychain('get',pid,k) for k in ('key','secret','account'))
    cano,ac=account.split('-')
    def get(params,more):
        token=lab.token_for('kis','real',key,secret)['access_token']
        headers=dict(authorization='Bearer '+token,appkey=key,appsecret=secret,
                     custtype='P',tr_id='TTTC8715R',tr_cont='N' if more else '')
        time.sleep(.25)
        return lab.authorized_get('kis','real',key,secret,lab.KIS['real'],
            '/uapi/domestic-stock/v1/trading/inquire-period-trade-profit',
            headers,dict(params,CANO=cano,ACNT_PRDT_CD=ac))[1:]
    result={}
    while start<=end:
        left=max(start,end-timedelta(days=89))
        result.update(window(get,left,end))
        end=left-timedelta(days=1)
    return result


def confirmed(home,pid,rows):
    """A correction or overlapping trade statement invalidates its day and symbol."""
    sums=defaultdict(lambda:[D(0)]*4)
    blocked=set()
    for r in rows:
        if r['kind'] not in ('BUY','SELL') or r['currency']!='KRW':
            continue
        key=r['day'],r['symbol']
        if r['source']!='kis' or r['problem'] not in (None,'order') or not r.get('amount'):
            blocked.add(key)
            continue
        col=0 if r['kind']=='BUY' else 2
        sums[key][col]+=r['qty']
        sums[key][col+1]+=D(r['amount'])
    with daily.storage(home) as db:
        offer={(d,s):tuple(map(D,v)) for d,s,*v in db.execute(
            'SELECT day,symbol,bq,ba,sq,sa,gain,fee,tax,interest FROM kis_result WHERE profile=?',(pid,))}
    return {k:v for k,v in offer.items() if k not in blocked and k in sums and tuple(sums[k])==v[:4]}


def update(app,recent=False):
    count=0
    for p in app.all_profiles():
        if p['mode']!='api' or p['broker']!='kis' or not p['authorized'] or p['environment']!='real':
            continue
        with closing(ledger.connect()) as db:
            days=[r['day'] for r in ledger_audit.active(db,p) if r['source']=='kis' and r['day']]
        if not days:
            continue
        last=datetime.now(daily.KST).date()
        start=date.fromisoformat(min(days))
        if recent:
            start=max(start,last-timedelta(days=14))
        rows=fetch(app,p,start,last)
        with daily.storage(app.HOME) as db:
            db.execute("DELETE FROM kis_result WHERE profile=? AND day BETWEEN ? AND ?",(p['id'],str(start),str(last)))
            db.executemany('INSERT INTO kis_result VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                           [(p['id'],d,s,*map(str,v)) for (d,s),v in rows.items()])
        count+=len(rows)
    return count


if __name__=='__main__':
    import app
    print('checked groups',update(app))
