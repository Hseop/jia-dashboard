import os
import io
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

import lab
import portfolio


class LabTests(unittest.TestCase):
    def setUp(self):
        isolated = patch.object(lab, "mac_keychain", return_value=None)
        isolated.start()
        self.addCleanup(isolated.stop)

    def tearDown(self):
        lab._TOKENS.clear()

    def test_token_reused_from_keychain_after_process_cache_clear(self):
        stored = {}
        calls = []
        def fake_keychain(action, account, value=None):
            if action == "set": stored[account] = value
            return stored.get(account)
        def fake_request(*args, **kwargs):
            calls.append(args[2])
            return 200, {}, {"access_token": "fake-token", "expires_in": 3600}
        with patch.object(lab, "mac_keychain", fake_keychain), patch.object(lab, "request", fake_request):
            lab.token_for("toss", "real", "cache-test-key", "cache-test-secret")
            lab._TOKENS.clear()
            lab.token_for("toss", "real", "cache-test-key", "cache-test-secret")
        self.assertEqual(calls, ["/oauth2/token"])
        self.assertNotIn("cache-test-secret", str(stored.keys()))

    def test_revoked_token_retries_read_only_get_once_with_fresh_token(self):
        headers = {"Authorization": "Bearer expired"}
        with patch.object(lab, "request", side_effect=[lab.LabError("증권사 HTTP 오류: 401"), (200, {}, {"ok": True})]) as send, patch.object(lab, "token_for", return_value={"access_token": "renewed"}) as renew:
            response = lab.authorized_get("toss", "real", "fake-key", "fake-secret", lab.TOSS, "/api/v1/accounts", headers)
        self.assertEqual(response[2], {"ok": True})
        self.assertEqual(send.call_count, 2)
        renew.assert_called_once_with("toss", "real", "fake-key", "fake-secret", force=True)
        self.assertEqual(headers["Authorization"], "Bearer renewed")

    def test_non_auth_broker_error_is_not_retried_as_token_failure(self):
        with patch.object(lab, "request", side_effect=lab.LabError("증권사 HTTP 오류: 429")) as send, patch.object(lab, "token_for") as renew:
            with self.assertRaises(lab.LabError):
                lab.authorized_get("toss", "real", "fake-key", "fake-secret", lab.TOSS, "/api/v1/accounts", {})
        send.assert_called_once()
        renew.assert_not_called()

    def test_read_only_rate_limit_retries_with_bounded_delay(self):
        class Response:
            status = 200
            headers = {}
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, _): return b'{"result":{}}'
        limited = urllib.error.HTTPError("https://example.invalid", 429, "limited", {"Retry-After": "20"}, io.BytesIO(b'{}'))
        with patch.object(lab.OPENER, "open", side_effect=[limited, Response()]) as send, patch.object(lab.time, "sleep") as pause:
            result = lab.request("GET", lab.TOSS, "/api/v1/accounts")
        self.assertEqual(result[0], 200)
        self.assertEqual(send.call_count, 2)
        pause.assert_called_once_with(5)

    def test_toss_cash_transactions_follow_pages_past_twenty_rows_to_checkpoint(self):
        first = {"result": {"transactions": [{"settled": True, "transactionTime": "2026-01-02T03:00:00Z"} for _ in range(20)], "hasNext": True, "nextCursor": "second"}}
        second = {"result": {"transactions": [{"settled": True, "transactionTime": "2025-12-31T03:00:00Z"}], "hasNext": True, "nextCursor": "third"}}
        calls = []
        def fake_get(*args):
            calls.append(args[-1].copy())
            return 200, {}, first if len(calls) == 1 else second
        with patch.object(lab, "token_for", return_value={"access_token": "fake"}), patch.object(lab, "authorized_get", side_effect=fake_get):
            pages = lab.toss_transactions_for_cash({}, {"key": "fake", "secret": "fake", "account": "1"}, "2026-01-01T03:00:00Z")
        self.assertEqual(len(pages), 2)
        self.assertEqual(calls[0]["limit"], 100)
        self.assertEqual(calls[1]["cursor"], "second")

    def test_toss_cash_transactions_fail_closed_on_missing_cursor_or_page_cap(self):
        incomplete = {"result": {"transactions": [], "hasNext": True, "nextCursor": None}}
        secret = {"key": "fake", "secret": "fake", "account": "1"}
        with patch.object(lab, "token_for", return_value={"access_token": "fake"}), patch.object(lab, "authorized_get", return_value=(200, {}, incomplete)):
            with self.assertRaisesRegex(lab.LabError, "커서"):
                lab.toss_transactions_for_cash({}, secret, "2026-01-01T03:00:00Z")
        incomplete["result"]["nextCursor"] = "second"
        with patch.object(lab, "token_for", return_value={"access_token": "fake"}), patch.object(lab, "authorized_get", return_value=(200, {}, incomplete)):
            with self.assertRaisesRegex(lab.LabError, "한도"):
                lab.toss_transactions_for_cash({}, secret, "2026-01-01T03:00:00Z", max_pages=1)
        with patch.object(lab, "token_for", return_value={"access_token": "fake"}), patch.object(lab, "authorized_get", return_value=(200, {}, incomplete)):
            with self.assertRaisesRegex(lab.LabError, "반복"):
                lab.toss_transactions_for_cash({}, secret, "2026-01-01T03:00:00Z", max_pages=3)

    def test_expired_token_is_renewed_instead_of_reusing_keychain_copy(self):
        stored = {}
        issued = []
        def fake_keychain(action, account, value=None):
            if action == "set": stored[account] = value
            return stored.get(account)
        def fake_request(*args, **kwargs):
            issued.append(len(issued) + 1)
            return 200, {}, {"access_token": "fake-token-" + str(issued[-1]), "expires_in": 120}
        with patch.object(lab, "mac_keychain", fake_keychain), patch.object(lab, "request", fake_request), patch.object(lab.time, "time", side_effect=[1000, 1100]):
            first = lab.token_for("toss", "real", "expiry-key", "expiry-secret")
            second = lab.token_for("toss", "real", "expiry-key", "expiry-secret")
        self.assertNotEqual(first["access_token"], second["access_token"])
        self.assertEqual(len(issued), 2)

    def test_missing_key_is_explicitly_pending(self):
        result = lab.run_check({"broker": "toss"}, {"key": "", "secret": ""}, "auth")
        self.assertEqual(result["state"], "live_pending")

    def test_masking_does_not_return_values(self):
        rows = lab.inspect({"accountNo": "12345678-01", "amount": "1000000", "nextCursor": "private"})
        self.assertNotIn("12345678", str(rows))
        self.assertNotIn("1000000", str(rows))
        self.assertNotIn("private", str(rows))

    def test_toss_cash_uses_read_only_endpoint_for_two_currencies(self):
        calls = []
        def fake_request(method, base, path, headers=None, params=None, form=None, body=None):
            calls.append((method, path, params))
            if path == "/oauth2/token": return 200, {}, {"access_token": "test-token"}
            if path == "/api/v1/buying-power": return 200, {}, {"result": {"amount": "10"}}
            raise AssertionError(path)
        with patch.object(lab, "request", fake_request):
            result = lab.run_check({"broker": "toss"}, {"key": "a", "secret": "b", "account": "1"}, "cash")
        self.assertEqual(result["state"], "live_verified")
        self.assertEqual([x[0] for x in calls], ["POST", "GET", "GET"])
        self.assertEqual([x[2]["currency"] for x in calls[1:]], ["KRW", "USD"])
        self.assertNotIn("test-token", str(result))

    def test_kis_balance_verifies_account_without_order(self):
        calls = []
        def fake_request(method, base, path, headers=None, params=None, form=None, body=None):
            calls.append((method, path, headers or {}))
            if path == "/oauth2/tokenP": return 200, {}, {"access_token": "test-token"}
            return 200, {}, {"rt_cd": "0", "output1": [], "output2": {"dnca_tot_amt": "100"}}
        with patch.object(lab, "request", fake_request):
            result = lab.run_check({"broker": "kis", "environment": "real"}, {"key": "a", "secret": "b", "account": "12345678-01"}, "account")
        self.assertEqual(result["state"], "live_verified")
        self.assertEqual(calls[1][1], "/uapi/domestic-stock/v1/trading/inquire-balance")
        self.assertEqual(calls[1][2]["tr_id"], "TTTC8434R")
        self.assertNotIn("12345678", str(result))

    def test_kis_incomplete_pagination_fails_instead_of_partial_total(self):
        with patch.object(lab, "token_for", return_value={"access_token": "fake-token"}), patch.object(lab, "request", return_value=(200, {"tr_cont": "M"}, {"rt_cd": "0", "output1": [], "output2": [], "ctx_area_nk100": ""})):
            with self.assertRaisesRegex(lab.LabError, "커서"):
                lab._kis({"broker": "kis", "environment": "real"}, {"key": "a", "secret": "b", "account": "12345678-01"}, "holdings", "", 20)

    def test_manual_average_cost_and_sell(self):
        base = {"profile_id": "manual", "trade_date": "2026-01-01", "symbol": "AAPL", "currency": "USD", "fee": "0"}
        trades = [dict(base, id="a", sequence=1, side="BUY", quantity="2", price="100"),
                  dict(base, id="b", sequence=2, side="BUY", quantity="2", price="200"),
                  dict(base, id="c", sequence=3, side="SELL", quantity="1", price="250")]
        result = portfolio.manual_positions(trades)
        self.assertEqual(result[0]["quantity"], "3")
        self.assertEqual(result[0]["average_price"], "150")
        self.assertEqual(result[0]["cost"], "450")
        with self.assertRaises(lab.LabError):
            portfolio.manual_positions([dict(base, id="d", side="SELL", quantity="1", price="100")])


