# -*- coding: utf-8 -*-
"""
Module zalo_connector.py cho dự án zLo:
- Quản lý tiến trình Zalo Web Bridge (Node.js + zca-js) chạy ngầm trên cổng 5007.
- Hỗ trợ chuẩn địa chỉ thống nhất:
    * zalo:<uid>   -> Người dùng Zalo cá nhân (thread_type = "user")
    * zalog:<gid>  -> Nhóm Zalo (thread_type = "group")
- Cung cấp các hàm: ensure_bridge_running, get_status, start_qr_login,
  reconnect, logout, get_contacts, send_message, strip_html_for_zalo.
"""

import base64
import os
import re
import html
import time
import subprocess
import requests


def is_zalo_target(recipient: str) -> bool:
    """Kiểm tra địa chỉ có thuộc kênh Zalo không (zalo:<uid> hoặc zalog:<gid>)."""
    s = str(recipient or "").strip().lower()
    return s.startswith("zalo:") or s.startswith("zalog:")


def parse_zalo_target(recipient: str) -> tuple[str, str]:
    """Tách (thread_id, thread_type) từ chuỗi 'zalo:<uid>' hoặc 'zalog:<gid>'."""
    s = str(recipient or "").strip()
    low = s.lower()
    if low.startswith("zalog:"):
        return s[6:].strip(), "group"
    if low.startswith("zalo:"):
        return s[5:].strip(), "user"
    return s, "user"


def format_zalo_chat_id(thread_id: str, thread_type: str = "user") -> str:
    """Định dạng ID chuẩn kênh Zalo cho hệ thống zLo."""
    tid = str(thread_id or "").strip()
    if tid.lower().startswith("zalo:") or tid.lower().startswith("zalog:"):
        return tid
    prefix = "zalog:" if str(thread_type).lower() == "group" else "zalo:"
    return f"{prefix}{tid}"


def strip_html_for_zalo(text: str) -> str:
    """Chuyển tin nhắn định dạng HTML (Telegram) sang văn bản thuần sạch đẹp cho Zalo."""
    if not text:
        return ""
    s = re.sub(r"<br\s*/?>", "\n", str(text), flags=re.IGNORECASE)
    s = re.sub(r"</?(?:b|strong|i|em|u|code|pre|a|span|p)[^>]*>", "", s, flags=re.IGNORECASE)
    return html.unescape(s).strip()


def convert_image_to_jpeg(image_bytes: bytes) -> bytes:
    """Chuyển đổi ảnh PNG/BMP/WebP sang JPEG chất lượng cao làm phương án dự phòng cho Zalo."""
    if not image_bytes or image_bytes.startswith(b"\xff\xd8"):
        return b""
    try:
        from io import BytesIO
        from PIL import Image

        with Image.open(BytesIO(image_bytes)) as img:
            rgb_img = img.convert("RGB")
            out = BytesIO()
            rgb_img.save(out, format="JPEG", quality=95, subsampling=0, optimize=True)
            return out.getvalue()
    except Exception:
        return b""


