import unittest

from accounting import aggregate, kis_snapshot, toss_snapshot


class AccountingTests(unittest.TestCase):
    def test_toss_reconciles_securities_and_keeps_buying_power_out_of_cash(self):
        holdings = {"result": {"items": [
            {"symbol": "005930", "currency": "KRW", "quantity": "2", "marketValue": {"amount": "200"}},
            {"symbol": "AAPL", "currency": "USD", "quantity": "1", "marketValue": {"amount": "50"}},
        ], "marketValue": {"amount": {"krw": "200", "usd": "50"}}}}
        power = {"KRW": {"result": {"currency": "KRW", "cashBuyingPower": "1000"}}}
        snap = toss_snapshot("toss-1", holdings, power, "2026-01-01T00:00:00+00:00")
        self.assertEqual(snap["securities"]["KRW"]["status"], "match")
        self.assertEqual(snap["buying_power"]["KRW"]["amount"], "1000")
        self.assertIsNone(snap["cash"]["KRW"]["amount"])
        total = aggregate([snap], "1400")
        self.assertEqual(total["observed_securities_krw"], "70200")
        self.assertIsNone(total["equity_krw"])

    def test_kis_output2_list_cash_and_broker_mismatch(self):
        domestic = {"output1": [{"pdno": "005930", "hldg_qty": "2", "evlu_amt": "200"}],
                    "output2": [{"dnca_tot_amt": "40", "scts_evlu_amt": "201", "tot_evlu_amt": "230",
                                 "nxdy_excc_amt": "30", "prvs_rcdl_excc_amt": "1"}]}
        snap = kis_snapshot("kis-1", {"domestic": domestic, "us": {"output1": []}})
        self.assertEqual(snap["cash"]["KRW"]["amount"], "40")
        self.assertEqual(snap["securities"]["KRW"]["status"], "match")
        self.assertEqual(snap["unsettled"]["KRW"]["next_day"], "30")
        self.assertEqual(snap["account_reconciliation"]["KRW"]["status"], "match")
        domestic["output2"][0]["scts_evlu_amt"] = "210"
        self.assertEqual(kis_snapshot("kis-1", {"domestic": domestic, "us": {"output1": []}})["securities"]["KRW"]["status"], "mismatch")

    def test_missing_market_value_is_not_zero(self):
        with self.assertRaises(ValueError):
            toss_snapshot("toss-1", {"result": {"items": [{"symbol": "AAPL", "currency": "USD", "quantity": "1"}],
                                                   "marketValue": {"amount": {"USD": "1"}}}})


if __name__ == "__main__":
    unittest.main()
