import os
import re
import sys
import socket
import threading
import json
import time
from datetime import datetime, timedelta

if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

from flask import Flask, request, jsonify, send_from_directory

# Đảm bảo đường dẫn import
sys.path.append(os.path.dirname(__file__))

from telegram_service import bot_service, now_vn
from auth import require_admin, generate_admin_token, verify_admin_auth, get_provided_auth
from lottery_engine import (
    fetch_xsmb,
    calculate_board_accounting,
    calculate_single_client_accounting,
    format_accounting_report
)


def get_local_ip_addresses() -> list[str]:
    """Tự động phát hiện toàn bộ địa chỉ IP mạng LAN thực tế của thiết bị (Android/MiBox/PC)"""
    ips = set()
    # 1. Thử kết nối socket UDP ra ngoài để tìm IP card mạng chính
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        s.connect(("8.8.8.8", 80))
        main_ip = s.getsockname()[0]
        s.close()
        if main_ip and not main_ip.startswith("127."):
            ips.add(main_ip)
    except Exception:
        pass

    # 2. Quét qua hostname
    try:
        hostname = socket.gethostname()
        for ip in socket.gethostbyname_ex(hostname)[2]:
            if not ip.startswith("127."):
                ips.add(ip)
    except Exception:
        pass

    return sorted(list(ips))


def start_udp_beacon(port: int = 5005, beacon_port: int = 5006):
    """Phát sóng UDP định kỳ để Tool C# trong mạng LAN tự động phát hiện mà không cần gõ IP"""
    def _beacon_loop():
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        except Exception:
            return
        while True:
            try:
                ips = get_local_ip_addresses()
                payload = json.dumps({
                    "service": "Z8_BOT_SERVER",
                    "port": port,
                    "ips": ips,
                    "name": "Z8 Telegram Bot Server"
                }).encode("utf-8")
                sock.sendto(payload, ("<broadcast>", beacon_port))
                sock.sendto(payload, ("255.255.255.255", beacon_port))
            except Exception:
                pass
            time.sleep(3)

    t = threading.Thread(target=_beacon_loop, daemon=True)
    t.start()


app = Flask(__name__)

MINI_APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "mini_app", "www"))
ZLO_ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


@app.route("/")
def serve_root_index():
    return send_from_directory(ZLO_ROOT_DIR, "index.html")


@app.route("/mini")
@app.route("/mini/")
def serve_mini_index():
    return send_from_directory(MINI_APP_DIR, "index.html")


@app.route("/mini/<path:filename>")
def serve_mini_asset(filename):
    return send_from_directory(MINI_APP_DIR, filename)

CORS_ALLOW_HEADERS = "Content-Type, Authorization, X-Admin-Password, X-API-Key, Accept, Origin, X-Requested-With"

# Cho phép CORS cho frontend localhost/lk, GitHub Pages và LAN IP
@app.before_request
def handle_preflight():
    if request.method == "OPTIONS":
        res = app.make_default_options_response()
        res.headers["Access-Control-Allow-Origin"] = "*"
        res.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS, PUT, DELETE"
        res.headers["Access-Control-Allow-Headers"] = CORS_ALLOW_HEADERS
        res.headers["Access-Control-Allow-Private-Network"] = "true"
        return res

@app.after_request
def add_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS, PUT, DELETE"
    response.headers["Access-Control-Allow-Headers"] = CORS_ALLOW_HEADERS
    response.headers["Access-Control-Allow-Private-Network"] = "true"
    return response


# Tự động khởi động bot nếu trên Cloud/Render hoặc cấu hình bot_mode == auto
if os.environ.get("AUTO_START_BOT", "").lower() in ["true", "1"] or os.environ.get("RENDER") or os.environ.get("PORT"):
    if bot_service.config.get("bot_token") and not bot_service.is_running:
        try:
            bot_service.start()
        except Exception as e:
            print(f"[WARN] Khởi động bot trên Cloud: {e}")


@app.route("/api/bot/status", methods=["GET"])
def get_status():
    bot_service.check_and_rollover_date()
    b_mode = bot_service.config.get("bot_mode", "auto")
    pending_cnt = len([b for b in getattr(bot_service, "pending_bets", []) if b.get("status") == "pending"])
    settle_st = bot_service.get_settle_status()
    raw_msgs = bot_service.get_all_raw_messages()
    return jsonify({
        "running": bot_service.is_running,
        "is_running": bot_service.is_running,
        "bot_mode": b_mode,
        "is_active": (b_mode == "auto"),
        "current_date": getattr(bot_service, "current_date", ""),
        "pending_count": pending_cnt,
        "total_messages": len(raw_msgs),
        "last_bet_timestamp": bot_service.last_bet_timestamp,
        "stats": bot_service.stats,
        "step_count": bot_service.balancer.step_count,
        "has_token": bool(bot_service.config.get("bot_token")),
        "recipient": bot_service.config.get("target_recipient"),
        "allowed_count": len(bot_service.config.get("allowed_senders", [])),
        "is_settled": settle_st.get("is_settled", False),
        "settled_date": settle_st.get("settled_date", ""),
        "settled_at": settle_st.get("settled_at", ""),
        "settled_time": settle_st.get("settled_time", ""),
        "settle_status": settle_st,
        "local_ips": get_local_ip_addresses(),
        "tool_name": bot_service.config.get("tool_name") or "Z8™",
        "channel_mode": bot_service.config.get("channel_mode", "both"),
        "telegram_enabled": bool(bot_service.config.get("telegram_enabled", True)),
        "zalo_enabled": bool(bot_service.config.get("zalo_enabled", True)),
        "setup_completed": bool(bot_service.config.get("setup_completed", False)),
        "needs_setup": not bool(bot_service.config.get("setup_completed", False)),
        "is_default_password": str(bot_service.config.get("admin_password", "123456")).strip() == "123456",
        "zalo_status": bot_service.zalo.get_status(auto_start=False),
        "last_contractor_settlement": getattr(bot_service, "last_contractor_settlement", None)
    })


@app.route("/api/bot/config", methods=["GET"])
def get_config():
    cfg = dict(bot_service.config)
    cfg["has_admin_password"] = bool(cfg.get("admin_password"))
    cfg.pop("admin_password", None)
    return jsonify(cfg)


@app.route("/api/bot/login", methods=["POST"])
@app.route("/api/bot/verify_password", methods=["POST"])
def verify_password():
    data = request.json or {}
    pwd = str(data.get("password", "")).strip()
    actual = str(bot_service.config.get("admin_password", "")).strip()
    if not actual or verify_admin_auth(pwd, actual):
        token = generate_admin_token(actual)
        return jsonify({
            "success": True,
            "token": token,
            "message": "Xác thực thành công!"
        })
    return jsonify({"success": False, "error": "Mật khẩu không chính xác!"}), 401


