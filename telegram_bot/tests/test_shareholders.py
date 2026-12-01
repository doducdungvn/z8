# -*- coding: utf-8 -*-
import unittest
import sys
import os
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from lottery_engine import (
    calculate_shareholder_accounting,
    format_shareholder_report,
)
from telegram_service import TelegramBotService


class TestShareholders(unittest.TestCase):
    def test_normalize_shareholders(self):
        raw = [
            {"chat_id": " @codong1 ", "name": "Anh Hùng", "percent": 30},
            {"chat_id": "@CODONG1", "name": "Trùng", "percent": 10},
            {"chat_id": "123456", "name": "Chị Lan", "percent": 150},
            {"chat_id": "", "name": "Rỗng", "percent": 20},
            {"chat_id": "999", "name": "Âm", "percent": -5},
        ]
        norm = TelegramBotService.normalize_shareholders(raw)
        self.assertEqual(len(norm), 3)
        self.assertEqual(norm[0]["chat_id"], "@codong1")
        self.assertEqual(norm[0]["percent"], 30.0)
        self.assertEqual(norm[1]["percent"], 100.0)
        self.assertEqual(norm[2]["percent"], 0.0)

    def test_shareholder_accounting_profit(self):
        giulai = {
            "deXac": 1000, "deWinXac": 0, "deNet": 720,
            "loXac": 100, "loWinXac": 0, "loNet": 2180,
            "baCangXac": 0, "baCangWinXac": 0, "baCangNet": 0,
            "xienXac": 0, "xienWinXac": 0, "xienNet": 0,
            "totalVon": 2900, "totalTrung": 0, "totalNet": 2900,
        }
        sh = calculate_shareholder_accounting(giulai, 30)
        self.assertAlmostEqual(sh["shareNet"], 870.0)
        self.assertAlmostEqual(sh["shareVon"], 870.0)

        rep = format_shareholder_report({"giulai": giulai, "date": "01/12/2026"}, "Anh Hùng", 30)
        self.assertIn("CHỐT CỔ ĐÔNG (30%)", rep)
        self.assertIn("Anh Hùng", rep)
        self.assertIn("Lời (Nhận về): 870", rep)

    def test_shareholder_accounting_loss(self):
        giulai = {
            "deXac": 100, "deWinXac": 100, "deNet": -6928,
            "loXac": 0, "loWinXac": 0, "loNet": 0,
            "baCangXac": 0, "baCangWinXac": 0, "baCangNet": 0,
            "xienXac": 0, "xienWinXac": 0, "xienNet": 0,
            "totalVon": 72, "totalTrung": 7000, "totalNet": -6928,
        }
        sh = calculate_shareholder_accounting(giulai, 25)
        self.assertAlmostEqual(sh["shareNet"], -1732.0)

        rep = format_shareholder_report({"giulai": giulai, "date": "01/12/2026"}, "Chị Lan", 25)
        self.assertIn("CHỐT CỔ ĐÔNG (25%)", rep)
        self.assertIn("Lỗ (Bù thêm): 1.732", rep)

    def test_notify_shareholders_retained(self):
        svc = TelegramBotService.__new__(TelegramBotService)
        svc.config = {
            "shareholders": [
                {"chat_id": "111", "name": "CĐ1", "percent": 30},
                {"chat_id": "222", "name": "CĐ2", "percent": 20},
            ]
        }
        svc.shareholder_msg_counter = 0
        sent_calls = []

        def fake_send(recipient, text, track_for_cleanup=False, tag="outgoing", **kwargs):
            sent_calls.append((recipient, text, tag))
            return True, ""

        svc.send_telegram_message = fake_send
        svc.log = lambda *args, **kwargs: None

        # Không gửi khi chuyển 100%
        self.assertEqual(svc.notify_shareholders_retained("Không ôm (Chuyển 100%)"), 0)
        self.assertEqual(len(sent_calls), 0)

        # Gửi khi có số giữ lại
        cnt = svc.notify_shareholders_retained("Đề 36.63x14\nLô 12x5")
        self.assertEqual(cnt, 2)
        self.assertEqual(len(sent_calls), 2)
        self.assertEqual(sent_calls[0][0], "111")
        self.assertIn("GIỮ LẠI TIN #1", sent_calls[0][1])
        self.assertIn("30%", sent_calls[0][1])
        self.assertIn("Đề 36.63x14", sent_calls[0][1])
        self.assertEqual(sent_calls[1][0], "222")
        self.assertIn("20%", sent_calls[1][1])

    def test_cleanup_old_history_removes_old_chat_conversations(self):
        import time
        svc = TelegramBotService.__new__(TelegramBotService)
        svc.config = {"history_retention_hours": 24.0}
        svc.client_bets = {}
        svc.pending_bets = []
        now = time.time()
        svc.chat_conversations = {
            "6569119253": {
                "name": "Pl",
                "messages": [
                    {"text": "Tin cũ 15/11", "ts": now - 48 * 3600},
                    {"text": "Tin mới 1h trước", "ts": now - 1 * 3600},
                ]
            }
        }
        saved = []
        svc.save_chat_conversations = lambda: saved.append(True)
        svc.save_client_bets = lambda: None
        svc.save_pending_bets = lambda: None
        svc.log = lambda *args, **kwargs: None

        res = svc.cleanup_old_history(hours=24.0)
        self.assertEqual(res["deleted_chats"], 1)
        self.assertEqual(len(svc.chat_conversations["6569119253"]["messages"]), 1)
        self.assertEqual(svc.chat_conversations["6569119253"]["messages"][0]["text"], "Tin mới 1h trước")
        self.assertTrue(len(saved) == 1)


if __name__ == "__main__":
    unittest.main()
