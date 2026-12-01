# -*- coding: utf-8 -*-
import unittest
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from balancer import BoardBalancer
from bet_parser import parse_bet_message


class TestBalancer(unittest.TestCase):
    def setUp(self):
        self.config = {
            "retain_type": "percentage",
            "retain_de": 70,
            "retain_lo": 50,
            "retain_3c": 0,
            "retain_x": 0,
            "retain_use_branch": True,
            "branch_de": 17,
            "branch_lo": 6,
            "branch_3c": 0,
            "branch_x": 0
        }
        self.balancer = BoardBalancer(self.config)

    def test_balance_de_percent_with_cap(self):
        # Đề giữ 70%, trần nhánh tối đa 17k
        # Đánh 20k -> 70% là 14k <= 17k -> giữ 14k, thừa 6k chuyển đi
        parsed = parse_bet_message("de 36x20")
        self.balancer.add_bets(parsed)
        excess = self.balancer.calculate_excess()
        self.assertEqual(excess.get("de", {}).get("36"), 6.0)

    def test_balance_de_exceed_cap(self):
        # Đánh 30k -> 70% là 21k > trần 17k -> giữ 17k, thừa 13k chuyển đi
        parsed = parse_bet_message("de 63x30")
        self.balancer.add_bets(parsed)
        excess = self.balancer.calculate_excess()
        self.assertEqual(excess.get("de", {}).get("63"), 13.0)

    def test_balance_lo_branch(self):
        # Lô giữ 50%, trần nhánh 6đ
        # Đánh 10đ -> 50% là 5đ <= 6đ -> giữ 5đ, thừa 5đ chuyển đi
        parsed = parse_bet_message("lo 12x10")
        self.balancer.add_bets(parsed)
        excess = self.balancer.calculate_excess()
        self.assertEqual(excess.get("lo", {}).get("12"), 5.0)


if __name__ == "__main__":
    unittest.main()