@app.route("/api/bot/change_password", methods=["POST"])
def change_password():
    data = request.json or {}
    old_pwd = str(data.get("old_password", "")).strip()
    new_pwd = str(data.get("new_password", "")).strip()
    actual = str(bot_service.config.get("admin_password", "123456")).strip()

    if old_pwd != actual:
        return jsonify({"success": False, "error": "Mật khẩu hiện tại không đúng!"}), 400
    if not new_pwd or len(new_pwd) < 4:
        return jsonify({"success": False, "error": "Mật khẩu mới phải có ít nhất 4 ký tự!"}), 400

    bot_service.config["admin_password"] = new_pwd
    bot_service.save_config()
    bot_service.log("Đã đổi mật khẩu quản trị hệ thống thành công", "SUCCESS")
    return jsonify({
        "success": True,
        "token": generate_admin_token(new_pwd),
        "message": "Đã đổi mật khẩu quản trị thành công!"
    })


@app.route("/api/bot/config", methods=["POST"])
@require_admin(lambda: bot_service)
def update_config():
    data = request.json or {}
    current = bot_service.config

    if "tool_name" in data:
        tname = str(data.get("tool_name") or "").strip()
        current["tool_name"] = tname or "Z8™"
    if "channel_mode" in data:
        ch_mode = str(data.get("channel_mode") or "").strip().lower()
        if ch_mode in ("zalo", "telegram", "both"):
            current["channel_mode"] = ch_mode
            current["zalo_enabled"] = ch_mode in ("zalo", "both")
            current["telegram_enabled"] = ch_mode in ("telegram", "both")
    if "telegram_enabled" in data and "channel_mode" not in data:
        current["telegram_enabled"] = bool(data["telegram_enabled"])
    if "bot_token" in data:
        current["bot_token"] = str(data["bot_token"]).strip()
    if "zalo_enabled" in data and "channel_mode" not in data:
        current["zalo_enabled"] = bool(data["zalo_enabled"])
    if "setup_completed" in data:
        current["setup_completed"] = bool(data["setup_completed"])
    if "allowed_senders" in data:
        current["allowed_senders"] = data["allowed_senders"]
    if "shareholders" in data:
        current["shareholders"] = bot_service.normalize_shareholders(data["shareholders"])
    if "target_recipient" in data:
        current["target_recipient"] = str(data["target_recipient"]).strip()
    if "auto_reply_client" in data:
        current["auto_reply_client"] = bool(data["auto_reply_client"])
    if "auto_forward_excess" in data:
        current["auto_forward_excess"] = bool(data["auto_forward_excess"])
    if "check_recipient_ack" in data:
        current["check_recipient_ack"] = bool(data["check_recipient_ack"])
    if "forward_contractor_to_owner" in data:
        current["forward_contractor_to_owner"] = bool(data["forward_contractor_to_owner"])
    if "forward_client_to_owner" in data:
        current["forward_client_to_owner"] = bool(data["forward_client_to_owner"])
    if "bet_filter_enabled" in data:
        current["bet_filter_enabled"] = bool(data["bet_filter_enabled"])
    if "bet_filter_keywords" in data:
        current["bet_filter_keywords"] = str(data["bet_filter_keywords"]).strip()
    if "number_limit_enabled" in data:
        current["number_limit_enabled"] = bool(data["number_limit_enabled"])
    if "number_limit_scope" in data:
        current["number_limit_scope"] = str(data["number_limit_scope"]).strip()
    if "number_limit_global" in data:
        current["number_limit_global"] = bool(data["number_limit_global"])
    if "number_limit_client" in data:
        current["number_limit_client"] = bool(data["number_limit_client"])
    if "number_limit_rules" in data:
        current["number_limit_rules"] = str(data["number_limit_rules"])
    if "number_limit_defaults" in data and isinstance(data["number_limit_defaults"], dict):
        raw_def = data["number_limit_defaults"]
        norm_def = {}
        for k in ("de", "lo", "bacang", "xien"):
            try:
                v = float(raw_def.get(k, 0) or 0)
            except (TypeError, ValueError):
                v = 0.0
            norm_def[k] = max(0.0, round(v, 2))
        current["number_limit_defaults"] = norm_def
    if "cancel_detail_client" in data:
        current["cancel_detail_client"] = bool(data["cancel_detail_client"])
    if "cancel_detail_contractor" in data:
        current["cancel_detail_contractor"] = bool(data["cancel_detail_contractor"])
    if "ok_detail_client" in data:
        current["ok_detail_client"] = bool(data["ok_detail_client"])
    if "ok_detail_contractor" in data:
        current["ok_detail_contractor"] = bool(data["ok_detail_contractor"])
    if "mode" in data:
        current["mode"] = data["mode"]
    if "bot_mode" in data and data["bot_mode"] in ["auto", "manual"]:
        current["bot_mode"] = data["bot_mode"]
    if "retain_config" in data:
        current["retain_config"] = data["retain_config"]
    if "price_config" in data:
        current["price_config"] = data["price_config"]
    if "client_prices" in data:
        current["client_prices"] = data["client_prices"]
    if "cutoff_config" in data:
        current["cutoff_config"] = data["cutoff_config"]
    if "cleanup_after_hours" in data:
        try:
            h = float(data["cleanup_after_hours"])
            if h > 0:
                current["cleanup_after_hours"] = h
                current["cleanup_after_seconds"] = int(h * 3600)
        except Exception:
            pass
    elif "cleanup_after_seconds" in data:
        try:
            s = int(data["cleanup_after_seconds"])
            if s > 0:
                current["cleanup_after_seconds"] = s
                current["cleanup_after_hours"] = round(s / 3600.0, 2)
        except Exception:
            pass
    if "history_retention_hours" in data:
        try:
            h_val = float(data["history_retention_hours"])
            if h_val >= 0:
                current["history_retention_hours"] = h_val
                current["history_retention_days"] = round(h_val / 24.0, 2)
                if h_val > 0:
                    bot_service.cleanup_old_history(h_val)
        except Exception:
            pass
    elif "history_retention_days" in data:
        try:
            d_val = float(data["history_retention_days"])
            if d_val >= 0:
                current["history_retention_days"] = d_val
                current["history_retention_hours"] = round(d_val * 24.0, 1)
                if d_val > 0:
                    bot_service.cleanup_old_history(d_val * 24.0)
        except Exception:
            pass
    if "owner_chat_id" in data:
        current["owner_chat_id"] = str(data["owner_chat_id"]).strip()
    if "admin_password" in data and str(data["admin_password"]).strip():
        current["admin_password"] = str(data["admin_password"]).strip()
    if "authenticated_admins" in data:
        current["authenticated_admins"] = data["authenticated_admins"]
    if "auto_fetch_kqxs_daily" in data:
        current["auto_fetch_kqxs_daily"] = bool(data["auto_fetch_kqxs_daily"])
    if "auto_notify_kqxs_owner" in data:
        current["auto_notify_kqxs_owner"] = bool(data["auto_notify_kqxs_owner"])
    if "kqxs_notify_recipients" in data:
        raw_rec = data["kqxs_notify_recipients"]
        if isinstance(raw_rec, str):
            rec_list = [x.strip() for x in re.split(r"[,;\n]+", raw_rec) if x.strip()]
        elif isinstance(raw_rec, list):
            rec_list = [str(x).strip() for x in raw_rec if str(x or "").strip()]
        else:
            rec_list = []
        current["kqxs_notify_recipients"] = rec_list

    bot_service.save_config(current)
    safe_cfg = dict(bot_service.config)
    safe_cfg["has_admin_password"] = bool(safe_cfg.get("admin_password"))
    safe_cfg.pop("admin_password", None)
    try:
        from number_limits import parse_number_limit_rules
        _rules, _errs = parse_number_limit_rules(safe_cfg.get("number_limit_rules", ""))
        safe_cfg["number_limit_rule_count"] = len(_rules)
        safe_cfg["number_limit_errors"] = _errs
    except Exception:
        pass
    return jsonify({"success": True, "config": safe_cfg})


