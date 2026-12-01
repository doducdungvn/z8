# -*- coding: utf-8 -*-
import unittest
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from bet_parser import parse_bet_message, expand_filter_numbers, filter_parsed_bets


class TestBetParser(unittest.TestCase):
    def test_parse_de_simple(self):
        res = parse_bet_message("de 36.63x100n")
        de_items = res.get("de", [])
        self.assertEqual(len(de_items), 2)
        nums = [x["number"] for x in de_items]
        self.assertIn("36", nums)
        self.assertIn("63", nums)
        self.assertEqual(de_items[0]["amount"], 100.0)

    def test_parse_lo_simple(self):
        res = parse_bet_message("lo 12.21x50d")
        lo_items = res.get("lo", [])
        self.assertEqual(len(lo_items), 2)
        nums = [x["number"] for x in lo_items]
        self.assertIn("12", nums)
        self.assertIn("21", nums)
        self.assertEqual(lo_items[0]["amount"], 50.0)

    def test_parse_3c_simple(self):
        res = parse_bet_message("3c 123x20n")
        items = res.get("bacang", [])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["number"], "123")
        self.assertEqual(items[0]["amount"], 20.0)

    def test_expand_filter_numbers(self):
        banned_2d, banned_3d = expand_filter_numbers("kep, tong 0")
        # kép: 00, 11, 22...
        self.assertIn("00", banned_2d)
        self.assertIn("99", banned_2d)
        # tổng 0: 00, 19, 91, 28, 82, 37, 73, 46, 64, 55
        self.assertIn("19", banned_2d)
        self.assertIn("55", banned_2d)

    def test_filter_parsed_bets(self):
        parsed = parse_bet_message("de 00.36x50")
        banned_2d, banned_3d = expand_filter_numbers("kep")
        accepted, rejected = filter_parsed_bets(parsed, banned_2d, banned_3d)
        acc_nums = [x["number"] for x in accepted.get("de", [])]
        rej_nums = [x["number"] for x in rejected.get("de", [])]

        self.assertIn("36", acc_nums)
        self.assertIn("00", rej_nums)


if __name__ == "__main__":
    unittest.main()
