# -*- coding: utf-8 -*-
import unittest
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from number_limits import parse_number_limit_rules, split_by_number_limits
from bet_parser import parse_bet_message


class TestNumberLimits(unittest.TestCase):
    def test_parse_rules_simple(self):
        text = "de 36.63x100\nlo 12x50"
        rules, errs = parse_number_limit_rules(text)
        self.assertEqual(len(errs), 0)
        self.assertEqual(rules.get(("de", "36")), (100.0, 100.0))
        self.assertEqual(rules.get(("de", "63")), (100.0, 100.0))
        self.assertEqual(rules.get(("lo", "12")), (50.0, 50.0))

    def test_parse_rules_shortcuts(self):
        text = "de kepx200\nde tong 7x50"
        rules, errs = parse_number_limit_rules(text)
        self.assertEqual(len(errs), 0)
        self.assertEqual(rules.get(("de", "00")), (200.0, 200.0))
        self.assertEqual(rules.get(("de", "11")), (200.0, 200.0))
        # tổng 7: 07, 70, 16, 61, 25, 52, 34, 43
        self.assertEqual(rules.get(("de", "25")), (50.0, 50.0))
        self.assertEqual(rules.get(("de", "34")), (50.0, 50.0))

    def test_split_by_limits_within(self):
        text = "de 36x100"
        rules, _ = parse_number_limit_rules(text)
        parsed = parse_bet_message("de 36x80")
        glob, cli = {}, {}
        acc, rej = split_by_number_limits(parsed, rules, glob, cli, use_global=True, use_client=False)
        self.assertEqual(len(acc.get("de", [])), 1)
        self.assertEqual(acc["de"][0]["amount"], 80.0)
        self.assertEqual(len(rej.get("de", [])), 0)

    def test_split_by_limits_exceeded(self):
        text = "de 36x100"
        rules, _ = parse_number_limit_rules(text)
        # Đã có 80k trước đó trong bảng
        glob = {"de": {"36": 80.0}}
        cli = {}
        # Khách đánh thêm 50k -> Chỉ nhận 20k (đạt trần 100k), trả lại 30k
        parsed = parse_bet_message("de 36x50")
        acc, rej = split_by_number_limits(parsed, rules, glob, cli, use_global=True, use_client=False)
        self.assertEqual(len(acc.get("de", [])), 1)
        self.assertEqual(acc["de"][0]["amount"], 20.0)
        self.assertEqual(len(rej.get("de", [])), 1)
        self.assertEqual(rej["de"][0]["amount"], 30.0)

    def test_split_by_limits_scope_client(self):
        text = "de 36x100"
        rules, _ = parse_number_limit_rules(text)
        # Giới hạn áp cho từng khách (use_global=False, use_client=True)
        # Khách 1 đã đánh 80k
        cli1 = {"de": {"36": 80.0}}
        # Khách 2 chưa đánh gì (0k)
        cli2 = {"de": {}}
        glob = {"de": {"36": 80.0}}

        parsed = parse_bet_message("de 36x50")

        # Khách 1 đánh 50k -> Chỉ nhận 20k, thừa 30k
        acc1, rej1 = split_by_number_limits(parsed, rules, glob, cli1, use_global=False, use_client=True)
        self.assertEqual(acc1["de"][0]["amount"], 20.0)
        self.assertEqual(rej1["de"][0]["amount"], 30.0)

        # Khách 2 đánh 50k -> Nhận đủ 50k vì chưa chạm trần riêng của khách 2
        acc2, rej2 = split_by_number_limits(parsed, rules, glob, cli2, use_global=False, use_client=True)
        self.assertEqual(acc2["de"][0]["amount"], 50.0)
        self.assertEqual(len(rej2.get("de", [])), 0)

    def test_category_default_limits_global_and_client(self):
        # Giới hạn chung: Đề tối đa 100k/1 con, Lô tối đa 50đ/1 con
        cat_limits = {"de": 100.0, "lo": 50.0, "bacang": 0.0, "xien": 0.0}
        parsed = parse_bet_message("de 15.25x120 lo 88x60")

        # 1. Tổng cả bảng (chưa có gì): đề 15 & 25 mỗi con nhận 100k, trả lại 20k; lô 88 nhận 50đ, trả lại 10đ
        acc, rej = split_by_number_limits(parsed, {}, {}, {}, use_global=True, use_client=False, category_limits=cat_limits)
        self.assertEqual([x["amount"] for x in acc["de"]], [100.0, 100.0])
        self.assertEqual([x["amount"] for x in rej["de"]], [20.0, 20.0])
        self.assertEqual(acc["lo"][0]["amount"], 50.0)
        self.assertEqual(rej["lo"][0]["amount"], 10.0)

        # 2. Giới hạn từng khách: Khách 1 đã đánh đề 15 = 90k, Khách 2 chưa đánh
        glob = {"de": {"15": 90.0}}
        cli1 = {"de": {"15": 90.0}}
        cli2 = {"de": {}}
        p2 = parse_bet_message("de 15x30")
        acc1, rej1 = split_by_number_limits(p2, {}, glob, cli1, use_global=False, use_client=True, category_limits=cat_limits)
        self.assertEqual(acc1["de"][0]["amount"], 10.0)
        self.assertEqual(rej1["de"][0]["amount"], 20.0)
        acc2, rej2 = split_by_number_limits(p2, {}, glob, cli2, use_global=False, use_client=True, category_limits=cat_limits)
        self.assertEqual(acc2["de"][0]["amount"], 30.0)
        self.assertEqual(len(rej2["de"]), 0)

    def test_specific_rule_overrides_category_default(self):
        # Chung đề 100k/con, nhưng riêng con 36 đặt luật riêng 50k
        cat_limits = {"de": 100.0, "lo": 0.0, "bacang": 0.0, "xien": 0.0}
        rules, _ = parse_number_limit_rules("de 36x50")
        parsed = parse_bet_message("de 36.63x80")
        acc, rej = split_by_number_limits(parsed, rules, {}, {}, use_global=True, use_client=False, category_limits=cat_limits)
        acc_map = {x["number"]: x["amount"] for x in acc["de"]}
        rej_map = {x["number"]: x["amount"] for x in rej["de"]}
        # 36 bị luật riêng 50k -> nhận 50, trả 30; 63 theo mức chung 100k -> nhận đủ 80
        self.assertEqual(acc_map["36"], 50.0)
        self.assertEqual(rej_map["36"], 30.0)
        self.assertEqual(acc_map["63"], 80.0)
        self.assertNotIn("63", rej_map)


if __name__ == "__main__":
    unittest.main()
