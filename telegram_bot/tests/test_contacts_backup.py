import json
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
import app as app_mod
import telegram_service as ts_mod
from telegram_service import TelegramBotService


class TestContactsBackupAndRestore(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.orig_known = ts_mod.KNOWN_USERS_PATH
        self.orig_cache = ts_mod.ZALO_CONTACTS_CACHE_PATH
        self.orig_cfg = ts_mod.CONFIG_PATH
        ts_mod.KNOWN_USERS_PATH = os.path.join(self.tmp_dir.name, "known_users.json")
        ts_mod.ZALO_CONTACTS_CACHE_PATH = os.path.join(self.tmp_dir.name, "zalo_contacts_cache.json")
        ts_mod.CONFIG_PATH = os.path.join(self.tmp_dir.name, "config.json")

    def tearDown(self):
        ts_mod.KNOWN_USERS_PATH = self.orig_known
        ts_mod.ZALO_CONTACTS_CACHE_PATH = self.orig_cache
        ts_mod.CONFIG_PATH = self.orig_cfg
        self.tmp_dir.cleanup()

    def _make_svc(self, live_contacts=None):
        svc = TelegramBotService.__new__(TelegramBotService)
        svc.config = {
            "admin_password": "secret",
            "kqxs_notify_recipients": ["1023927138", "zalog:7299589939834805153"],
            "retain_config": {},
        }
        svc.known_users = {
            "1023927138": {"user_id": "1023927138", "chat_id": 1023927138, "username": "Zeng86", "first_name": "Zeng", "updated_at": "01:00 09/12"}
        }
        svc.chat_conversations = {}
        svc.log = MagicMock()
        svc.zalo = MagicMock()
        if live_contacts is not None:
            svc.zalo.get_contacts.return_value = live_contacts
        else:
            svc.zalo.get_contacts.return_value = {"success": False, "error": "Zalo chưa kết nối", "friends": [], "groups": []}
        return svc

    def test_export_and_import_full_backup_and_fallback_cache(self):
        live = {
            "success": True,
            "self": {"id": "zalo:8467", "uid": "8467", "name": "Đức Dũng", "type": "self"},
            "friends": [{"id": "zalo:2083", "uid": "2083", "name": "Tùng Chạy", "type": "user"}],
            "groups": [{"id": "zalog:7299589939834805153", "uid": "7299589939834805153", "name": "Tổ 6 - CN BẮC NAM ĐỊNH", "type": "group"}],
        }
        svc = self._make_svc(live_contacts=live)
        svc.save_known_users()
        svc.save_config(svc.config)

        exported = svc.export_contacts_backup()
        self.assertTrue(exported["success"])
        self.assertEqual(exported["format"], "z8_contacts_backup")
        self.assertIn("1023927138", exported["telegram_contacts"])
        self.assertEqual(len(exported["zalo_contacts"]["friends"]), 1)
        self.assertEqual(len(exported["zalo_contacts"]["groups"]), 1)
        self.assertEqual(exported["kqxs_notify_recipients"], ["1023927138", "zalog:7299589939834805153"])
        self.assertEqual(exported["kqxs_recipients_detail"][1]["name"], "Tổ 6 - CN BẮC NAM ĐỊNH")

        # Simulate fresh server with disconnected Zalo & wiped known_users/cache
        svc2 = self._make_svc(live_contacts={"success": False, "error": "Disconnected", "friends": [], "groups": []})
        svc2.known_users = {}
        svc2.config["kqxs_notify_recipients"] = []
        ts_mod.atomic_write_json(ts_mod.ZALO_CONTACTS_CACHE_PATH, {"self": None, "friends": [], "groups": []}, make_backup=False)
        ts_mod.atomic_write_json(ts_mod.KNOWN_USERS_PATH, {}, make_backup=False)

        imp = svc2.import_contacts_backup(exported)
        self.assertTrue(imp["success"])
        self.assertEqual(imp["telegram_imported"], 1)
        self.assertEqual(imp["zalo_friends_total"], 1)
        self.assertEqual(imp["zalo_groups_total"], 1)
        self.assertTrue(imp["kqxs_restored"])
        self.assertEqual(svc2.config["kqxs_notify_recipients"], ["1023927138", "zalog:7299589939834805153"])

        # Even while Zalo Web is NOT connected, get_merged_zalo_contacts returns restored cache!
        merged = svc2.get_merged_zalo_contacts(prefer_live=True)
        self.assertTrue(merged["success"])
        self.assertTrue(merged["from_cache"])
        self.assertEqual(merged["friends"][0]["name"], "Tùng Chạy")
        self.assertEqual(merged["groups"][0]["name"], "Tổ 6 - CN BẮC NAM ĐỊNH")

    def test_flask_export_and_import_routes_with_admin_auth(self):
        client = app_mod.app.test_client()
        pw = app_mod.bot_service.config.get("admin_password", "123456")
        sample_backup = {
            "format": "z8_contacts_backup",
            "telegram_contacts": {"111": {"user_id": "111", "chat_id": 111, "username": "u1", "first_name": "U1"}},
            "zalo_contacts": {"friends": [{"id": "zalo:999", "uid": "999", "name": "Bạn Zalo", "type": "user"}], "groups": []},
            "kqxs_notify_recipients": ["111", "zalo:999"],
        }

        with patch.object(app_mod.bot_service, "export_contacts_backup", return_value={"success": True, **sample_backup}) as mock_exp, \
             patch.object(app_mod.bot_service, "import_contacts_backup", return_value={"success": True, "telegram_imported": 1, "telegram_total": 1, "zalo_friends_total": 1, "zalo_groups_total": 0, "kqxs_notify_recipients": ["111", "zalo:999"], "kqxs_restored": True}) as mock_imp:
            r1 = client.post("/api/bot/contacts/export", json={"kqxs_notify_recipients": ["111"]}, headers={"X-Admin-Password": pw})
            self.assertEqual(r1.status_code, 200)
            mock_exp.assert_called_once()

            r2 = client.post("/api/bot/contacts/import", json={"backup": sample_backup}, headers={"X-Admin-Password": pw})
            self.assertEqual(r2.status_code, 200)
            self.assertTrue(json.loads(r2.get_data(as_text=True))["kqxs_restored"])
            mock_imp.assert_called_once()


if __name__ == "__main__":
    unittest.main()