def _authorize_quick_setup(data: dict) -> tuple[bool, str]:
    """Xác thực cho wizard Thiết lập nhanh:
    - Chấp nhận token/header quản trị hợp lệ, HOẶC `current_password` khớp với mật khẩu hiện tại,
    - HOẶC cho phép đi qua ở lần thiết lập đầu tiên khi `setup_completed == False` và mật khẩu vẫn là mặc định `123456`.
    - Tuyệt đối KHÔNG vượt kiểm tra nếu mật khẩu đã được đổi khác `123456`.
    """
    actual_pwd = str(bot_service.config.get("admin_password", "123456")).strip()
    provided = get_provided_auth()
    if provided and verify_admin_auth(provided, actual_pwd):
        return True, actual_pwd
    cur_pwd = str((data or {}).get("current_password") or "").strip()
    if cur_pwd and verify_admin_auth(cur_pwd, actual_pwd):
        return True, actual_pwd
    if not bool(bot_service.config.get("setup_completed", False)) and actual_pwd == "123456":
        return True, actual_pwd
    return False, "Mật khẩu quản trị hiện tại không đúng!"


@app.route("/api/bot/quick_setup/unlock", methods=["POST"])
def quick_setup_unlock():
    data = request.get_json(silent=True) or {}
    ok, res_msg = _authorize_quick_setup(data)
    if not ok:
        return jsonify({"success": False, "error": res_msg}), 401

    changed = False
    if "tool_name" in data:
        tname = str(data.get("tool_name") or "").strip()
        if tname:
            bot_service.config["tool_name"] = tname
            changed = True
    new_pwd = str(data.get("new_password") or "").strip()
    if new_pwd:
        if len(new_pwd) < 4:
            return jsonify({"success": False, "error": "Mật khẩu mới phải có ít nhất 4 ký tự!"}), 400
        bot_service.config["admin_password"] = new_pwd
        changed = True
    if changed:
        bot_service.save_config(bot_service.config)

    active_pwd = str(bot_service.config.get("admin_password", "123456")).strip()
    return jsonify({
        "success": True,
        "token": generate_admin_token(active_pwd),
        "tool_name": bot_service.config.get("tool_name") or "Z8™",
    })


@app.route("/api/bot/quick_setup", methods=["POST"])
def quick_setup_save():
    data = request.get_json(silent=True) or {}
    ok, res_msg = _authorize_quick_setup(data)
    if not ok:
        return jsonify({"success": False, "error": res_msg}), 401

    current = bot_service.config
    if "tool_name" in data:
        tname = str(data.get("tool_name") or "").strip()
        current["tool_name"] = tname or "Z8™"

    new_pwd = str(data.get("new_password") or "").strip()
    if new_pwd:
        if len(new_pwd) < 4:
            return jsonify({"success": False, "error": "Mật khẩu mới phải có ít nhất 4 ký tự!"}), 400
        current["admin_password"] = new_pwd

    ch_mode = str(data.get("channel_mode") or current.get("channel_mode") or "both").strip().lower()
    if ch_mode not in ("zalo", "telegram", "both"):
        ch_mode = "both"
    current["channel_mode"] = ch_mode
    current["zalo_enabled"] = ch_mode in ("zalo", "both")
    current["telegram_enabled"] = ch_mode in ("telegram", "both")

    if "bot_token" in data:
        current["bot_token"] = str(data.get("bot_token") or "").strip()
    if "owner_chat_id" in data:
        current["owner_chat_id"] = str(data.get("owner_chat_id") or "").strip()
    if "target_recipient" in data:
        current["target_recipient"] = str(data.get("target_recipient") or "").strip()
    if "allowed_senders" in data:
        raw_allowed = data.get("allowed_senders")
        if isinstance(raw_allowed, str):
            current["allowed_senders"] = [x.strip() for x in re.split(r"[,;\n]+", raw_allowed) if x.strip()] or ["*"]
        elif isinstance(raw_allowed, list):
            current["allowed_senders"] = [str(x).strip() for x in raw_allowed if str(x or "").strip()] or ["*"]
    if "mode" in data and data["mode"] in ("instant", "batch"):
        current["mode"] = data["mode"]

    if isinstance(data.get("retain_config"), dict):
        merged_retain = dict(current.get("retain_config") or {})
        merged_retain.update(data["retain_config"])
        current["retain_config"] = merged_retain

    bool_keys = [
        "auto_reply_client",
        "auto_forward_excess",
        "check_recipient_ack",
        "forward_contractor_to_owner",
        "forward_client_to_owner",
        "auto_fetch_kqxs_daily",
        "auto_notify_kqxs_owner",
        "ok_detail_client",
        "ok_detail_contractor",
        "cancel_detail_client",
        "cancel_detail_contractor",
    ]
    for bk in bool_keys:
        if bk in data:
            current[bk] = bool(data[bk])

    if "kqxs_notify_recipients" in data:
        current["kqxs_notify_recipients"] = bot_service._normalize_recipients_input(data.get("kqxs_notify_recipients"))

    current["setup_completed"] = bool(data.get("setup_completed", True))
    bot_service.save_config(current)

    start_res = None
    if bool(data.get("start_bot_now")):
        try:
            start_res = bot_service.start()
        except Exception as ex:
            start_res = {"status": "error", "message": str(ex)}

    safe_cfg = dict(bot_service.config)
    safe_cfg["has_admin_password"] = bool(safe_cfg.get("admin_password"))
    safe_cfg.pop("admin_password", None)
    active_pwd = str(bot_service.config.get("admin_password", "123456")).strip()
    return jsonify({
        "success": True,
        "token": generate_admin_token(active_pwd),
        "config": safe_cfg,
        "start_result": start_res,
    })


