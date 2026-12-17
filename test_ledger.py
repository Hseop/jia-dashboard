import argparse
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ledger


class LedgerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        override = patch.object(ledger.app, "HOME", Path(folder.name))
        override.start()
        self.addCleanup(override.stop)
        self.db = ledger.connect()
        self.addCleanup(self.db.close)

    def record(self, source, rows, status="complete"):
        return ledger.record(self.db, "test", source, "2026-01-01", "2026-01-07", [rows], status)

    def visible(self):
        options = dict.fromkeys(("owner", "broker", "account", "profile", "symbol",
                                 "kind", "currency", "start", "end"))
        with contextlib.redirect_stdout(io.StringIO()) as output:
            ledger.listing(self.db, {"test": {}}, argparse.Namespace(history=False, **options))
        return [json.loads(line) for line in output.getvalue().splitlines()]

    def test_toss_preserves_identical_transactions_and_versions(self):
        row = dict(transactionType="BUY", settled=False, settlementDate="2026-01-03")
        self.record("toss", [row, row])
        self.assertEqual(len(self.visible()), 2)
        self.record("toss", [row, row])
        self.assertEqual(len(self.visible()), 2)
        batch = self.record("toss", [dict(row, settled=True), dict(row, isCancellation=True)])
        self.assertEqual({r["state"] for r in self.visible()}, {"settled", "canceled"})
        self.assertEqual(tuple(self.db.execute("SELECT added,missing FROM batch WHERE id=?",
                                              (batch,)).fetchone()), (2, 2))

    def test_kis_partial_and_failed_refresh(self):
        row = dict(ord_dt="20260103", ord_gno_brno="B", odno="O", tot_ccld_qty="1")
        self.record("kis", [row])
        self.record("kis", [dict(row, tot_ccld_qty="2")], "limit_reached")
        self.record("kis", [], "failed")
        self.assertEqual([r["quantity"] for r in self.visible()], ["1"])
        self.record("kis", [dict(row, tot_ccld_qty="2")])
        self.assertEqual([(r["quantity"], r["grain"]) for r in self.visible()],
                         [("2", "order_cumulative")])

    def test_csv_fx_and_transfer_rows_stay_separate(self):
        path = ledger.app.HOME / "synthetic.csv"
        path.write_text("day,kind,currency,symbol,quantity,amount\n"
                        "2026-01-01,EXCHANGE_OUT,KRW,,,-1400\n"
                        "2026-01-01,EXCHANGE_IN,USD,,,1\n"
                        "2026-01-01,TRANSFER_OUT,USD,,,-1\n")
        ledger.import_csv(self.db, "test", path)
        with self.assertRaises(ValueError):
            ledger.import_csv(self.db, "test", path)
        self.assertEqual(len(self.visible()), 3)
        self.assertEqual(self.db.execute("SELECT count(*) FROM confirmed").fetchone()[0], 0)

    def test_toss_minimized_and_deleted_profile(self):
        self.record("toss", [dict(transactionType="BUY", settlementDate="2026-01-04",
                                  settled=True, unused_private_field="synthetic-secret")])
        payload = self.db.execute("SELECT payload FROM collected").fetchone()[0]
        self.assertNotIn("synthetic-secret", payload)
        ledger.purge_profile("test")
        for table in ("batch", "collected", "normalized", "review"):
            self.assertEqual(self.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    def test_pending_snapshot_and_settlement_date_change(self):
        row = dict(transactionType="BUY", settlementDate="2026-01-08", settled=False)
        ledger.record(self.db, "test", "toss_pending", "", "", [[row]], "complete")
        self.assertEqual(len(self.visible()), 1)
        ledger.record(self.db, "test", "toss_pending", "", "", [[]], "complete")
        self.record("toss", [dict(row, settlementDate="2026-01-06", settled=True)])
        self.assertEqual([(r["day"], r["state"]) for r in self.visible()], [("2026-01-06", "settled")])

    def test_partial_window_replaces_only_covered_days(self):
        row = dict(transactionType="BUY", settled=True)
        self.record("toss", [dict(row, settlementDate="2026-01-02"),
                             dict(row, settlementDate="2026-01-04")])
        ledger.record(self.db, "test", "toss", "2026-01-03", "2026-01-05",
                      [[dict(row, settlementDate="2026-01-04")]], "complete")
        self.assertEqual([r["day"] for r in self.visible()], ["2026-01-04", "2026-01-02"])

    def test_provisional_difference_and_csv_overlap(self):
        from ledger_reconcile import compare
        baseline = "2026-01-01T09:00:00+09:00"
        with self.db:
            self.db.execute("INSERT INTO opening_cash_at VALUES(?,?,?,?)",
                            ("test", baseline, "KRW", "100"))
            self.db.execute("INSERT INTO opening_position VALUES(?,?,?,?,?,?)",
                            ("test", baseline, "KRW", "XYZ", "2", "20"))
        trade = dict(transactionType="BUY", currency="KRW", symbol="XYZ", quantity="1",
                     netAmount="10", settlementDate="2026-01-03", settled=True)
        self.record("toss", [trade])
        snapshot = dict(as_of="2026-01-05T09:00:00+09:00",
                        positions=[dict(currency="KRW", symbol="XYZ", quantity="3")],
                        cash={"KRW": dict(amount="89", status="reported")})
        profile = {"id": "test"}
        result = compare(self.db, profile, baseline, snapshot)
        self.assertIsNone(result["positions"][0]["difference"])
        self.assertEqual(result["excluded"]["trade_date_unverified"], 1)
        self.assertEqual(result["cash"]["KRW"]["difference"], "1")
        csv_row = dict(day="2026-01-03", kind="BUY", currency="KRW", symbol="XYZ",
                       quantity="1", amount="-10")
        self.record("csv", [csv_row])
        result = compare(self.db, profile, baseline, snapshot)
        self.assertEqual(result["excluded"]["possible_import_overlap"], 2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM confirmed").fetchone()[0], 0)

    def test_complete_baseline_atomicity_identity_and_retirement(self):
        import ledger_web
        data = dict(at="2026-01-01T00:00:00+09:00", complete=True, KRW="0", USD="0",
                    positions=[dict(symbol="XYZ", currency="USD", quantity="1", cost="4")])
        ledger_web.save(self.db, "test", data)
        with self.assertRaises(ledger.app.LabError):
            ledger_web.guard_identity("test")
        with self.assertRaises(ValueError):
            ledger_web.save(self.db, "test", dict(data, USD="", KRW="9"))
        self.assertEqual(self.db.execute("SELECT amount FROM opening_cash_at WHERE currency='KRW'").fetchone()[0], "0")
        ledger.purge_profile("test")
        with self.assertRaises(ValueError):
            ledger_web.save(self.db, "test", data)
        with self.assertRaises(ValueError):
            self.record("kis", [])

    def test_migration_reopen_and_busy_request(self):
        import ledger_web
        import sqlite3
        with self.db:
            self.db.execute("DROP TABLE repeat_check")
            self.db.execute("DROP INDEX collected_digest")
            self.db.execute("DROP TABLE api_opening")
            self.db.execute("DROP TABLE baseline")
            self.db.execute("PRAGMA user_version=4")
        with contextlib.closing(ledger.connect()) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 7)
        with ledger_web.gate:
            self.assertFalse(ledger_web.gate.acquire(False))

    def test_coverage_and_failed_retry(self):
        from ledger_reconcile import compare
        snapshot = dict(as_of="2026-01-05T09:00:00+09:00", positions=[], cash={})
        def issues():
            return compare(self.db, {"id":"test","broker":"kis"},
                           "2026-01-01T09:00:00+09:00", snapshot)["excluded"]
        self.assertEqual(issues()["missing_days"], 5)
        self.record("kis", [], "failed")
        self.assertEqual(issues()["failed_days"], 5)
        self.record("kis", [])
        self.assertNotIn("failed_days", issues())

    def test_toss_order_and_settlement_have_independent_dates(self):
        import ledger_web
        row = dict(day="2026-01-06", kind="BUY", symbol="XYZ", quantity="1",
                   currency="USD", amount="2", state="settled", source="toss")
        display = ledger_web.display_row(row)
        self.assertIsNone(display["trade"])
        self.assertEqual(display["settlement"], row["day"])

        def orders(*args, **kwargs):
            kwargs["on_page"]([dict(side="BUY", status="FILLED", symbol="XYZ", currency="USD",
                                    execution=dict(filledAt="2026-01-02T19:00:00+00:00"))])
            return {"status": "complete"}

        profile = dict(broker="toss", mode="api", environment="real", id="test")
        with patch.object(ledger.app, "keychain", return_value="synthetic"), patch.object(
                ledger.p1_probe, "walk_toss", side_effect=orders):
            summary = ledger_web.execution_rows(profile, None, None)[0]
        self.assertEqual(summary["trade"], "2026-01-03")
        self.assertIsNone(summary["settlement"])
        self.assertEqual(self.visible(), [])

    def test_korean_cash_statement(self):
        content = ('거래일자,거래구분,통화,입금액,출금액,비고\n'
                   '2026/01/02,환전출금,KRW,,"1,400",discard-me\n'
                   '20260102,환전입금,USD,1,,discard-me\n'
                   '2026-01-03,배당금,USD,2.10,,discard-me\n')
        ledger.import_data(self.db, "test", content.encode("cp949"))
        self.assertEqual({r["kind"]: r["amount"] for r in self.visible()},
                         {"EXCHANGE_OUT": "-1400", "EXCHANGE_IN": "1", "DIVIDEND": "2.10"})
        self.assertFalse(self.db.execute("SELECT 1 FROM collected WHERE payload LIKE '%discard-me%'").fetchone())
        with self.assertRaises(ValueError):
            ledger.import_data(self.db, "test", content.replace("배당금", "취소").encode())
        self.assertEqual(len(self.visible()), 3)

    def test_history_repagination_detects_missing_identical_row(self):
        import ledger_history as history
        row = {"settled": True, "settlementDate": "2025-01-02", "transactionType": "BUY"}
        with patch.object(history, "fetch", side_effect=[[[row, row]], [[row]]]):
            with self.assertRaisesRegex(ValueError, "changed"):
                history.verify({"broker": "toss"}, {}, None, ledger.date(2025, 1, 3))

    def test_archival_ranges_have_no_gaps(self):
        import ledger_history as history
        for day in (ledger.date(2026, 1, 1), ledger.date(2024, 3, 31)):
            ranges = list(history.windows(day))
            self.assertEqual(ranges[0][1], day)
            for (start, end), (_, previous_end) in zip(ranges, ranges[1:]):
                self.assertEqual(start - ledger.timedelta(days=1), previous_end)
                self.assertLessEqual(start, end)

    def test_repeat_evidence_is_scoped_to_snapshot(self):
        import ledger_audit as audit
        profile = dict(id="test", broker="toss", mode="api", authorized=True, environment="real")
        row = dict(transactionType="BUY", settlementDate="2026-01-03", settled=True)
        self.record("toss", [row, row])
        self.record("toss", [row, row])

        def fetch(*args, **kwargs):
            kwargs["on_page"]([row, row])
            return {"status": "complete"}

        with patch.object(ledger.app, "keychain", return_value="synthetic"), patch.object(
                ledger.p1_probe, "walk_toss", side_effect=fetch) as get:
            audit.verify_repeats(self.db, profile)
        self.assertEqual(get.call_count, 2)
        rows = audit.active(self.db, profile)
        summary = audit.summary(self.db, profile, rows, None)
        self.assertEqual((len(rows), summary["archived"], summary["repeated"]), (2, 2, 1))
        self.assertIn("기초잔고 미입력", summary["reasons"])
        self.record("toss", [row, row])
        result = audit.summary(self.db, profile, audit.active(self.db, profile), None)
        self.assertEqual((result["candidates"], result["repeated"]), (1, 0))
        ledger.purge_profile("test")
        self.assertEqual(self.db.execute("SELECT count(*) FROM repeat_check").fetchone()[0], 0)

    def test_missing_multiplicity_and_failed_replacement(self):
        import ledger_audit as audit
        profile = dict(id="test", broker="toss", mode="api")
        row = dict(transactionType="BUY", settlementDate="2026-01-03", settled=True)
        self.record("toss", [row, row])
        self.record("toss", [row])
        self.record("toss", [], "failed")
        result = audit.summary(self.db, profile, audit.active(self.db, profile), None)
        self.assertEqual((result["disappeared"], result["failed"]), (1, 7))

    def test_api_opening_unknown_cash_preserves_history(self):
        import ledger_snapshot
        import ledger_reconcile
        from datetime import datetime, timedelta
        now = datetime.now(ledger_reconcile.KST)
        at = now.isoformat()
        profile = dict(id="test", broker="toss", mode="api", authorized=True, environment="real")
        snap = dict(profile_id="test", broker="toss", source="api", as_of=at,
                    positions=[dict(symbol="XYZ", currency="USD", quantity="4", average_price=None)],
                    cash={c: dict(status="unavailable", amount=None) for c in ("KRW", "USD")})
        self.record("toss", [dict(transactionType="BUY", quantity="4", currency="USD",
                                  symbol="XYZ", settled=True, settlementDate="2026-01-02")])
        with patch.object(ledger, "sync", return_value=True), patch.object(
                ledger_snapshot, "fresh", return_value=snap):
            ledger_snapshot.capture(self.db, profile)
        self.assertEqual(len(self.visible()), 1)
        newer = dict(snap, as_of=(now + timedelta(minutes=1)).isoformat())
        result = ledger_reconcile.compare(self.db, profile, at, newer)
        self.assertEqual(result["positions"][0]["difference"], "0")
        self.assertIsNone(result["cash"]["USD"]["expected"])
        self.assertEqual(result["status"], "provisional")
        self.assertEqual(self.db.execute("SELECT count(*) FROM confirmed").fetchone()[0], 0)
        ledger.purge_profile("test")
        self.assertEqual(self.db.execute("SELECT count(*) FROM api_opening").fetchone()[0], 0)

    def test_api_cutoff_excludes_earlier_rows_and_includes_later_movements(self):
        from ledger_reconcile import compare
        at = "2026-01-03T10:00:00+09:00"
        with self.db:
            self.db.execute("INSERT INTO baseline VALUES('test',?,0)", (at,))
            self.db.execute("INSERT INTO api_opening VALUES('test',?,'{}')", (at,))
            self.db.execute("INSERT INTO opening_cash_at VALUES('test',?,'KRW','100')", (at,))
        self.record("csv", [dict(day=day, kind="DEPOSIT", currency="KRW", symbol="",
                                 quantity="", amount="10") for day in ("2026-01-02","2026-01-04")])
        observed = dict(as_of="2026-01-05T10:00:00+09:00", positions=[],
                        cash={"KRW": dict(amount="110",status="reported")})
        result = compare(self.db, {"id":"test"}, at, observed)
        self.assertEqual(result["cash"]["KRW"]["expected"], "110")

    def test_movements_and_unexplained_difference(self):
        from ledger_reconcile import compare
        at = "2026-01-01T10:00:00+09:00"
        with self.db:
            self.db.execute("INSERT INTO baseline VALUES('test',?,0)", (at,))
            self.db.execute("INSERT INTO api_opening VALUES('test',?,'{}')", (at,))
            for currency, value in (("KRW","2000"),("USD","0")):
                self.db.execute("INSERT INTO opening_cash_at VALUES('test',?,?,?)", (at,currency,value))
        self.record("toss", [dict(transactionType=kind, currency=currency, settled=True,
                                  netAmount=amount, settlementDate="2026-01-02")
                             for kind,currency,amount in [
                                 ("DEPOSIT","KRW","200"),("WITHDRAWAL","KRW","100"),
                                 ("EXCHANGE_OUT","KRW","1400"),("EXCHANGE_IN","USD","1")]])
        self.record("csv", [dict(day="2026-01-03", kind=kind, quantity=qty, amount=amount,
                                 symbol="XYZ", currency="KRW")
                            for kind,qty,amount in [("BUY","5","-50"),("SELL","2","20")]])
        snap = dict(as_of="2026-01-04T12:00:00+09:00",
                    positions=[dict(symbol="XYZ", currency="KRW", quantity="3")],
                    cash={"KRW": dict(status="reported", amount="669"),
                          "USD": dict(status="reported", amount="1")})
        r = compare(self.db, {"id":"test"}, at, snap)
        self.assertEqual(r["positions"][0]["changes"], {"BUY":"5","SELL":"-2"})
        self.assertEqual(r["positions"][0]["state"], "equal")
        self.assertEqual(r["cash"]["KRW"]["difference"], "1")
        self.assertEqual(r["cash"]["KRW"]["state"], "mismatch")
        self.assertTrue(any("원인 미확정" in note for note in r["cash"]["KRW"]["notes"]))
        self.assertEqual(r["cash"]["USD"]["state"], "equal")
        self.assertEqual(r["cash"]["KRW"]["changes"]["EXCHANGE_OUT"], "-1400")

    def test_same_day_settlement_cutoff_and_pending(self):
        from ledger_reconcile import compare
        at = "2026-01-01T10:00:00+09:00"
        with self.db:
            self.db.execute("INSERT INTO baseline VALUES('test',?,0)", (at,))
            self.db.execute("INSERT INTO api_opening VALUES('test',?,'{}')", (at,))
            self.db.execute("INSERT INTO opening_cash_at VALUES('test',?,'KRW','100')", (at,))
        trade = dict(transactionType="BUY", quantity="1", currency="KRW", symbol="XYZ",
                     netAmount="11", settlementDate="2026-01-01", settled=True)
        self.record("toss", [dict(trade, transactionTime=f"2026-01-01T{hour}:00:00+09:00")
                             for hour in ("09","11","13")])
        snap = dict(as_of="2026-01-01T12:00:00+09:00", positions=[],
                    cash={"KRW":dict(status="reported", amount="89")})
        result = compare(self.db, {"id":"test"}, at, snap)
        self.assertEqual(result["activity"], {"BUY":1})
        self.assertEqual(result["cash"]["KRW"]["expected"], "89")
        self.assertEqual(result["positions"][0]["state"], "unknown")
        self.record("toss_pending", [dict(trade, settled=False, settlementDate="2026-01-03")])
        result = compare(self.db, {"id":"test"}, at, snap)
        self.assertEqual(result["cash"]["KRW"]["expected"], "89")
        self.assertEqual(result["excluded"]["pending_or_canceled"], 1)
