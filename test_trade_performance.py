from datetime import date
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import app
import daily
import ledger
import ledger_web
import statement_close
import trade_performance as tp


class LedgerPerformance(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home=patch.object(app,'HOME',Path(tmp.name))
        home.start()
        self.addCleanup(home.stop)
        database=patch.object(app,'DB',Path(tmp.name)/'profiles.sqlite3')
        database.start()
        self.addCleanup(database.stop)
        self.p=dict(id='a',authorized=True,mode='api',broker='toss')
        profiles=patch.object(app,'all_profiles',return_value=[self.p])
        profiles.start()
        self.addCleanup(profiles.stop)
        self.db=ledger.connect()
        self.addCleanup(self.db.close)

    def item(self,day,kind,amount,qty=None,c='KRW',symbol='X',hour=12):
        return dict(settlementDate=day,transactionTime=day+'T%02d:00:00+09:00'%hour,
                    transactionType=kind,currency=c,netAmount=str(amount),quantity=qty,
                    symbol=symbol if qty else None,settled=True)

    def add(self,*items):
        return ledger.record(self.db,'a','toss','2025-01-01','2025-01-31',[list(items)],'complete')

    def run_report(self,**kw):
        return tp.report(app,kw)['accounts'][0]

    def test_recollection_moving_cost_partial_and_final_sale(self):
        rows=[self.item('2025-01-01','BUY',101,'2'),self.item('2025-01-02','BUY',49,'2'),
              self.item('2025-01-03','SELL',43,'1'),self.item('2025-01-04','SELL',107,'3')]
        self.add(*rows)
        self.add(*rows)
        a=self.run_report(start='2025-01-03',end='2025-01-03')
        self.assertEqual(D(a['totals']['KRW']['realized']),D('5.5'))
        self.assertEqual(D(self.run_report()['totals']['KRW']['realized']),0)
        self.assertFalse(a['verified'])
        self.assertEqual(self.db.execute('select count(*) from confirmed').fetchone()[0],0)

    def test_same_day_uncertain_sequence_full_round_trip_only(self):
        self.add(self.item('2025-01-01','BUY',30,'3'),self.item('2025-01-02','SELL',12,'1'),
                 self.item('2025-01-02','BUY',20,'1'),self.item('2025-01-03','SELL',55,'3'))
        self.assertFalse(self.run_report(end='2025-01-02')['sales'])
        self.assertFalse(self.run_report(start='2025-01-03')['sales'])
        all_sales=self.run_report()
        self.assertEqual(all_sales['totals']['KRW']['realized'],'17')
        self.assertFalse(all_sales['days'])

    def test_unidentified_isins_do_not_merge(self):
        self.add(*(dict(self.item(day,k,a,'1',symbol=None),isinCode=i)
                   for i,price in [('AAA',10),('BBB',20)]
                   for day,k,a in [('2025-01-01','BUY',price),('2025-01-02','SELL',14)]))
        self.assertEqual(sorted(D(x[2]['realized']) for x in self.run_report()['sales']),[-6,4])

    def test_repeat_review_and_transfer_cost(self):
        buy=self.item('2025-01-01','BUY',10,'1')
        sell=self.item('2025-01-02','SELL',23,'2')
        batch=self.add(buy,buy,sell)
        self.assertFalse(self.run_report()['sales'])
        with self.db:
            self.db.execute("INSERT INTO repeat_check VALUES(?,?,'reproduced',?)",(batch,'2025-01-01',ledger.now()))
        self.assertEqual(self.run_report()['totals']['KRW']['realized'],'3')
        self.add(buy,self.item('2025-01-01','SECURITIES_TRANSFER_IN',0,'1'),sell)
        self.assertFalse(self.run_report()['sales'])

    def snap(self,day,cash,usd,units,value):
        positions=[] if not units else [dict(currency='KRW',symbol='X',quantity=str(units),market_value=str(value))]
        a=dict(profile_id='a',positions=positions,status='complete',
               cash={c:dict(status='reported',amount=str(v)) for c,v in [('KRW',cash),('USD',usd)]})
        daily.record(app.HOME,dict(as_of=day+'T18:00:00+09:00',accounts=[a],errors=[],
                     totals=dict(status='calculated',equity_krw=str(cash+usd*1000+value),
                                 observed_securities_krw=str(value),fx_rate='1000')))

    def test_dietz_flow_exchange_trade_and_chain(self):
        self.snap('2025-01-01',5000,0,0,0)
        self.snap('2025-01-02',4000,1,2,1110)
        self.snap('2025-01-03',5070,1,0,0)
        query=dict(start='2025-01-02',end='2025-01-03')
        self.assertEqual(tp.report(app,query)['period']['reason'],'coverage')
        rows=[self.item('2025-01-02','DEPOSIT',1000,hour=6),
              self.item('2025-01-02','BUY',1000,'2'),
              self.item('2025-01-02','EXCHANGE_OUT',1000),
              self.item('2025-01-02','EXCHANGE_IN',1,c='USD'),
              self.item('2025-01-03','SELL',1170,'2'),
              self.item('2025-01-03','WITHDRAWAL',100,hour=6)]
        self.add(*rows)
        period=tp.report(app,query)['period']
        self.assertEqual(D(period['profit']),170)
        self.assertEqual(D(period['flow']),900)
        self.assertAlmostEqual(float(period['rate']),1.02*(1+60/6060)-1)
        self.add(*rows[:-1])
        self.assertEqual(tp.report(app,query)['period']['reason'],'mismatch')
        self.add(*rows[:3],*rows[4:])
        self.assertEqual(tp.report(app,query)['period']['reason'],'exchange')
        self.assertEqual(tp.report(app,dict(start='2024-12-31',end='2025-01-03'))['period']['reason'],'history')

    def test_kis_never_counts_order_gross_as_settled_cash(self):
        self.p['broker']='kis'
        def order(day,kind,qty,v):
            return dict(ord_dt=day,ord_gno_brno='B',odno='01',sll_buy_dvsn_cd=kind,pdno='X',
                        tot_ccld_qty=str(qty),tot_ccld_amt=str(v),cncl_yn='N')
        for qty in [1,2]:
            ledger.record(self.db,'a','kis','2025-01-01','2025-01-03',
                          [[order('20250101','02',qty,qty*10),order('20250102','01',2,28)]],'complete')
        self.snap('2025-01-01',0,0,2,20)
        self.snap('2025-01-02',28,0,0,0)
        result=tp.report(app,dict(start='2025-01-02',end='2025-01-02'))
        self.assertEqual(result['period']['reason'],'coverage')
        self.assertEqual(result['accounts'][0]['totals']['KRW']['realized'],'8')
        self.assertIn('gross',result['accounts'][0]['issues'])

    def test_approved_statement_matches_replay(self):
        self.p.update(mode='manual',broker='samsung')
        for day,qty,cost,cash in [('01',2,20,100),('03',3,45,90)]:
            ledger_web.save(self.db,'a',dict(at='2025-01-'+day+'T00:00:00+09:00',complete=True,
                KRW=str(cash),USD='0',positions=[dict(symbol='X',currency='KRW',quantity=str(qty),cost=str(cost))]))
        ledger.import_data(self.db,'a',b'day,kind,currency,symbol,quantity,amount\n2025-01-01,BUY,KRW,X,2,-40\n2025-01-02,SELL,KRW,X,1,30')
        args=self.db,self.p,date(2025,1,1),date(2025,1,3)
        self.assertFalse(self.run_report()['verified'])
        statement_close.verify(*args,statement_close.verify(*args)['proof'])
        result=self.run_report()
        self.assertTrue(result['verified'])
        self.assertEqual(result['totals']['KRW']['realized'],'15')

    def test_manual_trades_fee_and_shared_symbol_isolation(self):
        self.p.update(mode='manual',broker='samsung')
        def trade(i,pid,side,price):
            return dict(sequence=i,profile_id=pid,side=side,price=price,quantity='2',fee='1',
                        currency='USD',trade_date='2025-01-03',symbol='X')
        with patch.object(app,'all_trades',return_value=[trade(1,'a','BUY','10'),trade(2,'b','BUY','17'),
                                                        trade(3,'a','SELL','15')]):
            r=self.run_report()
            self.assertEqual(r['totals']['USD']['realized'],'8')
            self.assertFalse(r['verified'])

    def test_approved_flow_and_gap(self):
        self.snap('2025-01-01',100,0,0,0)
        self.snap('2025-01-02',135,0,0,0)
        with daily.storage(app.HOME) as db:
            db.execute("INSERT INTO flows VALUES ('2025-01-02','2025-01-01','25')")
        result=tp.report(app,dict(start='2025-01-02',end='2025-01-02'))['period']
        self.assertEqual(result['method'],'attested')
        self.assertEqual(result['profit'],'10')
        self.assertAlmostEqual(result['rate'],.1)

    def test_foreign_deposit_requires_actual_rate_and_balanced_fx(self):
        self.snap('2025-01-01',1000,0,0,0)
        self.snap('2025-01-02',1000,1,0,0)
        query=dict(start='2025-01-02',end='2025-01-02')
        usd=self.item('2025-01-02','DEPOSIT',1,c='USD')
        self.add(usd)
        self.assertEqual(tp.report(app,query)['period']['reason'],'fx')
        self.add(dict(usd,exchangeRate='1000'))
        self.assertEqual(D(tp.report(app,query)['period']['rate']),0)
        self.add(self.item('2025-01-02','EXCHANGE_IN',1,c='USD'))
        self.assertEqual(tp.report(app,query)['period']['reason'],'exchange')

    def test_cancellation_and_missing_basis_are_not_zero_profit(self):
        self.add(dict(self.item('2025-01-01','BUY',10,'1'),isCancellation=True),
                 self.item('2025-01-02','SELL',11,'1'))
        account=self.run_report()
        self.assertEqual(account['issues']['basis'],1)
        self.assertNotIn('realized',account['totals']['KRW'])
