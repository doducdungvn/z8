import os
import sys
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
import telegram_service as ts_mod
from lottery_engine import render_xsmb_image
from telegram_service import TelegramBotService


def _fake_kqxs(date_str="09/12/2026", is_complete=True):
    prizes = [
        "72985",
        "54608",
        "25935", "04969",
        "85018", "99695", "69731", "31307", "82269", "11543",
        "3633", "1746", "0627", "9904",
        "9719", "1066", "1156", "1553", "6998", "9535",
        "704", "026", "911",
        "18", "73", "26", "32",
    ]
    return {
        "success": True,
        "date": date_str,
        "is_complete": is_complete,
        "special_prize": "72985",
        "special_last2": "85",
        "special_last3": "985",
        "prizes": prizes,
        "all_last2": [p[-2:] for p in prizes],
    }


class TestAutoNotifyKqxsOwner(unittest.TestCase):
    def _make_service(self, auto_notify=True, owner_cid="999888777", recipients=None):
        svc = TelegramBotService.__new__(TelegramBotService)
        svc.config = {
            "auto_notify_kqxs_owner": auto_notify,
            "kqxs_notify_recipients": recipients if recipients is not None else [],
            "auto_fetch_kqxs_daily": True,
            "owner_chat_id": owner_cid,
        }
        svc.client_bets = {}
        svc.balancer = MagicMock(de_sums={}, lo_sums={}, bacang_sums={}, xien_bets=[])
        svc.last_daily_report_date = None
        svc.last_kqxs_notified_date = ""
        svc._last_kqxs_check_ts = 0
        svc.cached_kqxs = None
        svc.log = MagicMock()
        svc.get_owner_chat_id = MagicMock(return_value=owner_cid)
        svc.send_telegram_message = MagicMock(return_value=(True, ""))
        svc.send_telegram_photo = MagicMock(return_value=(True, ""))
        svc.settle_all = MagicMock()
        svc._reset_after_settle = MagicMock()
        return svc

    def test_render_xsmb_image_returns_valid_png(self):
        kq = _fake_kqxs("08/12/2026", is_complete=True)
        img_bytes = render_xsmb_image(kq)
        self.assertTrue(len(img_bytes) > 1000)
        self.assertTrue(img_bytes.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_sends_photo_to_custom_recipients_list_once_per_day(self):
        svc = self._make_service(
            auto_notify=True,
            owner_cid="999888777",
            recipients=["111222", "@khachA", "zalo:555666", "111222"],  # có trùng lặp
        )
        fake_now = datetime(2026, 12, 9, 18, 31, 0)
        kq = _fake_kqxs("09/12/2026", is_complete=True)

        with patch.object(ts_mod, "now_vn", return_value=fake_now), \
             patch.object(ts_mod, "fetch_xsmb", return_value=kq) as mock_fetch:
            svc.check_daily_schedule()
            self.assertEqual(mock_fetch.call_count, 1)
            # Phải gửi đúng 3 người nhận duy nhất (không gửi cho owner vì đã chọn danh sách riêng)
            self.assertEqual(svc.send_telegram_photo.call_count, 3)
            sent_targets = [c.args[0] for c in svc.send_telegram_photo.call_args_list]
            self.assertEqual(sent_targets, ["111222", "@khachA", "zalo:555666"])
            for c in svc.send_telegram_photo.call_args_list:
                self.assertTrue(c.args[1].startswith(b"\x89PNG"))
                self.assertIn("72985", c.kwargs.get("caption", ""))
                self.assertEqual(c.kwargs.get("tag"), "daily_kqxs")
                self.assertTrue(c.kwargs.get("force"))
            self.assertEqual(svc.last_kqxs_notified_date, "09/12/2026")
            svc.settle_all.assert_not_called()

            # Gọi lại trong cùng ngày -> không gửi trùng
            svc._last_kqxs_check_ts = 0
            svc.check_daily_schedule()
            self.assertEqual(mock_fetch.call_count, 1)
            self.assertEqual(svc.send_telegram_photo.call_count, 3)

    def test_empty_recipients_falls_back_to_owner(self):
        svc = self._make_service(auto_notify=True, owner_cid="999888777", recipients=[])
        fake_now = datetime(2026, 12, 9, 18, 31, 0)
        kq = _fake_kqxs("09/12/2026", is_complete=True)

        with patch.object(ts_mod, "now_vn", return_value=fake_now), \
             patch.object(ts_mod, "fetch_xsmb", return_value=kq):
            svc.check_daily_schedule()
            self.assertEqual(svc.send_telegram_photo.call_count, 1)
            self.assertEqual(svc.send_telegram_photo.call_args.args[0], "999888777")

    def test_disabled_does_not_fetch_or_send_when_no_bets(self):
        svc = self._make_service(auto_notify=False, owner_cid="999888777", recipients=["111"])
        fake_now = datetime(2026, 12, 9, 18, 36, 0)

        with patch.object(ts_mod, "now_vn", return_value=fake_now), \
             patch.object(ts_mod, "fetch_xsmb") as mock_fetch:
            svc.check_daily_schedule()
            mock_fetch.assert_not_called()
            svc.send_telegram_photo.assert_not_called()

    def test_incomplete_or_wrong_date_kqxs_does_not_mark_notified(self):
        svc = self._make_service(auto_notify=True, owner_cid="999888777", recipients=["111"])
        fake_now = datetime(2026, 12, 9, 18, 31, 0)
        old_kq = _fake_kqxs("08/12/2026", is_complete=True)

        with patch.object(ts_mod, "now_vn", return_value=fake_now), \
             patch.object(ts_mod, "fetch_xsmb", return_value=old_kq):
            svc.check_daily_schedule()
            svc.send_telegram_photo.assert_not_called()
            self.assertEqual(svc.last_kqxs_notified_date, "")


if __name__ == "__main__":
    unittest.main()
