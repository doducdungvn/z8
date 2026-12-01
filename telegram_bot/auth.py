# -*- coding: utf-8 -*-
"""
Module auth.py:
- Quản lý xác thực API cho hệ thống Bot Z8
- Hỗ trợ Bearer Token, X-Admin-Password, session token HMAC-SHA256
- Decorator @require_admin bảo vệ các endpoint nhạy cảm: cấu hình, bật/tắt bot, xóa bảng, chốt sổ...
"""

import hmac
import hashlib
import time
from functools import wraps
from flask import request, jsonify

SECRET_SALT = "Z8_TELEGRAM_BOT_SECRET_SALT_2026"


def generate_admin_token(password: str) -> str:
    """Sinh token xác thực phiên quản trị dựa trên password và ngày hiện tại"""
    if not password:
        return ""
    # Token có hiệu lực theo phiên (kết hợp mật khẩu + ngày/tháng)
    msg = f"{password}:{time.strftime('%Y-%m-%d')}:{SECRET_SALT}".encode("utf-8")
    signature = hmac.new(SECRET_SALT.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return f"z8tk_{signature[:32]}"


def verify_admin_auth(provided_secret: str, actual_password: str) -> bool:
    """
    Kiểm tra tính hợp lệ của mật khẩu hoặc token được gửi lên:
    1. So khớp trực tiếp mật khẩu
    2. Hoặc so khớp token được sinh từ mật khẩu (hôm nay hoặc hôm qua)
    """
    if not actual_password:
        return True  # Nếu hệ thống chưa đặt mật khẩu thì cho qua

    provided_secret = (provided_secret or "").strip()
    actual_password = str(actual_password).strip()

    if not provided_secret:
        return False

    # 1. So khớp trực tiếp mật khẩu
    if hmac.compare_digest(provided_secret, actual_password):
        return True

    # 2. So khớp token phiên hôm nay
    today_token = generate_admin_token(actual_password)
    if hmac.compare_digest(provided_secret, today_token):
        return True

    # 3. So khớp token phiên hôm qua (đảm bảo không bị out giữa nửa đêm)
    yesterday = time.strftime('%Y-%m-%d', time.localtime(time.time() - 86400))
    msg_y = f"{actual_password}:{yesterday}:{SECRET_SALT}".encode("utf-8")
    y_token = f"z8tk_{hmac.new(SECRET_SALT.encode('utf-8'), msg_y, hashlib.sha256).hexdigest()[:32]}"
    if hmac.compare_digest(provided_secret, y_token):
        return True

    return False


def get_provided_auth() -> str:
    """Lấy thông tin xác thực từ Header, Body hoặc Query Parameter"""
    # 1. Header X-Admin-Password hoặc X-API-Key
    secret = request.headers.get("X-Admin-Password") or request.headers.get("X-API-Key")
    if secret:
        return secret.strip()

    # 2. Authorization: Bearer <token>
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()

    # 3. Query string ?auth=... hoặc ?token=...
    q_auth = request.args.get("auth") or request.args.get("token") or request.args.get("api_key")
    if q_auth:
        return q_auth.strip()

    # 4. JSON body { "admin_password": ... }
    if request.is_json:
        try:
            body = request.get_json(silent=True) or {}
            b_auth = body.get("admin_password") or body.get("auth_token") or body.get("api_key")
            if b_auth:
                return str(b_auth).strip()
        except Exception:
            pass

    return ""


def require_admin(bot_service_getter):
    """
    Decorator bảo vệ endpoint API:
    bot_service_getter: hàm trả về bot_service hoặc config dict
    """
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if request.method == "OPTIONS":
                return f(*args, **kwargs)

            # Lấy service hoặc config
            service = bot_service_getter() if callable(bot_service_getter) else bot_service_getter
            config = getattr(service, "config", {}) if hasattr(service, "config") else (service or {})
            actual_password = config.get("admin_password")

            # Nếu máy chủ chưa cấu hình mật khẩu -> cho phép
            if not actual_password:
                return f(*args, **kwargs)

            # Kiểm tra xác thực
            provided = get_provided_auth()
            if not verify_admin_auth(provided, actual_password):
                return jsonify({
                    "success": False,
                    "error": "Yêu cầu xác thực quyền quản trị (Unauthorized). Vui lòng nhập đúng mật khẩu quản trị!",
                    "auth_required": True
                }), 401

            return f(*args, **kwargs)
        return decorated_function
    return decorator
