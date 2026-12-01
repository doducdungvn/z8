# -*- coding: utf-8 -*-
"""
Module storage.py:
- Ghi file JSON theo cơ chế Atomic (Nguyên tử): ghi ra file .tmp rồi os.replace để chống hỏng file khi mất điện/crash đột ngột.
- Tự động sao lưu (Auto Backup) định kỳ hoặc trước mỗi lần ghi đè vào thư mục backups/.
- Tự động xoay vòng (rotate) bản sao lưu để tiết kiệm dung lượng ổ cứng.
"""

import os
import json
import shutil
import tempfile
from datetime import datetime


def atomic_write_json(file_path, data, indent=2, encoding="utf-8", make_backup=True):
    """
    Ghi dữ liệu JSON an toàn tuyệt đối:
    1. Backup file cũ sang thư mục backups/ nếu make_backup=True
    2. Ghi ra file .tmp trong cùng thư mục
    3. fsync để đảm bảo dữ liệu ghi hẳn vào đĩa cứng
    4. os.replace thay thế nguyên tử file đích
    """
    abs_path = os.path.abspath(file_path)
    dir_name = os.path.dirname(abs_path)
    if dir_name and not os.path.exists(dir_name):
        os.makedirs(dir_name, exist_ok=True)

    if make_backup and os.path.exists(abs_path) and os.path.getsize(abs_path) > 0:
        try:
            backup_file(abs_path)
        except Exception:
            pass

    # Ghi ra file tạm cùng thư mục để đảm bảo cùng phân vùng đĩa (drive)
    fd, tmp_path = tempfile.mkstemp(dir=dir_name, prefix=".tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding=encoding) as f:
            json.dump(data, f, ensure_ascii=False, indent=indent)
            f.flush()
            os.fsync(f.fileno())

        # os.replace là atomic trên Windows (NTFS) và Linux
        os.replace(tmp_path, abs_path)
        return True
    except Exception as e:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass
        raise e


def backup_file(file_path, backup_subfolder="backups", max_backups=20):
    """
    Sao lưu 1 file vào thư mục con backups/ kèm timestamp,
    và tự dọn bớt các bản backup cũ vượt quá max_backups.
    """
    abs_path = os.path.abspath(file_path)
    if not os.path.exists(abs_path):
        return None

    dir_name = os.path.dirname(abs_path)
    backup_dir = os.path.join(dir_name, backup_subfolder)
    os.makedirs(backup_dir, exist_ok=True)

    base_name = os.path.basename(abs_path)
    name, ext = os.path.splitext(base_name)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_filename = f"{name}.{timestamp}{ext}.bak"
    backup_path = os.path.join(backup_dir, backup_filename)

    shutil.copy2(abs_path, backup_path)

    # Dọn dẹp bản backup cũ vượt quá giới hạn
    try:
        files = [
            os.path.join(backup_dir, f)
            for f in os.listdir(backup_dir)
            if f.startswith(name + ".") and f.endswith(".bak")
        ]
        if len(files) > max_backups:
            files.sort(key=lambda x: os.path.getmtime(x))
            for old_file in files[:-max_backups]:
                try:
                    os.remove(old_file)
                except Exception:
                    pass
    except Exception:
        pass

    return backup_path


def load_json_safe(file_path, default=None, encoding="utf-8"):
    """
    Đọc file JSON an toàn, nếu file hỏng hoặc không tồn tại sẽ trả về default.
    Nếu file chính hỏng, tự tìm bản backup gần nhất để phục hồi.
    """
    if default is None:
        default = {}

    abs_path = os.path.abspath(file_path)
    if not os.path.exists(abs_path):
        return default

    try:
        with open(abs_path, "r", encoding=encoding) as f:
            return json.load(f)
    except Exception as e:
        # Thử tìm bản backup gần nhất để phục hồi
        dir_name = os.path.dirname(abs_path)
        base_name = os.path.basename(abs_path)
        name, ext = os.path.splitext(base_name)
        backup_dir = os.path.join(dir_name, "backups")

        if os.path.exists(backup_dir):
            candidates = [
                os.path.join(backup_dir, f)
                for f in os.listdir(backup_dir)
                if f.startswith(name + ".") and f.endswith(".bak")
            ]
            if candidates:
                candidates.sort(key=lambda x: os.path.getmtime(x), reverse=True)
                for b_file in candidates:
                    try:
                        with open(b_file, "r", encoding=encoding) as bf:
                            recovered = json.load(bf)
                            print(f"[RECOVERY] Đã phục hồi dữ liệu {base_name} từ backup {b_file}")
                            return recovered
                    except Exception:
                        continue

        return default
