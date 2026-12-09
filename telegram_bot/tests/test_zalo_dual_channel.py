# -*- coding: utf-8 -*-
import unittest
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from zalo_connector import (
    is_zalo_target,
    parse_zalo_target,
    format_zalo_chat_id,
    strip_html_for_zalo,
)
from telegram_service import TelegramBotService
from balancer import BoardBalancer


class TestZaloDualChannel(unittest.TestCase):
    def test_zalo_address_helpers(self):
        self.assertTrue(is_zalo_target("zalo:123456"))
        self.assertTrue(is_zalo_target("zalog:987654"))
        self.assertFalse(is_zalo_target("7715286942"))
        self.assertFalse(is_zalo_target("@congty987"))

        self.assertEqual(parse_zalo_target("zalo:123456"), ("123456", "user"))
        self.assertEqual(parse_zalo_target("zalog:987654"), ("987654", "group"))
        self.assertEqual(format_zalo_chat_id("123456", "user"), "zalo:123456")
        self.assertEqual(format_zalo_chat_id("987654", "group"), "zalog:987654")

        plain = strip_html_for_zalo("<b>Ok tin 1</b><br><code>Đề 36x100</code>")
        self.assertEqual(plain, "Ok tin 1\nĐề 36x100")

    def test_dual_channel_zalo_client_to_telegram_contractor_and_vice_versa(self):
        svc = TelegramBotService.__new__(TelegramBotService)
        svc.config = {
            "bot_token": "FAKE_TG_TOKEN",
            "bot_mode": "auto",
            "mode": "instant",
            "zalo_enabled": True,
            "allowed_senders": ["*"],
            "target_recipient": "zalog:555001",  # Chủ thầu là Nhóm Zalo!
            "owner_chat_id": "100001",
            "auto_reply_client": True,
            "auto_forward_excess": True,
            "check_recipient_ack": False,
            "shareholders": [
                {"chat_id": "zalo:200001", "name": "CĐ Zalo", "percent": 30.0},
                {"chat_id": "200002", "name": "CĐ Tele", "percent": 20.0},
            ],
            "retain_config": {
                "retain_type": "percentage",
                "retain_de": 60, "retain_lo": 50, "retain_3c": 0, "retain_x": 0,
                "retain_use_branch": False, "branch_de": 0, "branch_lo": 0, "branch_3c": 0, "branch_x": 0
            },
            "price_config": {
                "thau": {"de_comm": 0.72, "de_payout": 70, "lo_cost": 21.8, "lo_payout": 80, "c3_comm": 0.7, "c3_payout": 400, "c3_apma": 0, "xien_comm": 1.0, "x2_payout": 10, "x3_payout": 40, "x4_payout": 100},
                "chuyen": {"de_comm": 0.72, "de_payout": 70, "lo_cost": 21.8, "lo_payout": 80, "c3_comm": 0.7, "c3_payout": 400, "c3_apma": 0, "xien_comm": 1.0, "x2_payout": 10, "x3_payout": 40, "x4_payout": 100},
            },
            "cutoff_config": {"de_enabled": False, "lo_enabled": False, "admin_bypass": True},
        }
        svc.balancer = BoardBalancer(svc.config["retain_config"])
        svc.client_bets = {}
        svc.known_users = {}
        svc.tracked_messages = []
        svc.pending_bets = []
        svc.chat_conversations = {}
        svc.pending_client_receipts = []
        svc.pending_recipient_acks = None
        svc.client_msg_counters = {}
        svc.shareholder_msg_counter = 0
        svc.is_running = True
        svc.is_settled_today = False
        svc.last_daily_report_date = ""
        svc.last_bet_timestamp = None
        svc.cached_kqxs = None
        svc.stats = {"messages_received": 0, "transfers_sent": 0, "bot_info": {"username": "zlobot"}}

        zalo_sent = []
        tg_sent = []

        class FakeZalo:
            def send_message(self, recipient, text):
                zalo_sent.append((recipient, strip_html_for_zalo(text)))
                return True, ""

        svc.zalo = FakeZalo()
        svc.save_client_bets = lambda: None
        svc.save_pending_bets = lambda: None
        svc.save_known_users = lambda: None
        svc.save_chat_conversations = lambda: None
        svc.save_tracked_messages = lambda: None
        svc.save_config = lambda *a, **kw: None
        svc.log = lambda *a, **kw: None
        svc.record_chat_message = lambda *a, **kw: None

        # Monkeypatch requests.post inside telegram_service for Telegram sends
        import telegram_service as ts_mod
        orig_post = ts_mod.requests.post

        class FakeResp:
            def json(self):
                return {"ok": True, "result": {"message_id": 1, "chat": {"id": 1}}}

        def fake_post(url, json=None, **kw):
            if "sendMessage" in url and json:
                tg_sent.append((str(json["chat_id"]), json["text"]))
            return FakeResp()

        ts_mod.requests.post = fake_post
        try:
            # 1. Khách Zalo gửi cược Đề 36x100
            r1 = svc.handle_zalo_incoming({
                "thread_id": "888001",
                "thread_type": "user",
                "sender_uid": "888001",
                "sender_name": "Khách Zalo A",
                "message_id": "z1",
                "text": "de 36x100",
            })
            self.assertTrue(r1.get("success"))
            # Chủ thầu nhóm Zalo nhận 36x40
            self.assertTrue(any(r == "zalog:555001" and "36x40" in t for r, t in zalo_sent))
            # Khách Zalo nhận Ok tin 1 qua Zalo
            self.assertTrue(any(r == "zalo:888001" and "Ok tin 1" in t for r, t in zalo_sent))
            # Cổ đông Zalo nhận giữ lại qua Zalo, Cổ đông Tele nhận qua Telegram!
            self.assertTrue(any(r == "zalo:200001" and "36x60" in t for r, t in zalo_sent))
            self.assertTrue(any(r == "200002" and "36x60" in t for r, t in tg_sent))

            # 2. Khách Telegram gửi cược Lô 12x20 -> Chủ thầu nhóm Zalo nhận 12x10!
            zalo_sent.clear()
            tg_sent.clear()
            svc.handle_incoming_message({
                "message_id": 202,
                "chat": {"id": 777001, "first_name": "Khách Tele B", "username": "khachtele"},
                "from": {"id": 777001, "first_name": "Khách Tele B", "username": "khachtele"},
                "text": "lo 12x20",
            })
            self.assertTrue(any(r == "zalog:555001" and "12x10" in t for r, t in zalo_sent))
            self.assertTrue(any(r == "777001" and "Ok tin 1" in t for r, t in tg_sent))
        finally:
            ts_mod.requests.post = orig_post

    def test_zalo_self_sync_and_media_and_dedup_and_tg_business(self):
        from unittest.mock import MagicMock

        svc = TelegramBotService.__new__(TelegramBotService)
        svc.config = {
            "zalo_enabled": True,
            "owner_chat_id": "100001",
            "target_recipient": "777",
            "authenticated_admins": [],
        }
        svc.client_bets = {}
        svc.known_users = {}
        svc.chat_conversations = {}
        svc.save_known_users = MagicMock()
        svc.save_chat_conversations = MagicMock()
        svc.log = MagicMock()
        svc.handle_incoming_message = MagicMock()

        # 1. handle_zalo_incoming with is_self=True records 'out' with zalo_self_sync & peer_name, does NOT invoke handle_incoming_message
        res_self = svc.handle_zalo_incoming({
            "is_self": True,
            "is_media": False,
            "thread_id": "2083944346266240007",
            "thread_type": "user",
            "sender_uid": "846732186359380012",
            "sender_name": "Đức Dũng",
            "peer_name": "Tùng Chạy",
            "text": "de 88x10",  # even if it looks like a bet, self-sync must NOT parse!
        })
        self.assertTrue(res_self.get("synced_self"))
        svc.handle_incoming_message.assert_not_called()
        conv = svc.chat_conversations.get("zalo:2083944346266240007")
        self.assertIsNotNone(conv)
        self.assertEqual(conv["name"], "[Zalo] Tùng Chạy")
        self.assertEqual(conv["username"], "")
        self.assertEqual(len(conv["messages"]), 1)
        self.assertEqual(conv["messages"][0]["direction"], "out")
        self.assertEqual(conv["messages"][0]["tag"], "zalo_self_sync")
        self.assertIn("Đức Dũng", conv["messages"][0]["sender_name"])

        # 2. Outgoing dedup skips identical 'out' text within 12s
        svc.record_chat_message("zalo:2083944346266240007", "out", "de 88x10", sender_name="🤖 Bot", tag="outgoing")
        self.assertEqual(len(conv["messages"]), 1)

        # 3. handle_zalo_incoming with is_media=True records placeholder without handle_incoming_message
        res_media = svc.handle_zalo_incoming({
            "is_self": False,
            "is_media": True,
            "thread_id": "2083944346266240007",
            "thread_type": "user",
            "sender_uid": "2083944346266240007",
            "sender_name": "Tùng Chạy",
            "peer_name": "Tùng Chạy",
            "text": "[Ảnh Zalo]",
        })
        self.assertTrue(res_media.get("media_only"))
        svc.handle_incoming_message.assert_not_called()
        self.assertEqual(len(conv["messages"]), 2)
        self.assertEqual(conv["messages"][1]["direction"], "in")
        self.assertEqual(conv["messages"][1]["text"], "[Ảnh Zalo]")

        # 4. Normal incoming Zalo text does NOT set username to zalo:...
        svc.handle_zalo_incoming({
            "is_self": False,
            "is_media": False,
            "thread_id": "2083944346266240007",
            "thread_type": "user",
            "sender_uid": "2083944346266240007",
            "sender_name": "Tùng Chạy",
            "peer_name": "Tùng Chạy",
            "text": "Ok anh",
        })
        svc.handle_incoming_message.assert_called_once()
        norm = svc.handle_incoming_message.call_args.args[0]
        self.assertEqual(norm["chat"]["username"], "")
        self.assertEqual(norm["from"]["username"], "")

        # 5. Telegram Business owner reply (from.id != chat.id) records out with tg_self_sync without handle_incoming_message
        svc.handle_incoming_message.reset_mock()
        svc.handle_telegram_business_message({
            "chat": {"id": 555123, "first_name": "Khách", "last_name": "VIP", "username": "khachvip"},
            "from": {"id": 100001, "first_name": "Chủ Bảng"},
            "text": "Chốt nhé em",
        })
        svc.handle_incoming_message.assert_not_called()
        tg_conv = svc.chat_conversations.get("555123")
        self.assertIsNotNone(tg_conv)
        self.assertEqual(tg_conv["name"], "Khách VIP")
        self.assertEqual(tg_conv["messages"][0]["direction"], "out")
        self.assertEqual(tg_conv["messages"][0]["tag"], "tg_self_sync")
        self.assertIn("Chủ Bảng", tg_conv["messages"][0]["sender_name"])


if __name__ == "__main__":
    unittest.main()
