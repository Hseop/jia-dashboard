"""Synthetic pagination tests. No real broker payloads or credentials."""
import unittest
from unittest.mock import patch

import lab
import p1_probe


class P1ProbeTests(unittest.TestCase):
    def test_toss_short_page_with_next_is_followed(self):
        pages = [
            (200, {}, {"result": {"transactions": [], "hasNext": True, "nextCursor": "opaque"}}),
            (200, {}, {"result": {"transactions": [{"currency": "KRW"}], "hasNext": False, "nextCursor": None}}),
        ]
        with patch.object(lab, "token_for", return_value={"access_token": "synthetic"}), \
             patch.object(lab, "authorized_get", side_effect=pages) as get, \
             patch.object(p1_probe.time, "sleep"):
            result = p1_probe.walk_toss({"key": "x", "secret": "y", "account": "1"},
                                        "/api/v1/transactions", {"limit": 100})
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["pages"], 2)
        self.assertEqual(result["fields"], {"currency": ["str"]})
        self.assertEqual(get.call_count, 2)

    def test_toss_repeated_cursor_fails(self):
        page = (200, {}, {"result": {"transactions": [], "hasNext": True, "nextCursor": "same"}})
        with patch.object(lab, "token_for", return_value={"access_token": "synthetic"}), \
             patch.object(lab, "authorized_get", return_value=page), \
             patch.object(p1_probe.time, "sleep"):
            with self.assertRaisesRegex(lab.LabError, "커서"):
                p1_probe.walk_toss({"key": "x", "secret": "y", "account": "1"},
                                   "/api/v1/transactions", {"limit": 100})

    def test_kis_overseas_uses_output_and_continuation(self):
        pages = [
            (200, {"tr_cont": "F"}, {"rt_cd": "0", "output": [], "ctx_area_fk200": "f", "ctx_area_nk200": "n"}),
            (200, {"tr_cont": "D"}, {"rt_cd": "0", "output": [{"odno": "synthetic"}], "ctx_area_fk200": "", "ctx_area_nk200": ""}),
        ]
        profile = {"environment": "real"}
        secret = {"key": "x", "secret": "y", "account": "12345678-01"}
        with patch.object(lab, "token_for", return_value={"access_token": "synthetic"}), \
             patch.object(lab, "authorized_get", side_effect=pages) as get, \
             patch.object(p1_probe.time, "sleep"):
            result = p1_probe.walk_kis(profile, secret, True, "20261201", "20261202")
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["pages"], 2)
        self.assertEqual(result["fields"], {"odno": ["str"]})
        self.assertEqual(get.call_count, 2)


if __name__ == "__main__":
    unittest.main()