@app.route("/api/bot/cleanup_history", methods=["POST"])
@require_admin(lambda: bot_service)
def cleanup_history():
    data = request.json or {}
    hours = data.get("hours")
    if hours is not None:
        try:
            hours = float(hours)
        except Exception:
            hours = None
    elif "days" in data and data.get("days") is not None:
        try:
            hours = float(data["days"]) * 24.0
        except Exception:
            hours = None
    res = bot_service.cleanup_old_history(hours)
    if isinstance(res, dict):
        del_files = res.get("deleted_files", 0)
        del_inbox = res.get("deleted_inbox", 0)
        del_chats = res.get("deleted_chats", 0)
    else:
        del_files = res
        del_inbox = 0
        del_chats = 0
    return jsonify({
        "success": True,
        "deleted_files_count": del_files,
        "deleted_inbox_count": del_inbox,
        "deleted_chats_count": del_chats,
        "message": f"Đã dọn dẹp {del_files} file lưu trữ, {del_inbox} tin cược và {del_chats} tin nhắn khung chat thành công."
    })


@app.route("/api/bot/backup_telegram", methods=["POST"])
@require_admin(lambda: bot_service)
def backup_telegram():
    data = request.json or {}
    target = data.get("target") or bot_service.get_owner_chat_id()
    ok, msg = bot_service.create_and_send_backup_zip(target)
    return jsonify({
        "success": ok,
        "message": msg if ok else f"Lỗi gửi backup: {msg}"
    }), (200 if ok else 400)


@app.route("/api/bot/start", methods=["POST"])
@require_admin(lambda: bot_service)
def start_bot():
    res = bot_service.start()
    return jsonify(res)


@app.route("/api/bot/stop", methods=["POST"])
@require_admin(lambda: bot_service)
def stop_bot():
    res = bot_service.stop()
    return jsonify(res)


@app.route("/api/bot/stop_polling", methods=["POST"])
@require_admin(lambda: bot_service)
def stop_polling_route():
    res = bot_service.stop_polling()
    return jsonify(res)


@app.route("/api/bot/toggle_mode", methods=["POST"])
@require_admin(lambda: bot_service)
def toggle_mode_route():
    cur = bot_service.config.get("bot_mode", "auto")
    new_mode = "manual" if cur == "auto" else "auto"
    if new_mode == "auto":
        res = bot_service.start()
    else:
        res = bot_service.stop()
    return jsonify(res)


@app.route("/api/bot/pending_bets", methods=["GET"])
def get_pending_bets_route():
    pb = getattr(bot_service, "pending_bets", [])
    return jsonify({
        "success": True,
        "pending_bets": pb,
        "pending_count": len([b for b in pb if b.get("status") == "pending"])
    })


def _is_blank_id(v):
    return v in (None, "", "null", "undefined")


@app.route("/api/bot/approve_bet", methods=["POST"])
@app.route("/api/bot/approve_pending", methods=["POST"])
@require_admin(lambda: bot_service)
def approve_bet_route():
    data = request.json or {}
    pid = data.get("pending_id")
    if _is_blank_id(pid):
        chat_id = data.get("chat_id")
        h_idx = data.get("history_idx")
        if not _is_blank_id(chat_id) and not _is_blank_id(h_idx):
            res = bot_service.confirm_history_bet(str(chat_id), int(h_idx))
            return jsonify(res), (200 if res.get("success") else 400)
        return jsonify({"success": False, "error": "Thiếu mã tin cược pending_id"}), 400
    res = bot_service.approve_pending_bet(int(pid))
    status_code = 200 if res.get("success") else 400
    return jsonify(res), status_code


@app.route("/api/bot/approve_all_bets", methods=["POST"])
@app.route("/api/bot/approve_all_pending", methods=["POST"])
def approve_all_bets_route():
    res = bot_service.approve_all_pending_bets()
    return jsonify(res)


@app.route("/api/bot/reject_bet", methods=["POST"])
@app.route("/api/bot/reject_pending", methods=["POST"])
@require_admin(lambda: bot_service)
def reject_bet_route():
    data = request.json or {}
    pid = data.get("pending_id")
    notify = bool(data.get("notify_client", False))
    reason = str(data.get("reason", "")).strip()
    if _is_blank_id(pid):
        chat_id = data.get("chat_id")
        h_idx = data.get("history_idx")
        if not _is_blank_id(chat_id) and not _is_blank_id(h_idx):
            res = bot_service.reject_history_bet(str(chat_id), int(h_idx), notify_client=notify, reason=reason)
            return jsonify(res), (200 if res.get("success") else 400)
        return jsonify({"success": False, "error": "Thiếu mã tin cược pending_id"}), 400
    res = bot_service.reject_pending_bet(int(pid), notify_client=notify, reason=reason)
    status_code = 200 if res.get("success") else 400
    return jsonify(res), status_code


@app.route("/api/bot/test_message", methods=["POST"])
def test_message():
    data = request.json or {}
    recipient = data.get("recipient") or bot_service.config.get("target_recipient")
    text = data.get("text", "🔔 <b>Kiểm tra kết nối Bot Telegram thành công!</b>\nHệ thống cân cược tự động đã sẵn sàng.")

    if not recipient:
        return jsonify({"success": False, "error": "Chưa có ID người nhận (Chat ID)"}), 400

    ok, err = bot_service.send_telegram_message(recipient, text)
    if ok:
        bot_service.log(f"Gửi tin nhắn test tới {recipient} thành công.", "SUCCESS")
        return jsonify({"success": True})
    else:
        return jsonify({"success": False, "error": err}), 400


@app.route("/api/bot/chats", methods=["GET"])
def get_chats_route():
    conversations = bot_service.get_chat_conversations_list()
    return jsonify({
        "success": True,
        "conversations": conversations
    })


@app.route("/api/bot/chats/send", methods=["POST"])
def send_chat_message_route():
    data = request.json or {}
    target = str(data.get("chat_id") or data.get("recipient") or "").strip()
    text = str(data.get("text") or "").strip()
    res = bot_service.send_direct_chat_message(target, text)
    status_code = 200 if res.get("success") else 400
    res["conversations"] = bot_service.get_chat_conversations_list()
    return jsonify(res), status_code


@app.route("/api/bot/chats/clear", methods=["POST"])
def clear_chat_history_route():
    data = request.json or {}
    target = str(data.get("chat_id") or "").strip()
    ok = bot_service.clear_chat_conversation(target)
    return jsonify({
        "success": ok,
        "conversations": bot_service.get_chat_conversations_list()
    })


@app.route("/api/bot/known_users", methods=["GET"])
def get_known_users():
    bot_service.known_users = bot_service.load_known_users()
    return jsonify(bot_service.known_users)


@app.route("/api/bot/contacts/export", methods=["GET", "POST"])
@require_admin(lambda: bot_service)
def export_contacts_backup_route():
    data = (request.get_json(silent=True) or {}) if request.method == "POST" else {}
    extra_kqxs = data.get("kqxs_notify_recipients") if "kqxs_notify_recipients" in data else None
    return jsonify(bot_service.export_contacts_backup(extra_kqxs_recipients=extra_kqxs))


@app.route("/api/bot/contacts/import", methods=["POST"])
@require_admin(lambda: bot_service)
def import_contacts_backup_route():
    data = request.get_json(silent=True) or {}
    backup = data.get("backup") if isinstance(data.get("backup"), dict) else data
    res = bot_service.import_contacts_backup(
        backup,
        restore_kqxs_recipients=bool(data.get("restore_kqxs_recipients", True)),
        replace_kqxs_recipients=bool(data.get("replace_kqxs_recipients", True)),
    )
    return jsonify(res), (200 if res.get("success") else 400)


