# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import market
import paper
import quote_audit


class QuoteAuditTests(unittest.TestCase):
    def test_recovers_one_feed_without_retrying_the_other_or_touching_the_ledger(self):
        case_day = "2026-12-07"
        started = 1796680000
        account = dict(status="active", comparison="stock-aligned", params={"pool": "stock"},
                       pending=dict(asof=case_day, missing=["APD"]), log=[])
        good = dict(open=100, high=102, low=99, close=101, volume=500)
        bad = dict(good, low=100.5)
        with tempfile.TemporaryDirectory() as root, patch.object(market, "DB", Path(root) / "temp.sqlite"):
            market.init()
            paper.init()
            quote_audit.init()
            with market.db() as db:
                db.execute("INSERT INTO paper_accounts VALUES (?,?,?)", ("stock-a", started, json.dumps(account)))
                task = json.dumps({"failed": {"APD": "官方价量待核对", "NEW": "insufficient"}})
                db.execute("INSERT INTO research_tasks VALUES (?,?,?,?)", (case_day, "fixed-stock", started, task))
            quote_audit.discover(case_day, started+3600, started)
            with patch.object(quote_audit, "yahoo_bar", return_value=bad) as y, \
                 patch.object(quote_audit, "nasdaq_bar", return_value=good) as n, \
                 patch.object(quote_audit.time, "time", return_value=started+1):
                quote_audit.check(started)
                quote_audit.check(started+60)
                y.assert_called_once()
                n.assert_called_once()
            first = quote_audit.status()["cases"]
            self.assertEqual([row["symbol"] for row in first], ["APD"])
            self.assertEqual(first[0]["sources"]["Yahoo"]["quality"], "价量异常")
            self.assertEqual(first[0]["sources"]["Nasdaq"]["first_valid"], started+1)
            self.assertIsNone(first[0]["difference_pct"])
            self.assertEqual(paper.load("stock-a"), account)
            account["log"] = [dict(date=case_day, processed_at=started+10)]
            with market.db() as db:
                db.execute("UPDATE paper_accounts SET payload=? WHERE id=?", (json.dumps(account), "stock-a"))
            quote_audit.discover(case_day, started+3600, started+310)
            with patch.object(quote_audit, "yahoo_bar", return_value=dict(good, volume=400)), \
                 patch.object(quote_audit, "nasdaq_bar") as n, \
                 patch.object(quote_audit.time, "time", return_value=started+311):
                quote_audit.check(started+310)
                n.assert_not_called()
            case, = quote_audit.status()["cases"]
            self.assertEqual(case["noticed"], started)
            self.assertEqual(case["booked"], started+10)
            self.assertEqual(case["difference_pct"]["volume"], 25)
            self.assertEqual(paper.load("stock-a"), account)


if __name__ == "__main__":
    unittest.main()
