# -*- coding: utf-8 -*-
"""
================================================================================
  ☆ Z8™ BOT CONTROLLER - PHẦN MỀM ĐIỀU HÀNH & QUẢN TRỊ TELEGRAM BOT CHUYÊN NGHIỆP ☆
================================================================================
Ứng dụng Desktop Native (Microsoft Edge WebView2 Engine):
- Đưa 100% toàn bộ giao diện quản trị Bot chuyên nghiệp vào phần mềm máy tính
- Tự động chạy Backend Python ngầm (Port 5005) không hiện cửa sổ đen DOS
- Thu nhỏ xuống khay hệ thống (System Tray cạnh đồng hồ Windows)
- Bấm [X] tự động ẩn xuống khay, duy trì Bot hoạt động 24/7
- Khóa Độc Quyền (Single Instance Mutex): Chỉ cho phép mở 1 cửa sổ duy nhất
"""

import sys
import os
import time
import shutil
import subprocess
import threading
import webbrowser
import winreg
import ctypes
from ctypes import wintypes

# ==================== SINGLE INSTANCE MUTEX ====================
MUTEX_NAME = "Global\\Z8_Bot_Controller_WebView_Mutex"
kernel32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32

mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
    hwnd = user32.FindWindowW(None, "☆ Z8™ - TRUNG TÂM ĐIỀU HÀNH TELEGRAM BOT ☆")
    if hwnd:
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
    sys.exit(0)

# Tự động ẩn console nếu có
try:
    chwnd = kernel32.GetConsoleWindow()
    if chwnd:
        user32.ShowWindow(chwnd, 0)
except Exception:
    pass

from PIL import Image, ImageDraw
import pystray
import requests
import webview

# Xác định đường dẫn
if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

LK_DIR = os.path.abspath(os.path.join(BASE_DIR, "..")) if os.path.basename(BASE_DIR).lower() == "tool" else BASE_DIR
BOT_DIR = os.path.join(LK_DIR, "telegram_bot")
APP_PY_PATH = os.path.join(BOT_DIR, "app.py")
REG_APP_KEY = "Z8_Telegram_Bot_Tool"

LOCAL_API = "http://127.0.0.1:5005"
APP_URL = "http://localhost/lk/index.html#bot"
FALLBACK_LOCAL_URL = f"file:///{os.path.join(LK_DIR, 'index.html').replace(os.sep, '/')}#bot"


def find_system_python():
    """Tìm đúng đường dẫn python.exe trên Windows"""
    which_py = shutil.which("python")
    if which_py and os.path.exists(which_py) and not which_py.lower().endswith(".exe"):
        return which_py

    user_prof = os.environ.get("USERPROFILE", "")
    candidates = [
        os.path.join(user_prof, r"AppData\Local\Programs\Python\Python313\python.exe"),
        os.path.join(user_prof, r"AppData\Local\Programs\Python\Python312\python.exe"),
        os.path.join(user_prof, r"AppData\Local\Programs\Python\Python311\python.exe"),
        os.path.join(user_prof, r"AppData\Local\Programs\Python\Python310\python.exe"),
        r"C:\Python313\python.exe",
        r"C:\Python312\python.exe",
        r"C:\Program Files\Python313\python.exe",
        r"C:\Program Files\Python312\python.exe"
    ]
    for c in candidates:
        if os.path.exists(c):
            return c

    return "python"


def start_backend_if_needed():
    """Khởi động backend app.py ngầm nếu chưa chạy"""
    try:
        r = requests.get(f"{LOCAL_API}/api/bot/status", timeout=1)
        if r.status_code == 200:
            return None
    except Exception:
        pass

    if os.path.exists(APP_PY_PATH):
        py_bin = find_system_python()
        flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
        try:
            return subprocess.Popen([py_bin, APP_PY_PATH], cwd=BOT_DIR, creationflags=flags)
        except Exception:
            pass
    return None


def create_tray_icon():
    img = Image.new('RGBA', (64, 64), color=(0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, 60, 60), fill='#0284c7', outline='#0369a1', width=3)
    d.polygon([(18, 16), (46, 16), (22, 48), (46, 48), (46, 42), (28, 42), (44, 22), (44, 16)], fill='white')
    d.ellipse((38, 22, 46, 30), fill='#38bdf8')
    return img


class Z8DesktopController:
    def __init__(self):
        self.window = None
        self.tray = None
        self.backend_proc = start_backend_if_needed()
        self.is_exiting = False

    def on_window_closing(self):
        """Bấm nút X -> Tự ẩn xuống khay thay vì tắt hẳn phần mềm"""
        if self.window and not self.is_exiting:
            self.window.hide()
            return False  # Ngăn chặn đóng cửa sổ
        return True

    def show_window(self):
        if self.window:
            self.window.show()
            self.window.restore()

    def reload_page(self):
        if self.window:
            self.window.load_url(APP_URL)

    def open_in_external_browser(self):
        webbrowser.open(APP_URL)

    def restart_backend(self):
        try:
            requests.post(f"{LOCAL_API}/api/bot/stop", timeout=2)
        except Exception:
            pass
        if self.backend_proc:
            try:
                self.backend_proc.terminate()
            except Exception:
                pass
        time.sleep(1)
        self.backend_proc = start_backend_if_needed()
        self.reload_page()

    def quit_all(self):
        self.is_exiting = True
        if self.tray:
            self.tray.stop()
        if self.backend_proc:
            try:
                self.backend_proc.terminate()
            except Exception:
                pass
        if self.window:
            self.window.destroy()

    def setup_tray(self):
        image = create_tray_icon()
        menu = pystray.Menu(
            pystray.MenuItem("☆ Mở Bảng Quản Trị Bot", lambda: self.show_window(), default=True),
            pystray.MenuItem("🔄 Tải Lại Trang (F5)", lambda: self.reload_page()),
            pystray.MenuItem("🌐 Mở Bằng Trình Duyệt Ngoài", lambda: self.open_in_external_browser()),
            pystray.MenuItem("⚡ Khởi Động Lại Bot", lambda: self.restart_backend()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("❌ Thoát Hoàn Toàn", lambda: self.quit_all())
        )
        self.tray = pystray.Icon("z8_controller", image, "☆ Z8™ Telegram Bot Manager (Đang chạy)", menu)
        threading.Thread(target=self.tray.run, daemon=True).start()

    def run(self):
        self.setup_tray()

        # Kiểm tra xem IIS có chạy cổng 80 không để chọn URL tốt nhất
        target_url = APP_URL
        try:
            r = requests.get("http://localhost/lk", timeout=1)
            if r.status_code != 200:
                target_url = FALLBACK_LOCAL_URL
        except Exception:
            target_url = FALLBACK_LOCAL_URL

        self.window = webview.create_window(
            title="☆ Z8™ - TRUNG TÂM ĐIỀU HÀNH TELEGRAM BOT ☆",
            url=target_url,
            width=1320,
            height=850,
            min_size=(1024, 700),
            resizable=True,
            confirm_close=False,
            easy_drag=False
        )

        self.window.events.closing += self.on_window_closing
        webview.start(gui="edgechromium", debug=False)


def main():
    app = Z8DesktopController()
    app.run()


if __name__ == "__main__":
    main()
