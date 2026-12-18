from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import daily
import market_history
import reconstruction as rec
import trade_performance as tp


class Reconstruction(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)

    def item(self, day, kind, qty=0, net=0):
        return dict(day=day,kind=kind,qty=D(qty),net=D(net),symbol='ABC',currency='KRW',
                    source='toss',problem='transfer' if kind.startswith('SECURITIES') else None,
                    time=datetime.fromisoformat(day+'T12:00:00+09:00'),id=1,confirmed_at=None)

    def test_nonadjusted_us_close_observable_next_day_and_paging(self):
        def get(q):
            self.assertEqual(q['adjusted'],'false')
            next_page=q['before']=='cursor'
            return dict(result=dict(nextBefore=None if next_page else 'cursor',candles=[
                dict(currency='USD',closePrice=11 if next_page else 12,
                     timestamp=('2024-02-01' if next_page else '2024-02-02')+'T00:00:00-05:00')]))
        data=list(market_history.candles(get,'USD','ABC',date(2024,2,1),date(2024,2,3)))
        self.assertEqual(data,[[('2024-02-03','12')],[('2024-02-02','11')]])

    def test_splits_preserve_total_cost_only_with_independent_factor(self):
        rows=[self.item('2025-01-01','BUY',10,-100),self.item('2025-01-03','SECURITIES_TRANSFER_OUT',10),
              self.item('2025-01-03','SECURITIES_TRANSFER_IN',20),self.item('2025-01-05','SELL',10,70)]
        self.assertFalse(tp.recover_splits(self.home,'a',rows))
        self.assertFalse(tp.replay(rows,None,'2025-01-05')[1])
        with daily.storage(self.home) as db:
            for table,prices in [('historical_close',['10','5']),('action_check',['5','5'])]:
                db.executemany('INSERT INTO '+table+' VALUES(?,?,?,?,?)',
                    [('a','KRW','ABC','2025-01-0'+str(i+1),v) for i,v in enumerate(prices)])
        splits=tp.recover_splits(self.home,'a',rows)
        amounts,_,_,errors=tp.replay(rows,None,'2025-01-05',splits=splits)
        self.assertEqual(errors['split'],1)
        self.assertEqual(amounts['KRW']['realized'],20)
        rows[2]['qty']=D(30)
        self.assertFalse(tp.recover_splits(self.home,'a',rows))
        daily.purge(self.home,'a')
        with daily.storage(self.home) as db:
            for table in ('historical_close','action_check'):
                self.assertFalse(db.execute('SELECT 1 FROM '+table).fetchone())

    def test_replacement_requires_unique_unfilled_parent(self):
        r=self.item('2025-01-01','BUY',2,-30)
        r['amount']='30'
        orig=dict(r,id=2,source_key='old',quantity='0')
        payload={1:dict(ord_gno_brno='x',orgn_odno='old',ord_qty='2',avg_prvs='15',rmn_qty='0',cncl_cfrm_qty='0')}
        parents={(r['day'],'x','old'):[orig]}
        self.assertTrue(tp.corrected_order(r,payload,parents,set()))
        orig['quantity']='1'
        self.assertFalse(tp.corrected_order(r,payload,parents,set()))

    def test_stock_only_cash_not_fabricated_and_missing_days_break_link(self):
        rows=[self.item('2025-01-01','BUY',2,-100),self.item('2025-01-02','SELL',1,65)]
        prices={('KRW','ABC'):{'2025-01-01':D(50),'2025-01-02':D(60)}}
        sessions=defaultdict(set,KRW={'2025-01-03'})
        covered={'2025-01-0'+str(d):True for d in range(1,5)}
        path=rec.stock_days(rows,prices,sessions,{},covered,{},'2025-01-04')
        self.assertIsNone(path['2025-01-03'][0])
        result=rec.combine([path],{}, {},'2025-01-04')
        self.assertEqual(result['stocks']['day'],[dict(end='2025-01-02',rate='0.25',change='25')])
        self.assertFalse(result['stocks']['month'])
        self.assertFalse(result['nav']['day'])
        self.assertTrue(all(p[2] is None for p in result['points']))

    def test_reconciled_cash_bridge_and_dietz(self):
        a=datetime.fromisoformat('2025-01-01T17:00:00+09:00')
        b=datetime.fromisoformat('2025-01-03T17:00:00+09:00')
        checkpoints=[(a,dict(KRW=D(100),USD=D(0))),(b,dict(KRW=D(120),USD=D(0)))]
        rows=[self.item('2025-01-02','DEPOSIT',net=20)]
        window={d:True for d in ('2025-01-01','2025-01-02','2025-01-03')}
        path=rec.cash_path(rows,checkpoints,window,'2025-01-03')
        self.assertEqual(path['2025-01-02']['KRW'],120)
        nav={'2025-01-01':'100','2025-01-02':'131'}
        self.assertEqual(rec.restored_returns(nav,{'a':rows})['2025-01-02'],(11,D('.1')))
        self.assertFalse(rec.cash_path(rows,checkpoints[:1],window,'2025-01-03'))
        rows[0]['net']=D(21)
        self.assertFalse(rec.cash_path(rows,checkpoints,window,'2025-01-03'))

    def test_no_future_rates_and_no_bridging_missing_returns(self):
        self.assertIsNone(rec.last_known({'2025-01-02':D(10)},date(2025,1,1),set()))
        series=rec.linked({'2025-01-01':(D(10),D('.1')),'2025-01-02':(D(-11),D('-.1'))})
        self.assertEqual(D(series['month'][0]['rate']),D('-.01'))
        gap=rec.linked({'2025-01-01':(1,D('.1')),'2025-01-03':(1,D('.1'))})
        self.assertEqual(gap['month'],[])

    def test_zero_capital_has_no_rate(self):
        data=rec.combine([{'2025-01-01':(D(0),0,0,False),'2025-01-02':(D(0),0,0,False)}],
                         {},{},'2025-01-02')
        self.assertFalse(data['stocks']['day'])

    def test_kis_profit_paging_totals_and_invalidation(self):
        import kis_history
        first=date(2025,1,1)
        last=date(2025,1,2)
        sums=dict(zip(kis_history.TOTALS,['2','100','2','140','37']))
        def get(params,more):
            values=['0','0','2','140','38','1','1','0'] if more else ['2','100','0','0','-1','1','0','0']
            entry=dict(zip(kis_history.FIELDS,values),pdno='ABC',trad_dt='20250102' if more else '20250101')
            return {'Tr_cont':'D' if more else 'M'},dict(rt_cd='0',output1=[entry],output2=sums,
                                                       ctx_area_fk100='x',ctx_area_nk100='y')
        result=kis_history.window(get,first,last)
        self.assertEqual(len(result),2)
        sums['tot_rlzt_pfls']='38'
        with self.assertRaises(ValueError):
            kis_history.window(get,first,last)
        with daily.storage(self.home) as db:
            db.executemany('INSERT INTO kis_result VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                           [('a',d,s,*map(str,v)) for (d,s),v in result.items()])
        rows=[dict(self.item('2025-01-01','BUY',2,-100),amount='100',source='kis'),
              dict(self.item('2025-01-02','SELL',2,140),amount='140',source='kis')]
        self.assertEqual(kis_history.confirmed(self.home,'a',rows),result)
        marks=rec.stock_days(rows,{('KRW','ABC'):{'2025-01-01':D(100)}},defaultdict(set),{},
                             {'2025-01-01':True,'2025-01-02':True},{},'2025-01-02',result)
        self.assertEqual(marks['2025-01-02'][2],138)
        rows[1]['amount']='141'
        self.assertEqual(len(kis_history.confirmed(self.home,'a',rows)),1)
        daily.purge(self.home,'a')
        self.assertFalse(kis_history.confirmed(self.home,'a',rows))