@app.route("/api/bot/known_users/<user_id>", methods=["DELETE", "POST"])
def delete_known_user(user_id):
    user_id = str(user_id).strip()
    bot_service.known_users = bot_service.load_known_users()
    deleted = False
    deleted_username = None

    # 1. Tìm và xóa khỏi known_users
    if user_id in bot_service.known_users:
        u_info = bot_service.known_users.pop(user_id)
        deleted_username = u_info.get("username")
        deleted = True
    else:
        # Tra cứu theo username nếu truyền vào username
        target_uid = None
        norm_id = user_id.lstrip("@").lower()
        for uid, info in bot_service.known_users.items():
            if (info.get("username") or "").lower() == norm_id:
                target_uid = uid
                deleted_username = info.get("username")
                break
        if target_uid:
            bot_service.known_users.pop(target_uid)
            deleted = True

    if deleted:
        bot_service.save_known_users()

        # 2. Xóa khỏi client_prices nếu có
        cfg = bot_service.config
        prices = cfg.get("client_prices", {})
        keys_to_remove = [k for k in prices if k == user_id or (deleted_username and k in [deleted_username, f"@{deleted_username}"])]
        for k in keys_to_remove:
            prices.pop(k, None)

        # 3. Đồng thời gỡ khỏi allowed_senders nếu có
        raw_allowed = cfg.get("allowed_senders", [])
        if isinstance(raw_allowed, str):
            raw_allowed = [x.strip() for x in raw_allowed.split(",") if x.strip()]
        if isinstance(raw_allowed, list):
            norm_targets = [user_id.lower()]
            if deleted_username:
                norm_targets.extend([deleted_username.lower(), f"@{deleted_username.lower()}"])
            new_allowed = [x for x in raw_allowed if x.lower() not in norm_targets]
            if len(new_allowed) != len(raw_allowed):
                cfg["allowed_senders"] = new_allowed

        bot_service.save_config()
        bot_service.log(f"Đã xóa người dùng {user_id} khỏi danh bạ CRM.", "INFO")
        return jsonify({"success": True, "message": f"Đã xóa người dùng {user_id}"})
    else:
        return jsonify({"success": False, "error": "Không tìm thấy người dùng trong danh bạ"}), 404


@app.route("/api/bot/logs", methods=["GET"])
def get_logs():
    return jsonify({
        "logs": bot_service.logs[-100:]  # 100 log mới nhất
    })


@app.route("/api/bot/clear_logs", methods=["POST"])
def clear_logs():
    bot_service.logs.clear()
    return jsonify({"success": True, "message": "Đã xóa toàn bộ nhật ký"})


@app.route("/api/bot/history_logs", methods=["GET"])
def get_history_logs():
    date_str = request.args.get("date", "").strip()
    log_path = os.path.join(os.path.dirname(__file__), "bot_activity.log")
    if not os.path.exists(log_path):
        return jsonify({"logs": []})
    try:
        with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
            lines = [l.strip() for l in f.readlines() if l.strip()]
        if date_str:
            lines = [l for l in lines if date_str in l]
        return jsonify({"logs": lines[-300:]})
    except Exception as e:
        return jsonify({"logs": [], "error": str(e)})


@app.route("/api/bot/board", methods=["GET"])
def get_board():
    date_arg = request.args.get("date")
    today_str = getattr(bot_service, "current_date", "") or datetime.now().strftime("%Y-%m-%d")
    clean_date = date_arg.replace("/", "-").strip() if date_arg else ""
    parts = clean_date.split("-")
    if len(parts) == 3 and len(parts[0]) == 2 and len(parts[2]) == 4:
        clean_date = f"{parts[2]}-{parts[1]}-{parts[0]}"

    is_today = not clean_date or (clean_date == today_str)

    if not is_today:
        archive = bot_service.load_daily_archive(date_arg)
        if archive:
            b_data = archive.get("board", {})
            raw_msgs = archive.get("raw_messages") or []
            if not raw_msgs and "client_bets" in archive:
                raw_msgs = []
                for cid_str, cdata in archive["client_bets"].items():
                    name = cdata.get("name") or cid_str
                    username = cdata.get("username") or ""
                    for h_idx, item in enumerate(cdata.get("history", [])):
                        raw_msgs.append({
                            "chat_id": cid_str,
                            "sender_name": name,
                            "username": username,
                            "raw_text": item.get("raw_text") or item.get("text", ""),
                            "timestamp": item.get("timestamp"),
                            "voided": item.get("voided", False)
                        })
            return jsonify({
                "from_archive": True,
                "date": archive.get("date"),
                "display_date": archive.get("display_date", date_arg),
                "saved_at": archive.get("saved_at"),
                "step_count": len(archive.get("transfer_history", [])),
                "de_sums": b_data.get("de_sums", {}),
                "lo_sums": b_data.get("lo_sums", {}),
                "bacang_sums": b_data.get("bacang_sums", {}),
                "xien_list": b_data.get("xien_bets", []),
                "xien_count": len(b_data.get("xien_bets", [])),
                "history": archive.get("transfer_history", []),
                "retained": b_data.get("retained", {}),
                "raw_messages": raw_msgs,
                "pending_transfers": {},
                "pending_text": "",
                "transfers": {},
                "is_settled": True,
                "settled_date": archive.get("display_date", date_arg),
                "settled_at": archive.get("saved_at", ""),
                "settled_time": archive.get("saved_at", "").split(" ")[0] if " " in archive.get("saved_at", "") else "",
                "settle_status": {
                    "is_settled": True,
                    "settled_date": archive.get("display_date", date_arg),
                    "settled_at": archive.get("saved_at", "")
                },
                "cached_kqxs": archive.get("kqxs")
            })

    # Nếu xem bảng ngày hôm nay, tự động kiểm tra xem đã qua nửa đêm sang ngày mới chưa
    bot_service.check_and_rollover_date()

    b = bot_service.balancer
    retained = b.get_retained_bets()
    raw_messages = bot_service.get_all_raw_messages()
    pending = b.calculate_excess()
    pending_text = b.format_transfer_message(pending, include_header=False)
    settle_st = bot_service.get_settle_status()
    return jsonify({
        "step_count": b.step_count,
        "de_sums": b.de_sums,
        "lo_sums": b.lo_sums,
        "bacang_sums": b.bacang_sums,
        "xien_list": b.xien_bets,
        "xien_count": len(b.xien_bets),
        "history": b.transfer_history,
        "retained": retained,
        "raw_messages": raw_messages,
        "pending_transfers": pending,
        "pending_text": pending_text,
        "transfers": {
            "de": b.cumulative_de_transfers,
            "lo": b.cumulative_lo_transfers,
            "bacang": b.cumulative_bacang_transfers,
            "xien": b.cumulative_xien_transfers
        },
        "is_settled": settle_st.get("is_settled", False),
        "settled_date": settle_st.get("settled_date", ""),
        "settled_at": settle_st.get("settled_at", ""),
        "settled_time": settle_st.get("settled_time", ""),
        "settle_status": settle_st,
        "cached_kqxs": bot_service.cached_kqxs
    })