class AppTests(unittest.TestCase):
    def test_host_allowlist_blocks_dns_rebinding_names(self):
        import app
        self.assertTrue(app.trusted_host("127.0.0.1:" + str(app.PORT)))
        self.assertFalse(app.trusted_host("attacker.example:" + str(app.PORT)))
        self.assertFalse(app.trusted_host("127.0.0.1:9999"))

    def test_manual_cash_and_app_comparison_stay_local_and_do_not_create_false_holdings(self):
        with tempfile.TemporaryDirectory() as temp:
            os.environ["JIA_LAB_HOME"] = temp
            import importlib
            import app
            importlib.reload(app)
            values = {}
            def fake_keychain(action, profile_id, field, value=None):
                if action == "set": values[(profile_id,field)] = value
                return values.get((profile_id,field), "")
            with patch.object(app, "keychain", fake_keychain):
                profile = app.add_profile({"label": "manual", "owner_label": "family one", "broker": "samsung", "relation": "family", "environment": "real", "account": "1234-5678"})
                app.save_manual_cash({"profile_id": profile["id"], "currency": "USD", "amount": "12.5", "as_of": "2026-01-01T00:00:00+09:00"})
                app.save_broker_app_check({"profile_id": profile["id"], "metric": "securities", "currency": "USD", "amount": "0", "as_of": "2026-01-01T00:00:00+09:00"})
                result = app.portfolio_data()
            snap = result["accounts"][0]
            self.assertIsNone(snap["cash"]["USD"]["amount"])
            self.assertEqual(snap["cash"]["USD"]["status"], "needs_confirmation")
            self.assertIsNone(snap["securities"]["USD"]["observed"])
            self.assertEqual(snap["app_checks"][0]["status"], "unavailable")
            self.assertEqual(result["totals"]["status"], "partial")
            self.assertTrue(any(g["level"] == "owner" and g["key"] == "family one" for g in result["groups"]))

    def test_duplicate_manual_account_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            os.environ["JIA_LAB_HOME"] = temp
            import importlib
            import app
            importlib.reload(app)
            values = {}
            def fake_keychain(action, profile_id, field, value=None):
                if action == "set": values[(profile_id, field)] = value
                return values.get((profile_id, field), "")
            data = {"label": "first", "owner_label": "family one", "broker": "samsung", "relation": "family", "environment": "real", "account": "1234-5678"}
            with patch.object(app, "keychain", fake_keychain):
                app.add_profile(data)
                with self.assertRaisesRegex(lab.LabError, "이미 등록"):
                    app.add_profile(dict(data, label="second"))

    def test_profile_saves_metadata_and_keychain_fields_separately(self):
        with tempfile.TemporaryDirectory() as temp:
            os.environ["JIA_LAB_HOME"] = temp
            import importlib
            import app
            importlib.reload(app)
            saved = {}
            def fake_keychain(action, profile_id, field, value=None):
                if action == "set": saved[field] = value
                return saved.get(field, "")
            with patch.object(app, "keychain", fake_keychain):
                result = app.add_profile({"label": "test", "broker": "kis", "relation": "self", "environment": "real", "account": "12345678-01", "key": "test-key", "secret": "test-secret"})
            with app.connect() as db:
                row = dict(db.execute("SELECT * FROM profiles WHERE id=?", (result["id"],)).fetchone())
            self.assertNotIn("test-key", str(row))
            self.assertNotIn("12345678", str(row))
            self.assertEqual(saved["account"], "12345678-01")

    def test_toss_account_list_masks_number_and_selection_checks_membership(self):
        with tempfile.TemporaryDirectory() as temp:
            os.environ["JIA_LAB_HOME"] = temp
            import importlib
            import app
            importlib.reload(app)
            with app.connect() as db:
                db.execute("INSERT INTO profiles (id,label,broker,relation,authorized,environment) VALUES (?,?,?,?,?,?)", ("profile", "test", "toss", "self", 1, "real"))
                db.commit()
            saved = {}
            def fake_keychain(action, profile_id, field, value=None):
                if action == "set": saved[field] = value
                return "test-value"
            response = (200, {}, {"result": [{"accountSeq": 7, "accountNo": "12345678901", "accountType": "BROKERAGE"}]})
            with patch.object(app, "keychain", fake_keychain), patch.object(app, "token_for", return_value={"access_token": "test-token"}), patch.object(app, "authorized_get", return_value=response):
                accounts = app.toss_accounts("profile")
                self.assertNotIn("12345678901", str(accounts))
                self.assertEqual(accounts[0]["accountSeq"], 7)
                with self.assertRaises(lab.LabError): app.select_toss_account({"id": "profile", "accountSeq": 8})
                app.select_toss_account({"id": "profile", "accountSeq": 7})
            self.assertEqual(saved["account"], "7")

    def test_samsung_family_account_is_manual_and_keyless(self):
        with tempfile.TemporaryDirectory() as temp:
            os.environ["JIA_LAB_HOME"] = temp
            import importlib
            import app
            importlib.reload(app)
            saved = {}
            def fake_keychain(action, profile_id, field, value=None):
                if action == "set": saved[field] = value
                return saved.get(field, "")
            with patch.object(app, "keychain", fake_keychain):
                result = app.add_profile({"label": "family", "owner_label": "family one", "broker": "samsung", "relation": "family", "environment": "real", "account": "1234-5678"})
                profile = next(x for x in app.all_profiles() if x["id"] == result["id"])
                checked = app.check_profile({"id": result["id"], "check": "account"})
            self.assertEqual(result["mode"], "manual")
            self.assertEqual(saved, {"account": "1234-5678"})
            self.assertEqual(profile["account_masked"], "••••5678")
            self.assertEqual(checked["state"], "manual_only")

    def test_manual_trade_is_local_and_rejects_oversell(self):
        with tempfile.TemporaryDirectory() as temp:
            os.environ["JIA_LAB_HOME"] = temp
            import importlib
            import app
            importlib.reload(app)
            with patch.object(app, "keychain", return_value=None):
                profile = app.add_profile({"label": "manual", "owner_label": "family one", "broker": "samsung", "relation": "family", "environment": "real", "account": "1234-5678"})
            base = {"profile_id": profile["id"], "trade_date": "2026-01-01", "symbol": "005930", "currency": "KRW", "fee": "0"}
            app.add_trade(dict(base, side="BUY", quantity="10", price="100"))
            with self.assertRaises(lab.LabError):
                app.add_trade(dict(base, side="SELL", quantity="11", price="100"))
            self.assertEqual(len(app.all_trades()), 1)
            self.assertEqual(portfolio.manual_positions(app.all_trades())[0]["quantity"], "10")


if __name__ == "__main__": unittest.main()
