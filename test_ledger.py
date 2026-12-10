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
            ledger.listing(self.db, {}, argparse.Namespace(history=False, **options))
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
