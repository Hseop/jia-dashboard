from datetime import date,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import app
import daily
import ledger
import ledger_web
import maintenance
import monitor
import performance
import statement_close


class DashboardTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        override = patch.object(app,"HOME",self.home)
        override.start()
        self.addCleanup(override.stop)

    def record(self, day, nav="100", stale=False, pid="test"):
        return daily.record(self.home, dict(as_of=day,errors=[],accounts=[dict(profile_id=pid,stale=stale)],
            totals=dict(status="calculated" if nav else "partial",equity_krw=nav,fx_rate="1",observed_securities_krw="90")))

    def test_day_rollover_preservation_and_purge(self):
        self.record("2020-01-01T15:00:00Z")
        self.assertFalse(self.record("2020-01-01T15:01:00Z",None))
        self.assertFalse(self.record("2020-01-01T15:02:00Z",stale=True))
        self.assertEqual(daily.history(self.home)[0]["day"],"2020-01-02")
        with self.assertRaises(app.LabError):
            ledger_web.guard_identity("test")
        daily.purge(self.home,"test")
        self.assertFalse(daily.history(self.home))

    def test_attestation_and_invalidation(self):
        a,b="2020-01-01T15:00:00Z","2020-01-02T15:00:00Z"
        self.record(a)
        self.record(b,"150")
        self.assertIsNone(performance.returns(daily.history(self.home)))
        data=dict(day="2020-01-03",prior=a,at=b,flow="50",checked=True)
        daily.attest(self.home,data)
        self.assertEqual(performance.returns(daily.history(self.home))["twr"],0)
        self.record("2020-01-02T15:01:00Z","155",pid="other")
        self.assertIsNone(daily.history(self.home)[1]["flow"])
        with self.assertRaises(ValueError):
            daily.attest(self.home,data)

    def test_linking_drawdown_and_annualization(self):
        start=date(2021,1,1)
        rows=[dict(day=str(start+timedelta(days=i)),nav=str(v),flow=str(f))
              for i,(v,f) in enumerate([(100,0),(210,100),(105,0)])]
        result=performance.returns(rows)
        self.assertAlmostEqual(result["twr"],-.45)
        self.assertAlmostEqual(result["mdd"],-.5)
        self.assertEqual(result["profit"],"-95")
        self.assertIsNone(performance.returns(rows[::2]))
        self.assertAlmostEqual(performance.xirr([(start,-100),(start+timedelta(days=365),110)]),.1)
        self.assertIsNone(performance.xirr([(start,-100),(start,50),(start,-10),(start,90)]))

    def test_statement_approval_and_revocation(self):
        db=ledger.connect()
        self.addCleanup(db.close)
        profile={"id":"p","mode":"manual"}
        for day,cash,quantity,cost in [("01","100","2","20"),("03","90","3","45")]:
            ledger_web.save(db,"p",dict(at="2021-01-"+day+"T00:00:00+09:00",complete=True,KRW=cash,USD="0",
                positions=[dict(symbol="A",currency="KRW",quantity=quantity,cost=cost)]))
        header=b"day,kind,currency,symbol,quantity,amount\n"
        ledger.import_data(db,"p",header+b"2021-01-01,BUY,KRW,A,2,-40\n2021-01-02,SELL,KRW,A,1,30")
        args=db,profile,date(2021,1,1),date(2021,1,3)
        result=statement_close.verify(*args)
        self.assertEqual(result["totals"]["KRW"]["realized"],"15")
        self.assertFalse(result["confirmed"])
        with self.assertRaises(app.LabError):
            statement_close.verify(*args,"wrong")
        self.assertTrue(statement_close.verify(*args,result["proof"])["confirmed"])
        self.assertEqual(db.execute("SELECT count(*) FROM confirmed").fetchone()[0],2)
        ledger.import_data(db,"p",header+b"2021-01-02,FEE,KRW,,,-1")
        self.assertEqual(db.execute("SELECT count(*) FROM confirmed").fetchone()[0],0)
        with self.assertRaises(app.LabError):
            statement_close.verify(*args)

    def test_scope_and_input(self):
        row=dict(symbol="A",currency="USD",market_value="2")
        result=monitor.exposure(dict(positions=[row,row,dict(row,stale=True)],totals=dict(fx_rate="1000",equity_krw=None)))
        self.assertEqual(result["stock"],"4000")
        self.assertEqual(result["excluded"],1)
        self.assertIsNone(result["cash"])
        for value in [dict(watch=["A&key=x"],notes={}),dict(watch=[],notes={"A":{"url":"x"}})]:
            with self.assertRaises(ValueError):
                monitor.preferences(self.home,value)
        self.assertFalse(app.trusted_host("untrusted.ts.net"))

    def test_restore(self):
        self.record("2020-01-01T15:00:00Z")
        folder=maintenance.backup()
        self.assertEqual((folder/"history.sqlite3").stat().st_mode & 0o777,0o600)
        daily.purge(self.home,"test")
        maintenance.restore(folder)
        self.assertEqual(len(daily.history(self.home)),1)

    def test_workspace_membership_and_ledger_filter(self):
        profiles = [
            dict(id="a", owner_label="sample", authorized=True, broker="kis"),
            dict(id="b", owner_label="sample", authorized=False, broker="toss"),
            dict(id="c", owner_label="other", authorized=True, broker="kis"),
        ]
        with ledger.connect() as db:
            for p in profiles:
                ledger.import_data(db, p["id"], b"day,kind,currency,symbol,quantity,amount\n2026-01-01,FEE,KRW,,,-10\n")
        with patch.object(app, "all_profiles", return_value=profiles):
            def rows(scope, **filters):
                return ledger_web.handle(dict(action="list_scope", profile=scope, **filters))
            self.assertEqual(rows("owner:sample")["skipped"], 1)
            self.assertEqual([r["profile"] for r in rows("owner:sample")["rows"]], ["a"])
            self.assertEqual(len(rows("broker:kis")["rows"]), 2)
            self.assertEqual(rows("broker:unknown")["rows"], [])
            self.assertEqual(rows("", start="2026-01-02")["rows"], [])
            self.assertEqual(rows("")["skipped"], 1)
            import trade_performance
            self.assertIn("reason",trade_performance.report(app,dict(profile="owner:sample"))["period"])

    def test_empty_workspace_with_isolated_registry(self):
        import collector
        with patch.object(app, "DB", self.home / "profiles.sqlite3"), patch.object(app,"keychain",return_value=""):
            book = collector.dashboard(app, "/api/history", {})
            self.assertEqual(book["charts"]["quarter"], [])
            self.assertIsNone(app.portfolio_data()["totals"]["equity_krw"])

    def test_quarter_requires_contiguous_observations(self):
        import reconstruction
        from decimal import Decimal as D
        pair = (D("10"), D(".05"))
        series = reconstruction.linked({"2026-01-01": pair, "2026-01-03": pair, "2026-04-01": pair})
        self.assertEqual(series["quarter"], [dict(end="2026-04-01", rate="0.05", change="10")])

    def test_analysis_calendar_boundary_and_account_selection(self):
        def record(day, price, quantity="3"):
            a = dict(currency="KRW", symbol="A", quantity="2", profile_id="a",
                     last_price=str(price), market_value=str(price*2), average_price="80")
            b = dict(currency="USD", symbol="B", quantity=quantity, profile_id="b",
                     last_price="10", market_value=str(int(quantity)*10), cost="20")
            data = dict(as_of=day+"T01:00:00Z", positions=[a,b], accounts=[
                dict(profile_id="a",positions=[a]),dict(profile_id="b",positions=[b])],
                errors=[],totals=dict(status="partial",observed_securities_krw="1",fx_rate="1000"))
            daily.record(self.home, data)
            return data
        record("2024-12-31",100)
        record("2025-01-01",105)
        record("2025-01-31",120)
        record("2025-02-01",130)
        end=record("2025-02-02",125,"4")
        periods=performance.period_marks(self.home,end)
        self.assertIsNone(periods["week"])
        for key, expected in [("year","50"),("quarter","50"),("month","10"),("day","-10")]:
            row,=periods[key]["rows"]
            self.assertEqual((row["profile"],row["change"]),("a",expected))
        charts=performance.chart_series(self.home, {"owner:sample": ["a","b"], "broker:test": ["a","missing"]})
        quarter = charts["quarter"][-1]
        self.assertEqual(quarter["assets"]["owner:sample"], "40250")
        self.assertNotIn("broker:test", quarter["assets"])
        self.assertNotIn("owner:sample", quarter["comparison"])
        jan,feb=charts["month"][-2:]
        self.assertEqual(jan["comparison"]["all"]["change"],"40")
        self.assertEqual(jan["comparison"]["all"]["basis"],"30200")
        self.assertFalse(jan["comparison"]["all"]["partial"])
        self.assertTrue(feb["comparison"]["all"]["partial"])
        self.assertNotIn("b",feb["comparison"])
        self.assertEqual(feb["comparison"]["a"]["change"],"10")
        self.assertEqual(charts["year"][-1]["comparison"]["all"]["change"],"50")
        self.assertEqual(charts["day"][2]["comparison"],{})

    def test_analysis_cost_and_cash_only_count_eligible_amounts(self):
        accounts={"one":dict(cash={"KRW":dict(status="entered",amount="12"),
                                  "USD":dict(status="reported",amount="5")},
                             buying_power={"KRW":dict(amount="999")},
                             positions=[dict(currency="KRW",market_value="70",average_price="30",quantity="2"),
                                        dict(currency="USD",market_value="10",cost="8"),
                                        dict(currency="KRW",market_value="90",balance_status="needs_confirmation")]),
                  "two":dict(cash={"KRW":dict(status="needs_confirmation",amount="55")},
                             positions=[dict(currency="KRW",market_value="20")])}
        assets,costs=performance._asset_totals(accounts,"1000")
        self.assertEqual(assets,{"one":"15082","two":"20","all":"15102"})
        self.assertEqual(costs,{"one":"13072"})
        accounts["two"]["stale"]=True
        assets,costs=performance._asset_totals(accounts,None)
        self.assertEqual(assets,{"one":"82","all":"82"})
        self.assertEqual(costs,{"one":"72","all":"72"})

    def test_daily_marks_kst_fx_and_missing_positions(self):
        p = dict(profile_id="a", currency="USD", symbol="XYZ", quantity="2",
                 last_price="10", market_value="20")
        a = dict(profile_id="a", positions=[p])
        data = dict(as_of="2025-02-01T14:50:00Z", accounts=[a], positions=[p],
                    errors=[], totals=dict(status="partial", observed_securities_krw="20000", fx_rate="1000"))
        daily.record(self.home, data)
        self.assertIsNone(performance.daily_marks(self.home, data))
        data["as_of"] = "2025-02-01T15:02:00Z"
        p.update(last_price="11", market_value="22")
        data["totals"]["fx_rate"] = "1100"
        row, = performance.daily_marks(self.home, data)["rows"]
        self.assertEqual((row["change"], row["basis"]), ("4200", "20000"))
        self.assertAlmostEqual(row["local"], .1)
        for change in [dict(quantity="1"), dict(profile_id="b"), dict(stale=True),
                       dict(market_value=None), dict(balance_status="needs_confirmation")]:
            self.assertFalse(performance.daily_marks(self.home, dict(data, positions=[dict(p, **change)]))["rows"])
        self.assertFalse(performance.daily_marks(self.home, dict(data, positions=[p,p]))["rows"])
        data["totals"]["fx_rate"] = None
        self.assertFalse(performance.daily_marks(self.home, data)["rows"])
        data["as_of"] = "2025-02-03T00:02:00Z"
        self.assertIsNone(performance.daily_marks(self.home, data))

    def test_currency_attribution(self):
        for day,price,rate in [("01","10","1000"),("02","11","1100")]:
            row=dict(symbol="A",currency="USD",quantity="2",last_price=price,market_value="20")
            daily.record(self.home,dict(as_of="2020-01-"+day+"T00:00:00Z",errors=[],
                accounts=[dict(profile_id="test",positions=[row])],
                totals=dict(status="partial",equity_krw=None,observed_securities_krw=None,fx_rate=rate)))
        result=performance.attribution(self.home)["rows"][0]
        self.assertEqual(result["price"],"2000")
        self.assertEqual(result["fx"],"2200")
        self.assertAlmostEqual(result["krw"],.21)

    def test_mixed_frequency_observations(self):
        import macro, zipfile, io
        stream=io.BytesIO()
        with zipfile.ZipFile(stream,"w") as z:
            z.writestr("daily.csv","observation_date,DGS2\n2020-01-02,2\n2020-01-03,.\n")
            z.writestr("weekly.csv","observation_date,WALCL\n2020-01-01,9\n")
        result=macro.parse(stream.getvalue())
        self.assertEqual(result["DGS2"]["day"],"2020-01-02")
        self.assertEqual(result["WALCL"]["value"],"9")

    def test_scheduler_isolation(self):
        import collector
        with patch.object(app,"portfolio_data",return_value={"accounts":[],"as_of":"2021-01-01T00:00:00Z","totals":{}}), patch.object(daily,"record",side_effect=OSError):
            self.assertEqual(collector.collect(app)["accounts"],[])
            self.assertEqual(collector.state["history"],"저장 실패")

    def test_look_through(self):
        item=dict(basket={"A":"1"},multiple="1",source="fixture",as_of="2020-01-01")
        notes={"A":item,"ETF":dict(item,multiple="-2",basket={"A":"0.5","B":"0.5"})}
        monitor.preferences(self.home,dict(watch=[],notes=notes))
        result=monitor.look_through(dict(ranked=[dict(symbol=s,currency="USD",value="10") for s in ("A","ETF","X")]),notes)
        self.assertEqual(result["gross"],"30")
        self.assertEqual(result["unclassified"],"10")
        self.assertEqual(result["overlap"]["A"]["USD ETF"],"-10.0")
        with self.assertRaises(ValueError):
            monitor.validate_basket(dict(item,basket={"A":"0.9"}))

    def test_partial_snapshot_marked_and_not_counted_as_nav(self):
        cash = dict(USD=dict(amount="5",status="entered"),KRW=dict(amount=None,status="unavailable"))
        data=dict(as_of="2021-02-03T01:00:00Z",errors=[],accounts=[dict(profile_id="demo",cash=cash)],
                  positions=[dict(symbol="US",currency="USD",market_value="10",unrealized_pl="-2"),
                             dict(symbol="KR",currency="KRW",market_value="200",unrealized_pl="100")],
                  totals=dict(status="partial",equity_krw=None,observed_securities_krw=None,fx_rate="1000"))
        risk=monitor.exposure(data)
        self.assertEqual((risk["stock"],risk["known_cash"],risk["subtotal"],risk["profit"]),
                         ("10200","5000","15200","-1900"))
        self.assertIsNone(risk["cash"])
        self.assertTrue(daily.record(self.home,data))
        row=daily.history(self.home)[0]
        self.assertEqual((row["nav"],row["stocks"],row["partial_stock"]),(None,None,"10200"))
        data["positions"][1]["market_value"]=None
        data["as_of"]="2021-02-03T02:00:00Z"
        self.assertFalse(daily.record(self.home,data))
        daily.purge(self.home,"demo")
        with daily.storage(self.home) as db:
            self.assertFalse(db.execute("SELECT 1 FROM observed_stock").fetchone())

    def test_stale_cash_and_buying_power_excluded(self):
        data=dict(positions=[],totals=dict(fx_rate=None,equity_krw=None),accounts=[
            dict(stale=True,cash=dict(KRW=dict(status="reported",amount="200"))),
            dict(cash=dict(KRW=dict(status="needs_confirmation",amount="100"),
                           USD=dict(status="entered",amount="20")),buying_power=dict(KRW=dict(amount="500")))])
        self.assertIsNone(monitor.exposure(data)["known_cash"])
        data["accounts"][1]["cash"]["KRW"]=dict(status="reported",amount="0")
        self.assertEqual(monitor.exposure(data)["known_cash"],"0")

    def test_domestic_name_bytes_and_leading_zero(self):
        import domestic, io, zipfile
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,"w") as z:
            z.writestr("kospi_code.mst",b"000001   KR0000000000"+"테스트".encode("cp949").ljust(40)+b"other fields")
        self.assertEqual(domestic.parse_master(buf.getvalue(),"kospi"),{"000001":"테스트"})

    def test_calendar_chart_separates_flows_and_partial_periods(self):
        for day,nav in [("2024-12-29","100"),("2024-12-30","160"),("2024-12-31","176"),("2025-01-01","200")]:
            self.record(day+"T01:00:00Z",nav)
        with daily.storage(self.home) as db:
            db.executemany("INSERT INTO flows VALUES(?,?,?)",[
                ("2024-12-30","2024-12-29","50"),("2024-12-31","2024-12-30","0")])
        charts=performance.chart_series(self.home)
        self.assertIsNone(charts["day"][0]["profit"])
        self.assertEqual(charts["day"][1]["profit"],"10")
        self.assertEqual(charts["year"][0]["profit"],"26")
        self.assertAlmostEqual(charts["month"][0]["twr"],.21)
        self.assertIsNone(charts["week"][-1]["profit"])
        self.assertIsNone(charts["year"][-1]["twr"])

    def test_calendar_account_marks_exclude_unpriced_and_keep_zero(self):
        accounts=[dict(profile_id=pid,positions=[dict(currency="USD",market_value=value,unrealized_pl=pl)])
                  for pid,value,pl in [("a","3","0"),("b","5","-2"),("c",None,"99")]]
        daily.record(self.home,dict(as_of="2025-01-01T01:00:00Z",accounts=accounts,errors=[],
                     totals=dict(status="partial",observed_securities_krw=None,fx_rate="1250")))
        for bars in performance.chart_series(self.home).values():
            self.assertEqual(bars[0]["marks"],dict(a="0",b="-2500",all="-2500"))
            self.assertIsNone(bars[0]["profit"])

    def test_price_slots_and_profile_purge(self):
        from datetime import datetime,timezone
        now=datetime.now(timezone.utc).replace(second=0,microsecond=0)
        def save(minutes,price):
            rows=[dict(profile_id=pid,currency="USD",symbol="EX",market_value="50",
                       last_price=price,stale=pid=="old") for pid in ("a","b","old")]
            daily.save_prices(self.home,dict(as_of=(now-timedelta(minutes=minutes)).isoformat(),positions=rows))
        save(1450,"10")
        save(10,"11")
        save(0,"12")
        save(0,"13")
        daily.purge(self.home,"b")
        self.assertEqual([(r[0],r[-1]) for r in daily.prices(self.home)],[("a","11"),("a","13")])

    def test_dividend_scope_and_evidence(self):
        db=ledger.connect()
        self.addCleanup(db.close)
        header=b"day,kind,currency,symbol,quantity,amount\n"
        ledger.import_data(db,"p",header+b"2021-01-01,DIVIDEND,USD,TEST,,3.50\n2021-01-02,DIVIDEND,KRW,EX,,40")
        self.assertEqual(performance.dividends(db,{"p"},"2021-01-03"),dict(months=[],pending={"p":2}))
        db.execute("INSERT INTO confirmed SELECT id,'2021-01-03','synthetic' FROM normalized")
        self.assertEqual(performance.dividends(db,set(),"2021-01-03")["months"],[])
        self.assertEqual(performance.dividends(db,{"p"},"2021-01-01")["months"],[["p","2021-01","USD","3.50"]])
        self.assertEqual(len(performance.dividends(db,{"p"},"2021-01-03")["months"]),2)

    def test_stock_history_does_not_substitute_net_assets(self):
        accounts=[dict(profile_id="p",positions=[dict(currency="USD",market_value="15",unrealized_pl="3")])]
        daily.record(self.home,dict(as_of="2025-01-01T01:00:00Z",accounts=accounts,errors=[],
                     totals=dict(status="partial",observed_securities_krw=None,fx_rate="1200")))
        for bars in performance.chart_series(self.home).values():
            self.assertEqual(bars[0]["stocks"],{"p":"18000","all":"18000"})
            self.assertIsNone(bars[0]["nav"])