@app.route("/api/bot/sync_web_bets", methods=["POST"])
def sync_web_bets():
    data = request.json or {}
    bet_text = str(data.get("bet_text", "")).strip()
    force = bool(data.get("force", False))
    if not bet_text:
        return jsonify({"success": False, "error": "Chưa có nội dung cược để đồng bộ."}), 400

    res = bot_service.add_web_bets(bet_text, force=force)
    if res.get("is_duplicate"):
        return jsonify(res), 200
    status_code = 200 if res.get("success") else 400
    return jsonify(res), status_code


@app.route("/api/bot/reload_shorthands", methods=["POST"])
def reload_shorthands_route():
    from bet_parser import reload_shorthands
    count = reload_shorthands()
    bot_service.log(f"Đã nạp lại {count} từ viết tắt từ nhaptat.txt", "SUCCESS")
    return jsonify({"success": True, "count": count})



@app.route("/api/bot/reset_board", methods=["POST"])
def reset_board():
    bot_service.balancer.reset_board()
    bot_service.last_web_bet_hash = None
    bot_service.last_web_bet_text = ""
    bot_service.client_bets = {}
    bot_service.save_client_bets()
    bot_service.client_msg_counters = {}
    bot_service.pending_recipient_acks = None
    bot_service.pending_client_receipts = []
    bot_service.pending_bets = []
    bot_service.save_pending_bets()
    bot_service.is_settled_today = False
    bot_service.log("Đã làm mới (reset) bảng cược và xóa toàn bộ tin nhắn gốc về 0.", "INFO")
    return jsonify({"success": True})


@app.route("/api/bot/delete_message", methods=["POST"])
@app.route("/api/bot/delete_client_message", methods=["POST"])
def delete_message():
    data = request.json or {}
    chat_id = str(data.get("chat_id", "")).strip()
    history_idx = data.get("history_idx")
    pending_id = data.get("pending_id")
    raw_text = data.get("raw_text")

    clean_pending_id = None
    if pending_id not in [None, "", "null", "undefined"]:
        try:
            clean_pending_id = int(pending_id)
        except (ValueError, TypeError):
            clean_pending_id = None

    clean_h_idx = None
    if history_idx not in [None, "", "null", "undefined"]:
        try:
            clean_h_idx = int(history_idx)
        except (ValueError, TypeError):
            clean_h_idx = None

    if clean_pending_id is None and not chat_id and clean_h_idx is None and not raw_text:
        return jsonify({"success": False, "error": "Thiếu thông tin nhận diện tin nhắn cần xóa"}), 400

    ok = bot_service.delete_single_raw_message(chat_id, clean_h_idx, pending_id=clean_pending_id, raw_text=raw_text)
    return jsonify({"success": ok, "message": "Đã xóa tin nhắn thành công" if ok else "Không tìm thấy tin nhắn cần xóa"})


@app.route("/api/bot/void_message", methods=["POST"])
@app.route("/api/bot/void_client_message", methods=["POST"])
@app.route("/api/bot/void_transfer", methods=["POST"])
def void_message():
    """Bỏ qua (hủy) hoặc khôi phục tin nhắn cược của khách hoặc tin chuyển của chủ thầu"""
    data = request.json or {}
    msg_type = data.get("type")
    if not msg_type:
        if request.path.endswith("/void_transfer") or "step_idx" in data:
            msg_type = "transfer"
        else:
            msg_type = "client"
    if msg_type == "client":
        chat_id = str(data.get("chat_id", "")).strip()
        history_idx = data.get("history_idx")
        if not chat_id or history_idx is None:
            return jsonify({"success": False, "error": "Thiếu chat_id hoặc history_idx"}), 400
        res = bot_service.toggle_client_message_void(chat_id, int(history_idx))
        return jsonify(res)
    elif msg_type == "transfer":
        step_idx = data.get("step_idx")
        if step_idx is None:
            return jsonify({"success": False, "error": "Thiếu step_idx"}), 400
        res = bot_service.toggle_transfer_void(int(step_idx))
        return jsonify(res)
    return jsonify({"success": False, "error": "Loại tin nhắn không hợp lệ"}), 400



@app.route("/api/bot/manual_transfer", methods=["POST"])
def manual_transfer():
    excess = bot_service.balancer.calculate_excess()
    excess_count = sum(len(v) for v in excess.values())
    if excess_count == 0:
        return jsonify({"success": False, "message": "Không có cược nào vượt hạn mức giữ lại để chuyển."})

    recipient = bot_service.config.get("target_recipient")
    if not recipient:
        return jsonify({"success": False, "error": "Chưa thiết lập Chat ID người nhận cược thừa."}), 400

    transfer_msg = bot_service.balancer.format_transfer_message(excess, header_prefix="Thầu Chuyển")
    ok, err = bot_service.send_telegram_message(recipient, transfer_msg, track_for_cleanup=True, tag="transfer")
    if ok:
        bot_service.balancer.commit_transfers(excess)
        bot_service.stats["transfers_sent"] += 1
        bot_service.log(f"Bắn cược thừa thủ công tới {recipient}:\n{transfer_msg}", "SUCCESS")
        return jsonify({"success": True, "message": transfer_msg})
    else:
        return jsonify({"success": False, "error": err}), 500


@app.route("/api/bot/cleanup", methods=["GET", "POST"])
def manage_cleanup():
    """Kiểm tra và kích hoạt dọn dẹp xóa dấu vết cược sau 24h"""
    if request.method == "POST":
        data = request.json or {}
        force = data.get("force", False)
        deleted, remaining = bot_service.check_and_cleanup_traces(force=force)
        return jsonify({"success": True, "deleted_count": deleted, "remaining_count": remaining})
    return jsonify({
        "tracked_messages_count": len(bot_service.tracked_messages),
        "cleanup_after_seconds": bot_service.config.get("cleanup_after_seconds", 86400),
        "tracked_sample": bot_service.tracked_messages[-20:]
    })


@app.route("/api/bot/kqxs", methods=["GET", "POST"])
def get_kqxs():
    date_arg = request.args.get("date")
    if not date_arg and request.is_json and request.json:
        date_arg = request.json.get("date")
    force = request.args.get("force") == "true" or request.method == "POST"

    if date_arg:
        kq = fetch_xsmb(date_arg)
        return jsonify(kq)

    if force or not bot_service.cached_kqxs:
        bot_service.cached_kqxs = fetch_xsmb()
    return jsonify(bot_service.cached_kqxs)


