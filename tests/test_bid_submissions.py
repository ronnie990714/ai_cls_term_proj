import json
import unittest
from decimal import Decimal
from http.client import RemoteDisconnected
from unittest.mock import patch

from scripts.import_bid_range import request
from scripts.import_bid_submissions import Opening, bidder_key, collect_opening, link_winners, source_row


class SubmissionTests(unittest.TestCase):
    g2b = Opening("g2b", 1, "RTEST", "001", "50", "002")
    eat = Opening("eat", 2, "E251107-535218-0", "", "", "")

    def test_g2b_checks_notice_order_lot_and_rebid(self):
        row = {"bidNtceNo":"RTEST", "bidNtceOrd":"1", "bidClsfcNo":"050", "rbidNo":"2",
               "prcbdrBizno":"123-45-67890", "bidprcAmt":"1,250", "opengRank":"01", "bidprcDt":"2025-11-05 12:00:00"}
        saved = source_row(self.g2b, row)
        self.assertEqual(saved["bid_amount"], Decimal("1250"))
        self.assertEqual(saved["opening_rank"], 1)
        self.assertEqual(saved["bidder_key"], bidder_key("1234567890"))
        with self.assertRaisesRegex(RuntimeError, "rebid"):
            source_row(self.g2b, {**row, "rbidNo":"000"})

    def test_g2b_links_business_number_and_amount_without_assuming_rank_one(self):
        winner = bidder_key("1234567890")
        award = {"id":13, "award_amount":Decimal("150"), "payload":json.dumps({"bidwinnrBizno":"1234567890"})}
        rows = [{"bidder_key":bidder_key("9876543210"), "bid_amount":Decimal("150"), "opening_rank":1},
                {"bidder_key":winner, "bid_amount":Decimal("150.004"), "opening_rank":2}]
        self.assertEqual(link_winners(self.g2b, rows, [award]), {1:13})
        self.assertEqual(link_winners(self.g2b, rows + [rows[1]], [award]), {})
        self.assertEqual(link_winners(self.g2b, rows, [{**award, "award_amount":Decimal("0")}]), {})

    def test_eat_links_explicit_winner_and_keeps_notice_suffix(self):
        award = {"id":40, "award_amount":None, "result_status":"낙찰"}
        rows = [{"source_status":"탈락", "bid_amount":Decimal("100"), "opening_rank":1},
                {"source_status":"낙찰", "bid_amount":Decimal("105"), "opening_rank":2}]
        self.assertEqual(link_winners(self.eat, rows, [award]), {1:40})
        self.assertEqual(link_winners(self.eat, rows, [award, {**award, "id":41}]), {})
        self.assertEqual(link_winners(self.eat, [{**rows[1], "source_status":None}], [award]), {})
        with self.assertRaisesRegex(RuntimeError, "requested notice"):
            source_row(self.eat, {"etnBidNo":"E251107-535218-1"})

    def test_partial_or_duplicate_pages_are_rejected(self):
        valid = {"bidNtceNo":"RTEST", "bidNtceOrd":"001", "bidClsfcNo":"50", "rbidNo":"002"}
        def response(items, total):
            return json.dumps({"response":{"header":{"resultCode":"00"}, "body":{"totalCount":total,"items":items}}})
        with patch("scripts.import_bid_submissions.request", side_effect=[response([valid], 2), response([], 2)]):
            with self.assertRaisesRegex(RuntimeError, "pagination"):
                collect_opening(self.g2b, "placeholder", "", "")
        with patch("scripts.import_bid_submissions.request", side_effect=[response([valid], 2), response([valid], 2)]):
            with self.assertRaisesRegex(RuntimeError, "duplicate"):
                collect_opening(self.g2b, "placeholder", "", "")


    def test_closed_remote_connection_is_retried(self):
        with patch("scripts.import_bid_range.urlopen", side_effect=RemoteDisconnected("closed")), \
                patch("scripts.import_bid_range.time.sleep") as delay:
            with self.assertRaisesRegex(RuntimeError, "API connection"):
                request("/sample", {})
        self.assertEqual(delay.call_count, 2)