class ZaloBridgeConnector:
    def __init__(self, bridge_port: int = 5007, backend_port: int = 5005):
        self.bridge_port = int(os.environ.get("ZALO_BRIDGE_PORT", bridge_port))
        self.backend_port = int(os.environ.get("PORT", backend_port))
        self.base_url = f"http://127.0.0.1:{self.bridge_port}"
        self.bridge_dir = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "zalo_bridge")
        )
        self._proc = None

    def _is_alive(self) -> bool:
        try:
            r = requests.get(f"{self.base_url}/zalo/status", timeout=1.5)
            return r.status_code == 200
        except Exception:
            return False

    def ensure_bridge_running(self) -> tuple[bool, str]:
        """Tự động khởi chạy Node.js Zalo Bridge ngầm nếu chưa chạy."""
        if self._is_alive():
            return True, "Zalo Bridge đang chạy."

        server_js = os.path.join(self.bridge_dir, "server.js")
        if not os.path.exists(server_js):
            return False, f"Không tìm thấy {server_js}"

        # Tự động cài đặt zca-js (npm install) nếu trên Render/máy mới chưa có node_modules
        zca_dir = os.path.join(self.bridge_dir, "node_modules", "zca-js")
        if not os.path.exists(zca_dir):
            try:
                npm_cmd = "npm.cmd" if os.name == "nt" else "npm"
                inst = subprocess.run(
                    [npm_cmd, "install", "--omit=dev", "--no-audit", "--no-fund"],
                    cwd=self.bridge_dir,
                    capture_output=True,
                    text=True,
                    timeout=90,
                )
                if inst.returncode != 0:
                    err_txt = (inst.stderr or inst.stdout or "").strip()[-300:]
                    return False, f"Lỗi cài thư viện Zalo (npm install): {err_txt}"
            except FileNotFoundError:
                return False, "Máy chủ chưa cài đặt Node.js / npm để chạy Zalo Web Bridge."
            except Exception as ie:
                return False, f"Lỗi cài đặt Zalo Bridge: {ie}"

        env = os.environ.copy()
        env["ZALO_BRIDGE_PORT"] = str(self.bridge_port)
        env["ZLO_BACKEND_URL"] = f"http://127.0.0.1:{self.backend_port}"

        creation_flags = 0
        if os.name == "nt":
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        try:
            self._proc = subprocess.Popen(
                ["node", server_js],
                cwd=self.bridge_dir,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=creation_flags,
            )
            for _ in range(24):
                time.sleep(0.4)
                if self._is_alive():
                    return True, "Đã khởi động Zalo Web Bridge thành công."
                if self._proc.poll() is not None:
                    err_out = ""
                    try:
                        err_out = (self._proc.stderr.read() or b"").decode("utf-8", errors="ignore").strip()[-300:]
                    except Exception:
                        pass
                    return False, f"Zalo Web Bridge bị dừng sớm: {err_out or 'exit ' + str(self._proc.returncode)}"
            return False, "Zalo Web Bridge khởi động quá thời gian chờ."
        except FileNotFoundError:
            return False, "Chưa cài đặt Node.js trên máy (không tìm thấy lệnh 'node')."
        except Exception as e:
            return False, f"Lỗi khởi động Zalo Bridge: {e}"

    def get_status(self, auto_start: bool = False) -> dict:
        if not self._is_alive():
            if auto_start:
                ok, err = self.ensure_bridge_running()
                if not ok:
                    return {"success": False, "connected": False, "status": "bridge_offline", "error": err}
            else:
                return {"success": True, "connected": False, "status": "bridge_offline", "error": ""}
        try:
            r = requests.get(f"{self.base_url}/zalo/status", timeout=4)
            return r.json()
        except Exception as e:
            return {"success": False, "connected": False, "status": "error", "error": str(e)}

    def start_qr_login(self) -> dict:
        ok, err = self.ensure_bridge_running()
        if not ok:
            return {"success": False, "error": err}
        try:
            r = requests.post(f"{self.base_url}/zalo/login_qr", json={}, timeout=10)
            return r.json()
        except Exception as e:
            return {"success": False, "error": str(e)}

    def reconnect(self) -> dict:
        ok, err = self.ensure_bridge_running()
        if not ok:
            return {"success": False, "error": err}
        try:
            r = requests.post(f"{self.base_url}/zalo/reconnect", json={}, timeout=15)
            return r.json()
        except Exception as e:
            return {"success": False, "error": str(e)}

    def logout(self) -> dict:
        if not self._is_alive():
            return {"success": True, "message": "Zalo Web đã ngắt kết nối."}
        try:
            r = requests.post(f"{self.base_url}/zalo/logout", json={}, timeout=6)
            return r.json()
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_contacts(self) -> dict:
        if not self._is_alive():
            return {"success": False, "error": "Zalo Web chưa kết nối.", "friends": [], "groups": []}
        try:
            r = requests.get(f"{self.base_url}/zalo/contacts", timeout=15)
            return r.json()
        except Exception as e:
            return {"success": False, "error": str(e), "friends": [], "groups": []}

    def send_message(self, recipient: str, text: str) -> tuple[bool, str]:
        """Gửi tin nhắn Zalo tới 'zalo:<uid>' hoặc 'zalog:<gid>'."""
        thread_id, thread_type = parse_zalo_target(recipient)
        if not thread_id:
            return False, "Thiếu ID người nhận Zalo."
        if not self._is_alive():
            ok, err = self.ensure_bridge_running()
            if not ok:
                return False, err
        clean_text = strip_html_for_zalo(text)
        if not clean_text:
            return False, "Nội dung tin nhắn rỗng."
        try:
            r = requests.post(
                f"{self.base_url}/zalo/send",
                json={"thread_id": thread_id, "thread_type": thread_type, "text": clean_text},
                timeout=12,
            )
            data = r.json()
            if data.get("success"):
                return True, ""
            return False, data.get("error") or "Gửi tin nhắn Zalo thất bại."
        except Exception as e:
            return False, f"Lỗi kết nối Zalo Bridge: {e}"

    def send_photo(self, recipient: str, image_bytes: bytes, caption: str = "", filename: str = "kqxs.png") -> tuple[bool, str]:
        """Gửi ảnh kèm chú thích qua Zalo Web tới 'zalo:<uid>' hoặc 'zalog:<gid>'."""
        thread_id, thread_type = parse_zalo_target(recipient)
        if not thread_id:
            return False, "Thiếu ID người nhận Zalo."
        if not image_bytes:
            return self.send_message(recipient, caption)
        if not self._is_alive():
            ok, err = self.ensure_bridge_running()
            if not ok:
                return False, err
        clean_caption = strip_html_for_zalo(caption)
        fname = filename or "kqxs.png"
        payload = {
            "thread_id": thread_id,
            "thread_type": thread_type,
            "caption": clean_caption,
            "image_base64": base64.b64encode(image_bytes).decode("ascii"),
            "filename": fname,
        }
        jpg_bytes = convert_image_to_jpeg(image_bytes)
        if jpg_bytes:
            payload["jpeg_base64"] = base64.b64encode(jpg_bytes).decode("ascii")
            payload["jpeg_filename"] = re.sub(r"\.[^.]+$", ".jpg", fname) if "." in fname else f"{fname}.jpg"
        try:
            r = requests.post(
                f"{self.base_url}/zalo/send_image",
                json=payload,
                timeout=35,
            )
            data = r.json()
            if data.get("success"):
                return True, str(data.get("warning") or "")
            return False, str(data.get("error") or "Gửi ảnh Zalo thất bại.")
        except Exception as e:
            return False, f"Lỗi kết nối Zalo Bridge khi gửi ảnh: {e}"