@app.route("/api/bot/send_kqxs_now", methods=["POST"])
@require_admin(lambda: bot_service)
def send_kqxs_now():
    """Gửi ngay bảng kết quả XSMB (ảnh 27 giải + Đầu/Lô tô kèm văn bản) cho danh sách người nhận đã chọn."""
    data = request.json or {}
    date_arg = str(data.get("date") or "").strip() or None
    raw_rec = data.get("recipients")
    if isinstance(raw_rec, str):
        rec_list = [x.strip() for x in re.split(r"[,;\n]+", raw_rec) if x.strip()]
    elif isinstance(raw_rec, list):
        rec_list = [str(x).strip() for x in raw_rec if str(x or "").strip()]
    else:
        rec_list = None

    targets = rec_list if rec_list else bot_service.get_kqxs_notify_recipients()
    if not targets:
        return jsonify({"success": False, "error": "Chưa có người nhận nào (hãy chọn người nhận hoặc nhập Chủ Bot)."}), 400

    kq = fetch_xsmb(date_arg)
    # Nếu test gửi trước 18h30 khi hôm nay chưa có kết quả, tự động lấy ngày gần nhất (hôm qua) để xem trước mẫu
    if (not kq.get("success") or not kq.get("is_complete")) and not date_arg:
        yesterday = (now_vn() - timedelta(days=1)).strftime("%d/%m/%Y")
        kq_prev = fetch_xsmb(yesterday)
        if kq_prev.get("success") and kq_prev.get("is_complete"):
            kq = kq_prev

    if not kq.get("success"):
        return jsonify({"success": False, "error": kq.get("error") or "Không lấy được KQXS Miền Bắc."}), 400

    res = bot_service.send_kqxs_to_recipients(kq, targets)
    return jsonify({
        "success": res["sent"] > 0,
        "date": kq.get("date", ""),
        "sent": res["sent"],
        "failed": res["failed"],
        "total": res["total"],
        "has_image": res.get("has_image", False),
        "details": res["details"],
        "error": "" if res["sent"] > 0 else "; ".join(f"{d['recipient']}: {d['error']}" for d in res["details"] if not d["ok"]),
    })


@app.route("/api/bot/report", methods=["GET"])
def get_report():
    date_arg = request.args.get("date")
    today_slash = datetime.now().strftime("%d/%m/%Y")
    target_date = date_arg or today_slash

    if date_arg:
        archive = bot_service.load_daily_archive(date_arg)
        if archive:
            settle_res = archive.get("settle_result", {})
            acc = settle_res.get("accounting", {})
            thau_txt = settle_res.get("thau_report")
            chuyen_txt = settle_res.get("chuyen_report")
            giulai_txt = settle_res.get("giulai_report")
            return jsonify({
                "from_archive": True,
                "date": archive.get("date"),
                "display_date": archive.get("display_date", date_arg),
                "saved_at": archive.get("saved_at"),
                "accounting": acc,
                "text_thau": thau_txt or format_accounting_report(acc, "thau"),
                "text_chuyen": chuyen_txt or format_accounting_report(acc, "chuyen"),
                "text_giulai": giulai_txt or format_accounting_report(acc, "giulai"),
                "summary_text": settle_res.get("summary_text", ""),
                "clients": settle_res.get("client_messages", []),
                "kqxs": archive.get("kqxs", {})
            })
        kq = fetch_xsmb(date_arg)
    else:
        if not bot_service.cached_kqxs or bot_service.cached_kqxs.get("date") != today_slash:
            bot_service.cached_kqxs = fetch_xsmb(today_slash)
        kq = bot_service.cached_kqxs

    price_cfg = bot_service.config.get("price_config")

    # KIỂM TRA BẮT BUỘC: Nếu chưa có KQXS hoặc KQXS không khớp ngày cược, KHÔNG tính ăn thua bằng kết quả cũ
    kq_date_norm = bot_service.normalize_date_format(kq.get("date"))
    target_date_norm = bot_service.normalize_date_format(target_date)
    if not kq.get("success") or not kq.get("is_complete") or (kq.get("date") and kq_date_norm != target_date_norm):
        kq_empty = {
            "success": False,
            "date": target_date,
            "error": kq.get("error") or f"Chưa có kết quả xổ số ngày {target_date}",
            "special_prize": "",
            "special_last2": "",
            "special_last3": "",
            "prizes": [],
            "all_last2": [],
            "is_complete": False
        }
        acc = calculate_board_accounting(bot_service.balancer, kq_empty, price_cfg)
        return jsonify({
            "accounting": acc,
            "text_thau": format_accounting_report(acc, "thau"),
            "text_chuyen": format_accounting_report(acc, "chuyen"),
            "text_giulai": format_accounting_report(acc, "giulai"),
            "clients": [],
            "kqxs": kq,
            "no_valid_kqxs": True,
            "error_kqxs": kq.get("error") or f"Chưa có KQXS ngày {target_date}. Không được dùng kết quả ngày cũ để tính toán."
        })

    acc = calculate_board_accounting(bot_service.balancer, kq, price_cfg)

    # Chi tiết từng khách cược (áp dụng giá riêng từng người nếu có)
    custom_client_prices = bot_service.config.get("client_prices", {})
    clients_summary = []
    for cid_str, cdata in bot_service.client_bets.items():
        c_price_cfg = bot_service.get_client_price_config(cid_str, cdata.get("username"))
        c_res = calculate_single_client_accounting(cdata, kq, c_price_cfg)
        has_custom_price = (cid_str in custom_client_prices) or (cdata.get("username") and f"@{cdata.get('username')}" in custom_client_prices) or (cdata.get("username") in custom_client_prices)
        clients_summary.append({
            "chat_id": cid_str,
            "name": cdata.get("name"),
            "username": cdata.get("username"),
            "msg_count": cdata.get("msg_count", 0),
            "has_custom_price": bool(has_custom_price),
            "custom_price": c_price_cfg if has_custom_price else None,
            "accounting": c_res["accounting"],
            "report_text": c_res["report_text"],
            "last_settled": cdata.get("last_settled")
        })

    return jsonify({
        "accounting": acc,
        "text_thau": format_accounting_report(acc, "thau"),
        "text_chuyen": format_accounting_report(acc, "chuyen"),
        "text_giulai": format_accounting_report(acc, "giulai"),
        "clients": clients_summary,
        "kqxs": kq
    })


