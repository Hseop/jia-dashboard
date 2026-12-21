import importlib
import os
import tempfile
import unittest
from unittest.mock import patch

import app
import portfolio
from lab import LabError


class PortfolioIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_home = os.environ.get("JIA_LAB_HOME")
        os.environ["JIA_LAB_HOME"] = self.temp.name
        importlib.reload(app)
        self.secrets = {}

        def fake_keychain(action, profile, field, value=None):
            key = (profile, field)
            if action == "set": self.secrets[key] = value
            if action == "delete": self.secrets.pop(key, None)
            return self.secrets.get(key, "")

        self.patcher = patch.object(app, "keychain", fake_keychain)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        if self.old_home is None: os.environ.pop("JIA_LAB_HOME", None)
        else: os.environ["JIA_LAB_HOME"] = self.old_home
        importlib.reload(app)
        self.temp.cleanup()

    def manual(self, label, account):
        return app.add_profile({"label": label, "owner_label": label, "relation": "family", "broker": "samsung", "environment": "real", "account": account})["id"]

    def test_esop_lots(self):
        profile = dict(label="demo",broker="esop",relation="self")
        pid = app.add_profile(profile)["id"]
        with self.assertRaises(LabError):
            app.add_profile(profile)
        row = dict(profile_id=pid,symbol="DEMO",currency="KRW",as_of=app.received_at(),
                   lots="2020-01-01,2021-01-01,2,2,100,1\n2022-01-01,2023-01-01,1,1,200,0")
        app.save_manual_holding(row)
        saved = app.all_manual_holdings()["holdings"][0]
        self.assertEqual((saved["quantity"],saved["average_price"]),("3","133.33333333"))
        self.assertEqual(len(saved["lots"]),2)
        self.assertEqual(app.portfolio_data()["positions"][0]["cost"],"400")
        with self.assertRaises(LabError):
            app.save_manual_holding(dict(row,lots=row["lots"]+"\n"+row["lots"]))
        app.delete_manual_holding(row)
        with app.connect() as db:
            self.assertFalse(db.execute("SELECT 1 FROM esop_lots").fetchone())

    def test_manual_holdings_are_account_scoped_and_survive_restart(self):
        first, second = self.manual("one", "1111"), self.manual("two", "2222")
        at = "2026-01-01T12:00:00+09:00"
        for profile, quantity in ((first, "2"), (second, "3")):
            app.save_manual_holding({"profile_id": profile, "symbol": "AAPL", "currency": "USD", "quantity": quantity, "average_price": "100", "as_of": at})
            for currency in ("KRW", "USD"):
                app.save_manual_cash({"profile_id": profile, "currency": currency, "amount": "0", "as_of": at})
            app.confirm_manual_account({"profile_id": profile})
        app.save_manual_holding({"profile_id": first, "symbol": "AAPL", "currency": "USD", "quantity": "4", "average_price": "110", "as_of": at})
        self.assertEqual(len(app.all_manual_holdings()["holdings"]), 2)
        self.assertNotIn(first, app.all_manual_holdings()["confirmed"])
        with self.assertRaisesRegex(LabError, "혼합"):
            app.add_trade({"profile_id": first, "trade_date": "2026-01-01", "symbol": "AAPL", "side": "BUY", "currency": "USD", "quantity": "1", "price": "100", "fee": "0"})
        importlib.reload(app)
        self.assertEqual(len(app.all_manual_holdings()["holdings"]), 2)
        self.assertIn(second, app.all_manual_holdings()["confirmed"])

    def test_toss_cash_is_separate_from_buying_power_and_failure_excludes_stale(self):
        profile = app.add_profile({"label": "test toss", "broker": "toss", "relation": "self", "environment": "real", "account": "1", "key": "fake-key", "secret": "fake-secret"})["id"]
        at = "2026-01-01T12:00:00+09:00"
        for currency, value in (("KRW", "50"), ("USD", "5")):
            app.save_manual_cash({"profile_id": profile, "currency": currency, "amount": value, "as_of": at})

        def fake_toss(_, __, check, ___, ____):
            if check == "holdings":
                data = {"result": {"items": [{"currency": "KRW", "symbol": "005930", "quantity": "2", "marketValue": {"amount": "200"}, "profitLoss": {"amount": "20"}}], "marketValue": {"amount": {"krw": "200", "usd": "0"}}}}
            elif check == "cash": data = {"KRW": {"result": {"currency": "KRW", "cashBuyingPower": "999"}}, "USD": {"result": {"currency": "USD", "cashBuyingPower": "888"}}}
            else: raise LabError("reference FX unavailable")
            return [data], None, None

        with patch.object(app, "_toss", fake_toss), patch.object(app, "toss_transactions_for_cash", return_value=[{"result": {"transactions": [], "hasNext": False}}]):
            result = app.portfolio_data()
        snap = result["accounts"][0]
        self.assertEqual(snap["cash"]["KRW"]["amount"], "50")
        self.assertEqual(snap["buying_power"]["KRW"]["amount"], "999")
        self.assertEqual(snap["securities"]["KRW"]["observed"], "200")
        self.assertEqual(result["totals"]["unrealized_pl"]["KRW"], "20")
        changed_page = {"result": {"transactions": [{"transactionType": "EXCHANGE_OUT", "currency": "KRW", "settled": True, "settlementDate": "2026-01-01", "transactionTime": "2026-01-01T12:01:00+09:00"}], "hasNext": False}}
        with patch.object(app, "_toss", fake_toss), patch.object(app, "toss_transactions_for_cash", return_value=[changed_page]):
            changed = app.portfolio_data()
        self.assertIsNone(changed["accounts"][0]["cash"]["KRW"]["amount"])
        self.assertEqual(changed["accounts"][0]["cash"]["KRW"]["status"], "needs_confirmation")
        self.assertEqual(changed["accounts"][0]["cash"]["USD"]["amount"], "5")
        with app.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM account_snapshots").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM manual_cash").fetchone()[0], 2)
        with patch.object(app, "_toss", fake_toss), patch.object(app, "toss_transactions_for_cash", side_effect=LabError("incomplete cursor")):
            incomplete = app.portfolio_data()
        self.assertIsNone(incomplete["accounts"][0]["cash"]["KRW"]["amount"])
        self.assertEqual(incomplete["accounts"][0]["cash"]["KRW"]["reference_amount"], "50")
        self.assertIsNone(incomplete["totals"]["equity_krw"])
        self.assertNotIn("incomplete cursor", str(incomplete))
        with patch.object(app, "_toss", side_effect=LabError("private broker error")):
            failed = app.portfolio_data()
        self.assertTrue(failed["accounts"][0]["stale"])
        self.assertIsNone(failed["totals"]["equity_krw"])
        self.assertNotIn("private broker error", str(failed))

    def test_toss_manual_cash_is_excluded_after_new_activity_or_unknown_activity(self):
        at = "2026-01-01T03:00:00+00:00"
        later = {"result": {"transactions": [{"transactionType": "EXCHANGE_OUT", "currency": "KRW", "settled": True, "settlementDate": "2026-01-01", "transactionTime": "2026-01-01T03:01:00Z"}], "hasNext": False}}
        self.assertEqual(app.toss_cash_activity([later], "KRW", at), "newer_activity")
        self.assertEqual(app.toss_cash_activity([later], "USD", at), "current")
        pending = {"result": {"transactions": [{"transactionType": "BUY", "currency": "USD", "settled": False, "settlementDate": "2026-01-03", "transactionTime": "2026-01-01T02:00:00Z"}], "hasNext": False}}
        self.assertEqual(app.toss_cash_activity([pending], "USD", at), "unsettled")
        unknown = {"result": {"transactions": [{"transactionType": "BUY", "currency": "USD", "settlementDate": "2026-01-03", "transactionTime": None}], "hasNext": False}}
        self.assertEqual(app.toss_cash_activity([unknown], "USD", at), "unverified")
        with self.assertRaises(ValueError): app.toss_cash_activity([{}], "KRW", at)

    def test_manual_input_expires_after_24_hours(self):
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        self.assertTrue(app.recent_manual_input((now - timedelta(hours=1)).isoformat()))
        self.assertFalse(app.recent_manual_input((now - timedelta(hours=25)).isoformat()))

    def test_expired_ria_cash_is_reference_only(self):
        profile = app.add_profile(dict(label="one", broker="toss_ria", relation="self", account="1111"))["id"]
        old = "2026-01-01T12:00:00+09:00"
        for currency, value in (("KRW", "100"), ("USD", "5")):
            app.save_manual_cash({"profile_id": profile, "currency": currency, "amount": value, "as_of": old})
        app.confirm_manual_account({"profile_id": profile})
        result = app.portfolio_data()
        self.assertIsNone(result["totals"]["equity_krw"])
        self.assertEqual(result["accounts"][0]["cash"]["KRW"]["reference_amount"], "100")
        self.assertIsNone(result["accounts"][0]["cash"]["KRW"]["amount"])

    def test_samsung_holding_persists_independently_of_cash_and_confirmation(self):
        profile = self.manual("one", "1111")
        old = "2026-01-01T12:00:00+09:00"
        app.save_manual_holding({"profile_id": profile, "symbol": "AAPL", "currency": "USD", "quantity": "2", "average_price": "100", "as_of": old})
        for currency in ("KRW", "USD"):
            app.save_manual_cash({"profile_id": profile, "currency": currency, "amount": "0", "as_of": old})
        app.confirm_manual_account({"profile_id": profile})
        def quote(rows, *_):
            rows[0]["market_value"] = "240"
            return None
        with patch.object(app, "add_manual_quotes", side_effect=quote):
            result = app.portfolio_data()
        position = result["positions"][0]
        self.assertEqual(position["market_value"], "240")
        self.assertEqual(position["unrealized_pl"], "40")
        self.assertEqual(result["accounts"][0]["securities"]["USD"]["observed"], "240")
        self.assertEqual(result["accounts"][0]["cash"]["USD"]["amount"], "0")
        self.assertIsNone(result["totals"]["equity_krw"])

    def test_standing_holdings_reprice_without_rewriting_inputs(self):
        import monitor
        for broker in ("samsung", "esop"):
            pid=app.add_profile(dict(label=broker,broker=broker,relation="self",account="1234" if broker=="samsung" else ""))["id"]
            app.save_manual_holding(dict(profile_id=pid,symbol="ABC",currency="USD" if broker=="samsung" else "KRW",
                quantity="2",average_price="100",as_of="2020-01-01T12:00:00+09:00"))
        original=app.all_manual_holdings()
        for price,fx in [(120,1300),(135,1400)]:
            def quote(rows,*args):
                for row in rows:
                    row.update(last_price=str(price),market_value=str(2*price))
            with patch.object(app,"add_manual_quotes",side_effect=quote):
                result=app.portfolio_data()
            result["totals"]["fx_rate"]=str(fx)
            self.assertEqual(int(monitor.exposure(result)["stock"]),2*price*(1+fx))
            self.assertEqual(app.all_manual_holdings(),original)
            self.assertTrue(all("manual holdings refresh" not in a["missing"] for a in result["accounts"]))

    def test_replay_edit_delete_and_rollback(self):
        from decimal import Decimal as D
        for broker in ("samsung", "esop"):
            pid = app.add_profile(dict(label=broker, broker=broker, relation="self",
                                       account="1234" if broker=="samsung" else ""))["id"]
            base = dict(profile_id=pid, currency="KRW", as_of="2020-01-01T01:00:00+09:00")
            lots = "2019-01-01,2020-01-01,5,0,100,0" if broker=="esop" else ""
            app.save_manual_holding(dict(base, symbol="ABC", quantity="5", average_price="100", lots=lots))
            app.save_manual_cash(dict(base, amount="1000"))
            def save(kind, day=3, **extra):
                return app.journal(dict(action="save", profile=pid, currency="KRW", kind=kind,
                                        trade=f"2025-01-{day:02}", **extra))["journal_id"]
            def check(qty, avg, cash):
                snapshot = next(a for a in app.portfolio_data()["accounts"] if a["profile_id"]==pid)
                self.assertEqual(D(snapshot["cash"]["KRW"]["amount"]), D(cash))
                if qty:
                    row, = snapshot["positions"]
                    self.assertEqual((D(row["quantity"]), D(row["average_price"])), (D(qty),D(avg)))
                else:
                    self.assertEqual(snapshot["positions"], [])
                    self.assertEqual(snapshot["securities"]["KRW"]["observed"], "0")
            buy = save("BUY", symbol="ABC", quantity="5", price="119", fee="5")
            sale = save("SELL", symbol="ABC", quantity="7", price="130", fee="2")
            check(3,110,1308)
            for op in (lambda: app.journal(dict(action="delete",profile=pid,journal_id=buy)),
                       lambda: save("SELL",2,symbol="ABC",quantity="7",price="130",fee="2",journal_id=sale),
                       lambda: save("WITHDRAWAL",amount="9999")):
                with self.assertRaises(LabError):
                    op()
                check(3,110,1308)
            save("BUY",2,symbol="ABC",quantity="5",price="139",fee="5",journal_id=buy)
            check(3,120,1208)
            save("DEPOSIT",1,amount="10.10")
            withdrawal = save("WITHDRAWAL",amount="0.10")
            check(3,120,1218)
            save("WITHDRAWAL",amount="1.10",journal_id=withdrawal)
            check(3,120,1217)
            app.journal(dict(action="delete",profile=pid,journal_id=withdrawal))
            save("SELL",symbol="ABC",quantity="3",price="10",fee="1")
            check(0,0,"1247.10")
            self.assertEqual(next(r for r in app.all_manual_holdings()["holdings"] if r["profile_id"]==pid)["quantity"],"5")

    def test_partial_accounts_preserve_only_observed_currency_balances(self):
        ids = [app.add_profile(dict(label=n, broker="samsung", relation="self", account=n))["id"]
               for n in ("1111", "2222")]
        for pid, currency, value in [(ids[0], "KRW", "0"), (ids[0], "USD", "0"), (ids[1], "USD", "5")]:
            app.save_manual_cash(dict(profile_id=pid, currency=currency, amount=value, as_of=app.received_at()))
        groups = {g["scope"]: g["totals"] for g in app.portfolio_data()["groups"]}
        self.assertEqual(groups[ids[0]]["cash"], {"KRW": "0", "USD": "0"})
        self.assertEqual(groups["broker:samsung"]["cash"], {"KRW": None, "USD": "5"})
        self.assertIsNone(groups[ids[0]]["equity_krw"])
        self.assertEqual(groups["broker:samsung"]["status"], "partial")

    def test_unknown_cash_and_legacy_journal(self):
        pid = app.add_profile(dict(label="demo",broker="samsung",relation="self",account="1234"))["id"]
        with app.connect() as db:
            db.execute("INSERT INTO manual_journal VALUES('old',?,?)",(pid,'{"amount":"50"}'))
        data=dict(profile=pid, action="save", kind="DEPOSIT", currency="USD", amount="20", trade="2025-01-01")
        self.assertFalse(app.journal(dict(data, journal_id="old"))["applied"])
        app.journal(data)
        usd = app.portfolio_data()["accounts"][0]["cash"]["USD"]
        self.assertIsNone(usd["amount"])
        self.assertEqual(usd["change"],"20")
        app.save_manual_cash(dict(profile_id=pid, currency="USD", amount="0", as_of=app.received_at()))
        self.assertEqual(app.portfolio_data()["accounts"][0]["cash"]["USD"]["amount"],"20")

    def test_api_profile_journal_is_independent(self):
        pid = self.manual("demo", "1111")
        with app.connect() as db:
            db.execute("UPDATE profiles SET mode='api', broker='kis', authorized=1 WHERE id=?", (pid,))
        data = dict(profile=pid, action="save", trade="2025-01-01", currency="KRW", amount="500")
        for kind in ("DEPOSIT", "WITHDRAWAL"):
            app.journal(dict(data, kind=kind))
        rows = app.journal(dict(action="list", profile=pid))["rows"]
        self.assertEqual([r["amount"] for r in rows], ["-500", "500"])
        with app.connect() as db:
            self.assertFalse(db.execute("SELECT * FROM manual_cash").fetchall())
            db.execute("UPDATE profiles SET authorized=0 WHERE id=?", (pid,))
        self.assertFalse(app.journal(dict(action="list"))["rows"])
        with self.assertRaises(LabError):
            app.journal(dict(data, kind="DEPOSIT"))

    def test_journal_preserves_opening_rows(self):
        pid=app.add_profile(dict(label="demo",broker="samsung",relation="self",account="1234"))["id"]
        app.save_manual_holding(dict(profile_id=pid,symbol="ABC",quantity="3",average_price="10",currency="USD",as_of=app.received_at()))
        data=dict(action="save",profile=pid,kind="BUY",trade=app.dt.datetime.now(app.dt.timezone(app.dt.timedelta(hours=9))).date().isoformat(),symbol="ABC",currency="USD",quantity="3",price="10",fee="1")
        key=app.journal(data)["journal_id"]
        data.update(journal_id=key,kind="SELL",quantity="2")
        app.journal(data)
        rows=app.journal(dict(action="list",profile=pid))["rows"]
        self.assertEqual([r["amount"] for r in rows],["19"])
        self.assertFalse(app.all_trades())
        self.assertEqual(app.all_manual_holdings()["holdings"][0]["quantity"],"3")
        with self.assertRaises(LabError):
            app.journal(dict(data,profile="other"))
        app.journal(dict(data,action="delete"))
        self.assertFalse(app.journal(dict(action="list"))["rows"])

    def test_future_manual_cash_time_is_rejected(self):
        from datetime import datetime, timedelta, timezone
        profile = self.manual("one", "1111")
        future = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        with self.assertRaisesRegex(LabError, "미래"):
            app.save_manual_cash({"profile_id": profile, "currency": "KRW", "amount": "100", "as_of": future})

    def test_cash_activity_checks_both_currencies_across_pages(self):
        at = "2026-01-01T03:00:00+00:00"
        newer_usd = {"result": {"transactions": [{"transactionType": "BUY", "currency": "USD", "settled": True, "settlementDate": "2026-01-02", "transactionTime": "2026-01-02T03:00:00Z"}], "hasNext": True, "nextCursor": "next"}}
        older_krw = {"result": {"transactions": [{"transactionType": "DEPOSIT", "currency": "KRW", "settled": True, "settlementDate": "2025-12-31", "transactionTime": "2025-12-31T03:00:00Z"}], "hasNext": True, "nextCursor": "older"}}
        self.assertEqual(app.toss_cash_activity([newer_usd, older_krw], "KRW", at), "current")
        self.assertEqual(app.toss_cash_activity([newer_usd, older_krw], "USD", at), "newer_activity")
        self.assertEqual(app.toss_cash_activity([newer_usd], "KRW", at), "unverified")

    def test_profile_update_and_delete_remove_local_data_and_keychain(self):
        profile = self.manual("before", "1111")
        app.update_profile({"id": profile, "label": "after", "owner_label": "after", "relation": "family", "authorized": True})
        self.assertEqual(app.all_profiles()[0]["label"], "after")
        app.save_manual_cash({"profile_id": profile, "currency": "KRW", "amount": "1", "as_of": "2026-01-01T12:00:00+09:00"})
        with self.assertRaisesRegex(LabError, "새 계좌"):
            app.update_profile({"id": profile, "label": "after", "owner_label": "after", "relation": "family", "account": "3333"})
        with self.assertRaisesRegex(LabError, "일치하지"):
            app.delete_profile({"id": profile, "confirm_label": "wrong"})
        app.delete_profile({"id": profile, "confirm_label": "after"})
        self.assertFalse(app.all_profiles())
        self.assertFalse(self.secrets)

    def test_manual_quote_updates_each_account_without_merging_positions(self):
        first, second = self.manual("one", "1111"), self.manual("two", "2222")
        rows = [{"profile_id": profile, "symbol": "AAPL", "currency": "USD", "source": "manual", "quantity": quantity, "market_value": None}
                for profile, quantity in ((first, "2"), (second, "3"))]
        broker = {"id": "quote", "broker": "toss", "mode": "api", "authorized": True}
        quote = (200, {}, {"result": [{"symbol": "AAPL", "currency": "USD", "lastPrice": "120", "timestamp": "2026-01-01T12:00:00Z"}]})
        with patch.object(portfolio, "token_for", return_value={"access_token": "fake"}), patch.object(portfolio, "authorized_get", return_value=quote):
            warning = portfolio.add_manual_quotes(rows, [broker], {"quote": {"key": "fake", "secret": "fake"}})
        self.assertIsNone(warning)
        self.assertEqual([row["market_value"] for row in rows], ["240", "360"])
        self.assertTrue(all(row["market_value_source"] == "calculated" for row in rows))


if __name__ == "__main__": unittest.main()
