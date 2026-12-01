# -*- coding: utf-8 -*-
import unittest
import sys
import os
import tempfile
import shutil

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from auth import generate_admin_token, verify_admin_auth
from storage import atomic_write_json, load_json_safe


class TestAuthAndStorage(unittest.TestCase):
    def test_auth_token_verify(self):
        pwd = "SecretPassword123"
        # 1. So khớp mật khẩu trực tiếp
        self.assertTrue(verify_admin_auth(pwd, pwd))
        self.assertFalse(verify_admin_auth("WrongPass", pwd))

        # 2. Sinh token và so khớp token
        token = generate_admin_token(pwd)
        self.assertTrue(token.startswith("z8tk_"))
        self.assertTrue(verify_admin_auth(token, pwd))
        self.assertFalse(verify_admin_auth(token, "OtherPass"))

    def test_atomic_write_and_recovery(self):
        tmp_dir = tempfile.mkdtemp()
        test_file = os.path.join(tmp_dir, "test_data.json")
        try:
            data = {"version": 1, "items": ["a", "b", "c"]}
            atomic_write_json(test_file, data, make_backup=True)

            # Đọc lại an toàn
            loaded = load_json_safe(test_file)
            self.assertEqual(loaded, data)

            # Cập nhật lần 2 -> sinh backup
            data2 = {"version": 2, "items": ["x", "y"]}
            atomic_write_json(test_file, data2, make_backup=True)

            loaded2 = load_json_safe(test_file)
            self.assertEqual(loaded2, data2)

            # Kiểm tra xem có file backup trong thư mục backups không
            backup_dir = os.path.join(tmp_dir, "backups")
            self.assertTrue(os.path.exists(backup_dir))
            b_files = os.listdir(backup_dir)
            self.assertTrue(len(b_files) > 0)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