@app.route("/api/bot/client_prices", methods=["GET", "POST", "DELETE"])
@app.route("/api/bot/client_price", methods=["GET", "POST", "DELETE"])
def manage_client_prices():
    prices = bot_service.config.get("client_prices", {})
    if request.method == "GET":
        return jsonify({"success": True, "client_prices": prices})

    data = request.json or {}
    client_key = str(data.get("client_key") or data.get("chat_id") or data.get("username") or "").strip()
    if not client_key:
        return jsonify({"success": False, "error": "Chưa chỉ định ID hoặc Username khách cược"}), 400

    if request.method == "DELETE" or data.get("action") == "delete" or ("price" in data and data.get("price") is None):
        if client_key in prices:
            del prices[client_key]
        alt_key = client_key.lstrip("@")
        if alt_key in prices:
            del prices[alt_key]
        if f"@{alt_key}" in prices:
            del prices[f"@{alt_key}"]
        bot_service.config["client_prices"] = prices
        bot_service.save_config()
        bot_service.log(f"Đã xóa cấu hình giá riêng của khách {client_key}", "INFO")
        return jsonify({"success": True, "client_prices": prices})

    # POST: Update/Set custom price
    rate_cfg = data.get("rates") or data.get("price_config") or data.get("price") or {}
    if not rate_cfg:
        return jsonify({"success": False, "error": "Chưa có thông số bảng giá"}), 400

    prices[client_key] = rate_cfg
    bot_service.config["client_prices"] = prices
    bot_service.save_config()
    bot_service.log(f"Đã cập nhật bảng giá riêng cho khách {client_key}", "SUCCESS")
    return jsonify({"success": True, "client_prices": prices})


@app.route("/api/bot/client_bets", methods=["GET"])
def get_client_bets():
    return jsonify(bot_service.client_bets)


@app.route("/api/bot/settle_now", methods=["POST"])
def settle_now():
    data = request.json or {}
    date_arg = data.get("date")
    send_tg = data.get("send_telegram", True)

    today_slash = datetime.now().strftime("%d/%m/%Y")
    target_date = (date_arg or today_slash).strip()

    kq = fetch_xsmb(target_date)
    # KIỂM TRA NGHIÊM NGẶT: Bắt buộc KQXS phải thành công, đủ 27 giải và KHỚP ĐÚNG NGÀY
    if not kq.get("success") or not kq.get("is_complete") or not kq.get("prizes"):
        err_msg = kq.get("error") or f"Chưa có kết quả xổ số ngày {target_date} để chốt tiền."
        return jsonify({
            "success": False,
            "error": err_msg,
            "detail": "Tuyệt đối không được phép lấy kết quả xổ số ngày hôm trước để tính toán chốt tiền!"
        }), 400

    # Đối chiếu ngày khớp chính xác (chuẩn hóa về định dạng DD/MM/YYYY)
    kq_date = bot_service.normalize_date_format(kq.get("date"))
    target_clean = bot_service.normalize_date_format(target_date)
    if kq_date != target_clean:
        return jsonify({
            "success": False,
            "error": f"Ngày kết quả xổ số ({kq.get('date')}) không khớp với ngày cược ({target_date}). Không được dùng kết quả ngày cũ để chốt tiền!",
            "detail": "Bắt buộc phải lấy kết quả đúng ngày khớp với ngày nhắn tin cược và thầu."
        }), 400

    res = bot_service.settle_all(
        kq,
        notify_clients=send_tg,
        notify_recipient=send_tg,
        notify_owner=send_tg,
        notify_shareholders=send_tg
    )
    bot_service._reset_after_settle(kq.get('date', ''), settle_result=res, kqxs=kq)
    if isinstance(res, dict):
        res["kqxs"] = kq
        res["cached_kqxs"] = kq
    return jsonify(res)



@app.route("/api/bot/shortcuts", methods=["GET", "POST"])
def manage_shortcuts():
    import bet_parser
    shortcuts_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "nhaptat.txt"))
    if request.method == "GET":
        content = ""
        if os.path.exists(shortcuts_path):
            try:
                with open(shortcuts_path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
            except Exception:
                pass
        count = bet_parser.reload_shorthands()
        return jsonify({
            "success": True,
            "content": content,
            "count": count,
            "path": shortcuts_path
        })

    data = request.json or {}
    content = data.get("content")
    if content is not None and isinstance(content, str):
        try:
            with open(shortcuts_path, "w", encoding="utf-8") as f:
                f.write(content)
            count = bet_parser.reload_shorthands()
            bot_service.log(f"Đã cập nhật file nhaptat.txt và nạp lại {count} từ khóa viết tắt.", "SUCCESS")
            return jsonify({"success": True, "count": count, "path": shortcuts_path})
        except Exception as e:
            return jsonify({"success": False, "error": str(e)}), 500
    else:
        count = bet_parser.reload_shorthands()
        return jsonify({"success": True, "count": count, "path": shortcuts_path})


# ==================== KÊNH ZALO WEB (SONG SONG VỚI TELEGRAM) ====================
@app.route("/api/zalo/status", methods=["GET"])
def zalo_status():
    auto_start = request.args.get("auto_start", "0") in ("1", "true", "yes")
    st = bot_service.zalo.get_status(auto_start=auto_start)
    st["zalo_enabled"] = bool(bot_service.config.get("zalo_enabled", True))
    return jsonify(st)


@app.route("/api/zalo/login_qr", methods=["POST"])
@require_admin(lambda: bot_service)
def zalo_login_qr():
    res = bot_service.zalo.start_qr_login()
    return jsonify(res), (200 if res.get("success") else 400)


@app.route("/api/zalo/reconnect", methods=["POST"])
@require_admin(lambda: bot_service)
def zalo_reconnect():
    res = bot_service.zalo.reconnect()
    return jsonify(res), (200 if res.get("success") else 400)


@app.route("/api/zalo/logout", methods=["POST"])
@require_admin(lambda: bot_service)
def zalo_logout():
    res = bot_service.zalo.logout()
    return jsonify(res)


@app.route("/api/zalo/contacts", methods=["GET"])
@require_admin(lambda: bot_service)
def zalo_contacts():
    res = bot_service.get_merged_zalo_contacts(prefer_live=True)
    return jsonify(res), (200 if res.get("success") else 400)


@app.route("/api/zalo/incoming", methods=["POST"])
def zalo_incoming():
    # Chỉ nhận webhook nội bộ từ Node.js Zalo Bridge trên localhost
    if request.remote_addr not in ("127.0.0.1", "::1", "localhost"):
        return jsonify({"success": False, "error": "Forbidden"}), 403
    data = request.json or {}
    res = bot_service.handle_zalo_incoming(data)
    return jsonify(res)


if __name__ == "__main__":
    if (bot_service.config.get("bot_token") or bot_service.config.get("zalo_enabled", True)) and bot_service.config.get("bot_mode", "auto") == "auto":
        try:
            bot_service.start()
        except Exception as e:
            print(f"[WARN] Khởi động bot tự động: {e}")
    port = int(os.environ.get("PORT", 5005))
    local_ips = get_local_ip_addresses()
    print("=" * 64)
    print("  ☆ zLo BOT SERVER (SONG SONG ZALO WEB + TELEGRAM) ☆")
    if local_ips:
        for ip in local_ips:
            print(f"  👉 ĐỊA CHỈ TRUY CẬP LAN: http://{ip}:{port}")
    else:
        print(f"  👉 ĐỊA CHỈ TRUY CẬP CỤC BỘ: http://127.0.0.1:{port}")
    print("  ⚡ Đã bật sóng dò tìm tự động (UDP Beacon Port 5006)")
    print("=" * 64)
    start_udp_beacon(port=port, beacon_port=5006)
    app.run(host="0.0.0.0", port=port, debug=False)
