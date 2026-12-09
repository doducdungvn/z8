import os
import sys
import json
import time
import threading
import requests
import re
import zipfile
import html as _html
from datetime import datetime, timezone, timedelta

VN_TZ = timezone(timedelta(hours=7))

def now_vn() -> datetime:
    return datetime.now(VN_TZ)

from bet_parser import (
    parse_bet_message,
    format_ok_receipt,
    format_ok_receipt_detailed,
    expand_filter_numbers,
    filter_parsed_bets,
    format_rejected_receipt,
    update_parsed_summary,
    strip_accents
)
from balancer import BoardBalancer
from number_limits import (
    parse_number_limit_rules,
    split_by_number_limits,
    count_bets,
)
from storage import atomic_write_json, backup_file, load_json_safe
from lottery_engine import (
    DEFAULT_PRICE_CONFIG,
    fetch_xsmb,
    format_xsmb_message,
    render_xsmb_image,
    calculate_board_accounting,
    calculate_single_client_accounting,
    calculate_shareholder_accounting,
    format_accounting_report,
    format_shareholder_report,
    format_price_config_summary,
    format_retain_config_summary
)
from zalo_connector import (
    ZaloBridgeConnector,
    is_zalo_target,
    format_zalo_chat_id,
    strip_html_for_zalo,
)

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config.json")
LOG_PATH = os.path.join(os.path.dirname(__file__), "bot_activity.log")
KNOWN_USERS_PATH = os.path.join(os.path.dirname(__file__), "known_users.json")
ZALO_CONTACTS_CACHE_PATH = os.path.join(os.path.dirname(__file__), "zalo_contacts_cache.json")
TRACKED_MESSAGES_PATH = os.path.join(os.path.dirname(__file__), "tracked_messages.json")
CLIENT_BETS_PATH = os.path.join(os.path.dirname(__file__), "client_bets.json")
PENDING_BETS_PATH = os.path.join(os.path.dirname(__file__), "pending_bets.json")
CHAT_CONVERSATIONS_PATH = os.path.join(os.path.dirname(__file__), "chat_conversations.json")


class TelegramBotService:
    def __init__(self):
        self.config = self.load_config()
        self.known_users = self.load_known_users()
        self.zalo_contacts_cache = self.load_zalo_contacts_cache()
        self.tracked_messages = self.load_tracked_messages()
        self.client_bets = self.load_client_bets()
        self.pending_bets = self.load_pending_bets()
        self.chat_conversations = self.load_chat_conversations()
        self.pending_recipient_acks = None  # Theo dõi phản hồi của người nhận cược thừa (timeout 5p)
        self.pending_client_receipts = []  # Danh sách tin xác nhận khách cược đang chờ chủ thầu Ok
        self.last_contractor_settlement = None  # Lưu bảng chốt tiền gần nhất nhận từ chủ thầu
        self.last_cleanup_ts = 0
        self.last_bet_timestamp = None
        self.shareholder_msg_counter = 0
        self.zalo = ZaloBridgeConnector()
        self.balancer = BoardBalancer(self.config.get("retain_config", {}))
        self.is_running = False
        self.polling_thread = None
        self.last_update_id = 0
        self.current_date = now_vn().strftime("%Y-%m-%d")
        self.last_daily_report_date = None
        self.is_settled_today = False
        self.cached_kqxs = None
        # Kiểm tra xem hôm nay đã chốt sổ trong daily_history chưa
        try:
            today_arch = os.path.join(DAILY_DIR, f"{self.current_date}.json")
            if os.path.exists(today_arch):
                with open(today_arch, "r", encoding="utf-8") as af:
                    ad = json.load(af)
                    if ad.get("is_settled"):
                        self.is_settled_today = True
                        self.last_daily_report_date = now_vn().strftime("%d/%m/%Y")
        except Exception:
            pass
        self.logs = []  # Ring buffer log messages (max 200)
        self.client_msg_counters = {}  # Đếm số thứ tự tin của từng khách trong ngày (Ok tin 1, Ok tin 2...)
        self.stats = {
            "messages_received": 0,
            "transfers_sent": 0,
            "last_active": None,
            "bot_info": None,
            "error_message": None
        }
        if self.config.get("bot_token"):
            try:
                self.check_bot_token()
            except Exception:
                pass

    def load_config(self) -> dict:
        if os.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                    # Bổ sung các trường mới nếu thiếu
                    if "price_config" not in cfg:
                        cfg["price_config"] = DEFAULT_PRICE_CONFIG
                    if "owner_chat_id" not in cfg:
                        cfg["owner_chat_id"] = ""
                    if "cleanup_after_seconds" not in cfg:
                        cfg["cleanup_after_seconds"] = 86400  # 24 giờ tự động xóa vết cược
                    if "cleanup_after_hours" not in cfg:
                        cfg["cleanup_after_hours"] = 24.0
                    if "admin_password" not in cfg or not cfg.get("admin_password"):
                        cfg["admin_password"] = "123456"
                    if "authenticated_admins" not in cfg:
                        cfg["authenticated_admins"] = []
                    if "shareholders" not in cfg or not isinstance(cfg.get("shareholders"), list):
                        cfg["shareholders"] = []
                    cfg.setdefault("zalo_enabled", True)
                    cfg.setdefault("auto_notify_kqxs_owner", True)
                    if "forward_contractor_to_owner" not in cfg:
                        cfg["forward_contractor_to_owner"] = False
                    if "forward_client_to_owner" not in cfg:
                        cfg["forward_client_to_owner"] = False
                    if "bet_filter_enabled" not in cfg:
                        cfg["bet_filter_enabled"] = False
                    # Tính năng: giới hạn tiền đánh theo con số (phần thừa trả lại khách)
                    cfg.setdefault("number_limit_enabled", False)
                    cfg.setdefault("number_limit_global", True)    # giới hạn tổng của cả bảng
                    cfg.setdefault("number_limit_client", False)   # giới hạn riêng từng khách
                    cfg.setdefault("number_limit_rules", "")
                    if "number_limit_defaults" not in cfg or not isinstance(cfg.get("number_limit_defaults"), dict):
                        cfg["number_limit_defaults"] = {"de": 0, "lo": 0, "bacang": 0, "xien": 0}
                    if "bot_filter_keywords" not in cfg:
                        cfg["bet_filter_keywords"] = ""
                    if "bot_mode" not in cfg:
                        cfg["bot_mode"] = "auto"
                    if "auto_notify_kqxs_owner" not in cfg:
                        cfg["auto_notify_kqxs_owner"] = True
                    if "kqxs_notify_recipients" not in cfg or not isinstance(cfg.get("kqxs_notify_recipients"), list):
                        cfg["kqxs_notify_recipients"] = []
                    if "cutoff_config" not in cfg:
                        cfg["cutoff_config"] = {
                            "de_enabled": True,
                            "de_hour": 18,
                            "de_minute": 25,
                            "lo_enabled": True,
                            "lo_hour": 18,
                            "lo_minute": 10,
                            "admin_bypass": False
                        }
                    # Đọc bổ sung từ biến môi trường (nếu có, tiện cho Cloud hosting)
                    if os.environ.get("TELEGRAM_BOT_TOKEN") and not cfg.get("bot_token"):
                        cfg["bot_token"] = os.environ.get("TELEGRAM_BOT_TOKEN")
                    if os.environ.get("TARGET_RECIPIENT") and not cfg.get("target_recipient"):
                        cfg["target_recipient"] = os.environ.get("TARGET_RECIPIENT")
                    if os.environ.get("OWNER_CHAT_ID") and not cfg.get("owner_chat_id"):
                        cfg["owner_chat_id"] = os.environ.get("OWNER_CHAT_ID")
                    if os.environ.get("ADMIN_PASSWORD") and not cfg.get("admin_password"):
                        cfg["admin_password"] = os.environ.get("ADMIN_PASSWORD")
                    cfg.setdefault("tool_name", "Z8™")
                    ch_mode = str(cfg.get("channel_mode") or "").strip().lower()
                    if ch_mode not in ("zalo", "telegram", "both"):
                        ch_mode = "both" if cfg.get("zalo_enabled", True) else "telegram"
                    cfg["channel_mode"] = ch_mode
                    cfg["zalo_enabled"] = ch_mode in ("zalo", "both")
                    cfg["telegram_enabled"] = ch_mode in ("telegram", "both")
                    if "setup_completed" not in cfg:
                        cfg["setup_completed"] = bool(str(cfg.get("bot_token") or "").strip())
                    return cfg
            except Exception as e:
                self.log(f"Lỗi đọc config.json: {e}", "WARN")
        
        # Cấu hình mặc định
        default_cfg = {
            "bot_token": "",
            "bot_mode": "auto",           # "auto" (Bật tự động) hoặc "manual" (Tắt - Treo chờ duyệt)
            "allowed_senders": ["*"],     # Mặc định * để nhận cược thuận tiện
            "target_recipient": "7715286942", # Mặc định trên localhost là @lalalew (7715286942)
            "owner_chat_id": "",          # Chat ID của chủ bảng (nhận báo cáo & lệnh admin)
            "auto_reply_client": True,    # Tự động báo nhận cược cho khách
            "auto_forward_excess": True,  # Tự động bắn cược thừa cho người nhận
            "forward_contractor_to_owner": False, # Chuyển tiếp tin nhắn chủ thầu cho chủ bot
            "forward_client_to_owner": False,     # Chuyển tiếp tin nhắn khách cược cho chủ bot
            "bet_filter_enabled": False,  # Bật/tắt bộ lọc cược cấm nhận
            "bet_filter_keywords": "",    # Từ khóa hoặc số cấm nhận
            "number_limit_enabled": False,        # Bật giới hạn tiền theo con số
            "number_limit_global": True,          # Giới hạn tổng của cả bảng
            "number_limit_client": False,         # Giới hạn riêng từng khách
            "number_limit_rules": "",             # Danh sách luật (xem number_limits.py)
            "number_limit_defaults": {"de": 0, "lo": 0, "bacang": 0, "xien": 0},  # Giới hạn chung theo loại (0 = không giới hạn)
            "cancel_detail_client": False,      # Kèm diễn giải con số cược khi nhắn hủy cho Khách
            "cancel_detail_contractor": False,  # Kèm diễn giải con số cược khi báo hủy cho Chủ thầu
            "ok_detail_client": False,          # Kèm diễn giải con số cược & giá tiền khi Ok tin cho Khách
            "ok_detail_contractor": False,      # Kèm diễn giải con số cược & giá tiền khi Ok tin cho Chủ thầu
            "auto_fetch_kqxs_daily": True,# Tự động lấy KQXS lúc 18h30
            "auto_notify_kqxs_owner": True,  # Tự động nhắn bảng KQXS khi có kết quả (~18h30)
            "kqxs_notify_recipients": [],    # Danh sách người nhận KQXS tự động (để trống = gửi cho Chủ Bot)
            "mode": "instant",            # "instant" hoặc "batch"
            "retain_config": BoardBalancer.default_config(),
            "price_config": DEFAULT_PRICE_CONFIG,
            "cleanup_after_seconds": 86400,
            "cleanup_after_hours": 24.0,
            "history_retention_hours": 36.0,
            "cutoff_config": {
                "de_enabled": True,
                "de_hour": 18,
                "de_minute": 25,
                "lo_enabled": True,
                "lo_hour": 18,
                "lo_minute": 10,
                "admin_bypass": False
            },
            "admin_password": "123456",
            "authenticated_admins": [],
            "shareholders": [],
            "tool_name": "Z8™",
            "channel_mode": "both",
            "telegram_enabled": True,
            "zalo_enabled": True,
            "setup_completed": False
        }
        self.save_config(default_cfg)
        return default_cfg

    def is_admin(self, chat_id: int | str, username: str = "") -> bool:
        """Kiểm tra một chat_id hoặc username có quyền quản trị viên hay không"""
        cid = str(chat_id).strip()
        if not cid:
            return False
        u = (username or "").strip().lstrip("@").lower()
        if not u and hasattr(self, "known_users") and cid in self.known_users:
            u = (self.known_users[cid].get("username") or "").strip().lstrip("@").lower()
        owner = str(self.config.get("owner_chat_id", "")).strip()
        if owner:
            owner_clean = owner.lstrip("@").lower()
            if cid == owner or cid == owner_clean or (u and u == owner_clean):
                return True
        admins = [str(x).strip().lstrip("@").lower() for x in self.config.get("authenticated_admins", [])]
        return cid in admins or (u and u in admins)

    @staticmethod
    def normalize_shareholders(raw_list) -> list[dict]:
        """Chuẩn hóa danh sách Cổ đông [{chat_id, name, percent}]."""
        if not isinstance(raw_list, list):
            return []
        result = []
        seen = set()
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            cid = str(item.get("chat_id", "") or item.get("id", "") or "").strip()
            if not cid:
                continue
            try:
                pct = float(item.get("percent", 0) or 0)
            except (TypeError, ValueError):
                pct = 0.0
            pct = max(0.0, min(100.0, round(pct, 2)))
            name = str(item.get("name", "") or "").strip()
            key = cid.lstrip("@").lower()
            if key in seen:
                continue
            seen.add(key)
            result.append({
                "chat_id": cid,
                "name": name,
                "percent": pct,
            })
        return result

    def get_shareholders(self) -> list[dict]:
        """Trả về danh sách cổ đông hợp lệ (có chat_id và percent > 0)."""
        raw = self.config.get("shareholders", [])
        return [s for s in self.normalize_shareholders(raw) if s.get("percent", 0) > 0]

    def is_shareholder(self, chat_id: int | str, username: str = "") -> bool:
        """Kiểm tra một chat_id hoặc username có thuộc phân quyền Cổ đông không."""
        cid = str(chat_id).strip()
        u = (username or "").strip().lstrip("@").lower()
        if not u and hasattr(self, "known_users") and cid in self.known_users:
            u = (self.known_users[cid].get("username") or "").strip().lstrip("@").lower()
        for sh in self.get_shareholders():
            sh_clean = str(sh.get("chat_id", "")).strip().lstrip("@").lower()
            if cid == sh_clean or cid == str(sh.get("chat_id", "")).strip() or (u and u == sh_clean):
                return True
        return False

    def notify_shareholders_retained(self, retained_text: str, msg_idx=None) -> int:
        """
        Sau mỗi tin cược được nhận, gửi các con số được giữ lại của tin đó cho từng Cổ đông.
        Trả về số cổ đông đã gửi thành công.
        """
        shareholders = self.get_shareholders()
        if not shareholders:
            return 0
        txt = (retained_text or "").strip()
        if not txt or txt == "Không ôm (Chuyển 100%)":
            return 0

        self.shareholder_msg_counter = getattr(self, "shareholder_msg_counter", 0) + 1
        seq = self.shareholder_msg_counter
        sent_cnt = 0
        for sh in shareholders:
            sh_cid = sh.get("chat_id", "").strip()
            pct = sh.get("percent", 0.0)
            pct_str = f"{int(pct)}" if float(pct).is_integer() else f"{pct:g}"
            msg = (
                f"🤝 <b>GIỮ LẠI TIN #{seq}</b> (Cổ phần {pct_str}%):\n"
                f"{txt}"
            )
            ok, err = self.send_telegram_message(sh_cid, msg, track_for_cleanup=True, tag="shareholder_bet")
            if ok:
                sent_cnt += 1
            else:
                self.log(f"⚠️ Lỗi gửi tin giữ lại #{seq} cho cổ đông {sh_cid}: {err}", "WARN")
        if sent_cnt > 0:
            self.log(f"🤝 Đã gửi tin giữ lại #{seq} tới {sent_cnt}/{len(shareholders)} cổ đông.", "INFO")
        return sent_cnt

    def notify_shareholders_cancel(self, retained_text: str, msg_idx=None) -> int:
        """Thông báo hủy phần giữ lại cho các Cổ đông khi khách hủy tin."""
        shareholders = self.get_shareholders()
        if not shareholders:
            return 0
        txt = (retained_text or "").strip()
        if not txt or txt == "Không ôm (Chuyển 100%)":
            return 0

        sent_cnt = 0
        for sh in shareholders:
            sh_cid = sh.get("chat_id", "").strip()
            msg = f"🚫 <b>HỦY TIN GIỮ LẠI:</b>\n{txt}"
            ok, err = self.send_telegram_message(sh_cid, msg, track_for_cleanup=True, tag="shareholder_cancel")
            if ok:
                sent_cnt += 1
            else:
                self.log(f"⚠️ Lỗi gửi báo hủy tin giữ lại cho cổ đông {sh_cid}: {err}", "WARN")
        return sent_cnt

    def get_owner_chat_id(self) -> str:
        """Lấy Chat ID dạng số của Chủ bot để gửi thông báo hệ thống / tin cược treo"""
        owner_val = str(self.config.get("owner_chat_id", "")).strip()
        if not owner_val:
            owner_val = os.environ.get("OWNER_CHAT_ID", "").strip()

        # 1. Nếu đã là số nguyên (Chat ID)
        if owner_val and (owner_val.lstrip("-").isdigit()):
            return owner_val

        # 2. Nếu là @username hoặc tên
        if owner_val:
            clean_un = owner_val.lstrip("@").lower().strip()
            if clean_un == "zeng86":
                return "1023927138"

            self.known_users = self.load_known_users()
            for uid, info in self.known_users.items():
                if str(uid) in ["11223344", "99999", "111"]:
                    continue
                if (info.get("username") or "").lower().strip() == clean_un:
                    return str(info.get("chat_id") or uid)

            for cid_str, cinfo in self.client_bets.items():
                if (cinfo.get("username") or "").lower().strip() == clean_un:
                    return str(cid_str)

        # 3. Tra trong authenticated_admins
        admins = self.config.get("authenticated_admins", [])
        for adm in admins:
            adm_str = str(adm).strip()
            if adm_str.lstrip("-").isdigit():
                return adm_str

        # 4. Fallback mặc định cho Chủ bot Zeng86
        return "1023927138"

    def is_contractor_settlement_report(self, text: str) -> bool:
        """Kiểm tra tin nhắn có phải là bảng chốt tiền / đối soát công nợ từ chủ thầu hay không"""
        if not text:
            return False
        t = text.lower().strip()
        # 1. Các từ khóa chốt tiền / đối soát phổ biến
        settle_keywords = [
            "tong nhan", "tổng nhận", "tong thu", "tổng thu", "tong tra", "tổng trả",
            "chot tien", "chốt tiền", "chot so", "chốt sổ", "bang chot", "bảng chốt",
            "tong ket", "tổng kết", "thanh toan", "thanh toán", "doi soat", "đối soát",
            "tong ket ngay", "tổng kết ngày"
        ]
        if any(k in t for k in settle_keywords):
            return True

        # 2. Định dạng tổng kết số liệu có đề / lô và dấu bằng kết quả âm/dương (= -... hoặc = +...)
        # Ví dụ: "24/09/2026: De: 491(4)=-112 Lo: 88(13)=-887 Tong nhan:-999"
        has_de_or_lo = bool(re.search(r"\b(de|đề|lo|lô)\s*:\s*\d+", t))
        has_calc_equals = bool(re.search(r"=\s*[-+]?\d+", t))
        if has_de_or_lo and has_calc_equals:
            return True

        return False

    def msg_need_auth(self) -> str:
        return (
            "🔒 <b>KHU VỰC QUẢN TRỊ ĐƯỢC BẢO VỆ BẰNG MẬT KHẨU!</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Mục này chứa dữ liệu tài chính & cấu hình của Chủ bảng.\n"
            "👉 Vui lòng nhập mật khẩu để mở khóa:\n"
            "<code>/mk &lt;mật_khẩu&gt;</code>\n"
            "<i>(Tin nhắn mật khẩu sẽ được tự động xóa ngay để bảo mật)</i>"
        )

    def save_config(self, cfg: dict = None):
        if cfg:
            self.config = cfg
        try:
            atomic_write_json(CONFIG_PATH, self.config, make_backup=True)
            if hasattr(self, "balancer"):
                self.balancer.config = self.config.get("retain_config", {})
        except Exception as e:
            self.log(f"Lỗi lưu config.json: {e}", "ERROR")

    def load_known_users(self) -> dict:
        return load_json_safe(KNOWN_USERS_PATH, default={})

    def save_known_users(self):
        try:
            atomic_write_json(KNOWN_USERS_PATH, self.known_users, make_backup=False)
        except Exception:
            pass

    def load_zalo_contacts_cache(self) -> dict:
        data = load_json_safe(
            ZALO_CONTACTS_CACHE_PATH,
            default={"self": None, "friends": [], "groups": [], "updated_at": ""},
        )
        if not isinstance(data, dict):
            data = {}
        return {
            "self": data.get("self") if isinstance(data.get("self"), dict) else None,
            "friends": data.get("friends") if isinstance(data.get("friends"), list) else [],
            "groups": data.get("groups") if isinstance(data.get("groups"), list) else [],
            "updated_at": str(data.get("updated_at") or ""),
        }

    def save_zalo_contacts_cache(self):
        try:
            atomic_write_json(ZALO_CONTACTS_CACHE_PATH, self.zalo_contacts_cache, make_backup=False)
        except Exception:
            pass

    @staticmethod
    def _normalize_zalo_contact_entry(item: dict, default_type: str = "user") -> dict:
        if not isinstance(item, dict):
            return {}
        raw_id = str(item.get("id") or "").strip()
        uid = str(item.get("uid") or "").strip()
        ctype = str(item.get("type") or default_type).strip().lower()
        if not raw_id and uid:
            prefix = "zalog:" if ctype == "group" else "zalo:"
            raw_id = f"{prefix}{uid}"
        if not raw_id:
            return {}
        if not is_zalo_target(raw_id):
            prefix = "zalog:" if ctype == "group" else "zalo:"
            raw_id = f"{prefix}{raw_id}"
        if not uid:
            uid = raw_id.split(":", 1)[1] if ":" in raw_id else raw_id
        name = str(item.get("name") or "").strip() or raw_id
        return {
            "id": raw_id,
            "uid": uid,
            "name": name,
            "type": "group" if (ctype == "group" or raw_id.lower().startswith("zalog:")) else "user",
        }

    def merge_zalo_contacts_cache(self, data: dict) -> dict:
        """Gộp danh bạ Zalo (live hoặc từ file backup) vào zalo_contacts_cache.json."""
        cache = self.load_zalo_contacts_cache()
        if not isinstance(data, dict):
            return cache

        for bucket, default_type in (("friends", "user"), ("groups", "group")):
            by_id = {}
            for existing in cache.get(bucket, []):
                norm = self._normalize_zalo_contact_entry(existing, default_type)
                if norm:
                    by_id[norm["id"].lower()] = norm
            for incoming in (data.get(bucket) or []):
                norm = self._normalize_zalo_contact_entry(incoming, default_type)
                if not norm:
                    continue
                key = norm["id"].lower()
                old = by_id.get(key)
                if not old:
                    by_id[key] = norm
                else:
                    old_name = str(old.get("name") or "").strip()
                    new_name = str(norm.get("name") or "").strip()
                    new_is_real = bool(new_name and new_name != norm["id"] and not new_name.startswith("Nhóm Zalo "))
                    old_is_real = bool(old_name and old_name != old["id"] and not old_name.startswith("Nhóm Zalo "))
                    if new_is_real or not old_is_real:
                        old["name"] = new_name or old_name
            cache[bucket] = list(by_id.values())

        if isinstance(data.get("self"), dict) and (data["self"].get("id") or data["self"].get("uid")):
            s_entry = self._normalize_zalo_contact_entry(data["self"], "user")
            if s_entry:
                s_entry["type"] = "self"
                cache["self"] = s_entry

        cache["updated_at"] = now_vn().strftime("%H:%M:%S %d/%m/%Y")
        self.zalo_contacts_cache = cache
        self.save_zalo_contacts_cache()

        # Cập nhật lại tên hiển thị cho các cuộc hội thoại cũ nếu đang chỉ hiện ID thô
        if hasattr(self, "chat_conversations") and isinstance(self.chat_conversations, dict):
            name_map = {}
            for c in cache.get("friends", []) + cache.get("groups", []):
                if c.get("id") and c.get("name") and c["name"] != c["id"]:
                    name_map[c["id"].lower()] = f"[Zalo] {c['name']}" if not str(c["name"]).startswith("[Zalo]") else c["name"]
            conv_changed = False
            for cid_k, conv in self.chat_conversations.items():
                mapped_name = name_map.get(str(cid_k).lower())
                if mapped_name:
                    cur_nm = str(conv.get("name") or "").strip()
                    if not cur_nm or cur_nm == cid_k or is_zalo_target(cur_nm):
                        conv["name"] = mapped_name
                        conv_changed = True
            if conv_changed:
                self.save_chat_conversations()

        return cache

    def get_merged_zalo_contacts(self, prefer_live: bool = True) -> dict:
        """Lấy danh bạ Zalo live (nếu đang kết nối) và tự động lưu cache; fallback về cache nếu chưa quét QR."""
        cache = self.load_zalo_contacts_cache()
        self.zalo_contacts_cache = cache
        live = None
        if prefer_live and getattr(self, "zalo", None) is not None:
            try:
                live = self.zalo.get_contacts()
            except Exception as e:
                live = {"success": False, "error": str(e), "friends": [], "groups": []}

        if isinstance(live, dict) and live.get("success"):
            merged = self.merge_zalo_contacts_cache(live)
            return {
                "success": True,
                "from_cache": False,
                "self": merged.get("self"),
                "friends": merged.get("friends", []),
                "groups": merged.get("groups", []),
                "updated_at": merged.get("updated_at", ""),
            }

        if cache.get("friends") or cache.get("groups") or cache.get("self"):
            return {
                "success": True,
                "from_cache": True,
                "self": cache.get("self"),
                "friends": cache.get("friends", []),
                "groups": cache.get("groups", []),
                "updated_at": cache.get("updated_at", ""),
                "message": "Đang dùng danh bạ Zalo đã nạp từ file backup.",
            }

        if isinstance(live, dict):
            return live
        return {"success": False, "error": "Zalo Web chưa kết nối và chưa có danh bạ dự phòng.", "friends": [], "groups": []}

    @staticmethod
    def _normalize_recipients_input(raw) -> list[str]:
        if isinstance(raw, str):
            items = [x.strip() for x in re.split(r"[,;\n]+", raw) if x.strip()]
        elif isinstance(raw, list):
            items = [str(x).strip() for x in raw if str(x or "").strip()]
        else:
            items = []
        seen = set()
        out = []
        for s in items:
            k = s.lower()
            if k not in seen:
                seen.add(k)
                out.append(s)
        return out

    def export_contacts_backup(self, extra_kqxs_recipients: list = None) -> dict:
        """Xuất bản sao lưu danh bạ Telegram + Zalo + Danh sách người nhận KQXS tự động."""
        self.known_users = self.load_known_users()
        try:
            zalo_data = self.get_merged_zalo_contacts(prefer_live=True)
        except Exception:
            zalo_data = self.load_zalo_contacts_cache()

        z_friends = zalo_data.get("friends") if isinstance(zalo_data, dict) else []
        z_groups = zalo_data.get("groups") if isinstance(zalo_data, dict) else []
        z_self = zalo_data.get("self") if isinstance(zalo_data, dict) else None

        if extra_kqxs_recipients is not None:
            kqxs_list = self._normalize_recipients_input(extra_kqxs_recipients)
        else:
            kqxs_list = self._normalize_recipients_input(self.config.get("kqxs_notify_recipients") or [])

        label_map = {}
        for uid, u in (self.known_users or {}).items():
            if not isinstance(u, dict):
                continue
            cid = str(u.get("chat_id") or uid or "").strip()
            un = str(u.get("username") or "").strip().lstrip("@")
            fn = str(u.get("first_name") or "").strip()
            lbl = fn or (f"@{un}" if un else cid)
            if cid:
                label_map[cid.lower()] = lbl
            if un:
                label_map[un.lower()] = lbl
                label_map[f"@{un.lower()}"] = lbl
        for zitem in list(z_friends or []) + list(z_groups or []) + ([z_self] if isinstance(z_self, dict) else []):
            zid = str(zitem.get("id") or "").strip()
            znm = str(zitem.get("name") or "").strip()
            if zid and znm:
                label_map[zid.lower()] = znm

        kqxs_detail = [{"id": r, "name": label_map.get(r.lower(), "")} for r in kqxs_list]

        return {
            "success": True,
            "format": "z8_contacts_backup",
            "version": 1,
            "exported_at": now_vn().strftime("%Y-%m-%d %H:%M:%S"),
            "telegram_contacts": self.known_users or {},
            "zalo_contacts": {
                "self": z_self,
                "friends": z_friends or [],
                "groups": z_groups or [],
            },
            "kqxs_notify_recipients": kqxs_list,
            "kqxs_recipients_detail": kqxs_detail,
        }

    def import_contacts_backup(self, payload: dict, restore_kqxs_recipients: bool = True, replace_kqxs_recipients: bool = True) -> dict:
        """Nạp lại danh bạ Telegram + Zalo + Danh sách người nhận KQXS từ file JSON backup."""
        if not isinstance(payload, dict):
            return {"success": False, "error": "Dữ liệu backup không hợp lệ (phải là JSON object)."}

        if not hasattr(self, "known_users") or not isinstance(self.known_users, dict):
            self.known_users = self.load_known_users()

        # Hỗ trợ cả định dạng chuẩn z8_contacts_backup lẫn file known_users.json thô
        tg_raw = payload.get("telegram_contacts")
        if tg_raw is None and "zalo_contacts" not in payload and "kqxs_notify_recipients" not in payload:
            # Kiểm tra xem payload có phải dict known_users.json trực tiếp không
            looks_like_known_users = any(
                isinstance(v, dict) and ("chat_id" in v or "user_id" in v)
                for v in payload.values()
            )
            if looks_like_known_users:
                tg_raw = payload

        tg_added = 0
        if isinstance(tg_raw, dict):
            for k, u in tg_raw.items():
                if not isinstance(u, dict):
                    continue
                uid = str(u.get("user_id") or u.get("chat_id") or k or "").strip()
                if not uid:
                    continue
                self.known_users[uid] = {
                    "user_id": uid,
                    "chat_id": u.get("chat_id") if u.get("chat_id") is not None else uid,
                    "username": str(u.get("username") or "").strip(),
                    "first_name": str(u.get("first_name") or "").strip(),
                    "updated_at": str(u.get("updated_at") or now_vn().strftime("%H:%M:%S %d/%m")),
                }
                tg_added += 1
        elif isinstance(tg_raw, list):
            for u in tg_raw:
                if not isinstance(u, dict):
                    continue
                uid = str(u.get("user_id") or u.get("chat_id") or "").strip()
                if not uid:
                    continue
                self.known_users[uid] = {
                    "user_id": uid,
                    "chat_id": u.get("chat_id") if u.get("chat_id") is not None else uid,
                    "username": str(u.get("username") or "").strip(),
                    "first_name": str(u.get("first_name") or "").strip(),
                    "updated_at": str(u.get("updated_at") or now_vn().strftime("%H:%M:%S %d/%m")),
                }
                tg_added += 1

        if tg_added > 0:
            self.save_known_users()

        zalo_raw = payload.get("zalo_contacts")
        cache = self.load_zalo_contacts_cache()
        if isinstance(zalo_raw, dict):
            cache = self.merge_zalo_contacts_cache(zalo_raw)

        kqxs_restored = False
        if restore_kqxs_recipients and "kqxs_notify_recipients" in payload:
            norm_list = self._normalize_recipients_input(payload.get("kqxs_notify_recipients"))
            if replace_kqxs_recipients:
                self.config["kqxs_notify_recipients"] = norm_list
            else:
                existing = self._normalize_recipients_input(self.config.get("kqxs_notify_recipients") or [])
                self.config["kqxs_notify_recipients"] = self._normalize_recipients_input(existing + norm_list)
            self.save_config(self.config)
            kqxs_restored = True

        return {
            "success": True,
            "telegram_imported": tg_added,
            "telegram_total": len(self.known_users),
            "zalo_friends_total": len(cache.get("friends", [])),
            "zalo_groups_total": len(cache.get("groups", [])),
            "kqxs_notify_recipients": self.config.get("kqxs_notify_recipients", []),
            "kqxs_restored": kqxs_restored,
        }

    def record_user(self, from_user: dict, chat_id: int):
        if not from_user:
            return
        uid = str(from_user.get("id"))
        username = from_user.get("username", "")
        first_name = from_user.get("first_name", "")
        self.known_users[uid] = {
            "user_id": uid,
            "chat_id": chat_id,
            "username": username,
            "first_name": first_name,
            "updated_at": now_vn().strftime("%H:%M:%S %d/%m")
        }
        self.save_known_users()

    def load_client_bets(self) -> dict:
        return load_json_safe(CLIENT_BETS_PATH, default={})

    def save_client_bets(self):
        try:
            atomic_write_json(CLIENT_BETS_PATH, self.client_bets, make_backup=True)
        except Exception:
            pass

    def load_pending_bets(self) -> list:
        return load_json_safe(PENDING_BETS_PATH, default=[])

    def save_pending_bets(self):
        try:
            atomic_write_json(PENDING_BETS_PATH, self.pending_bets, make_backup=False)
        except Exception:
            pass

    def load_chat_conversations(self) -> dict:
        data = load_json_safe(CHAT_CONVERSATIONS_PATH, default={})
        return data if isinstance(data, dict) else {}

    def save_chat_conversations(self):
        try:
            atomic_write_json(CHAT_CONVERSATIONS_PATH, self.chat_conversations, make_backup=False)
        except Exception:
            pass

    def get_contact_role_info(self, chat_id_str: str, username: str = "") -> tuple[str, str]:
        """Xác định vai trò của đối tượng giao tiếp với Bot: owner, contractor, hoặc client"""
        cid_clean = str(chat_id_str or "").strip()
        un_clean = str(username or "").strip().lstrip("@").lower()

        owner_cid = str(self.get_owner_chat_id() or "").strip()
        owner_cfg = str(self.config.get("owner_chat_id", "")).strip().lstrip("@").lower()

        target_rec = str(self.config.get("target_recipient", "")).strip()
        target_rec_clean = target_rec.lstrip("@").lower()
        target_resolved_cid = ""
        if target_rec:
            try:
                rcid, _ = self.resolve_recipient(target_rec)
                if rcid:
                    target_resolved_cid = str(rcid).strip()
            except Exception:
                pass

        # Ưu tiên nhận diện Chủ thầu (Người nhận cược thừa) nếu khớp target_recipient
        if target_rec_clean and (
            cid_clean == target_rec_clean or
            cid_clean == target_resolved_cid or
            (un_clean and un_clean == target_rec_clean)
        ):
            return "contractor", "🛸 Chủ Thầu"

        # Nhận diện Chủ Bot
        if (owner_cid and cid_clean == owner_cid) or (owner_cfg and (cid_clean.lower() == owner_cfg or (un_clean and un_clean == owner_cfg))):
            return "owner", "👑 Chủ Bot"

        return "client", "👤 Khách Cược"

    def record_chat_message(self, chat_id_str: str, direction: str, text: str, sender_name: str = "", username: str = "", tag: str = "message", peer_name: str = ""):
        """Ghi nhận 1 tin nhắn trao đổi 2 chiều giữa Bot và đối tượng (Chủ / Thầu / Khách)"""
        cid = str(chat_id_str or "").strip()
        if not cid or cid in ["11223344", "99999", "111", "web_sync"]:
            return
        if not hasattr(self, "chat_conversations") or not isinstance(self.chat_conversations, dict):
            self.chat_conversations = self.load_chat_conversations()

        # Tra cứu thông tin tên & username từ known_users / client_bets nếu chưa có
        u_info = (getattr(self, "known_users", {}) or {}).get(cid) or {}
        c_info = (getattr(self, "client_bets", {}) or {}).get(cid) or {}
        resolved_un = username or u_info.get("username") or c_info.get("username") or ""
        if is_zalo_target(resolved_un):
            resolved_un = ""
        clean_peer_name = str(peer_name or "").strip()
        if clean_peer_name == cid or is_zalo_target(clean_peer_name):
            clean_peer_name = ""

        resolved_name = (
            clean_peer_name or
            (sender_name if direction == "in" and sender_name and sender_name != "Bot" else "") or
            u_info.get("first_name") or
            c_info.get("name") or
            (f"@{resolved_un}" if resolved_un else cid)
        )
        role, role_label = self.get_contact_role_info(cid, resolved_un)

        conv = self.chat_conversations.get(cid)
        if not conv:
            conv = {
                "chat_id": cid,
                "name": resolved_name,
                "username": resolved_un,
                "role": role,
                "role_label": role_label,
                "last_updated": now_vn().strftime("%H:%M:%S %d/%m"),
                "last_ts": time.time(),
                "messages": []
            }
            self.chat_conversations[cid] = conv
        else:
            existing_name = str(conv.get("name") or "").strip()
            if resolved_name and resolved_name != cid and not is_zalo_target(resolved_name):
                if not existing_name or existing_name == cid or is_zalo_target(existing_name):
                    conv["name"] = resolved_name
            if resolved_un:
                conv["username"] = resolved_un
            elif is_zalo_target(conv.get("username")):
                conv["username"] = ""
            conv["role"] = role
            conv["role_label"] = role_label
            conv["last_updated"] = now_vn().strftime("%H:%M:%S %d/%m")
            conv["last_ts"] = time.time()

        # Làm sạch HTML cơ bản để hiển thị đẹp trong bong bóng chat
        clean_display = re.sub(r"<br\s*/?>", "\n", str(text or ""), flags=re.IGNORECASE)
        clean_display = re.sub(r"</?b>|</?i>|</?u>|</?code>|</?pre>", "", clean_display, flags=re.IGNORECASE)
        clean_display = html_lib_unescape(clean_display) if "html_lib_unescape" in globals() else clean_display.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
        final_text = clean_display.strip()

        msgs = conv.setdefault("messages", [])
        now_ts = time.time()
        # Chống ghi trùng tin nhắn đi ("out") giống hệt nhau trong vòng 12 giây
        if direction == "out":
            for prev in msgs[-3:]:
                if (
                    prev.get("direction") == "out"
                    and prev.get("text") == final_text
                    and abs(now_ts - float(prev.get("ts") or 0)) < 12.0
                ):
                    return

        msg_entry = {
            "id": f"{int(now_ts * 1000)}_{len(msgs) + 1}",
            "direction": direction,  # "in" (Đối tượng -> Bot) | "out" (Bot -> Đối tượng)
            "sender_name": (sender_name or "🤖 Bot") if direction == "out" else (sender_name or conv.get("name") or cid),
            "text": final_text,
            "timestamp": now_vn().strftime("%H:%M:%S %d/%m"),
            "ts": now_ts,
            "tag": tag
        }
        msgs.append(msg_entry)
        # Giữ tối đa 150 tin nhắn gần nhất mỗi đối tượng
        if len(msgs) > 150:
            conv["messages"] = msgs[-150:]
        self.save_chat_conversations()

    def get_chat_conversations_list(self) -> list:
        """Lấy danh sách tất cả các đối tượng đang giao tiếp với Bot (Chủ, Thầu, Khách) kèm lịch sử chat"""
        if not hasattr(self, "chat_conversations") or not isinstance(self.chat_conversations, dict):
            self.chat_conversations = self.load_chat_conversations()

        self.known_users = self.load_known_users()
        changed = False

        # 1. Đảm bảo Chủ thầu (target_recipient) luôn xuất hiện nếu đã cấu hình
        target_rec = str(self.config.get("target_recipient", "")).strip()
        target_cid = None
        if target_rec:
            rcid, _ = self.resolve_recipient(target_rec)
            target_cid = str(rcid).strip() if rcid else target_rec
            if target_cid and target_cid not in ["11223344", "99999", "111"]:
                if target_cid not in self.chat_conversations:
                    u_info = self.known_users.get(target_cid) or {}
                    un = u_info.get("username") or (target_rec.lstrip("@") if target_rec.startswith("@") else "")
                    nm = u_info.get("first_name") or (f"@{un}" if un else f"Chủ thầu ({target_rec})")
                    self.chat_conversations[target_cid] = {
                        "chat_id": target_cid,
                        "name": nm,
                        "username": un,
                        "role": "contractor",
                        "role_label": "🛸 Chủ Thầu",
                        "last_updated": u_info.get("updated_at") or now_vn().strftime("%H:%M:%S %d/%m"),
                        "last_ts": time.time() - 3600,
                        "messages": []
                    }
                    changed = True
                # Nếu chưa có lịch sử chat của Chủ thầu nhưng hôm nay đã có các bước chuyển thầu -> đồng bộ vào khung chat
                conv_thau = self.chat_conversations[target_cid]
                if not conv_thau.get("messages") and getattr(self, "balancer", None) and self.balancer.transfer_history:
                    for st in self.balancer.transfer_history:
                        t_txt = st.get("transfer_text") or st.get("message") or ""
                        if t_txt:
                            conv_thau["messages"].append({
                                "id": f"sync_tf_{st.get('step', 0)}",
                                "direction": "out",
                                "sender_name": "🤖 Bot",
                                "text": t_txt,
                                "timestamp": st.get("timestamp") or now_vn().strftime("%H:%M:%S"),
                                "ts": time.time() - 60,
                                "tag": "transfer"
                            })
                    changed = True

        # 2. Đồng bộ từ client_bets (Khách cược trong ngày)
        for cid_str, cdata in (self.client_bets or {}).items():
            cid = str(cid_str).strip()
            if not cid or cid in ["11223344", "99999", "111", "web_sync"]:
                continue
            un = cdata.get("username") or (self.known_users.get(cid) or {}).get("username") or ""
            nm = cdata.get("name") or (self.known_users.get(cid) or {}).get("first_name") or cid
            role, role_label = self.get_contact_role_info(cid, un)
            if cid not in self.chat_conversations:
                self.chat_conversations[cid] = {
                    "chat_id": cid,
                    "name": nm,
                    "username": un,
                    "role": role,
                    "role_label": role_label,
                    "last_updated": now_vn().strftime("%H:%M:%S %d/%m"),
                    "last_ts": time.time() - 1800,
                    "messages": []
                }
                changed = True
            conv_c = self.chat_conversations[cid]
            # Nếu đối tượng chưa có tin nhắn trong khung chat nhưng có lịch sử cược hôm nay -> nạp vào khung chat
            if not conv_c.get("messages") and cdata.get("history"):
                for idx, h in enumerate(cdata.get("history", [])):
                    raw_t = h.get("raw_text") or ""
                    ts_str = h.get("timestamp") or ""
                    m_idx = h.get("msg_index") or (idx + 1)
                    if raw_t:
                        conv_c["messages"].append({
                            "id": f"sync_in_{cid}_{idx}",
                            "direction": "in",
                            "sender_name": nm,
                            "text": raw_t,
                            "timestamp": ts_str,
                            "ts": time.time() - 300 + idx,
                            "tag": "bet"
                        })
                        if h.get("rejected"):
                            reply_txt = f"❌ Từ chối nhận Tin {m_idx} (Thầu trả lại / Không nhận)"
                        elif h.get("voided"):
                            if self.config.get("cancel_detail_client", False) and (h.get("parsed") or raw_t):
                                p_void = h.get("parsed") or parse_bet_message(raw_t)
                                d_lines = format_ok_receipt_detailed(p_void, m_idx).splitlines()[1:] if p_void else []
                                d_str = "\n".join(d_lines).strip() or raw_t
                                reply_txt = f"🚫 Đã hủy Tin {m_idx}:\n{d_str}"
                            else:
                                reply_txt = f"🚫 Đã hủy Tin {m_idx}"
                        elif h.get("is_ok", True):
                            if self.config.get("ok_detail_client", False) and (h.get("parsed") or raw_t):
                                p_ok = h.get("parsed") or parse_bet_message(raw_t)
                                reply_txt = format_ok_receipt_detailed(p_ok, m_idx)
                            else:
                                reply_txt = f"Ok tin {m_idx}"
                        else:
                            reply_txt = ""
                        if reply_txt:
                            conv_c["messages"].append({
                                "id": f"sync_out_{cid}_{idx}",
                                "direction": "out",
                                "sender_name": "🤖 Bot",
                                "text": reply_txt,
                                "timestamp": ts_str,
                                "ts": time.time() - 299 + idx,
                                "tag": "reply"
                            })
                changed = True

        # 3. Đồng bộ từ pending_bets (Khách đang có tin treo)
        for pb in getattr(self, "pending_bets", []):
            if pb.get("status") != "pending":
                continue
            cid = str(pb.get("chat_id") or "").strip()
            if not cid or cid in ["11223344", "99999", "111", "web_sync"]:
                continue
            un = pb.get("username") or ""
            nm = (pb.get("sender_label") or "").strip("()") or cid
            role, role_label = self.get_contact_role_info(cid, un)
            if cid not in self.chat_conversations:
                self.chat_conversations[cid] = {
                    "chat_id": cid,
                    "name": nm,
                    "username": un,
                    "role": role,
                    "role_label": role_label,
                    "last_updated": pb.get("timestamp") or now_vn().strftime("%H:%M:%S %d/%m"),
                    "last_ts": pb.get("created_at") or time.time(),
                    "messages": [{
                        "id": f"sync_pb_{pb.get('id')}",
                        "direction": "in",
                        "sender_name": nm,
                        "text": pb.get("raw_text") or "",
                        "timestamp": pb.get("timestamp") or "",
                        "ts": pb.get("created_at") or time.time(),
                        "tag": "pending_bet"
                    }]
                }
                changed = True

        # 4. Đồng bộ từ known_users (Tất cả người dùng đã từng tương tác với Bot: Chủ, Thầu, Khách)
        for uid, uinfo in (self.known_users or {}).items():
            cid = str(uinfo.get("chat_id") or uid).strip()
            if not cid or cid in ["11223344", "99999", "111", "web_sync"]:
                continue
            un = uinfo.get("username") or ""
            nm = uinfo.get("first_name") or (f"@{un}" if un else cid)
            role, role_label = self.get_contact_role_info(cid, un)
            if cid not in self.chat_conversations:
                self.chat_conversations[cid] = {
                    "chat_id": cid,
                    "name": nm,
                    "username": un,
                    "role": role,
                    "role_label": role_label,
                    "last_updated": uinfo.get("updated_at") or "",
                    "last_ts": 0,
                    "messages": []
                }
                changed = True
            else:
                self.chat_conversations[cid]["role"] = role
                self.chat_conversations[cid]["role_label"] = role_label
                if nm and (not self.chat_conversations[cid].get("name") or self.chat_conversations[cid].get("name") == cid):
                    self.chat_conversations[cid]["name"] = nm
                if un:
                    self.chat_conversations[cid]["username"] = un

        if changed:
            self.save_chat_conversations()

        # Lọc bỏ các tài khoản test ảo và sắp xếp theo thứ tự ưu tiên: Chủ Thầu -> Chủ Bot -> Khách có tin nhắn mới nhất
        result = []
        role_priority = {"contractor": 0, "owner": 1, "client": 2}
        for cid, conv in self.chat_conversations.items():
            if str(cid) in ["11223344", "99999", "111", "web_sync"]:
                continue
            role, role_label = self.get_contact_role_info(cid, conv.get("username", ""))
            conv["role"] = role
            conv["role_label"] = role_label
            result.append(conv)

        result.sort(key=lambda c: (
            0 if len(c.get("messages", [])) > 0 else 1,
            role_priority.get(c.get("role", "client"), 2),
            -(c.get("last_ts") or 0)
        ))
        return result

    def send_direct_chat_message(self, target: str, text: str) -> dict:
        """Gửi tin nhắn trực tiếp từ giao diện Web tới đối tượng (Chủ / Thầu / Khách) dưới danh nghĩa là Bot"""
        clean_target = str(target or "").strip()
        clean_text = str(text or "").strip()
        if not clean_target:
            return {"success": False, "error": "Chưa chọn đối tượng nhận tin nhắn"}
        if not clean_text:
            return {"success": False, "error": "Nội dung tin nhắn không được để trống"}

        ok, err = self.send_telegram_message(clean_target, clean_text, force=True, tag="manual_chat")
        if ok:
            self.log(f"💬 [Chat Trực Tiếp] Bot -> {clean_target}: {clean_text}", "SUCCESS")
            return {"success": True, "chat_id": clean_target}
        return {"success": False, "error": err or "Không thể gửi tin nhắn"}

    def clear_chat_conversation(self, chat_id_str: str) -> bool:
        cid = str(chat_id_str or "").strip()
        if cid in self.chat_conversations:
            self.chat_conversations[cid]["messages"] = []
            self.save_chat_conversations()
            return True
        return False

    def get_next_pending_id(self) -> int:
        if not hasattr(self, "pending_bets") or not self.pending_bets:
            return 1
        return max(int(b.get("id", 0)) for b in self.pending_bets) + 1

    def add_pending_bet(self, chat_id_str: str, sender_label: str, username: str, parsed: dict, raw_text: str = "", user_msg_id: int = None, filter_return_msg: str = "") -> dict:
        pid = self.get_next_pending_id()
        item = {
            "id": pid,
            "chat_id": chat_id_str,
            "sender_label": sender_label,
            "username": username,
            "timestamp": now_vn().strftime("%H:%M:%S %d/%m"),
            "raw_text": raw_text,
            "parsed": json.loads(json.dumps(parsed)),
            "filter_return_msg": filter_return_msg,
            "user_msg_id": user_msg_id,
            "status": "pending",
            "created_at": time.time()
        }
        self.pending_bets.append(item)
        self.save_pending_bets()
        return item

    def record_client_bet(self, chat_id_str: str, sender_label: str, username: str, parsed: dict, raw_text: str = "", msg_index: int = 1, transfer_text: str = "", retain_text: str = "", user_msg_id: int = None):
        c = self.client_bets.setdefault(chat_id_str, {
            "name": sender_label,
            "username": username,
            "de": {},
            "lo": {},
            "bacang": {},
            "xien": [],
            "history": [],
            "msg_count": 0,
            "last_settled": None
        })
        c["name"] = sender_label
        c["username"] = username
        c["msg_count"] = c.get("msg_count", 0) + 1

        if "history" not in c:
            c["history"] = []

        if raw_text:
            c["history"].append({
                "timestamp": now_vn().strftime("%H:%M:%S %d/%m"),
                "raw_text": raw_text,
                "msg_index": msg_index,
                "summary": parsed.get("summary", {}),
                "invalid_items": parsed.get("invalid_items", []),
                "parsed": parsed,
                "voided": False,
                "is_ok": True,
                "transfer_text": transfer_text,  # Nội dung cân chuyển sang thầu (nếu có)
                "retain_text": retain_text,       # Tóm tắt phần giữ lại
                "user_msg_id": user_msg_id
            })


        for b in parsed.get("de", []):
            num = str(b["number"]).zfill(2)
            c["de"][num] = c["de"].get(num, 0.0) + float(b["amount"])

        for b in parsed.get("lo", []):
            num = str(b["number"]).zfill(2)
            c["lo"][num] = c["lo"].get(num, 0.0) + float(b["amount"])

        for b in parsed.get("bacang", []):
            num = str(b["number"]).zfill(3)
            c["bacang"][num] = c["bacang"].get(num, 0.0) + float(b["amount"])

        all_xien = parsed.get("xien2", []) + parsed.get("xien3", []) + parsed.get("xien4", [])
        for b in all_xien:
            c.setdefault("xien", []).append({
                "numbers": [str(x).zfill(2) for x in b["numbers"]],
                "amount": float(b["amount"])
            })

        self.save_client_bets()

    def update_last_bet_transfer(self, chat_id_str: str, transfer_text: str = "", retain_text: str = "", is_ok: bool = True):
        """Cập nhật thông tin cân chuyển/giữ lại và trạng thái Ok vào item lịch sử cuối cùng của khách.
        Được gọi SAU khi đã tính toán excess, để lưu vào Hộp Thư hiển thị cho admin xem."""
        if chat_id_str in self.client_bets:
            hist = self.client_bets[chat_id_str].get("history", [])
            if hist:
                hist[-1]["transfer_text"] = transfer_text
                hist[-1]["retain_text"] = retain_text
                hist[-1]["is_ok"] = is_ok
                self.save_client_bets()

    def recompute_client_totals(self, chat_id_str: str):
        """Tính toán lại tổng cược tích lũy của 1 khách từ các tin nhắn ĐÃ OK và chưa bị hủy bỏ (voided=False, is_ok=True)"""
        if chat_id_str not in self.client_bets:
            return
        c = self.client_bets[chat_id_str]
        c["de"] = {}
        c["lo"] = {}
        c["bacang"] = {}
        c["xien"] = []
        for h in c.get("history", []):
            if h.get("voided", False) or h.get("is_ok") is False:
                continue
            p = h.get("parsed")
            if not p and h.get("raw_text"):
                p = parse_bet_message(h.get("raw_text", ""))
                if self.config.get("bet_filter_enabled", False) and self.config.get("bet_filter_keywords", ""):
                    b2d, b3d = expand_filter_numbers(self.config.get("bet_filter_keywords", ""))
                    p, _ = filter_parsed_bets(p, b2d, b3d)
            if p:
                for b in p.get("de", []):
                    num = str(b["number"]).zfill(2)
                    c["de"][num] = c["de"].get(num, 0.0) + float(b["amount"])
                for b in p.get("lo", []):
                    num = str(b["number"]).zfill(2)
                    c["lo"][num] = c["lo"].get(num, 0.0) + float(b["amount"])
                for b in p.get("bacang", []):
                    num = str(b["number"]).zfill(3)
                    c["bacang"][num] = c["bacang"].get(num, 0.0) + float(b["amount"])
                all_xien = p.get("xien2", []) + p.get("xien3", []) + p.get("xien4", [])
                for b in all_xien:
                    c["xien"].append({
                        "numbers": [str(x).zfill(2) for x in b["numbers"]],
                        "amount": float(b["amount"])
                    })
        self.save_client_bets()

    def rebuild_board_from_active_bets(self):
        """Tái cấu trúc lại bảng cược balancer từ tất cả các tin cược ĐÃ OK và chưa bị hủy bỏ"""
        self.balancer.de_sums = {}
        self.balancer.lo_sums = {}
        self.balancer.bacang_sums = {}
        self.balancer.xien_bets = []

        for cid_str, cdata in self.client_bets.items():
            for h in cdata.get("history", []):
                if h.get("voided", False) or h.get("is_ok") is False:
                    continue
                p = h.get("parsed")
                if not p and h.get("raw_text"):
                    p = parse_bet_message(h.get("raw_text", ""))
                    if self.config.get("bet_filter_enabled", False) and self.config.get("bet_filter_keywords", ""):
                        b2d, b3d = expand_filter_numbers(self.config.get("bet_filter_keywords", ""))
                        p, _ = filter_parsed_bets(p, b2d, b3d)
                if p:
                    for item in p.get('de', []):
                        self.balancer.de_sums[item['number']] = self.balancer.de_sums.get(item['number'], 0.0) + item['amount']
                    for item in p.get('lo', []):
                        self.balancer.lo_sums[item['number']] = self.balancer.lo_sums.get(item['number'], 0.0) + item['amount']
                    for item in p.get('bacang', []):
                        self.balancer.bacang_sums[item['number']] = self.balancer.bacang_sums.get(item['number'], 0.0) + item['amount']
                    for cat in ['xien2', 'xien3', 'xien4']:
                        for item in p.get(cat, []):
                            self.balancer.xien_bets.append(item)

        self.balancer.recalculate_cumulative_transfers()

    def get_all_raw_messages(self) -> list:
        """Lấy danh sách tất cả tin nhắn gốc đã nhận từ các khách (bao gồm cả tin đang treo chờ duyệt)"""
        all_msgs = []
        for cid_str, cdata in self.client_bets.items():
            name = cdata.get("name") or cid_str
            username = cdata.get("username") or ""
            history = cdata.get("history") or []
            for h_idx, item in enumerate(history):
                all_msgs.append({
                    "chat_id": cid_str,
                    "sender_name": name,
                    "username": username,
                    "timestamp": item.get("timestamp"),
                    "raw_text": item.get("raw_text"),
                    "msg_index": item.get("msg_index"),
                    "history_idx": h_idx,
                    "summary": item.get("summary", {}),
                    "invalid_items": item.get("invalid_items", []),
                    "voided": item.get("voided", False) and not item.get("rejected", False),
                    "reject_reason": item.get("cancel_reason", "") if item.get("rejected", False) else "",
                    "transfer_text": item.get("transfer_text", ""),
                    "retained_text": item.get("retained_text") or item.get("retain_text", ""),
                    "is_pending": (not item.get("is_ok", True)) and not item.get("voided", False),
                    "status": "rejected" if item.get("rejected", False) else ("voided" if item.get("voided", False) else ("pending" if not item.get("is_ok", True) else "active"))
                })

        for pb in getattr(self, "pending_bets", []):
            if pb.get("status") == "approved":
                continue
            all_msgs.append({
                "chat_id": pb.get("chat_id"),
                "sender_name": pb.get("sender_label") or pb.get("chat_id"),
                "username": pb.get("username", ""),
                "timestamp": pb.get("timestamp"),
                "raw_text": pb.get("raw_text"),
                "msg_index": pb.get("msg_idx", 0),
                "pending_id": pb.get("id"),
                "summary": pb.get("parsed", {}).get("summary", {}),
                "invalid_items": pb.get("parsed", {}).get("invalid_items", []),
                "voided": False,
                "transfer_text": pb.get("transfer_text", ""),
                "retained_text": pb.get("retained_text") or pb.get("retain_text", ""),
                "is_pending": (pb.get("status") == "pending"),
                "status": pb.get("status", "pending")
            })

        return all_msgs

    @staticmethod
    def _next_counter_base(hist: list) -> int:
        """Tính cơ số thứ tự tin của khách dựa trên tin HỢP LỆ (chưa hủy/từ chối) có số thứ tự lớn nhất:
        - Chỉ có tin 1 mà hủy tin 1 -> không còn tin hợp lệ nào -> base = 0 -> tin mới sẽ là tin 1.
        - Có tin 1, tin 2 mà hủy tin 2 -> tin hợp lệ lớn nhất là tin 1 -> base = 1 -> tin mới sẽ là tin 2.
        - Có tin 1, tin 2 mà hủy tin 1 -> tin hợp lệ lớn nhất là tin 2 -> base = 2 -> tin mới sẽ là tin 3.
        """
        best = 0
        for h in hist:
            if h.get("voided", False) or h.get("rejected", False):
                continue
            try:
                best = max(best, int(h.get("msg_index") or 0))
            except (TypeError, ValueError):
                pass
        return best

    def toggle_client_message_void(self, chat_id_str: str, history_idx: int) -> dict:
        """Bật/tắt trạng thái bỏ qua tin nhắn cược của khách, đồng thời tự động hủy/khôi phục cược chuyển thầu tương ứng"""
        if chat_id_str in self.client_bets:
            hist = self.client_bets[chat_id_str].get("history", [])
            if 0 <= history_idx < len(hist):
                item = hist[history_idx]
                if item.get("rejected", False):
                    return {"success": False, "error": "Tin này đã bị từ chối / thầu trả lại (không nhận), không thể khôi phục"}
                item["voided"] = not item.get("voided", False)
                is_voided = item["voided"]

                # 1. Tự động hủy đồng bộ các bước chuyển thầu sinh ra từ tin cược này
                m_idx = item.get("msg_index")
                affected_transfers = self.balancer.void_transfers_for_client_bet(
                    client_chat_id=chat_id_str,
                    client_history_idx=history_idx,
                    client_msg_idx=m_idx,
                    voided=is_voided
                )

                # 2. Tính lại tiền cược của khách và nạp lại bảng Balancer
                self.recompute_client_totals(chat_id_str)
                self.rebuild_board_from_active_bets()

                # 3. Đồng bộ lại số thứ tự tin hợp lệ của khách
                # Nếu tin bị bỏ qua, số tin hợp lệ lùi lại để tin tiếp theo khách gửi sẽ nhận đúng số thứ tự
                self.client_msg_counters[chat_id_str] = self._next_counter_base(hist)

                status_txt = "BỎ QUA (không tính tiền)" if is_voided else "KHÔI PHỤC tính tiền"
                tf_note = f" (Đã tự động hủy {affected_transfers} bước chuyển thầu tương ứng)" if (is_voided and affected_transfers > 0) else ""
                self.log(f"Đã {status_txt} tin #{history_idx + 1} của khách {chat_id_str}{tf_note}. Đã cập nhật lại bảng cược & tiền thầu.", "SUCCESS")
                return {"success": True, "voided": is_voided, "affected_transfers": affected_transfers}
        return {"success": False, "error": "Không tìm thấy tin nhắn"}

    def toggle_transfer_void(self, step_idx: int) -> dict:
        """Bật/tắt trạng thái bỏ qua tin chuyển cho chủ thầu"""
        voided = self.balancer.toggle_transfer_void(step_idx)
        status_txt = "BỎ QUA (không tính thầu)" if voided else "KHÔI PHỤC tính thầu"
        self.log(f"Đã {status_txt} tin chuyển #{step_idx + 1}. Đã cập nhật lại bảng cược & tiền thầu.", "SUCCESS")
        return {"success": True, "voided": voided}

    def _check_cancel_cutoff(self, has_de: bool, has_lo: bool, msg_idx = None) -> tuple[bool, str]:
        """Kiểm tra điều kiện: Trước 1 phút khi hết giờ nhận cược của loại hình nào
        thì không cho phép hủy tin có chứa loại hình đó (và khi đã hết giờ cũng không hủy được).
        """
        cutoff_cfg = self.config.get("cutoff_config", {})
        de_enabled = cutoff_cfg.get("de_enabled", True)
        try:
            de_hour = int(cutoff_cfg.get("de_hour", 18))
            de_minute = int(cutoff_cfg.get("de_minute", 25))
        except Exception:
            de_hour, de_minute = 18, 25

        lo_enabled = cutoff_cfg.get("lo_enabled", True)
        try:
            lo_hour = int(cutoff_cfg.get("lo_hour", 18))
            lo_minute = int(cutoff_cfg.get("lo_minute", 10))
        except Exception:
            lo_hour, lo_minute = 18, 10

        now_v = now_vn()
        cur_min = now_v.hour * 60 + now_v.minute

        # Thời hạn hủy: trước giờ hết nhận 1 phút
        lo_cancel_deadline = (lo_hour * 60 + lo_minute) - 1
        de_cancel_deadline = (de_hour * 60 + de_minute) - 1

        lo_dl_h = (lo_cancel_deadline // 60) % 24
        lo_dl_m = lo_cancel_deadline % 60

        de_dl_h = (de_cancel_deadline // 60) % 24
        de_dl_m = de_cancel_deadline % 60

        is_lo_expired = lo_enabled and (cur_min >= lo_cancel_deadline)
        is_de_expired = de_enabled and (cur_min >= de_cancel_deadline)

        prefix = f"tin #{msg_idx} " if msg_idx else ""

        # Nếu tin có chứa Lô và đã quá hạn hủy Lô (trước giờ khóa 1 phút hoặc đã hết giờ)
        if has_lo and is_lo_expired:
            return False, f"⚠️ Không thể hủy {prefix}(cược Lô chỉ được hủy trước {lo_dl_h:02d}:{lo_dl_m:02d})."

        # Nếu tin có chứa Đề và đã quá hạn hủy Đề (trước giờ khóa 1 phút hoặc đã hết giờ)
        if has_de and is_de_expired:
            return False, f"⚠️ Không thể hủy {prefix}(cược Đề chỉ được hủy trước {de_dl_h:02d}:{de_dl_m:02d})."

        return True, ""

    def cancel_client_bet_by_index(self, chat_id_str: str, sender_label: str, target_msg_idx: int = None, target_msg_id: int = None, target_raw_text: str = None, is_admin: bool = False) -> dict:
        """Xử lý yêu cầu hủy tin cược từ khách (VD: 'hủy tin 1' hoặc reply tin cược nhắn 'hủy').
        Thực hiện đầy đủ:
        1. Tìm tin cược theo msg_index, message_id (reply), hoặc raw_text của khách đó.
        2. Đánh dấu HỦY (Void) tin cược của khách và tính lại tiền cược.
        3. HỦY các bước chuyển thầu sinh ra từ tin cược này và dựng lại bảng balancer.
        4. Gửi tin nhắn thông báo hủy cho CHỦ THẦU (KHÔNG nhắc đến khách để bảo mật).
        5. Thông báo cho Chủ Bot (có ghi rõ khách nào để chủ bot quản lý).
        6. Trả về câu phản hồi gửi lại cho khách (VD: 'Đã hủy tin 1' - KHÔNG nhắc đến thầu).
        """
        cid_str = str(chat_id_str).strip()

        # 1. Kiểm tra nếu là tin treo (chưa duyệt)
        if hasattr(self, "pending_bets"):
            for i, pb in enumerate(self.pending_bets):
                match = False
                if str(pb.get("chat_id")) == cid_str:
                    if target_msg_idx is not None and pb.get("msg_idx") == target_msg_idx:
                        match = True
                    elif target_msg_id is not None and pb.get("user_msg_id") == target_msg_id:
                        match = True
                    elif target_raw_text and pb.get("raw_text", "").strip() == target_raw_text.strip():
                        match = True

                if match:
                    m_idx = pb.get("msg_idx", target_msg_idx or pb.get("id"))
                    raw_txt = pb.get("raw_text", "").strip()

                    # Kiểm tra quy tắc trước 1 phút khi hết giờ không được hủy
                    pb_parsed = pb.get("parsed") or {}
                    pb_summary = pb_parsed.get("summary") or pb.get("summary") or {}
                    has_de = bool(pb_summary.get("de_count", 0) > 0 or pb_summary.get("bacang_count", 0) > 0 or pb_parsed.get("de") or pb_parsed.get("bacang"))
                    has_lo = bool(pb_summary.get("lo_count", 0) > 0 or pb_summary.get("xien_count", 0) > 0 or pb_parsed.get("lo") or pb_parsed.get("xien2") or pb_parsed.get("xien3") or pb_parsed.get("xien4"))
                    if not has_de and not has_lo and raw_txt:
                        p_fb = parse_bet_message(raw_txt)
                        s_fb = p_fb.get("summary", {})
                        has_de = bool(s_fb.get("de_count", 0) > 0 or s_fb.get("bacang_count", 0) > 0)
                        has_lo = bool(s_fb.get("lo_count", 0) > 0 or s_fb.get("xien_count", 0) > 0)

                    cutoff_cfg = self.config.get("cutoff_config", {})
                    admin_bypass = bool(cutoff_cfg.get("admin_bypass", False))
                    if not (is_admin and admin_bypass):
                        can_cancel, err_cancel = self._check_cancel_cutoff(has_de, has_lo, m_idx)
                        if not can_cancel:
                            self.log(f"Khách {sender_label}: {err_cancel}", "WARN")
                            return {
                                "success": False,
                                "client_reply": err_cancel,
                                "cancelled_transfers": 0
                            }

                    self.pending_bets.pop(i)
                    self.save_pending_bets()
                    self.log(f"Đã hủy tin treo #{m_idx} của khách {sender_label}", "SUCCESS")
                    include_details_client = bool(self.config.get("cancel_detail_client", False))
                    c_reply = f"Đã hủy tin {m_idx}:\n{raw_txt}" if (include_details_client and raw_txt) else f"Đã hủy tin {m_idx}"
                    return {
                        "success": True,
                        "client_reply": c_reply,
                        "cancelled_transfers": 0
                    }

        # 2. Tìm trong client_bets
        target_client_key = None
        if cid_str in self.client_bets:
            target_client_key = cid_str
        else:
            for k, c in self.client_bets.items():
                if str(k) == cid_str or str(k).lstrip("@") == cid_str.lstrip("@") or str(c.get("username", "")).lstrip("@") == cid_str.lstrip("@"):
                    target_client_key = k
                    break

        if not target_client_key or target_client_key not in self.client_bets:
            lbl = f"#{target_msg_idx}" if target_msg_idx else ""
            return {
                "success": False,
                "client_reply": f"Không tìm thấy tin cược {lbl} để hủy.".strip(),
                "cancelled_transfers": 0
            }

        client_data = self.client_bets[target_client_key]
        hist = client_data.get("history", [])

        # Tìm tin cược trong history
        found_hist_idx = None
        found_item = None

        # Ưu tiên 1: Theo target_msg_idx (nếu có chỉ định) - ưu tiên tin đang hợp lệ (chưa hủy) mới nhất trước
        if target_msg_idx is not None:
            for idx in range(len(hist) - 1, -1, -1):
                item = hist[idx]
                if item.get("msg_index") == target_msg_idx and not item.get("voided", False):
                    found_hist_idx = idx
                    found_item = item
                    break
            if found_item is None:
                for idx in range(len(hist) - 1, -1, -1):
                    item = hist[idx]
                    if item.get("msg_index") == target_msg_idx:
                        found_hist_idx = idx
                        found_item = item
                        break
            # Fallback theo vị trí index nếu phù hợp
            if found_item is None and 0 <= (target_msg_idx - 1) < len(hist):
                found_hist_idx = target_msg_idx - 1
                found_item = hist[found_hist_idx]

        # Ưu tiên 2: Theo message_id của tin nhắn khách được reply
        if found_item is None and target_msg_id is not None:
            for idx in range(len(hist) - 1, -1, -1):
                item = hist[idx]
                if item.get("user_msg_id") == target_msg_id:
                    found_hist_idx = idx
                    found_item = item
                    break

        # Ưu tiên 3: Theo nội dung tin cược raw_text
        if found_item is None and target_raw_text:
            clean_tgt = target_raw_text.strip()
            for idx in range(len(hist) - 1, -1, -1):
                item = hist[idx]
                if item.get("raw_text", "").strip() == clean_tgt and not item.get("voided", False):
                    found_hist_idx = idx
                    found_item = item
                    break

        # Ưu tiên 4: Nếu không có target_msg_idx và khách chỉ có đúng 1 tin chưa hủy
        if found_item is None and target_msg_idx is None:
            unvoided = [(i, it) for i, it in enumerate(hist) if not it.get("voided", False)]
            if len(unvoided) == 1:
                found_hist_idx, found_item = unvoided[0]

        if found_item is None:
            lbl = f"#{target_msg_idx}" if target_msg_idx else ""
            return {
                "success": False,
                "client_reply": f"Không tìm thấy tin cược {lbl} để hủy.".strip(),
                "cancelled_transfers": 0
            }

        target_msg_idx = found_item.get("msg_index", found_hist_idx + 1)

        if found_item.get("voided", False):
            return {
                "success": True,
                "client_reply": f"Tin #{target_msg_idx} đã được hủy trước đó rồi.",
                "cancelled_transfers": 0
            }

        # Kiểm tra trước 1 phút khi hết giờ không cho hủy tin có loại hình đó
        item_parsed = found_item.get("parsed") or {}
        item_summary = found_item.get("summary") or item_parsed.get("summary") or {}
        has_de = bool(item_summary.get("de_count", 0) > 0 or item_summary.get("bacang_count", 0) > 0 or item_parsed.get("de") or item_parsed.get("bacang"))
        has_lo = bool(item_summary.get("lo_count", 0) > 0 or item_summary.get("xien_count", 0) > 0 or item_parsed.get("lo") or item_parsed.get("xien2") or item_parsed.get("xien3") or item_parsed.get("xien4"))
        if not has_de and not has_lo and found_item.get("raw_text"):
            p_fb = parse_bet_message(found_item["raw_text"])
            s_fb = p_fb.get("summary", {})
            has_de = bool(s_fb.get("de_count", 0) > 0 or s_fb.get("bacang_count", 0) > 0)
            has_lo = bool(s_fb.get("lo_count", 0) > 0 or s_fb.get("xien_count", 0) > 0)

        cutoff_cfg = self.config.get("cutoff_config", {})
        admin_bypass = bool(cutoff_cfg.get("admin_bypass", False))
        if not (is_admin and admin_bypass):
            can_cancel, err_cancel = self._check_cancel_cutoff(has_de, has_lo, target_msg_idx)
            if not can_cancel:
                self.log(f"Khách {sender_label}: {err_cancel}", "WARN")
                if self.config.get("forward_client_to_owner", False):
                    owner_cid = self.get_owner_chat_id()
                    if owner_cid:
                        self.send_telegram_message(str(owner_cid), f"⚠️ [TỪ CHỐI HỦY] Khách {sender_label} xin hủy tin #{target_msg_idx} nhưng: {err_cancel}", force=True, tag="owner_alert")
                return {
                    "success": False,
                    "client_reply": err_cancel,
                    "cancelled_transfers": 0
                }

        # Đánh dấu HỦY tin cược của khách
        found_item["voided"] = True
        raw_text_cancelled = found_item.get("raw_text", "")

        # 3. Hủy đồng bộ các bước chuyển thầu tương ứng trong balancer.transfer_history
        transfers_to_notify = []
        for h in getattr(self.balancer, "transfer_history", []):
            h_cid = str(h.get("client_chat_id", "")).strip()
            h_idx = h.get("client_history_idx")
            m_idx = h.get("client_msg_idx")

            match = False
            if h_cid == target_client_key:
                if found_hist_idx is not None and h_idx is not None:
                    match = (h_idx == found_hist_idx)
                elif m_idx is not None and m_idx == target_msg_idx:
                    match = True

            if match and not h.get("voided", False):
                h["voided"] = True
                transfers_to_notify.append(h)

        if transfers_to_notify:
            self.balancer.recalculate_cumulative_transfers()

        # Tính lại tiền cược của khách và nạp lại bảng Balancer
        self.recompute_client_totals(target_client_key)
        self.rebuild_board_from_active_bets()
        self.save_client_bets()

        # Đồng bộ lại số thứ tự tin của khách theo quy tắc:
        # chỉ có tin 1 mà hủy -> tin mới là 1; có >=2 tin hủy tin cuối -> lùi về số đó; hủy tin đầu -> giữ tiếp sau số lớn nhất
        self.client_msg_counters[target_client_key] = self._next_counter_base(hist)

        # 4. Gửi tin nhắn thông báo HỦY SANG CHỦ THẦU (target_recipient)
        # BẢO MẬT TUYỆT ĐỐI: KHÔNG NHẮC ĐẾN TÊN HOẶC TIN CỦA KHÁCH KHI GỬI CHỦ THẦU
        # Chỉ gửi thông báo ngắn gọn: "Hủy tin 1", "Hủy tin 2"... KHÔNG viết thêm diễn giải các con số cược
        target_recipient = self.config.get("target_recipient", "").strip()
        contractor_notified = False
        include_details_contractor = bool(self.config.get("cancel_detail_contractor", False))
        if transfers_to_notify and target_recipient:
            sent_cancel_steps = set()
            for t_item in transfers_to_notify:
                step_num = t_item.get("step")
                cancel_num = step_num if (step_num is not None and str(step_num).strip() != "") else (target_msg_idx or 1)
                if cancel_num in sent_cancel_steps:
                    continue
                sent_cancel_steps.add(cancel_num)

                if include_details_contractor:
                    t_text = t_item.get("transfer_text", "").strip()
                    if not t_text:
                        transferred_dict = t_item.get("transferred", {})
                        t_text = self.balancer.format_transfer_message(transferred_dict, include_header=False)
                    cancel_contractor_msg = f"Hủy tin {cancel_num}:\n{t_text}" if t_text else f"Hủy tin {cancel_num}"
                else:
                    cancel_contractor_msg = f"Hủy tin {cancel_num}"

                ok, err = self.send_telegram_message(target_recipient, cancel_contractor_msg, track_for_cleanup=True, tag="transfer_cancel")
                if ok:
                    contractor_notified = True
                    self.log(f"📤 Đã gửi tin báo HỦY CƯỢC sang chủ thầu {target_recipient}: {cancel_contractor_msg}", "SUCCESS")
                else:
                    self.log(f"⚠️ Không gửi được tin báo hủy sang chủ thầu {target_recipient}: {err}", "WARN")

        # 5. Thông báo cho Chủ Bot (owner_chat_id)
        # CHỈ GỬI CHO CHỦ BOT MỚI NÊU RÕ KHÁCH NÀO ĐỂ CHỦ BOT QUẢN LÝ
        owner_cid = self.get_owner_chat_id()
        if owner_cid:
            owner_msg = (
                f"🔔 <b>KHÁCH HỦY TIN #{target_msg_idx}:</b>\n"
                f"👤 Khách: {sender_label}\n"
                f"📝 Nội dung tin hủy: <code>{raw_text_cancelled}</code>"
            )
            self.send_telegram_message(str(owner_cid), owner_msg, force=True, tag="owner_alert")

        # 5b. Thông báo hủy phần giữ lại cho Cổ đông (nếu tin này có phần giữ lại)
        cancelled_retain_txt = str(found_item.get("retain_text", "") or "").strip()
        if cancelled_retain_txt and cancelled_retain_txt != "Không ôm (Chuyển 100%)":
            self.notify_shareholders_cancel(cancelled_retain_txt, msg_idx=target_msg_idx)

        include_details_client = bool(self.config.get("cancel_detail_client", False))
        if include_details_client and (item_parsed or raw_text_cancelled):
            p_cancel = item_parsed if (item_parsed and any(item_parsed.get(k) for k in ("de", "lo", "bacang", "xien2", "xien3", "xien4"))) else (parse_bet_message(raw_text_cancelled) if raw_text_cancelled else {})
            d_lines = format_ok_receipt_detailed(p_cancel, target_msg_idx).splitlines()[1:] if p_cancel else []
            d_txt = "\n".join(d_lines).strip() or raw_text_cancelled
            client_reply_msg = f"Đã hủy tin {target_msg_idx}:\n{d_txt}"
        else:
            client_reply_msg = f"Đã hủy tin {target_msg_idx}"

        self.log(f"✅ Đã hủy thành công tin #{target_msg_idx} của khách {sender_label}: {client_reply_msg}", "SUCCESS")
        return {
            "success": True,
            "client_reply": client_reply_msg,
            "cancelled_transfers": len(transfers_to_notify),
            "contractor_notified": contractor_notified
        }

    def delete_single_raw_message(self, chat_id_str: str, history_idx: int = None, pending_id: any = None, raw_text: str = None) -> bool:
        """Xóa 1 tin nhắn gốc cụ thể khỏi danh sách (hoặc tin treo) và xóa đồng bộ cược chuyển thầu"""
        clean_pending_id = None
        if pending_id not in [None, "", "null", "undefined"]:
            try:
                clean_pending_id = int(pending_id)
            except (ValueError, TypeError):
                clean_pending_id = None

        # 1. Xóa nếu là tin treo (pending)
        if clean_pending_id is not None:
            for i, pb in enumerate(getattr(self, "pending_bets", [])):
                if pb.get("id") == clean_pending_id:
                    m_idx = pb.get("msg_idx")
                    self.balancer.delete_transfers_for_client_bet(
                        client_chat_id=pb.get("chat_id"),
                        client_msg_idx=m_idx
                    )
                    self.pending_bets.pop(i)
                    self.save_pending_bets()
                    self.log(f"Đã xóa vĩnh viễn tin treo #{clean_pending_id}", "SUCCESS")
                    return True

        # 2. Xóa nếu là tin đã nhận trong client_bets
        cid_str = str(chat_id_str or "").strip()
        target_cid = None
        if cid_str in self.client_bets:
            target_cid = cid_str
        else:
            for k, c in self.client_bets.items():
                if str(k) == cid_str or str(k).lstrip("@") == cid_str.lstrip("@") or str(c.get("username", "")).lstrip("@") == cid_str.lstrip("@"):
                    target_cid = k
                    break

        if target_cid and target_cid in self.client_bets:
            hist = self.client_bets[target_cid].get("history", [])
            target_h_idx = None

            # Xác định index cần xóa: ưu tiên history_idx, nếu lệch thì đối chiếu raw_text
            if history_idx is not None and 0 <= history_idx < len(hist):
                target_h_idx = history_idx
            elif raw_text:
                clean_raw = raw_text.strip()
                for idx, h in enumerate(hist):
                    if h.get("raw_text", "").strip() == clean_raw:
                        target_h_idx = idx
                        break

            if target_h_idx is not None and 0 <= target_h_idx < len(hist):
                item = hist[target_h_idx]
                m_idx = item.get("msg_index")
                self.balancer.delete_transfers_for_client_bet(
                    client_chat_id=target_cid,
                    client_history_idx=target_h_idx,
                    client_msg_idx=m_idx
                )
                hist.pop(target_h_idx)
                self.balancer.shift_history_idx_after_delete(target_cid, target_h_idx)
                self.save_client_bets()
                self.recompute_client_totals(target_cid)
                self.rebuild_board_from_active_bets()
                self.client_msg_counters[target_cid] = self._next_counter_base(hist)
                self.log(f"Đã xóa vĩnh viễn tin nhắn gốc #{target_h_idx + 1} của khách {target_cid}", "SUCCESS")
                return True

        # 3. Phương án vét cạn: tìm theo raw_text trên toàn bộ client_bets
        if raw_text:
            clean_raw = raw_text.strip()
            for k, c in self.client_bets.items():
                hist = c.get("history", [])
                for idx, h in enumerate(hist):
                    if h.get("raw_text", "").strip() == clean_raw:
                        m_idx = h.get("msg_index")
                        self.balancer.delete_transfers_for_client_bet(client_chat_id=k, client_history_idx=idx, client_msg_idx=m_idx)
                        hist.pop(idx)
                        self.balancer.shift_history_idx_after_delete(k, idx)
                        self.save_client_bets()
                        self.recompute_client_totals(k)
                        self.rebuild_board_from_active_bets()
                        self.client_msg_counters[k] = self._next_counter_base(hist)
                        self.log(f"Đã tìm thấy và xóa vĩnh viễn tin nhắn theo nội dung của khách {k}", "SUCCESS")
                        return True

        return False


    def add_web_bets(self, bet_text: str, force: bool = False) -> dict:
        """
        Nhận cược từ Web nạp sang Bot:
        Phân tích cú pháp, nạp vào bảng cân cược và bắn cược thừa nếu vượt hạn mức.
        Có cơ chế chống đẩy trùng lặp nội dung.
        """
        clean_text = bet_text.strip()
        if not clean_text:
            return {"success": False, "error": "Chưa có nội dung cược để nạp."}

        self.check_and_rollover_date()

        if getattr(self, "is_settled_today", False):
            self.balancer.reset_board()
            self.client_bets = {}
            self.save_client_bets()
            self.client_msg_counters = {}
            self.shareholder_msg_counter = 0
            self.pending_bets = []
            self.save_pending_bets()
            self.is_settled_today = False

        import hashlib
        text_hash = hashlib.md5(clean_text.encode("utf-8")).hexdigest()

        if not force and hasattr(self, "last_web_bet_hash") and self.last_web_bet_hash == text_hash:
            return {
                "success": False,
                "is_duplicate": True,
                "error": "Nội dung cược này vừa được nạp vào Bot rồi (dữ liệu không có gì thay đổi). Bot đã chặn để tránh cược bị nhân đôi và bắn lặp tin!",
                "total_bets": 0
            }

        from bet_parser import parse_bet_message
        parsed = parse_bet_message(clean_text)
        summary = parsed.get("summary", {})
        total_bets_count = summary.get("de_count", 0) + summary.get("lo_count", 0) + summary.get("bacang_count", 0) + summary.get("xien_count", 0)
        
        if total_bets_count == 0:
            return {"success": False, "error": "Nội dung không chứa cú pháp cược hợp lệ.", "parsed": parsed}

        self.last_web_bet_hash = text_hash
        self.last_web_bet_text = clean_text

        chat_id_str = "web_input"
        sender_label = "Chủ Bảng (Web)"
        msg_idx = self.client_msg_counters.get(chat_id_str, 0) + 1
        self.client_msg_counters[chat_id_str] = msg_idx
        self.record_client_bet(chat_id_str, sender_label, "web_user", parsed, raw_text=clean_text, msg_index=msg_idx)

        excess = self.balancer.add_bets(parsed)
        excess_count = sum(len(v) for v in excess.values())
        self.log(f"📥 Đã nạp {total_bets_count} cược từ Web vào Bot. Vượt mức giữ lại {excess_count} con.", "SUCCESS")

        transfer_msg = ""
        transferred = False
        if excess_count > 0:
            transfer_msg = self.balancer.format_transfer_message(excess, header_prefix="Thầu")
            if self.config.get("auto_forward_excess", True):
                target_recipient = self.config.get("target_recipient", "").strip()
                if target_recipient:
                    ok, err = self.send_telegram_message(target_recipient, transfer_msg, track_for_cleanup=True, tag="transfer")
                    if ok:
                        self.balancer.commit_transfers(excess)
                        self.stats["transfers_sent"] += 1
                        transferred = True
                        self.log(f"🛸 Đã tự động bắn cược thừa từ Web tới {target_recipient}:\n{transfer_msg}", "SUCCESS")

        return {
            "success": True,
            "total_bets": total_bets_count,
            "excess_count": excess_count,
            "transferred": transferred,
            "transfer_message": transfer_msg,
            "board": {
                "step_count": self.balancer.step_count,
                "de_sums": self.balancer.de_sums,
                "lo_sums": self.balancer.lo_sums,
                "bacang_sums": self.balancer.bacang_sums,
                "xien_count": len(self.balancer.xien_bets)
            }
        }

    def load_tracked_messages(self) -> list:
        return load_json_safe(TRACKED_MESSAGES_PATH, default=[])

    def save_tracked_messages(self):
        try:
            atomic_write_json(TRACKED_MESSAGES_PATH, self.tracked_messages, make_backup=False)
        except Exception:
            pass

    def track_message(self, chat_id: int | str, message_id: int, tag: str = "bet"):
        """Lưu lại message_id và chat_id để tự động xóa sau 24h"""
        if not chat_id or not message_id:
            return
        try:
            cid = str(chat_id)
            mid = int(message_id)
            for item in self.tracked_messages:
                if str(item.get("chat_id")) == cid and item.get("message_id") == mid:
                    return
            self.tracked_messages.append({
                "chat_id": cid,
                "message_id": mid,
                "created_at": time.time(),
                "tag": tag
            })
            self.save_tracked_messages()
        except Exception as e:
            self.log(f"Lỗi theo dõi tin nhắn #{message_id}: {e}", "WARN")

    def delete_telegram_message(self, chat_id: int | str, message_id: int) -> tuple[bool, str]:
        """Gọi API Telegram deleteMessage để xóa tin nhắn"""
        token = self.config.get("bot_token", "").strip()
        if not token:
            return False, "Chưa nhập Bot Token"
        url = f"https://api.telegram.org/bot{token}/deleteMessage"
        payload = {
            "chat_id": str(chat_id),
            "message_id": int(message_id)
        }
        try:
            resp = requests.post(url, json=payload, timeout=8)
            data = resp.json()
            if data.get("ok"):
                return True, ""
            desc = data.get("description", "Không rõ lỗi")
            # Nếu tin nhắn đã bị xóa trước đó thì coi như thành công
            if "message to delete not found" in desc.lower():
                return True, desc
            return False, desc
        except Exception as e:
            return False, str(e)

    def clean_old_logs(self, max_age_seconds: int = 86400):
        """Xóa các dòng log cũ hơn 24h trong bot_activity.log để bảo mật tuyệt đối"""
        if not os.path.exists(LOG_PATH):
            return
        try:
            now = now_vn()
            kept_lines = []
            with open(LOG_PATH, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()
            
            current_entry_keep = True
            for line in lines:
                if len(line) >= 17 and line[0] == '[' and line[9] == ' ' and line[15] == ']':
                    date_str = line[10:15]  # DD/MM
                    time_str = line[1:9]    # HH:MM:SS
                    try:
                        d, m = map(int, date_str.split('/'))
                        h, mi, s = map(int, time_str.split(':'))
                        entry_dt = datetime(now.year, m, d, h, mi, s, tzinfo=VN_TZ)
                        if entry_dt > now + timedelta(days=1):
                            entry_dt = entry_dt.replace(year=now.year - 1)
                        age_sec = (now - entry_dt).total_seconds()
                        current_entry_keep = (0 <= age_sec <= max_age_seconds)
                    except Exception:
                        current_entry_keep = True
                if current_entry_keep:
                    kept_lines.append(line)
            
            if len(kept_lines) < len(lines):
                with open(LOG_PATH, "w", encoding="utf-8") as f:
                    f.writelines(kept_lines)
        except Exception:
            pass

    def check_and_cleanup_traces(self, force: bool = False) -> tuple[int, int]:
        """Tự động kiểm tra và xóa dấu vết cược sau 24h"""
        cleanup_seconds = int(self.config.get("cleanup_after_seconds", 86400))
        now = time.time()
        remaining = []
        deleted_count = 0

        for item in self.tracked_messages:
            item_time = item.get("created_at", 0)
            if force or (now - item_time >= cleanup_seconds):
                cid = item.get("chat_id")
                mid = item.get("message_id")
                ok, err = self.delete_telegram_message(cid, mid)
                if ok:
                    deleted_count += 1
                else:
                    # Nếu lỗi vĩnh viễn không thể xóa (ví dụ quá 48h, hoặc giới hạn Telegram)
                    if "can't be deleted" in err.lower() or "not found" in err.lower():
                        deleted_count += 1
                    else:
                        remaining.append(item)
            else:
                remaining.append(item)

        h_label = f"{round(cleanup_seconds/3600, 1):g}h"
        if deleted_count > 0:
            self.tracked_messages = remaining
            self.save_tracked_messages()
            self.log(f"🗑️ [Tự động xóa {h_label}] Đã xóa {deleted_count} tin nhắn cược trên Telegram.", "INFO")

        # Xóa nhật ký log cũ hơn cleanup_seconds
        self.clean_old_logs(max_age_seconds=cleanup_seconds)

        # Xóa dữ liệu cược trên bảng nếu sau cleanup_seconds không có hoạt động
        if self.last_bet_timestamp and (now - self.last_bet_timestamp >= cleanup_seconds):
            has_bets = (len(self.balancer.de_sums) > 0 or len(self.balancer.lo_sums) > 0 or 
                        len(self.balancer.bacang_sums) > 0 or len(self.balancer.xien_bets) > 0)
            if has_bets:
                self.balancer.reset_board()
                self.client_msg_counters = {}
                self.last_bet_timestamp = None
                self.log(f"🗑️ [Tự động xóa {h_label}] Đã tự động reset bảng cược và số thứ tự tin về 0 sau {h_label} không có hoạt động.", "INFO")

        return deleted_count, len(self.tracked_messages)

    def resolve_recipient(self, recipient_input: str) -> tuple[str, str]:
        """
        Phân giải recipient từ input (có thể là Chat ID số, hoặc @username).
        Trả về (chat_id, error_message).
        """
        raw = str(recipient_input).strip()
        if not raw:
            return "", "Chưa nhập thông tin người nhận."

        # Kênh Zalo Web: zalo:<uid> (cá nhân) hoặc zalog:<gid> (nhóm)
        if is_zalo_target(raw):
            return raw, ""

        # Nếu là số điện thoại (bắt đầu bằng +84 hoặc 0 và có từ 9 chữ số)
        cleaned_num = raw.replace(" ", "").replace("-", "")
        if (cleaned_num.startswith("+84") and len(cleaned_num) >= 11) or (cleaned_num.startswith("0") and len(cleaned_num) >= 10):
            return "", "Telegram Bot KHÔNG THỂ gửi tin bằng Số điện thoại! Bạn cần lấy số Chat ID (ví dụ: 123456789) hoặc bảo người đó mở Bot bấm /start."

        # Nếu là @username hoặc tên hiển thị
        bot_uname = (self.stats.get("bot_info") or {}).get("username") or "bot"
        if raw.startswith("@") or not raw.lstrip("-").isdigit():
            uname = raw.lstrip("@").lower().strip()
            # Luôn nạp lại danh sách mới nhất từ known_users.json
            self.known_users = self.load_known_users()
            # 1. Tra trong known_users theo username
            for uid, info in self.known_users.items():
                if (info.get("username") or "").lower().strip() == uname:
                    return str(info.get("chat_id") or uid), ""
            # 2. Tra trong known_users theo first_name / display name
            for uid, info in self.known_users.items():
                if (info.get("first_name") or "").lower().strip() == uname:
                    return str(info.get("chat_id") or uid), ""
            # 3. Tra trong client_bets
            for cid_str, cinfo in self.client_bets.items():
                if (cinfo.get("username") or "").lower().strip() == uname:
                    return str(cid_str), ""
                if uname in (cinfo.get("name") or "").lower():
                    return str(cid_str), ""
            # Chưa từng nhắn cho bot
            return "", f"Người dùng @{uname} chưa từng mở chat hoặc bấm /start với @{bot_uname}. Hãy bảo @{uname} tìm @{bot_uname} trên Telegram và bấm /start trước, hoặc bấm nút '👥 Người đã chat' để chọn nhanh số Chat ID."

        # Nếu là số nguyên (hoặc số âm với nhóm Telegram)
        if raw.lstrip("-").isdigit():
            return raw, ""

        return "", f"Không nhận diện được người nhận '{raw}'. Vui lòng nhập Chat ID dạng số hoặc @username hợp lệ."

    def log(self, message: str, level: str = "INFO"):
        now_str = now_vn().strftime("%H:%M:%S %d/%m")
        entry = {
            "timestamp": now_str,
            "level": level,
            "message": message
        }
        self.logs.append(entry)
        if len(self.logs) > 200:
            self.logs.pop(0)

        # Ghi log ra file
        try:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(f"[{now_str}] [{level}] {message}\n")
        except Exception:
            pass

    # ------------------------------------------------------------------
    # FORWARD TIN BOT -> KHÁCH SANG CHỦ BOT (dùng chung ô forward_client_to_owner)
    # ------------------------------------------------------------------
    _MIRROR_SKIP_TAGS = {
        "mirror", "transfer", "transfer_cancel", "owner_alert", "system_alert",
        "daily_report", "recipient_settlement", "contractor_settlement",
    }
    _MIRROR_SKIP_COMMANDS = {
        "mk", "/mk", "pass", "/pass", "login", "/login",
        "matkhau", "/matkhau", "doimk", "/doimk",
    }

    def _chat_display_name(self, chat_id_str: str) -> str:
        c = self.client_bets.get(chat_id_str) or {}
        if c.get("name"):
            return str(c["name"])
        u = self.known_users.get(chat_id_str) or {}
        if u.get("username"):
            return f"@{u['username']}"
        if u.get("first_name"):
            return str(u["first_name"])
        return chat_id_str

    def _mirror_to_owner(self, direction: str, chat_id_str: str, text: str,
                              tag: str = "", username: str = "", label: str = ""):
        """Sao chép tin nhắn giữa bot và KHÁCH sang chủ bot (nếu bật cấu hình).
        direction: 'in' (khách -> bot) hoặc 'out' (bot -> khách)."""
        try:
            if not self.config.get("forward_client_to_owner", False):
                return
            if not text or tag in self._MIRROR_SKIP_TAGS:
                return
            owner_id = str(self.get_owner_chat_id()).strip()
            if not owner_id:
                return
            target = owner_id
            contractor = str(self.config.get("target_recipient", "")).strip()
            first = text.strip().split()[0].lower() if text.strip() else ""
            if direction == "in" and (text.strip().startswith("/") or first in self._MIRROR_SKIP_COMMANDS):
                return  # không bao giờ forward lệnh / mật khẩu

            # Bỏ qua tin của chính chủ thầu, chủ bot và admin
            cid = str(chat_id_str).strip()
            if contractor:
                c_cid, _ = self.resolve_recipient(contractor)
                if cid == contractor.lstrip("@").lower() or (c_cid and cid == str(c_cid)):
                    return  # chat với chủ thầu không phải hội thoại khách
            if cid == owner_id or self.is_admin(cid, username):
                return

            name = label or self._chat_display_name(cid)
            if direction == "in":
                head = f"🔁 <b>[Khách → Bot]</b> {_html.escape(name)}"
                body = _html.escape(text)
            else:
                head = f"🔁 <b>[Bot → Khách]</b> {_html.escape(name)}"
                body = text
            self.send_telegram_message(
                target, f"{head}\n{body}", tag="mirror", force=True
            )
        except Exception as e:
            self.log(f"Lỗi forward hội thoại sang chủ bot: {e}", "WARN")

    # ------------------------------------------------------------------
    # GIỚI HẠN TIỀN ĐÁNH THEO CON SỐ (phần thừa trả lại khách)
    # ------------------------------------------------------------------
    def _collect_limit_totals(self, chat_id_str: str) -> tuple[dict, dict]:
        """Tổng tiền hiện có của cả bảng (glob) và của riêng khách này (cli), theo từng con số."""
        glob = {
            "de": dict(self.balancer.de_sums),
            "lo": dict(self.balancer.lo_sums),
            "bacang": dict(self.balancer.bacang_sums),
            "xien": {},
        }
        for x in self.balancer.xien_bets:
            key = "-".join(sorted(str(n).zfill(2) for n in x.get("numbers", [])))
            glob["xien"][key] = glob["xien"].get(key, 0.0) + float(x.get("amount", 0))

        c = self.client_bets.get(chat_id_str) or {}
        cli = {
            "de": dict(c.get("de", {})),
            "lo": dict(c.get("lo", {})),
            "bacang": dict(c.get("bacang", {})),
            "xien": {},
        }
        for x in c.get("xien", []):
            key = "-".join(sorted(str(n).zfill(2) for n in x.get("numbers", [])))
            cli["xien"][key] = cli["xien"].get(key, 0.0) + float(x.get("amount", 0))
        return glob, cli

    def apply_number_limits(self, parsed: dict, chat_id_str: str):
        """Áp hạn mức từng con số. Trả về (accepted, rejected_text).
        rejected_text rỗng nếu không có gì bị trả lại."""
        if not self.config.get("number_limit_enabled", False):
            return parsed, ""
        use_g = bool(self.config.get("number_limit_global", True))
        use_c = bool(self.config.get("number_limit_client", False))
        if not (use_g or use_c):
            return parsed, ""
        rules, errs = parse_number_limit_rules(self.config.get("number_limit_rules", ""))
        for e in errs:
            self.log(f"[Hạn mức số] {e}", "WARN")
        cat_limits = self.config.get("number_limit_defaults") or {}
        has_cat_limits = False
        for c_key in ("de", "lo", "bacang", "xien"):
            try:
                if float(cat_limits.get(c_key, 0) or 0) > 0:
                    has_cat_limits = True
                    break
            except (TypeError, ValueError):
                pass
        if not rules and not has_cat_limits:
            return parsed, ""
        glob, cli = self._collect_limit_totals(chat_id_str)
        accepted, rejected = split_by_number_limits(parsed, rules, glob, cli, use_g, use_c, category_limits=cat_limits)
        if count_bets(rejected) == 0:
            return parsed, ""
        text = format_rejected_receipt(rejected)
        if text:
            text += " (vượt hạn mức)"
        return accepted, text

    def send_telegram_message(self, recipient: str, text: str, track_for_cleanup: bool = False, tag: str = "outgoing", reply_markup: dict = None, force: bool = False) -> tuple[bool, str]:
        """Gửi tin nhắn qua Telegram Bot API. Trả về (thành công, thông điệp lỗi nếu có)"""
        rec_str = str(recipient).strip()
        owner_id = self.get_owner_chat_id()
        is_owner_target = (rec_str in [owner_id, "1023927138", "@Zeng86", "Zeng86", "@zeng86", "zeng86"] or
                           rec_str == str(self.config.get("owner_chat_id", "")).strip() or
                           tag in ["owner_alert", "system_alert", "daily_report"])

        # Nếu bot TẮT: chỉ chặn tin khách/thầu thông thường. KHÔNG chặn tin gửi cho Chủ bot hoặc tin có cờ force
        if not self.is_running and not force and not is_owner_target:
            self.log(f"⚠️ Bot đang TẮT: Đã chặn gửi tin nhắn tới {recipient}.", "WARN")
            return False, "Bot đang ở trạng thái TẮT (Chưa bấm Bật Bot trên Web)"

        if is_owner_target:
            chat_id = owner_id
        else:
            chat_id, err = self.resolve_recipient(recipient)
            if not chat_id:
                self.log(f"Lỗi gửi tin tới {recipient}: {err}", "WARN")
                return False, err

        # ========== KÊNH ZALO WEB (SONG SONG VỚI TELEGRAM) ==========
        if is_zalo_target(chat_id) or is_zalo_target(rec_str):
            z_target = chat_id if is_zalo_target(chat_id) else rec_str
            if not self.config.get("zalo_enabled", True) and not force:
                return False, "Kênh Zalo Web đang bị tắt trong cấu hình."
            ok, err = self.zalo.send_message(z_target, text)
            if not ok:
                self.log(f"Lỗi gửi Zalo tới {z_target}: {err}", "WARN")
                return False, err
            try:
                self.record_chat_message(str(z_target), "out", strip_html_for_zalo(text), sender_name="Bot (Zalo)", tag=tag)
            except Exception:
                pass
            if not is_owner_target:
                self._mirror_to_owner("out", str(z_target), strip_html_for_zalo(text), tag=tag)
            return True, ""

        # ========== KÊNH TELEGRAM BOT API ==========
        token = self.config.get("bot_token", "").strip()
        if not token:
            return False, "Chưa nhập Bot Token."

        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML"
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        try:
            resp = requests.post(url, json=payload, timeout=10)
            data = resp.json()
            if not data.get("ok"):
                desc = data.get("description", "Lỗi Telegram không xác định")
                bot_uname = (self.stats.get("bot_info") or {}).get("username") or "bot"
                if "chat not found" in desc.lower():
                    friendly_err = f"Telegram báo 'chat not found': Người nhận ({recipient}) chưa từng bấm /start với @{bot_uname} hoặc sai Chat ID."
                elif "blocked" in desc.lower():
                    friendly_err = f"Người nhận ({recipient}) đã chặn (block) Bot."
                else:
                    friendly_err = f"Lỗi Telegram: {desc}"
                self.log(f"Lỗi gửi tin tới {recipient} (Chat ID: {chat_id}): {friendly_err}", "WARN")
                return False, friendly_err

            # Nếu bật theo dõi để tự động xóa sau 24h
            sent_msg = data.get("result", {})
            sent_cid = sent_msg.get("chat", {}).get("id") or chat_id
            if track_for_cleanup:
                sent_mid = sent_msg.get("message_id")
                if sent_mid and sent_cid:
                    self.track_message(sent_cid, sent_mid, tag=tag)

            # Lưu vào lịch sử khung chat 2 chiều
            try:
                self.record_chat_message(str(sent_cid), "out", text, sender_name="Bot", tag=tag)
            except Exception:
                pass

            # Forward tin bot -> khách sang chủ bot (nếu bật)
            if not is_owner_target:
                self._mirror_to_owner("out", str(sent_cid), text, tag=tag)

            return True, ""
        except Exception as e:
            err_msg = f"Lỗi kết nối máy chủ Telegram: {e}"
            self.log(f"Lỗi kết nối tới {recipient}: {err_msg}", "ERROR")
            return False, err_msg

    def send_telegram_photo(self, recipient: str, image_bytes: bytes, caption: str = "", filename: str = "kqxs.png", force: bool = False, tag: str = "outgoing") -> tuple[bool, str]:
        """Gửi ảnh kèm chú thích qua Telegram (sendPhoto) hoặc Zalo Web (attachments).
        Nếu không có dữ liệu ảnh thì tự động fallback sang gửi tin nhắn văn bản.
        """
        if not image_bytes:
            return self.send_telegram_message(recipient, caption, force=force, tag=tag)

        rec_str = str(recipient).strip()
        owner_id = self.get_owner_chat_id()
        is_owner_target = (
            rec_str in [owner_id, "1023927138", "@Zeng86", "Zeng86", "@zeng86", "zeng86"]
            or rec_str == str(self.config.get("owner_chat_id", "")).strip()
            or tag in ["owner_alert", "system_alert", "daily_report"]
        )

        if not self.is_running and not force and not is_owner_target:
            return False, "Bot đang ở trạng thái TẮT (Chưa bấm Bật Bot trên Web)"

        if is_owner_target:
            chat_id = owner_id
        else:
            chat_id, err = self.resolve_recipient(recipient)
            if not chat_id:
                self.log(f"Lỗi gửi ảnh tới {recipient}: {err}", "WARN")
                return False, err

        # ========== KÊNH ZALO WEB ==========
        if is_zalo_target(chat_id) or is_zalo_target(rec_str):
            z_target = chat_id if is_zalo_target(chat_id) else rec_str
            if not self.config.get("zalo_enabled", True) and not force:
                return False, "Kênh Zalo Web đang bị tắt trong cấu hình."
            ok, err = self.zalo.send_photo(z_target, image_bytes, caption=caption, filename=filename)
            if not ok:
                self.log(f"Lỗi gửi ảnh Zalo tới {z_target}: {err}", "WARN")
                return False, err
            if err:
                self.log(f"Cảnh báo gửi ảnh Zalo tới {z_target}: {err}", "WARN")
            try:
                plain_cap = strip_html_for_zalo(caption)
                chat_txt = plain_cap if (err and "từ chối gửi ảnh" in err) else f"[Ảnh {filename}] {plain_cap}"
                self.record_chat_message(str(z_target), "out", chat_txt, sender_name="Bot (Zalo)", tag=tag)
            except Exception:
                pass
            return True, err or ""

        # ========== KÊNH TELEGRAM ==========
        token = self.config.get("bot_token", "").strip()
        if not token:
            return False, "Chưa nhập Bot Token."

        url = f"https://api.telegram.org/bot{token}/sendPhoto"
        safe_caption = caption if len(caption) <= 1020 else (caption[:1017] + "...")
        try:
            files = {"photo": (filename or "kqxs.png", image_bytes, "image/png")}
            data = {"chat_id": chat_id, "caption": safe_caption, "parse_mode": "HTML"}
            resp = requests.post(url, data=data, files=files, timeout=30)
            res_data = resp.json()
            if not res_data.get("ok"):
                desc = res_data.get("description", "Lỗi gửi ảnh Telegram")
                self.log(f"Lỗi gửi ảnh Telegram tới {chat_id}: {desc}", "WARN")
                return False, desc
            try:
                self.record_chat_message(str(chat_id), "out", f"[Ảnh {filename}] {safe_caption}", sender_name="Bot", tag=tag)
            except Exception:
                pass
            return True, ""
        except Exception as e:
            err_msg = f"Lỗi gửi ảnh tới Telegram: {e}"
            self.log(err_msg, "ERROR")
            return False, err_msg

    def get_kqxs_notify_recipients(self) -> list[str]:
        """Trả về danh sách người nhận KQXS tự động.
        Nếu người dùng đã cấu hình danh sách riêng (`kqxs_notify_recipients`), dùng danh sách đó;
        nếu để trống thì mặc định gửi cho Chủ Bot (`owner_chat_id`).
        """
        raw = self.config.get("kqxs_notify_recipients") or []
        if isinstance(raw, str):
            raw = [x.strip() for x in re.split(r"[,;\n]+", raw) if x.strip()]
        seen = set()
        result = []
        for item in raw:
            s = str(item or "").strip()
            if not s:
                continue
            key = s.lower()
            if key not in seen:
                seen.add(key)
                result.append(s)
        if not result:
            owner_cid = self.get_owner_chat_id()
            if owner_cid:
                result.append(str(owner_cid))
        return result

    def send_kqxs_to_recipients(self, kq: dict, recipients: list[str] = None) -> dict:
        """Gửi bảng kết quả XSMB (ảnh mẫu 27 giải + Đầu/Lô tô kèm caption văn bản) cho danh sách người nhận."""
        targets = recipients if recipients is not None else self.get_kqxs_notify_recipients()
        if not targets:
            return {"sent": 0, "failed": 0, "total": 0, "details": [], "has_image": False}

        kq_msg = format_xsmb_message(kq)
        img_bytes = render_xsmb_image(kq) if kq.get("success") else b""
        date_slug = str(kq.get("date") or "today").replace("/", "-")
        fname = f"xsmb_{date_slug}.png"

        sent = 0
        failed = 0
        details = []
        for rec in targets:
            if img_bytes:
                ok, err = self.send_telegram_photo(str(rec), img_bytes, caption=kq_msg, filename=fname, force=True, tag="daily_kqxs")
            else:
                ok, err = self.send_telegram_message(str(rec), kq_msg, force=True, tag="daily_kqxs")
            if ok:
                sent += 1
            else:
                failed += 1
            details.append({"recipient": rec, "ok": ok, "error": err or ""})

        return {"sent": sent, "failed": failed, "total": len(targets), "details": details, "has_image": bool(img_bytes)}

    def send_telegram_document(self, recipient: str, file_path: str, caption: str = "") -> tuple[bool, str]:
        """Gửi tệp tin đính kèm (file backup zip, báo cáo) qua Telegram Bot API"""
        token = self.config.get("bot_token", "").strip()
        if not token:
            return False, "Chưa nhập Bot Token."
        owner_id = self.get_owner_chat_id()
        rec_str = str(recipient).strip()
        chat_id = owner_id if (rec_str in [owner_id, "1023927138", "@Zeng86", "Zeng86", "@zeng86", "zeng86"] or not rec_str) else rec_str
        
        url = f"https://api.telegram.org/bot{token}/sendDocument"
        try:
            with open(file_path, "rb") as f:
                files = {"document": f}
                data = {"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"}
                resp = requests.post(url, data=data, files=files, timeout=35)
                res_data = resp.json()
                if not res_data.get("ok"):
                    desc = res_data.get("description", "Lỗi gửi file Telegram")
                    self.log(f"Lỗi gửi file tới {chat_id}: {desc}", "WARN")
                    return False, desc
                return True, "Gửi file thành công"
        except Exception as e:
            err_msg = f"Lỗi gửi tệp tin tới Telegram: {e}"
            self.log(err_msg, "ERROR")
            return False, err_msg

    def create_and_send_backup_zip(self, recipient: str = None) -> tuple[bool, str]:
        """Tạo file zip chứa toàn bộ database JSON và gửi về Telegram Chủ bot"""
        rec = recipient or self.get_owner_chat_id()
        ts_str = now_vn().strftime("%Y%m%d_%H%M%S")
        zip_name = f"Z8_Backup_{ts_str}.zip"
        bot_dir = os.path.dirname(__file__)
        zip_path = os.path.join(bot_dir, zip_name)
        
        target_files = [
            CONFIG_PATH, CLIENT_BETS_PATH, PENDING_BETS_PATH, 
            KNOWN_USERS_PATH, CHAT_CONVERSATIONS_PATH, TRACKED_MESSAGES_PATH
        ]
        try:
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for fp in target_files:
                    if os.path.exists(fp):
                        zf.write(fp, os.path.basename(fp))
            
            caption = (
                f"📦 <b>BẢN SAO LƯU DỮ LIỆU Z8 BOT AN TOÀN</b>\n"
                f"⏰ Thời gian: <code>{now_vn().strftime('%d/%m/%Y %H:%M:%S')}</code>\n"
                f"📁 File: <code>{zip_name}</code>\n"
                f"💡 Tự động bảo vệ dữ liệu sổ sách, an tâm 100% không lo mất dữ liệu."
            )
            ok, msg = self.send_telegram_document(rec, zip_path, caption=caption)
            try:
                if os.path.exists(zip_path):
                    os.remove(zip_path)
            except Exception:
                pass
            if ok:
                self.log(f"✅ Đã gửi bản sao lưu dữ liệu Telegram {zip_name} về Chủ bot thành công!", "SUCCESS")
            return ok, msg
        except Exception as e:
            err_str = f"Lỗi tạo tệp sao lưu zip: {e}"
            self.log(err_str, "ERROR")
            return False, err_str

    def check_bot_token(self) -> dict:
        """Kiểm tra tính hợp lệ của Bot Token qua getMe"""
        token = self.config.get("bot_token", "").strip()
        if not token:
            return {"valid": False, "error": "Chưa nhập Bot Token"}

        url = f"https://api.telegram.org/bot{token}/getMe"
        try:
            resp = requests.get(url, timeout=6)
            data = resp.json()
            if data.get("ok"):
                self.stats["bot_info"] = data.get("result")
                return {"valid": True, "info": data.get("result")}
            else:
                err = data.get("description", "Token không hợp lệ")
                self.stats["error_message"] = err
                return {"valid": False, "error": err}
        except Exception as e:
            err = f"Không kết nối được server Telegram: {e}"
            self.stats["error_message"] = err
            return {"valid": False, "error": err}

    def is_sender_allowed(self, user_id: int, username: str) -> bool:
        """Kiểm tra người gửi có nằm trong danh sách khách được chỉ định không"""
        uid_str = str(user_id).strip()
        uname_raw = (username or "").strip().lstrip("@").lower()

        # 1. Chủ Bot luôn luôn có toàn quyền cược và điều khiển
        owner_val = str(self.config.get("owner_chat_id", "")).strip().lstrip("@").lower()
        if owner_val and (owner_val == uid_str or (uname_raw and owner_val == uname_raw)):
            return True

        # 2. Kiểm tra danh sách khách được phép gửi
        allowed = self.config.get("allowed_senders", [])
        if not allowed or "*" in allowed or "" in allowed:
            return True  # Cho phép tất cả nếu danh sách để trống hoặc chứa *

        # Chuẩn hóa
        uname_str = ("@" + uname_raw) if uname_raw else ""

        for item in allowed:
            item_str = str(item).strip().lower()
            if item_str == uid_str:
                return True
            if uname_raw and (item_str == uname_str or item_str.lstrip("@") == uname_raw):
                return True
        return False

    def parse_contractor_return_text(self, text: str, context_transferred: dict = None, context_parsed: dict = None) -> tuple[dict, str]:
        """
        Phân tích phần cược bị chủ thầu từ chối / trả lại trong tin nhắn:
        Ví dụ: 'Ok tin 1 Đề 12.32.52.62x10 trả lại Đề 98x10' -> ({'de': [{'number': '98', 'amount': 10.0}], ...}, 'Đề 98x10')
        """
        ret_match = re.search(
            r'(?:trả\s*lại|tra\s*lai|không\s*nhận|khong\s*nhan|ko\s*nhận|ko\s*nhan|k\s*nhận|k\s*nhan|từ\s*chối|tu\s*choi|\btrả\b|\btra\b)\s*(.*)',
            text,
            re.IGNORECASE
        )
        if not ret_match:
            return {}, ""

        raw_part = ret_match.group(1).strip()
        if not raw_part:
            return {}, ""

        parsed = parse_bet_message(raw_part)
        has_bets = bool(
            parsed.get('de') or parsed.get('lo') or parsed.get('bacang') or
            parsed.get('xien2') or parsed.get('xien3') or parsed.get('xien4')
        )

        # Nếu không parse được cược trực tiếp (ví dụ: 'trả lại 98' hoặc 'trả 98'),
        # đối chiếu với các số trong context_transferred hoặc context_parsed
        if not has_bets:
            candidate_nums = re.findall(r'\b\d{2,3}\b', raw_part)
            amt_match = re.search(r'[xX*](\d+(?:\.\d+)?)', raw_part)
            custom_amt = float(amt_match.group(1)) if amt_match else None

            for n in candidate_nums:
                matched = False
                # 1. Tra trong context_transferred
                if context_transferred:
                    if n in context_transferred.get('de', {}):
                        amt = custom_amt if custom_amt is not None else context_transferred['de'][n]
                        parsed['de'].append({'number': n, 'amount': amt})
                        matched = True
                    elif n in context_transferred.get('lo', {}):
                        amt = custom_amt if custom_amt is not None else context_transferred['lo'][n]
                        parsed['lo'].append({'number': n, 'amount': amt})
                        matched = True
                    elif n in context_transferred.get('bacang', {}):
                        amt = custom_amt if custom_amt is not None else context_transferred['bacang'][n]
                        parsed['bacang'].append({'number': n, 'amount': amt})
                        matched = True
                # 2. Tra trong context_parsed nếu chưa match
                if not matched and context_parsed:
                    for b in context_parsed.get('de', []):
                        if b['number'] == n:
                            amt = custom_amt if custom_amt is not None else b['amount']
                            parsed['de'].append({'number': n, 'amount': amt})
                            matched = True
                            break
                    if not matched:
                        for b in context_parsed.get('lo', []):
                            if b['number'] == n:
                                amt = custom_amt if custom_amt is not None else b['amount']
                                parsed['lo'].append({'number': n, 'amount': amt})
                                matched = True
                                break
                    if not matched:
                        for b in context_parsed.get('bacang', []):
                            if b['number'] == n:
                                amt = custom_amt if custom_amt is not None else b['amount']
                                parsed['bacang'].append({'number': n, 'amount': amt})
                                matched = True
                                break

        # Tra cứu bổ sung nếu có invalid_items dạng số
        if not (parsed.get('de') or parsed.get('lo') or parsed.get('bacang')):
            for inv in parsed.get('invalid_items', []):
                if inv.isdigit():
                    if context_transferred and inv in context_transferred.get('de', {}):
                        parsed['de'].append({'number': inv, 'amount': context_transferred['de'][inv]})
                    elif context_parsed:
                        for b in context_parsed.get('de', []):
                            if b['number'] == inv:
                                parsed['de'].append({'number': inv, 'amount': b['amount']})
                                break

        update_parsed_summary(parsed)
        return parsed, raw_part

    def apply_contractor_returned_bets(self, text_clean: str, sender_label: str) -> bool:
        """
        Xử lý khi Chủ thầu nhắn Ok kèm trả lại một phần:
        - Trừ các số trả lại khỏi chuyển thầu (không tính nợ thầu)
        - Trừ các số trả lại khỏi cược của khách (không tính tiền khách)
        - Gửi xác nhận cho khách (Ok tin X + Trả lại ...)
        - Forward cảnh báo cho Chủ bot
        """
        # 1. Thu thập ngữ cảnh cược đã chuyển và cược của khách
        last_transfer = None
        for th in reversed(self.balancer.transfer_history):
            if not th.get("voided", False):
                last_transfer = th
                break
        context_transferred = last_transfer.get("transferred", {}) if last_transfer else {}

        context_parsed = {}
        if self.pending_client_receipts:
            context_parsed = self.pending_client_receipts[-1].get("parsed", {})

        parsed_ret, raw_return_part = self.parse_contractor_return_text(text_clean, context_transferred, context_parsed)
        if not raw_return_part:
            return False

        # 2. Trừ khỏi lần chuyển gần nhất cho Chủ thầu
        if last_transfer:
            trans = last_transfer.get("transferred", {})
            for item in parsed_ret.get("de", []):
                num = str(item["number"]).zfill(2)
                amt = float(item["amount"])
                if num in trans.get("de", {}):
                    trans["de"][num] = max(0.0, trans["de"][num] - amt)
                    if trans["de"][num] <= 0.001:
                        del trans["de"][num]

            for item in parsed_ret.get("lo", []):
                num = str(item["number"]).zfill(2)
                amt = float(item["amount"])
                if num in trans.get("lo", {}):
                    trans["lo"][num] = max(0.0, trans["lo"][num] - amt)
                    if trans["lo"][num] <= 0.001:
                        del trans["lo"][num]

            for item in parsed_ret.get("bacang", []):
                num = str(item["number"]).zfill(3)
                amt = float(item["amount"])
                if num in trans.get("bacang", {}):
                    trans["bacang"][num] = max(0.0, trans["bacang"][num] - amt)
                    if trans["bacang"][num] <= 0.001:
                        del trans["bacang"][num]

            for cat in ["xien2", "xien3", "xien4"]:
                for item in parsed_ret.get(cat, []):
                    key_str = "-".join(str(x).zfill(2) for x in item.get("numbers", []))
                    amt = float(item["amount"])
                    if key_str in trans.get("xien", {}):
                        trans["xien"][key_str] = max(0.0, trans["xien"][key_str] - amt)
                        if trans["xien"][key_str] <= 0.001:
                            del trans["xien"][key_str]

            last_transfer["transferred"] = trans
            last_transfer["transfer_text"] = self.balancer.format_transfer_message(trans, include_header=False)
            self.balancer.recalculate_cumulative_transfers()

        # 3. Trừ khỏi cược của khách trong client_bets & gửi tin báo khách
        ret_summary = format_rejected_receipt(parsed_ret)
        if not ret_summary:
            ret_summary = f"Trả lại {raw_return_part}"

        if self.pending_client_receipts:
            for pending in list(self.pending_client_receipts):
                cid = pending.get("chat_id")
                m_idx = pending.get("msg_idx", 1)
                s_label = pending.get("sender_label", cid)
                orig_text = pending.get("text", "")

                if cid and cid in self.client_bets:
                    cdata = self.client_bets[cid]
                    h_target = None
                    for h in reversed(cdata.get("history", [])):
                        if h.get("msg_index") == m_idx and not h.get("voided", False):
                            h_target = h
                            break
                    if not h_target and cdata.get("history"):
                        h_target = cdata["history"][-1]

                    if h_target and h_target.get("parsed"):
                        p_hist = h_target["parsed"]
                        # Trừ đề
                        for ret_item in parsed_ret.get("de", []):
                            num = str(ret_item["number"]).zfill(2)
                            amt = float(ret_item["amount"])
                            for b in list(p_hist.get("de", [])):
                                if str(b.get("number")).zfill(2) == num:
                                    if b.get("amount", 0) <= amt:
                                        amt -= b.get("amount", 0)
                                        p_hist["de"].remove(b)
                                    else:
                                        b["amount"] -= amt
                                        amt = 0
                                    if amt <= 0:
                                        break
                        # Trừ lô
                        for ret_item in parsed_ret.get("lo", []):
                            num = str(ret_item["number"]).zfill(2)
                            amt = float(ret_item["amount"])
                            for b in list(p_hist.get("lo", [])):
                                if str(b.get("number")).zfill(2) == num:
                                    if b.get("amount", 0) <= amt:
                                        amt -= b.get("amount", 0)
                                        p_hist["lo"].remove(b)
                                    else:
                                        b["amount"] -= amt
                                        amt = 0
                                    if amt <= 0:
                                        break
                        # Trừ 3 càng
                        for ret_item in parsed_ret.get("bacang", []):
                            num = str(ret_item["number"]).zfill(3)
                            amt = float(ret_item["amount"])
                            for b in list(p_hist.get("bacang", [])):
                                if str(b.get("number")).zfill(3) == num:
                                    if b.get("amount", 0) <= amt:
                                        amt -= b.get("amount", 0)
                                        p_hist["bacang"].remove(b)
                                    else:
                                        b["amount"] -= amt
                                        amt = 0
                                    if amt <= 0:
                                        break
                        # Trừ xiên
                        for cat in ["xien2", "xien3", "xien4"]:
                            for ret_item in parsed_ret.get(cat, []):
                                ret_nums = sorted([str(x).zfill(2) for x in ret_item.get("numbers", [])])
                                amt = float(ret_item["amount"])
                                for b in list(p_hist.get(cat, [])):
                                    b_nums = sorted([str(x).zfill(2) for x in b.get("numbers", [])])
                                    if b_nums == ret_nums:
                                        if b.get("amount", 0) <= amt:
                                            amt -= b.get("amount", 0)
                                            p_hist[cat].remove(b)
                                        else:
                                            b["amount"] -= amt
                                            amt = 0
                                        if amt <= 0:
                                            break

                        update_parsed_summary(p_hist)
                        h_target["summary"] = p_hist.get("summary", {})
                        h_target["is_ok"] = True
                        if last_transfer is not None:
                            h_target["transfer_text"] = last_transfer.get("transfer_text", "")

                    self.recompute_client_totals(cid)

                # Nhắn xác nhận cho khách: Ok tin X + Trả lại ...
                client_reply = f"Ok tin {m_idx}\n{ret_summary}".strip()
                self.send_telegram_message(cid, client_reply, track_for_cleanup=True, tag="receipt")
                self.log(f"Khách {s_label}: {orig_text} (Chủ thầu Ok có trả lại -> Đã gửi: '{client_reply}')", "SUCCESS")

            self.pending_client_receipts.clear()

        self.rebuild_board_from_active_bets()
        self.save_client_bets()

        # 4. Gửi cảnh báo cho Chủ bot
        owner_cid = self.get_owner_chat_id()
        if owner_cid:
            owner_alert = (
                f"⚠️ <b>CHỦ THẦU TRẢ LẠI MỘT PHẦN TIỀN CƯỢC:</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"📩 Chủ thầu {sender_label}: <i>{text_clean}</i>\n"
                f"👉 <b>{ret_summary}</b>\n"
                f"✅ <i>Đã tự động trừ số này ra khỏi tính tiền thầu & tiền khách, và đã nhắn báo trả lại khách cược!</i>"
            )
            self.send_telegram_message(str(owner_cid), owner_alert, force=True, tag="owner_alert")

        return True

    def notify_owner_new_pending_bet(self, item: dict):
        """Gửi tin nhắn thông báo cho Chủ bot khi có tin cược mới ở trạng thái Treo chờ duyệt"""
        owner_cid = self.get_owner_chat_id()
        if not owner_cid:
            self.log(f"⚠️ Có tin treo #{item.get('id')} nhưng chưa tìm thấy Chat ID của Chủ bot.", "WARN")
            return

        parsed = item.get("parsed", {})
        summary = parsed.get("summary", {})
        de_sum = summary.get("de_sum", 0)
        lo_sum = summary.get("lo_sum", 0)
        bc_sum = summary.get("bacang_sum", 0)
        x_sum = summary.get("xien_sum", 0)

        details = []
        if de_sum > 0: details.append(f"Đề: {summary.get('de_count')} con ({de_sum:g}k)")
        if lo_sum > 0: details.append(f"Lô: {summary.get('lo_count')} con ({lo_sum:g}đ)")
        if bc_sum > 0: details.append(f"3C: {summary.get('bacang_count')} con ({bc_sum:g}k)")
        if x_sum > 0: details.append(f"Xiên: {summary.get('xien_count')} cặp ({x_sum:g}k)")
        detail_txt = " | ".join(details) if details else "Hợp lệ"

        pid = item.get("id")
        sender_label = item.get("sender_label", "")
        raw_text = item.get("raw_text", "")

        msg = (
            f"⏳ <b>[TIN CƯỢC MỚI ĐANG TREO - CHỜ DUYỆT]</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"🔢 <b>Mã tin:</b> <code>#{pid}</code>\n"
            f"👤 <b>Khách:</b> {sender_label}\n"
            f"📩 <b>Nội dung:</b> <code>{raw_text}</code>\n"
            f"📊 <b>Tổng cược:</b> {detail_txt}\n"
            f"⚠️ <i>Bot đang ở chế độ Treo -> Tin đang chờ bạn duyệt!</i>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"👉 Duyệt tin này: <code>/duyet {pid}</code>\n"
            f"👉 Duyệt tất cả: <code>/duyet all</code>\n"
            f"👉 Từ chối tin: <code>/huy {pid}</code>\n"
            f"<i>(Hoặc bấm nút duyệt nhanh trực tiếp bên dưới)</i>"
        )
        reply_markup = {
            "inline_keyboard": [
                [
                    {"text": f"✅ Duyệt #{pid}", "callback_data": f"duyet_{pid}"},
                    {"text": f"❌ Hủy #{pid}", "callback_data": f"huy_{pid}"}
                ],
                [
                    {"text": "⚡ Duyệt tất cả tin treo", "callback_data": "duyet_all"}
                ]
            ]
        }
        ok, err = self.send_telegram_message(str(owner_cid), msg, reply_markup=reply_markup, force=True, tag="owner_alert")
        if ok:
            self.log(f"🔔 Đã gửi tin báo tin treo #{pid} cho Chủ bot ({owner_cid})", "SUCCESS")
        else:
            self.log(f"⚠️ Lỗi gửi tin báo tin treo #{pid} cho Chủ bot ({owner_cid}): {err}", "ERROR")

    def approve_pending_bet(self, pending_id: int) -> dict:
        """
        Duyệt một tin cược đang ở trạng thái treo.
        Khi duyệt:
        - Tính toán cược, ghi nhận vào client_bets
        - Đưa vào balancer, tính toán cân chuyển cho chủ thầu
        - Bắn cược thừa cho chủ thầu (nếu có)
        - Nhắn tin Ok lại cho khách cược!
        """
        item = None
        for b in self.pending_bets:
            if b.get("id") == pending_id:
                item = b
                break

        if not item:
            return {"success": False, "error": f"Không tìm thấy tin cược #{pending_id}"}

        if item.get("status") != "pending":
            return {"success": False, "error": f"Tin cược #{pending_id} đã ở trạng thái '{item.get('status')}'"}

        chat_id_str = item["chat_id"]
        sender_label = item.get("sender_label", chat_id_str)
        username = item.get("username", "")
        parsed = item["parsed"]
        text = item["raw_text"]
        filter_return_msg = item.get("filter_return_msg", "")

        # 1. Tăng số thứ tự tin của khách (Ok tin 1, Ok tin 2...)
        msg_idx = self.client_msg_counters.get(chat_id_str, 0) + 1
        self.client_msg_counters[chat_id_str] = msg_idx
        item["msg_idx"] = msg_idx

        # 2. Ghi nhận cược vào client_bets
        self.record_client_bet(chat_id_str, sender_label, username, parsed, raw_text=text, msg_index=msg_idx, user_msg_id=item.get("user_msg_id"))
        hist_idx = len(self.client_bets[chat_id_str].get("history", [])) - 1

        # 3. Cân bảng và tính phần cược thừa
        excess = self.balancer.add_bets(parsed)
        excess_count = sum(len(v) for v in excess.values())
        has_forwarded_excess = False
        transfer_failed = False
        transfer_err = ""

        # 4. Nếu có cược thừa và bật chế độ tự động bắn
        if self.config.get("auto_forward_excess", True) and self.config.get("mode", "instant") == "instant":
            if excess_count > 0:
                target_recipient = self.config.get("target_recipient", "").strip()
                if target_recipient:
                    transfer_msg = self.balancer.format_transfer_message(excess, header_prefix="Thầu")
                    success, err = self.send_telegram_message(target_recipient, transfer_msg, track_for_cleanup=True, tag="transfer")
                    if success:
                        self.balancer.commit_transfers(
                            excess,
                            client_chat_id=chat_id_str,
                            client_msg_idx=msg_idx,
                            client_history_idx=hist_idx
                        )
                        self.stats["transfers_sent"] += 1
                        self.pending_recipient_acks = {
                            "timestamp": time.time(),
                            "recipient": target_recipient,
                            "alerted": False
                        }
                        has_forwarded_excess = True
                        transfer_summary = " ; ".join(transfer_msg.strip().splitlines())
                        self.log(f"Gửi chủ thầu {target_recipient}: {transfer_summary}", "INFO")
                    else:
                        transfer_failed = True
                        transfer_err = err or "Lỗi gửi Telegram"
                        self.log(f"❌ Thất bại khi gửi cược thừa tới {target_recipient}: {err}", "ERROR")
                else:
                    transfer_failed = True
                    transfer_err = "Chưa thiết lập người nhận cược thừa (target_recipient)"
                    self.log("⚠️ Có cược thừa nhưng chưa thiết lập người nhận (target_recipient)!", "WARN")

        # NẾU CÓ CƯỢC THỪA NHƯNG GỬI THẦU THẤT BẠI TRONG LÚC DUYỆT THỦ CÔNG:
        if excess_count > 0 and not has_forwarded_excess:
            self.balancer.rollback_bets(parsed)
            c_hist = self.client_bets.get(chat_id_str, {}).get("history", [])
            if c_hist and c_hist[-1].get("msg_index") == msg_idx:
                c_hist.pop()
                self.recompute_client_totals(chat_id_str)
                self.client_msg_counters[chat_id_str] = max(0, msg_idx - 1)
                self.save_client_bets()
            item["status"] = "pending"
            item["transfer_error"] = transfer_err or "Lỗi gửi thầu"
            self.save_pending_bets()
            err_msg = f"Không thể duyệt tin #{pending_id} vì bắn cược thừa sang chủ thầu thất bại ({transfer_err}). Vui lòng kiểm tra lại chủ thầu!"
            self.log(f"❌ {err_msg}", "ERROR")
            return {"success": False, "error": err_msg}

        # Lưu nội dung cân chuyển và giữ lại vào chi tiết tin khách
        single_transfer_txt = self.balancer.format_transfer_message(excess, include_header=False) if excess_count > 0 else ""
        single_retained_txt = self.balancer.calculate_retained_from_single_bet(parsed, excess)
        wait_contractor_ack = bool(self.config.get("check_recipient_ack", True))
        need_wait_contractor = has_forwarded_excess and wait_contractor_ack
        is_bet_ok = not need_wait_contractor
        self.update_last_bet_transfer(chat_id_str, transfer_text=single_transfer_txt, retain_text=single_retained_txt, is_ok=is_bet_ok)
        item["transfer_text"] = single_transfer_txt
        item["retained_text"] = single_retained_txt

        # 5. Phản hồi xác nhận cho khách (hoặc chủ thầu):
        is_contractor_sender = False
        target_rec = str(self.config.get("target_recipient", "")).strip().lstrip("@").lower()
        if target_rec:
            sender_uname = (item.get("username") or "").strip().lstrip("@").lower()
            if str(chat_id_str).strip().lower() == target_rec or sender_uname == target_rec:
                is_contractor_sender = True

        ok_detailed = bool(self.config.get("ok_detail_contractor", False)) if is_contractor_sender else bool(self.config.get("ok_detail_client", False))
        if ok_detailed:
            receipt_text = format_ok_receipt_detailed(parsed, msg_idx)
        else:
            receipt_text = format_ok_receipt(parsed, msg_idx)
        if filter_return_msg:
            receipt_text = f"{receipt_text}\n{filter_return_msg}"

        if need_wait_contractor:
            self.pending_client_receipts.append({
                "chat_id": chat_id_str,
                "receipt_text": receipt_text,
                "msg_idx": msg_idx,
                "sender_label": sender_label,
                "text": text,
                "parsed": json.loads(json.dumps(parsed)),
                "retained_text": single_retained_txt,
                "created_at": time.time()
            })
            self.log(f"Khách {sender_label}: {text} (Đã duyệt tin #{pending_id} -> Đã chuyển thầu {target_recipient}, chờ thầu Ok mới nhắn khách...)", "INFO")
        else:
            if len(receipt_text) > 3800:
                chunks = [receipt_text[i:i+3800] for i in range(0, len(receipt_text), 3800)]
                for chunk in chunks:
                    self.send_telegram_message(chat_id_str, chunk, track_for_cleanup=True, tag="receipt")
            else:
                self.send_telegram_message(chat_id_str, receipt_text, track_for_cleanup=True, tag="receipt")
            self.notify_shareholders_retained(single_retained_txt, msg_idx=msg_idx)
            if has_forwarded_excess:
                self.pending_recipient_acks = None
                self.log(f"Khách {sender_label}: {text} (Đã duyệt tin #{pending_id} -> Đã chuyển thầu {target_recipient} [Auto nhận], đã nhắn ngay Ok tin {msg_idx})", "SUCCESS")
            else:
                self.log(f"Khách {sender_label}: {text} (Đã duyệt tin #{pending_id} -> Giữ lại 100%, đã nhắn Ok tin {msg_idx})", "SUCCESS")

        # 6. Đánh dấu đã duyệt
        item["status"] = "approved"
        item["approved_at"] = now_vn().strftime("%H:%M:%S %d/%m")
        self.save_pending_bets()
        self.save_client_bets()

        return {"success": True, "message": f"Đã duyệt thành công tin #{pending_id}"}

    def approve_all_pending_bets(self) -> dict:
        """Duyệt tất cả các tin cược đang ở trạng thái treo"""
        pending_list = [b for b in self.pending_bets if b.get("status") == "pending"]
        if not pending_list:
            return {"success": False, "message": "Không có tin cược nào đang chờ duyệt."}

        approved_count = 0
        for b in pending_list:
            res = self.approve_pending_bet(b.get("id"))
            if res.get("success"):
                approved_count += 1

        return {"success": True, "approved_count": approved_count, "message": f"Đã duyệt thành công {approved_count} tin cược!"}

    def reject_pending_bet(self, pending_id: int, notify_client: bool = False, reason: str = "") -> dict:
        """Từ chối / Hủy một tin cược đang treo"""
        item = None
        for b in self.pending_bets:
            if b.get("id") == pending_id:
                item = b
                break

        if not item:
            return {"success": False, "error": f"Không tìm thấy tin cược #{pending_id}"}

        if item.get("status") != "pending":
            return {"success": False, "error": f"Tin #{pending_id} đã ở trạng thái '{item.get('status')}'"}

        item["status"] = "rejected"
        item["rejected_at"] = now_vn().strftime("%H:%M:%S %d/%m")
        self.save_pending_bets()

        chat_id_str = item["chat_id"]
        sender_label = item.get("sender_label", chat_id_str)
        text = item["raw_text"]

        # Đồng bộ lại bộ đếm theo các tin hợp lệ đang có (không tăng counter khi tin bị từ chối)
        hist_cur = self.client_bets.get(chat_id_str, {}).get("history", [])
        self.client_msg_counters[chat_id_str] = self._next_counter_base(hist_cur)
        item["msg_idx"] = self.client_msg_counters[chat_id_str] + 1

        # Xóa các receipt đang chờ thầu OK cho khách này khỏi hàng đợi
        # (tránh trường hợp tin cũ được gửi nhầm cho khách khi thầu OK sau đó)
        before_count = len(self.pending_client_receipts)
        self.pending_client_receipts = [
            r for r in self.pending_client_receipts
            if r.get("chat_id") != chat_id_str
        ]
        if len(self.pending_client_receipts) < before_count:
            self.log(f"🗑️ Đã xóa {before_count - len(self.pending_client_receipts)} receipt đang chờ thầu của {sender_label} do tin #{pending_id} bị từ chối.", "WARN")

        if notify_client:
            reject_msg = f"Bot không nhận tin cược này:\n{text}"
            if reason:
                reject_msg += f"\n(Lý do: {reason})"
            self.send_telegram_message(chat_id_str, reject_msg)

        self.log(f"Chủ bot đã TỪ CHỐI tin #{pending_id} của {sender_label} ('{text}')", "WARN")
        return {"success": True, "message": f"Đã từ chối tin #{pending_id}"}

    def _void_history_bet_with_transfers(self, chat_id_str: str, h_idx: int, reason: str = "", rejected: bool = False) -> int:
        """Loại 1 tin cược trong history khỏi tính tiền và HỦY các bước chuyển thầu sinh ra từ tin đó.
        rejected=True: tin bị thầu TRẢ LẠI / KHÔNG NHẬN (chưa từng được nhận) -> đánh dấu 'rejected'
        và XÓA hẳn bước chuyển (không còn dấu vết 'đã bán').
        Trả về số bước chuyển đã xử lý."""
        hist = self.client_bets.get(chat_id_str, {}).get("history", [])
        if not (0 <= h_idx < len(hist)):
            return 0
        h = hist[h_idx]
        h["voided"] = True
        h["is_ok"] = False
        if rejected:
            h["rejected"] = True
        if reason:
            h["cancel_reason"] = reason
        if rejected:
            affected = self.balancer.delete_transfers_for_client_bet(
                client_chat_id=chat_id_str,
                client_history_idx=h_idx,
                client_msg_idx=h.get("msg_index")
            )
        else:
            affected = self.balancer.void_transfers_for_client_bet(
                client_chat_id=chat_id_str,
                client_history_idx=h_idx,
                client_msg_idx=h.get("msg_index"),
                voided=True
            )
        self.recompute_client_totals(chat_id_str)
        self.client_msg_counters[chat_id_str] = self._next_counter_base(hist)
        return affected

    def confirm_history_bet(self, chat_id_str: str, history_idx: int) -> dict:
        """Chủ bot bấm Duyệt cho tin đã chuyển thầu nhưng đang chờ thầu Ok (tin nằm trong history)"""
        hist = self.client_bets.get(chat_id_str, {}).get("history", [])
        if not (0 <= history_idx < len(hist)):
            return {"success": False, "error": "Không tìm thấy tin cược"}
        h = hist[history_idx]
        if h.get("voided", False):
            return {"success": False, "error": "Tin này đã bị hủy/từ chối, không thể duyệt"}
        m_idx = h.get("msg_index")
        h["is_ok"] = True
        for pending in list(self.pending_client_receipts):
            if pending.get("chat_id") == chat_id_str and pending.get("msg_idx") == m_idx:
                r_text = pending.get("receipt_text", "")
                if r_text:
                    self.send_telegram_message(chat_id_str, r_text, track_for_cleanup=True, tag="receipt")
                ret_txt = pending.get("retained_text") or h.get("retain_text", "")
                self.notify_shareholders_retained(ret_txt, msg_idx=m_idx)
                self.pending_client_receipts.remove(pending)
        self.save_client_bets()
        self.log(f"Chủ bot đã DUYỆT tin #{m_idx} của khách {chat_id_str}", "SUCCESS")
        return {"success": True, "message": f"Đã duyệt tin #{m_idx}"}

    def reject_history_bet(self, chat_id_str: str, history_idx: int, notify_client: bool = False, reason: str = "") -> dict:
        """Chủ bot bấm Từ chối cho tin đang chờ thầu Ok (tin nằm trong history): hủy tin + hủy bước chuyển thầu"""
        hist = self.client_bets.get(chat_id_str, {}).get("history", [])
        if not (0 <= history_idx < len(hist)):
            return {"success": False, "error": "Không tìm thấy tin cược"}
        h = hist[history_idx]
        m_idx = h.get("msg_index")
        text = h.get("raw_text", "")
        self._void_history_bet_with_transfers(chat_id_str, history_idx, "Chủ bot từ chối", rejected=True)
        self.pending_client_receipts = [
            r for r in self.pending_client_receipts
            if not (r.get("chat_id") == chat_id_str and r.get("msg_idx") == m_idx)
        ]
        self.rebuild_board_from_active_bets()
        self.save_client_bets()
        if notify_client:
            msg = f"Bot không nhận tin cược này:\n{text}"
            if reason:
                msg += f"\n(Lý do: {reason})"
            self.send_telegram_message(chat_id_str, msg)
        self.log(f"Chủ bot đã TỪ CHỐI tin #{m_idx} của khách {chat_id_str} ('{text}')", "WARN")
        return {"success": True, "message": f"Đã từ chối tin #{m_idx}"}

    def answer_callback_query(self, callback_query_id: str, text: str = ""):
        """Gửi phản hồi cho callback query (nút bấm inline của Telegram)"""
        token = self.config.get("bot_token", "").strip()
        if not token or not callback_query_id:
            return
        try:
            requests.post(
                f"https://api.telegram.org/bot{token}/answerCallbackQuery",
                json={"callback_query_id": str(callback_query_id), "text": text},
                timeout=5
            )
        except Exception:
            pass

    def handle_callback_query(self, cb: dict):
        """Xử lý khi người dùng (Chủ bot) bấm nút inline trên Telegram"""
        cb_id = cb.get("id")
        data = cb.get("data", "")
        from_user = cb.get("from", {})
        sender_cid = str(from_user.get("id", ""))
        sender_un = (from_user.get("username") or "").lower().lstrip("@")

        # Kiểm tra quyền: phải là chủ bot hoặc admin
        if not self.is_admin(sender_cid, sender_un):
            self.answer_callback_query(cb_id, "Bạn không có quyền thực hiện thao tác này.")
            return

        if data.startswith("duyet_"):
            val = data.replace("duyet_", "").strip()
            if val == "all":
                res = self.approve_all_pending_bets()
                cnt = res.get("approved_count", 0)
                msg_txt = f"✅ Đã duyệt tất cả {cnt} tin treo thành công!" if cnt > 0 else "ℹ️ Không có tin treo nào cần duyệt."
                self.answer_callback_query(cb_id, msg_txt)
                self.send_telegram_message(sender_cid, f"🟢 <b>{msg_txt}</b>", force=True, tag="owner_alert")
            elif val.isdigit():
                pid = int(val)
                res = self.approve_pending_bet(pid)
                if res.get("success"):
                    self.answer_callback_query(cb_id, f"✅ Đã duyệt tin #{pid}!")
                    self.send_telegram_message(sender_cid, f"🟢 <b>Đã duyệt thành công tin cược #{pid}!</b>\nBot đã cân chuyển và gửi tin Ok cho khách.", force=True, tag="owner_alert")
                else:
                    err = res.get("error", "Không tìm thấy tin treo này.")
                    self.answer_callback_query(cb_id, f"❌ {err}")
        elif data.startswith("huy_"):
            val = data.replace("huy_", "").strip()
            if val.isdigit():
                pid = int(val)
                res = self.reject_pending_bet(pid)
                if res.get("success"):
                    self.answer_callback_query(cb_id, f"❌ Đã từ chối tin #{pid}!")
                    self.send_telegram_message(sender_cid, f"🔴 <b>Đã từ chối/hủy tin treo #{pid}.</b>", force=True, tag="owner_alert")
                else:
                    err = res.get("error", "Không tìm thấy tin treo này.")
                    self.answer_callback_query(cb_id, f"❌ {err}")


    @staticmethod
    def _extract_telegram_media_label(message: dict) -> str:
        """Trả về nhãn hiển thị khi tin nhắn Telegram chỉ có ảnh/file/sticker/voice mà không có text."""
        if not isinstance(message, dict):
            return ""
        if message.get("photo"):
            return "[Ảnh Telegram]"
        if message.get("video") or message.get("video_note"):
            return "[Video]"
        if message.get("document"):
            fname = (message.get("document") or {}).get("file_name") or ""
            return f"[Tệp đính kèm: {fname}]" if fname else "[Tệp đính kèm]"
        if message.get("sticker"):
            emoji = (message.get("sticker") or {}).get("emoji") or ""
            return f"[Sticker {emoji}]".strip() if emoji else "[Sticker]"
        if message.get("voice"):
            return "[Tin nhắn thoại]"
        if message.get("audio"):
            return "[Âm thanh]"
        return ""

    def handle_telegram_business_message(self, biz_msg: dict):
        """Đồng bộ tin nhắn Telegram Business (bao gồm tin Chủ Bot tự nhắn cho khách trên app Telegram cá nhân)."""
        if not isinstance(biz_msg, dict):
            return
        chat = biz_msg.get("chat") or {}
        from_user = biz_msg.get("from") or {}
        chat_id = str(chat.get("id") or "").strip()
        from_id = str(from_user.get("id") or "").strip()

        if from_id and chat_id and from_id != chat_id:
            text = (biz_msg.get("text") or biz_msg.get("caption") or "").strip() or self._extract_telegram_media_label(biz_msg)
            if not text:
                return
            peer_nm = " ".join(x for x in [chat.get("first_name"), chat.get("last_name")] if x).strip()
            self.record_chat_message(
                chat_id,
                "out",
                text,
                sender_name=f"Bạn ({from_user.get('first_name') or 'Telegram'})",
                username=chat.get("username") or "",
                tag="tg_self_sync",
                peer_name=peer_nm,
            )
            return

        self.handle_incoming_message(biz_msg)

    def handle_incoming_message(self, message: dict):
        """Xử lý một tin nhắn nhận được từ khách"""
        chat = message.get("chat", {})
        chat_id = chat.get("id")
        chat_type = chat.get("type", "private")
        is_group = chat_type in ["group", "supergroup"]
        group_title = f" [Nhóm: {chat.get('title')}]" if is_group else ""

        from_user = message.get("from", {})
        user_id = from_user.get("id")
        username = from_user.get("username", "")
        first_name = from_user.get("first_name", "")
        text = (message.get("text") or message.get("caption") or "").strip()

        sender_un_clean = (username or "").lower().lstrip("@")
        is_owner_in_group = bool(is_group and user_id is not None and self.is_admin(str(user_id), sender_un_clean))
        peer_nm = str(chat.get("title") or "").strip() if is_group else ""

        if not text:
            media_lbl = self._extract_telegram_media_label(message)
            if media_lbl and chat_id is not None:
                try:
                    self.record_user(from_user, chat_id)
                    if is_owner_in_group:
                        self.record_chat_message(
                            str(chat_id),
                            "out",
                            media_lbl,
                            sender_name=f"Bạn ({first_name or 'Telegram'})",
                            username=username,
                            tag="tg_self_sync",
                            peer_name=peer_nm,
                        )
                    else:
                        self.record_chat_message(
                            str(chat_id),
                            "in",
                            media_lbl,
                            sender_name=first_name or (f"@{username}" if username else str(user_id)),
                            username=username,
                            tag="incoming_media",
                            peer_name=peer_nm,
                        )
                except Exception:
                    pass
            return

        # Tự động kiểm tra sang ngày mới trước khi tiếp nhận bất kỳ tin nhắn nào
        self.check_and_rollover_date()

        # Lưu người dùng vào known_users
        self.record_user(from_user, chat_id)

        # Lưu tin nhắn đến vào lịch sử khung chat 2 chiều
        try:
            if is_owner_in_group:
                self.record_chat_message(
                    str(chat_id),
                    "out",
                    text,
                    sender_name=f"Bạn ({first_name or 'Telegram'})",
                    username=username,
                    tag="tg_self_sync",
                    peer_name=peer_nm,
                )
            else:
                self.record_chat_message(
                    str(chat_id),
                    "in",
                    text,
                    sender_name=first_name or (f"@{username}" if username else str(user_id)),
                    username=username,
                    tag="incoming",
                    peer_name=peer_nm,
                )
        except Exception:
            pass

        sender_label = f"(@{username})" if username else (f"({first_name})" if first_name else f"({user_id})")

        # Kiểm tra nếu người gửi là Người nhận cược thừa (target_recipient) đang được theo dõi phản hồi
        target_rec = str(self.config.get("target_recipient", "")).strip().lstrip("@").lower()
        is_recipient_sender = False
        if target_rec:
            sender_uid = str(user_id).strip()
            sender_cid = str(chat_id).strip()
            sender_un = (username or "").lower().lstrip("@")
            target_cid, _ = self.resolve_recipient(target_rec)
            if target_rec in [sender_uid, sender_cid, sender_un] or (target_cid and target_cid in [sender_uid, sender_cid]):
                is_recipient_sender = True
                if self.pending_recipient_acks:
                    self.pending_recipient_acks = None

                owner_cid = self.get_owner_chat_id()
                forward_contractor_all = self.config.get("forward_contractor_to_owner", False)

                # Phân tích nội dung tin nhắn của Chủ thầu:
                text_clean = text.strip()
                text_lower = text_clean.lower()

                # 1. Kiểm tra từ khóa từ chối / trả lại: "trả", "trả lại", "không nhận", "ko nhận"...
                reject_phrases = ["trả lại", "tra lai", "không nhận", "khong nhan", "ko nhận", "ko nhan", "k nhận", "k nhan", "từ chối", "tu choi", "hủy", "huy"]
                has_rejection = any(p in text_lower for p in reject_phrases) or bool(re.search(r"(?:\b|^)(trả|tra)(?:\b|$|\s|[0-9])", text_lower))

                # 2. Kiểm tra có chữ Ok, ok, OK ở đầu tin
                has_ok_start = bool(re.match(r"^\s*(ok|ок)\b", text_clean, re.IGNORECASE))

                # 3. Kiểm tra xem bot có đang có tin cược nào chuyển thầu chờ thầu Ok hay không
                has_pending_receipts = bool(hasattr(self, "pending_client_receipts") and self.pending_client_receipts)

                # 4. Kiểm tra có phải là tin nhắn chốt tiền / đối soát công nợ từ chủ thầu gửi sang hay không
                is_settle_report = self.is_contractor_settlement_report(text_clean)

                if is_settle_report:
                    # TRƯỜNG HỢP: CHỦ THẦU GỬI BẢNG CHỐT TIỀN / ĐỐI SOÁT CÔNG NỢ
                    self.last_contractor_settlement = {
                        "timestamp": now_vn().strftime("%H:%M:%S %d/%m"),
                        "text": text_clean,
                        "sender": sender_label
                    }
                    self.log(f"Chủ thầu {sender_label} gửi bảng chốt tiền: {text}", "SUCCESS")
                    if owner_cid and str(chat_id) != str(owner_cid):
                        self.send_telegram_message(
                            str(owner_cid),
                            f"📊 <b>CHỦ THẦU GỬI BẢNG CHỐT TIỀN:</b>\n"
                            f"👤 Chủ thầu: {sender_label}\n"
                            f"📝 Nội dung:\n<code>{text_clean}</code>",
                            force=True, tag="contractor_settlement"
                        )

                elif has_ok_start:
                    if has_rejection:
                        # TRƯỜNG HỢP 1A: CHỦ THẦU CÓ OK Ở ĐẦU TIN KÈM THEO TRẢ LẠI MỘT PHẦN
                        # Ví dụ: "Ok tin 1 Đề 12.32.52.62x10 trả lại Đề 98x10"
                        self.log(f"Chủ thầu {sender_label}: {text} (Ok có trả lại số)", "WARN")
                        handled = self.apply_contractor_returned_bets(text_clean, sender_label)
                        if not handled:
                            if forward_contractor_all and owner_cid and str(chat_id) != str(owner_cid):
                                self.send_telegram_message(str(owner_cid), f"📩 Chủ thầu {sender_label}: {text}")
                    else:
                        # TRƯỜNG HỢP 1B: CHỦ THẦU OK TOÀN BỘ
                        if has_pending_receipts:
                            self.log(f"Chủ thầu {sender_label}: {text} (đã xác nhận Ok toàn bộ)", "SUCCESS")
                            if forward_contractor_all and owner_cid and str(chat_id) != str(owner_cid):
                                self.send_telegram_message(str(owner_cid), f"📩 Chủ thầu {sender_label}: {text}")

                            # Giải phóng hàng đợi: Nhắn Ok tin X cho các khách đang chờ
                            for pending in list(self.pending_client_receipts):
                                cid = pending["chat_id"]
                                r_text = pending["receipt_text"]
                                s_label = pending.get("sender_label", cid)
                                orig_text = pending.get("text", "")
                                m_idx = pending.get("msg_idx", "")
                                if cid in self.client_bets:
                                    for h in self.client_bets[cid].get("history", []):
                                        if h.get("msg_index") == m_idx and not h.get("voided", False):
                                            h["is_ok"] = True
                                if len(r_text) > 3800:
                                    chunks = [r_text[i:i+3800] for i in range(0, len(r_text), 3800)]
                                    for chunk in chunks:
                                        self.send_telegram_message(cid, chunk, track_for_cleanup=True, tag="receipt")
                                else:
                                    self.send_telegram_message(cid, r_text, track_for_cleanup=True, tag="receipt")
                                ret_txt = pending.get("retained_text", "")
                                if not ret_txt and cid in self.client_bets:
                                    for h in self.client_bets[cid].get("history", []):
                                        if h.get("msg_index") == m_idx and not h.get("voided", False):
                                            ret_txt = h.get("retain_text", "")
                                            break
                                self.notify_shareholders_retained(ret_txt, msg_idx=m_idx)
                                self.log(f"Khách {s_label}: {orig_text} (Chủ thầu đã Ok -> Đã nhắn lại Ok tin {m_idx})", "SUCCESS")
                            self.pending_client_receipts.clear()
                            self.pending_recipient_acks = None
                            self.save_client_bets()
                        else:
                            # Không có tin cược nào đang chờ thầu Ok (ví dụ thầu nhắn trò chuyện "Ok em")
                            self.log(f"Chủ thầu {sender_label}: {text}", "INFO")
                            if forward_contractor_all and owner_cid and str(chat_id) != str(owner_cid):
                                self.send_telegram_message(str(owner_cid), f"📩 Chủ thầu {sender_label}: {text}")

                elif has_rejection:
                    # TRƯỜNG HỢP 2: CHỦ THẦU TỪ CHỐI / TRẢ LẠI TOÀN BỘ (KHÔNG CÓ OK Ở ĐẦU TIN)
                    if has_pending_receipts:
                        self.log(f"⚠️ Chủ thầu {sender_label} TỪ CHỐI/TRẢ LẠI TOÀN BỘ: '{text}' -> Bot KHÔNG gửi Ok cho khách!", "WARN")
                        if owner_cid and str(chat_id) != str(owner_cid):
                            reject_alert = (
                                f"🚨 <b>CẢNH BÁO: CHỦ THẦU TỪ CHỐI / TRẢ LẠI TIN CƯỢC!</b>\n"
                                f"━━━━━━━━━━━━━━━━━━\n"
                                f"📩 Chủ thầu {sender_label}: <i>{text}</i>\n"
                                f"👉 <b>Bot KHÔNG gửi Ok cho khách cược!</b>"
                            )
                            self.send_telegram_message(str(owner_cid), reject_alert)

                        for pending in list(self.pending_client_receipts):
                            cid = pending.get("chat_id")
                            m_idx = pending.get("msg_idx")
                            s_label = pending.get("sender_label", "")
                            orig_text = pending.get("text", "")
                            if cid in self.client_bets:
                                for h_i, h in enumerate(self.client_bets[cid].get("history", [])):
                                    if h.get("msg_index") == m_idx and not h.get("voided", False):
                                        self._void_history_bet_with_transfers(cid, h_i, "Thầu trả lại - không nhận", rejected=True)
                                self.recompute_client_totals(cid)
                            if owner_cid:
                                self.send_telegram_message(str(owner_cid), f"⚠️ Tin #{m_idx} của {s_label} ('{orig_text}') chưa được thầu nhận do bị trả lại.")
                        self.pending_client_receipts.clear()
                        self.pending_recipient_acks = None
                        self.rebuild_board_from_active_bets()
                        self.save_client_bets()
                    else:
                        self.log(f"Chủ thầu {sender_label}: {text} (từ chối/trả lại)", "WARN")
                        if forward_contractor_all and owner_cid and str(chat_id) != str(owner_cid):
                            self.send_telegram_message(str(owner_cid), f"📩 Chủ thầu {sender_label}: {text}")

                else:
                    # TRƯỜNG HỢP 3: TIN NHẮN KHÁC CỦA CHỦ THẦU
                    if has_pending_receipts:
                        self.log(f"Chủ thầu {sender_label}: {text} (chưa có Ok ở đầu tin -> tiếp tục đợi Ok cho tin cược đang chờ)", "INFO")
                    else:
                        # Bot không gửi cược nào và không chờ gì từ chủ thầu
                        self.log(f"Chủ thầu {sender_label}: {text}", "INFO")
                    if forward_contractor_all and owner_cid and str(chat_id) != str(owner_cid):
                        self.send_telegram_message(str(owner_cid), f"📩 Chủ thầu {sender_label}: {text}")

        # Xử lý các lệnh điều khiển hệ thống
        cmd = text.lower().strip()
        parts = text.split()
        cmd_root = parts[0].lower() if parts else ""

        # Nếu người gửi là Chủ thầu và không phải gõ lệnh quản trị, dừng lại tại đây (không coi là cược của khách)
        if is_recipient_sender:
            admin_cmds = ["/mk", "mk", "/pass", "pass", "/login", "login", "/matkhau", "matkhau", "/help", "help", "/menu", "/status", "status"]
            if not any(cmd_root.startswith(c) for c in admin_cmds):
                return

        message_id = message.get("message_id")
        user_is_admin = self.is_admin(chat_id, username)

        # A. Đăng nhập mật khẩu (/mk <pass>, /pass <pass>, /login <pass>, /matkhau <pass>)
        if cmd_root in ["/mk", "mk", "/pass", "pass", "/login", "login", "/matkhau", "matkhau"] or cmd_root.startswith("/mk@") or cmd_root.startswith("/pass@"):
            # BẢO MẬT TUYỆT ĐỐI: TỰ ĐỘNG XÓA TIN NHẮN CHỨA MẬT KHẨU KHỎI LỊCH SỬ CHAT
            if message_id:
                self.delete_telegram_message(chat_id, message_id)

            if len(parts) < 2:
                self.send_telegram_message(str(chat_id), "🔑 <b>Nhập mật khẩu quản trị:</b>\n👉 Hãy gõ: <code>/mk &lt;mật_khẩu&gt;</code>\n<i>(Tin nhắn mật khẩu sẽ được tự động xóa ngay để bảo mật)</i>")
                return
            entered_pass = parts[1].strip()
            admin_pass = str(self.config.get("admin_password", "123456")).strip()
            if entered_pass == admin_pass:
                admins = self.config.setdefault("authenticated_admins", [])
                cid_str = str(chat_id)
                if cid_str not in [str(x) for x in admins]:
                    admins.append(cid_str)
                    self.save_config()
                self.log(f"{sender_label} đã đăng nhập quyền quản trị viên thành công!", "SUCCESS")
                welcome_msg = (
                    "🔓 <b>ĐĂNG NHẬP QUẢN TRỊ VIÊN THÀNH CÔNG!</b>\n"
                    "━━━━━━━━━━━━━━━━━━\n"
                    "Chào mừng Chủ bảng! Bạn đã mở khóa toàn bộ quyền xem và thiết lập hệ thống:\n\n"
                    "📊 <b>/baocao</b>: Xem Báo Cáo Thầu / Giữ lại / Chuyển\n"
                    "📋 <b>/bang</b>: Xem Bảng Cược Tích Lũy hôm nay\n"
                    "⚙️ <b>/canchuyen</b>: Xem & Sửa Thiết Lập Cân Chuyển\n"
                    "🏷️ <b>/gia</b>: Xem & Sửa Bảng Giá & Hoa Hồng\n"
                    "🚀 <b>/chuyen</b>: Bắn Cược Thừa Ngay Lập Tức\n"
                    "👑 <b>/chubot</b>: Cài đặt nick Chủ Bot tự nhận diện\n"
                    "⏰ <b>/khoagio</b>: Xem & Sửa Giờ Khóa Nhận Cược Đề/Lô\n"
                    "⏰ <b>/timer &lt;giờ&gt;</b>: Đổi số giờ tự động xóa vết cược\n"
                    "🧹 <b>/clean</b>: Xóa ngay các vết tin cược cũ\n"
                    "🗑️ <b>/reset</b>: Xóa bảng cược bắt đầu ngày mới\n"
                    "🔑 <b>/doimk &lt;mk_mới&gt;</b>: Đổi mật khẩu quản trị\n"
                    "🚪 <b>/logout</b>: Đăng xuất quyền quản trị trên thiết bị này\n"
                    "━━━━━━━━━━━━━━━━━━\n"
                    "💡 <i>Gõ /help bất kỳ lúc nào để xem lại danh sách lệnh.</i>"
                )
                self.send_telegram_message(str(chat_id), welcome_msg)
                return
            else:
                self.log(f"{sender_label} nhập sai mật khẩu quản trị: '{entered_pass}'", "WARN")
                self.send_telegram_message(str(chat_id), "❌ <b>Mật khẩu không chính xác!</b>\nVui lòng thử lại: <code>/mk &lt;mật_khẩu&gt;</code>")
                return

        # B. Đổi mật khẩu (/doimk <mk_moi>, /doimatkhau <mk_moi>)
        if cmd_root in ["/doimk", "doimk", "/doimatkhau", "doimatkhau"] or cmd_root.startswith("/doimk@"):
            # TỰ ĐỘNG XÓA TIN NHẮN ĐỔI MẬT KHẨU ĐỂ BẢO VỆ
            if message_id:
                self.delete_telegram_message(chat_id, message_id)

            if not user_is_admin:
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            if len(parts) < 2 or not parts[1].strip():
                self.send_telegram_message(str(chat_id), "⚠️ Cú pháp: <code>/doimk &lt;mật_khẩu_mới&gt;</code>\nVí dụ: <code>/doimk 654321</code>")
                return
            new_pass = parts[1].strip()
            self.config["admin_password"] = new_pass
            self.save_config()
            self.log(f"{sender_label} đã đổi mật khẩu quản trị sang: {new_pass}", "INFO")
            self.send_telegram_message(str(chat_id), f"🔑 <b>Thành công:</b> Đã đổi mật khẩu quản trị mới thành công!\nHãy ghi nhớ mật khẩu này cho các lần truy cập sau.")
            return

        # B2. Cài đặt hoặc xem Chủ Bot (/chubot [id/@username], /owner)
        if cmd_root in ["/chubot", "chubot", "/owner", "owner"] or cmd_root.startswith("/chubot@"):
            if not user_is_admin:
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            if len(parts) >= 2:
                new_owner = parts[1].strip()
                if new_owner.lower() in ["xoa", "clear", "huy"]:
                    self.config["owner_chat_id"] = ""
                    self.save_config()
                    self.send_telegram_message(str(chat_id), "👑 Đã xóa Chủ Bot. Bây giờ cần nhập mật khẩu (/mk) để quản trị.")
                    return
                self.config["owner_chat_id"] = new_owner
                self.save_config()
                self.log(f"{sender_label} đã đặt Chủ Bot là: {new_owner}", "SUCCESS")
                self.send_telegram_message(str(chat_id), f"👑 <b>Thành công:</b> Đã cài đặt Chủ Bot là: <code>{new_owner}</code>\nTài khoản này sẽ tự động được nhận diện làm Chủ bảng với toàn quyền điều khiển mà không cần gõ mật khẩu!")
                return
            cur_owner = self.config.get("owner_chat_id") or "Chưa cài đặt"
            self.send_telegram_message(str(chat_id), f"👑 <b>Chủ Bot hiện tại:</b> <code>{cur_owner}</code>\n\n👉 Cài đặt Chủ Bot: <code>/chubot &lt;chat_id_hoặc_@username&gt;</code>\n👉 Xóa: <code>/chubot xoa</code>\n<i>(Khi đã là Chủ Bot, nhắn tin lệnh điều khiển sẽ tự động nhận diện không cần gõ /mk)</i>")
            return

        # B3. Duyệt tin cược đang treo: /duyet <id> hoặc /duyet all
        if cmd_root in ["/duyet", "duyet"] or cmd_root.startswith("/duyet@"):
            if not user_is_admin:
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            if len(parts) < 2:
                self.send_telegram_message(str(chat_id), "👉 Vui lòng nhập mã tin cần duyệt:\nVí dụ: <code>/duyet 1</code> hoặc <code>/duyet all</code> để duyệt tất cả.")
                return
            target_arg = parts[1].strip().lower()
            if target_arg in ["all", "het", "tatca"]:
                res = self.approve_all_pending_bets()
                self.send_telegram_message(str(chat_id), res.get("message", "Đã xử lý duyệt tất cả!"))
            elif target_arg.isdigit():
                res = self.approve_pending_bet(int(target_arg))
                if res.get("success"):
                    self.send_telegram_message(str(chat_id), f"✅ Đã duyệt thành công tin #{target_arg}!")
                else:
                    self.send_telegram_message(str(chat_id), f"❌ {res.get('error', 'Lỗi không xác định')}")
            else:
                self.send_telegram_message(str(chat_id), "❌ Mã tin không hợp lệ. Vui lòng nhập số (ví dụ: <code>/duyet 1</code>).")
            return

        # B4. Hủy / Từ chối tin cược đang treo: /huy <id>
        if cmd_root.startswith("/huy") or cmd_root in ["/tuchoi", "/reject"]:
            if not user_is_admin:
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            if len(parts) < 2 or not parts[1].strip().isdigit():
                self.send_telegram_message(str(chat_id), "👉 Vui lòng nhập mã tin cần từ chối: <code>/huy 1</code>")
                return
            pid = int(parts[1].strip())
            res = self.reject_pending_bet(pid)
            if res.get("success"):
                self.send_telegram_message(str(chat_id), f"❌ Đã từ chối tin #{pid}!")
            else:
                self.send_telegram_message(str(chat_id), f"❌ {res.get('error', 'Lỗi không xác định')}")
            return

        # B5. Xem danh sách tin cược đang treo: /treo
        if cmd_root in ["/treo", "treo", "/pending", "pending"] or cmd_root.startswith("/treo@"):
            if not user_is_admin:
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            pending_list = [b for b in self.pending_bets if b.get("status") == "pending"]
            if not pending_list:
                self.send_telegram_message(str(chat_id), "🟢 Hiện tại không có tin cược nào đang treo chờ duyệt.")
                return
            lines = [f"⏳ <b>DANH SÁCH TIN ĐANG TREO CHỜ DUYỆT ({len(pending_list)} tin):</b>\n━━━━━━━━━━━━━━━━━━"]
            for b in pending_list:
                lines.append(f"• <b>#{b.get('id')}</b> - {b.get('sender_label')}: <code>{b.get('raw_text')}</code>")
            lines.append("\n👉 Nhắn <code>/duyet &lt;mã&gt;</code> hoặc <code>/duyet all</code> để duyệt.")
            self.send_telegram_message(str(chat_id), "\n".join(lines))
            return

        # B6. Bật / Tắt chế độ tự động của Bot: /bat, /tat
        if cmd_root in ["/bat", "bat"] or cmd_root.startswith("/bat@"):
            if not user_is_admin:
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            self.config["bot_mode"] = "auto"
            self.save_config()
            self.log("Chủ bot đã BẬT Bot (Chế độ tự động)", "SUCCESS")
            self.send_telegram_message(str(chat_id), "🟢 <b>ĐÃ BẬT BOT (TỰ ĐỘNG)</b>\nBot sẽ tự động nhận cược, cân chuyển và Ok lại cho khách!")
            return

        if cmd_root in ["/tat", "tat"] or cmd_root.startswith("/tat@"):
            if not user_is_admin:
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            self.config["bot_mode"] = "manual"
            self.save_config()
            self.log("Chủ bot đã TẮT Bot (Chế độ Treo chờ duyệt)", "WARN")
            self.send_telegram_message(str(chat_id), "🟡 <b>ĐÃ TẮT BOT (CHẾ ĐỘ TREO CHỜ DUYỆT)</b>\nBot vẫn quản lý tin nhắn nhưng không tự ý Ok khách. Mọi tin cược sẽ ở trạng thái Treo chờ bạn duyệt!")
            return

        # C. Đăng xuất (/logout, /dangxuat)
        if cmd_root in ["/logout", "logout", "/dangxuat", "dangxuat"] or cmd_root.startswith("/logout@"):
            cid_str = str(chat_id)
            admins = self.config.get("authenticated_admins", [])
            self.config["authenticated_admins"] = [x for x in admins if str(x) != cid_str]
            self.save_config()
            self.log(f"{sender_label} đã đăng xuất quyền quản trị", "INFO")
            self.send_telegram_message(str(chat_id), "🔒 <b>Đã đăng xuất quyền quản trị.</b>\nĐể truy cập lại các tính năng quản lý, hãy gõ: <code>/mk &lt;mật_khẩu&gt;</code>")
            return

        # D. /start hoặc /id
        if cmd in ["/start", "start", "/id", "id"] or cmd.startswith("/start@") or cmd.startswith("/id@"):
            admin_status = " 👑 <i>(Quản trị viên đã đăng nhập)</i>" if self.is_admin(chat_id) else ""
            reply = (
                f"👋 <b>Xin chào {first_name}!</b>{admin_status}\n\n"
                f"🆔 <b>Chat ID của bạn:</b> <code>{chat_id}</code>\n"
                f"👤 <b>Username:</b> @{username if username else '(Chưa có)'}\n\n"
                f"👉 <i>Sao chép Chat ID <code>{chat_id}</code> này dán vào ô <b>'Người nhận cược thừa'</b> hoặc <b>'Khách được chỉ định'</b> trên Web nhé!</i>\n\n"
            )
            if self.is_admin(chat_id):
                reply += "💡 <i>Gõ <b>/help</b> để xem đầy đủ các lệnh quản trị hệ thống.</i>"
            else:
                reply += "💡 <i>Gửi tin cược (VD: <code>de 88=100</code>, <code>lo 12=10d</code>) để đặt số.\n🔒 Quản trị viên: Gõ <code>/mk &lt;mật_khẩu&gt;</code> để mở khóa quyền quản lý.</i>"
            self.send_telegram_message(str(chat_id), reply)
            self.log(f"Người dùng {sender_label} đã kết nối và nhận Chat ID: {chat_id}", "INFO")

            # Nếu người bấm /start chính là Chủ thầu (target_recipient), kiểm tra xem có tin treo đang chờ không
            target_rec = str(self.config.get("target_recipient", "")).strip().lstrip("@").lower()
            sender_uname = (username or "").strip().lstrip("@").lower()
            if target_rec and (str(chat_id).strip().lower() == target_rec or sender_uname == target_rec):
                pending_list = [b for b in getattr(self, "pending_bets", []) if b.get("status") == "pending"]
                if pending_list:
                    owner_cid = self.get_owner_chat_id()
                    if owner_cid:
                        remind_msg = (
                            f"🟢 <b>CHỦ THẦU ({sender_label}) VỪA BẤM /START MỞ LẠI KẾT NỐI!</b>\n"
                            f"━━━━━━━━━━━━━━━━━━\n"
                            f"Hiện có <b>{len(pending_list)} tin cược treo</b> đang chờ chuyển thầu.\n"
                            f"👉 Bấm nút bên dưới để duyệt và tự động bắn cược thừa sang thầu ngay:"
                        )
                        reply_markup = {
                            "inline_keyboard": [
                                [{"text": "⚡ Duyệt tất cả tin treo ngay", "callback_data": "duyet_all"}]
                            ]
                        }
                        self.send_telegram_message(str(owner_cid), remind_msg, reply_markup=reply_markup, force=True, tag="owner_alert")
                        self.log(f"🔔 Đã gửi tin nhắc duyệt {len(pending_list)} tin treo cho Chủ bot khi Chủ thầu kết nối lại.", "SUCCESS")
            return

        # E. /help hoặc help
        if cmd in ["/help", "help", "/menu", "menu"] or cmd.startswith("/help@"):
            if self.is_admin(chat_id):
                help_text = (
                    "🤖 <b>CÁC LỆNH QUẢN TRỊ HỆ THỐNG (Chủ Bảng):</b>\n"
                    "━━━━━━━━━━━━━━━━━━\n"
                    "📊 <b>/baocao</b>: Xem Báo cáo Thầu / Giữ lại / Chuyển\n"
                    "📋 <b>/bang</b>: Xem tổng cược tích lũy hôm nay\n"
                    "⚙️ <b>/canchuyen [bat|tat]</b>: Bật/Tắt Cân Chuyển hoặc Xem/Sửa mức giữ\n"
                    "🛸 <b>/nguoinhan [id|@user|xoa]</b>: Xem/Đổi/Xóa người nhận cược thừa\n"
                    "👥 <b>/khach [them|xoa|tatca]</b>: Xem/Thêm/Xóa khách gửi cược\n"
                    "📒 <b>/danhba</b>: Xem danh bạ những người đã chat với Bot\n"
                    "🏷️ <b>/gia</b>: Xem & Sửa Bảng Giá Thầu & Chuyển\n"
                    "🚀 <b>/chuyen [bat|tat]</b>: Bật/Tắt hoặc Bắn ngay các cược vượt định mức\n"
                    "⏰ <b>/khoagio</b>: Xem & Sửa Giờ Khóa Nhận Cược Đề/Lô\n"
                    "⏰ <b>/timer &lt;giờ&gt;</b>: Đổi số giờ tự động xóa vết cược\n"
                    "🧹 <b>/clean</b>: Xóa dấu vết tin cược cũ ngay lập tức\n"
                    "🗑️ <b>/reset</b>: Xóa cược bắt đầu ngày mới\n"
                    "🎯 <b>/kqxs</b>: Xem Kết quả Xổ số Miền Bắc hôm nay\n"
                    "🔑 <b>/doimk &lt;mk_mới&gt;</b>: Đổi mật khẩu quản trị\n"
                    "🚪 <b>/logout</b>: Đăng xuất quyền quản trị\n"
                    "🆔 <b>/id</b>: Xem Chat ID của bạn\n"
                    "━━━━━━━━━━━━━━━━━━\n"
                    "<i>Tin nhắn cược của khách (VD: de 88x100, lo 12x20d) bot vẫn tự động nhận & cân bảng.</i>"
                )
            else:
                help_text = (
                    "🤖 <b>HƯỚNG DẪN ĐẶT CƯỢC TỰ ĐỘNG:</b>\n"
                    "━━━━━━━━━━━━━━━━━━\n"
                    "Bạn chỉ cần nhắn tin cược theo cú pháp, hệ thống sẽ tự động nhận & phản hồi biên nhận:\n"
                    "• Đề: <code>de 88=100</code>, <code>de 141 292x25k</code>, <code>dau 5=10</code>\n"
                    "• Lô: <code>lo 65=30d</code>, <code>lo 09 575=10d</code>\n"
                    "• 3 Càng: <code>3c 686 685 586=10k</code>\n"
                    "• Xiên: <code>xien 12.34=50k</code>, <code>xq 12.34.56=20k</code>\n"
                    "• Hủy tin: <code>hủy tin 1</code>, <code>huy tin 2</code> (để hủy tin cược đã đặt)\n"
                    "━━━━━━━━━━━━━━━━━━\n"
                    "🆔 <b>/id</b>: Xem Chat ID của bạn\n"
                    "🎯 <b>/kqxs</b>: Xem Kết quả Xổ số Miền Bắc hôm nay\n"
                    "🔒 <i>Chức năng quản trị bảng cược yêu cầu mật khẩu:</i> <code>/mk &lt;mật_khẩu&gt;</code>"
                )
            self.send_telegram_message(str(chat_id), help_text)
            return

        # F. /kqxs hoặc kết quả (Mở cho tất cả, hỗ trợ xem theo ngày: /kqxs DD/MM/YYYY)
        if cmd_root in ["/kqxs", "kqxs", "kết quả", "ket qua", "kq"] or cmd_root.startswith("/kqxs@"):
            target_date = parts[1].strip() if len(parts) >= 2 else None
            self.log(f"{sender_label} yêu cầu lấy KQXS {target_date or 'hôm nay'}", "INFO")
            kq = fetch_xsmb(target_date)
            if not target_date or target_date == now_vn().strftime("%d/%m/%Y"):
                self.cached_kqxs = kq

            msg = format_xsmb_message(kq)
            img_bytes = render_xsmb_image(kq) if kq.get("success") else b""
            if img_bytes:
                date_slug = str(kq.get("date") or "today").replace("/", "-")
                self.send_telegram_photo(str(chat_id), img_bytes, caption=msg, filename=f"xsmb_{date_slug}.png")
            else:
                self.send_telegram_message(str(chat_id), msg)

            if kq.get("success"):
                # Nếu là Admin, gửi thêm báo cáo tài chính tổng hợp
                if self.is_admin(chat_id):
                    acc = calculate_board_accounting(self.balancer, kq, self.config.get("price_config"))
                    thau_rep = format_accounting_report(acc, "thau")
                    giulai_rep = format_accounting_report(acc, "giulai")
                    chuyen_rep = format_accounting_report(acc, "chuyen")
                    admin_rep = (
                        f"📊 <b>BÁO CÁO TÀI CHÍNH ({kq.get('date')}):</b>\n"
                        f"━━━━━━━━━━━━━━━━━━\n"
                        f"📋 <b>BẢNG THẦU:</b>\n{thau_rep}\n\n"
                        f"🛸 <b>BẢNG CHUYỂN:</b>\n{chuyen_rep}\n\n"
                        f"🛡️ <b>BẢNG GIỮ LẠI (Ăn thua):</b>\n{giulai_rep}\n"
                        f"━━━━━━━━━━━━━━━━━━\n"
                        f"👉 Gõ <code>/chottien {kq.get('date')}</code> để chốt và gửi tin nhắn âm dương tới từng khách & người nhận."
                    )
                    self.send_telegram_message(str(chat_id), admin_rep)
                # Nếu là Khách cược đã có cược trong ngày, gửi bảng chốt riêng của khách
                elif str(chat_id) in self.client_bets:
                    cdata = self.client_bets[str(chat_id)]
                    c_res = calculate_single_client_accounting(cdata, kq, self.config.get("price_config"))
                    if c_res["accounting"]["totalVon"] > 0:
                        self.send_telegram_message(str(chat_id), f"📊 <b>BẢNG CHỐT TIỀN CỦA BẠN:</b>\n{c_res['report_text']}")
            return

        # G. /baocao (Yêu cầu mật khẩu)
        if cmd in ["/baocao", "baocao", "báo cáo", "bao cao", "/bc", "bc"] or cmd.startswith("/baocao@"):
            if not self.is_admin(chat_id):
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            self.log(f"{sender_label} yêu cầu xuất báo cáo", "INFO")
            kq = self.cached_kqxs or fetch_xsmb()
            self.cached_kqxs = kq
            acc = calculate_board_accounting(self.balancer, kq, self.config.get("price_config"))

            thau_rep = format_accounting_report(acc, "thau")
            giulai_rep = format_accounting_report(acc, "giulai")
            chuyen_rep = format_accounting_report(acc, "chuyen")

            reply_msg = (
                f"📊 <b>BÁO CÁO TÀI CHÍNH TỔNG HỢP - {kq.get('date')}</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"📋 <b>BẢNG THẦU:</b>\n{thau_rep}\n\n"
                f"🛸 <b>BẢNG CHUYỂN:</b>\n{chuyen_rep}\n\n"
                f"🛡️ <b>GIỮ LẠI (Ăn thua):</b>\n{giulai_rep}\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"👑 Đề về: <b>{kq.get('special_last2', '--')}</b> | 3C: <b>{kq.get('special_last3', '---')}</b>\n"
                f"👉 Gõ <code>/chottien</code> để tự động gửi tin nhắn âm dương tới khách và người nhận."
            )
            self.send_telegram_message(str(chat_id), reply_msg)
            return

        # G2. /chottien (Chốt tiền tự động bắn tin âm dương cho khách & người nhận - Yêu cầu mật khẩu)
        if cmd_root in ["/chottien", "chottien", "/chot", "chot", "/chotso", "chotso"] or cmd_root.startswith("/chottien@"):
            if not self.is_admin(chat_id):
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return

            target_date = parts[1].strip() if len(parts) >= 2 else now_vn().strftime("%d/%m/%Y")
            self.log(f"{sender_label} kích hoạt lệnh chốt tiền ngày {target_date}", "INFO")
            kq = fetch_xsmb(target_date)

            # KIỂM TRA NGHIÊM NGẶT: Bắt buộc KQXS phải thành công, đủ 27 giải và KHỚP ĐÚNG NGÀY
            is_valid_date = self.normalize_date_format(kq.get("date")) == self.normalize_date_format(target_date)
            if not kq.get("success") or not kq.get("is_complete") or not is_valid_date:
                err_desc = kq.get('error') or f"Chưa có kết quả xổ số chính thức cho ngày {target_date}."
                self.send_telegram_message(
                    str(chat_id),
                    f"⚠️ <b>KHÔNG THỂ CHỐT TIỀN:</b>\n"
                    f"• Lý do: {err_desc}\n"
                    f"⛔ <b>Quy tắc:</b> Bắt buộc phải lấy kết quả đúng ngày khớp với ngày cược. Tuyệt đối không lấy kết quả của ngày hôm trước để tính toán!"
                )
                return

            res = self.settle_all(kq, notify_clients=True, notify_recipient=True, notify_owner=True, requested_by=str(chat_id))
            self._reset_after_settle(kq.get('date', ''), settle_result=res, kqxs=kq)
            self.send_telegram_message(str(chat_id), f"✅ <b>ĐÃ HOÀN TẤT CHỐT TIỀN NGÀY {kq.get('date')}!</b>\n👉 Đã gửi tin nhắn âm/dương tới <b>{res['settled_clients_count']}</b> khách cược và người nhận cược thừa.\n🔄 Bảng cược đã được reset sang ngày mới (Đã lưu lịch sử đối soát).")
            return


        # H. /bang hoặc /canbang (Yêu cầu mật khẩu)
        if cmd in ["/bang", "bảng", "bang", "/canbang", "cân bảng", "can bang"] or cmd.startswith("/bang@"):
            if not self.is_admin(chat_id):
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            b = self.balancer
            de_c = len(b.de_sums)
            de_s = sum(b.de_sums.values())
            lo_c = len(b.lo_sums)
            lo_s = sum(b.lo_sums.values())
            bc_c = len(b.bacang_sums)
            bc_s = sum(b.bacang_sums.values())
            x_c = len(b.xien_bets)
            x_s = sum(x.get("amount", 0) for x in b.xien_bets)

            lines = [
                "📋 <b>BẢNG CƯỢC TÍCH LŨY HÔM NAY:</b>",
                "━━━━━━━━━━━━━━━━━━",
                f"🔴 <b>Đề:</b> {de_c} con (Tổng: {de_s:,.0f}k)",
                f"🔵 <b>Lô:</b> {lo_c} con (Tổng: {lo_s:,.0f}đ)",
                f"🟣 <b>3 Càng:</b> {bc_c} con (Tổng: {bc_s:,.0f}k)",
                f"🟢 <b>Xiên:</b> {x_c} cặp (Tổng: {x_s:,.0f}k)",
                f"🛸 <b>Đã bắn cược:</b> {b.step_count} lần",
                "━━━━━━━━━━━━━━━━━━"
            ]
            if de_c > 0:
                top_de = sorted(b.de_sums.items(), key=lambda x: x[1], reverse=True)[:5]
                top_de_str = ", ".join(f"{k}x{v:,.0f}" for k, v in top_de)
                lines.append(f"• Top Đề: {top_de_str}")
            if lo_c > 0:
                top_lo = sorted(b.lo_sums.items(), key=lambda x: x[1], reverse=True)[:5]
                top_lo_str = ", ".join(f"{k}x{v:,.0f}đ" for k, v in top_lo)
                lines.append(f"• Top Lô: {top_lo_str}")

            self.send_telegram_message(str(chat_id), "\n".join(lines))
            return

        # I. /canchuyen, /thietlap, /giulai (Xem & Sửa thiết lập cân chuyển - Yêu cầu mật khẩu)
        if cmd_root in ["/canchuyen", "canchuyen", "/thietlap", "thietlap", "/giulai", "giulai", "/bancuoc", "bancuoc", "/batcanchuyen", "batcanchuyen", "/tatcanchuyen", "tatcanchuyen"] or cmd_root.startswith("/canchuyen@") or cmd_root.startswith("/giulai@") or cmd_root.startswith("/bancuoc@"):
            if not self.is_admin(chat_id):
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return

            # Xử lý lệnh dạng /batcanchuyen hoặc /tatcanchuyen
            if cmd_root in ["/batcanchuyen", "batcanchuyen"]:
                self.config["auto_forward_excess"] = True
                self.save_config()
                self.log(f"{sender_label} đã BẬT chức năng cân chuyển cược", "INFO")
                mode_txt = "Tức thì (instant)" if self.config.get("mode") == "instant" else "Gom bảng (batch)"
                self.send_telegram_message(str(chat_id), f"🟢 <b>Thành công:</b> Đã <b>BẬT</b> chức năng cân chuyển cược tự động!\n\n💡 <i>Chế độ hiện tại: <b>{mode_txt}</b>. Cược của khách vượt định mức giữ lại sẽ được tự động cân và chuyển sang người nhận.</i>")
                return
            elif cmd_root in ["/tatcanchuyen", "tatcanchuyen"]:
                self.config["auto_forward_excess"] = False
                self.save_config()
                self.log(f"{sender_label} đã TẮT chức năng cân chuyển cược", "INFO")
                self.send_telegram_message(str(chat_id), "🔴 <b>Thành công:</b> Đã <b>TẮT</b> chức năng cân chuyển cược tự động!\n\n💡 <i>Bot vẫn nhận cược và gửi tin xác nhận (Ok...) cho khách bình thường, nhưng TẠM DỪNG tự động cân và bắn cược thừa sang thầu trên.\n👉 Để bật lại: gõ <code>/canchuyen bat</code></i>")
                return

            if len(parts) == 1:
                summary_msg = format_retain_config_summary(self.config)
                self.send_telegram_message(str(chat_id), summary_msg)
                return

            arg1 = parts[1].lower()
            if arg1 in ["tat", "off", "0", "huy", "dong", "disable", "pause", "tamdung", "dung"]:
                self.config["auto_forward_excess"] = False
                self.save_config()
                self.log(f"{sender_label} đã TẮT chức năng cân chuyển cược", "INFO")
                self.send_telegram_message(str(chat_id), "🔴 <b>Thành công:</b> Đã <b>TẮT</b> chức năng cân chuyển cược tự động!\n\n💡 <i>Bot vẫn nhận cược và gửi tin xác nhận (Ok...) cho khách bình thường, nhưng TẠM DỪNG tự động cân và bắn cược thừa sang thầu trên.\n👉 Để bật lại: gõ <code>/canchuyen bat</code></i>")
                return
            elif arg1 in ["bat", "on", "1", "mo", "enable", "chay"]:
                self.config["auto_forward_excess"] = True
                self.save_config()
                self.log(f"{sender_label} đã BẬT chức năng cân chuyển cược", "INFO")
                mode_txt = "Tức thì (instant)" if self.config.get("mode") == "instant" else "Gom bảng (batch)"
                self.send_telegram_message(str(chat_id), f"🟢 <b>Thành công:</b> Đã <b>BẬT</b> chức năng cân chuyển cược tự động!\n\n💡 <i>Chế độ hiện tại: <b>{mode_txt}</b>. Cược của khách vượt định mức giữ lại sẽ được tự động cân và chuyển sang người nhận.\n👉 Để tắt: gõ <code>/canchuyen tat</code></i>")
                return

            sub_type = parts[1].lower().replace("%", "percentage").replace("phantram", "percentage").replace("pt", "percentage")
            if sub_type in ["percentage", "percent", "tien", "money", "k"]:
                r_type = "percentage" if sub_type in ["percentage", "percent"] else "money"
                r = self.config.setdefault("retain_config", {})
                r["retain_type"] = r_type
                nums = []
                for p in parts[2:]:
                    val_str = p.replace(",", ".").replace("%", "").replace("k", "").replace("d", "").replace("đ", "")
                    try:
                        nums.append(float(val_str))
                    except ValueError:
                        pass
                if len(nums) >= 1: r["retain_de"] = nums[0]
                if len(nums) >= 2: r["retain_lo"] = nums[1]
                if len(nums) >= 3: r["retain_3c"] = nums[2]
                if len(nums) >= 4: r["retain_x"] = nums[3]

                self.balancer.config = r
                self.save_config()
                unit = "%" if r_type == "percentage" else "k/đ"
                self.log(f"Đã cập nhật mức giữ lại ({r_type}): Đề={r.get('retain_de')}{unit}, Lô={r.get('retain_lo')}{unit}, 3C={r.get('retain_3c')}{unit}, X={r.get('retain_x')}{unit}", "INFO")
                reply = (
                    f"✅ <b>Thành công:</b> Đã cập nhật mức giữ lại theo <b>{'Phần trăm (%)' if r_type == 'percentage' else 'Tiền (k/đ)'}</b>:\n"
                    f"• Đề: <code>{r.get('retain_de', 0):g}{unit}</code> | Lô: <code>{r.get('retain_lo', 0):g}{unit}</code> | 3C: <code>{r.get('retain_3c', 0):g}{unit}</code> | Xiên: <code>{r.get('retain_x', 0):g}{unit}</code>"
                )
                self.send_telegram_message(str(chat_id), reply)
                return

            target_item = parts[1].lower()
            if target_item in ["de", "đề", "lo", "lô", "3c", "3cang", "3_cang", "xien", "x"]:
                if len(parts) >= 3:
                    val_raw = parts[2].lower()
                    is_pct_explicit = "%" in val_raw
                    val_clean = val_raw.replace(",", ".").replace("%", "").replace("k", "").replace("d", "").replace("đ", "")
                    try:
                        v = float(val_clean)
                        r = self.config.setdefault("retain_config", {})
                        if is_pct_explicit:
                            r["retain_type"] = "percentage"
                        key_map = {"de": "retain_de", "đề": "retain_de", "lo": "retain_lo", "lô": "retain_lo", "3c": "retain_3c", "3cang": "retain_3c", "3_cang": "retain_3c", "xien": "retain_x", "x": "retain_x"}
                        cfg_k = key_map[target_item]
                        r[cfg_k] = v
                        self.balancer.config = r
                        self.save_config()
                        u = "%" if r.get("retain_type") == "percentage" else ("đ" if "lo" in target_item else "k")
                        self.send_telegram_message(str(chat_id), f"✅ <b>Thành công:</b> Đã cập nhật giữ <b>{target_item.upper()}</b> = <code>{v:g}{u}</code>!")
                        return
                    except ValueError:
                        pass

            nums = []
            for p in parts[1:]:
                val_str = p.replace(",", ".").replace("%", "").replace("k", "").replace("d", "").replace("đ", "")
                try:
                    nums.append(float(val_str))
                except ValueError:
                    pass
            if len(nums) >= 2:
                r = self.config.setdefault("retain_config", {})
                if any("%" in p for p in parts[1:]):
                    r["retain_type"] = "percentage"
                if len(nums) >= 1: r["retain_de"] = nums[0]
                if len(nums) >= 2: r["retain_lo"] = nums[1]
                if len(nums) >= 3: r["retain_3c"] = nums[2]
                if len(nums) >= 4: r["retain_x"] = nums[3]
                self.balancer.config = r
                self.save_config()
                unit = "%" if r.get("retain_type") == "percentage" else "k/đ"
                reply = (
                    f"✅ <b>Thành công:</b> Đã cập nhật mức giữ lại:\n"
                    f"• Đề: <code>{r.get('retain_de', 0):g}{unit}</code> | Lô: <code>{r.get('retain_lo', 0):g}{unit}</code> | 3C: <code>{r.get('retain_3c', 0):g}{unit}</code> | Xiên: <code>{r.get('retain_x', 0):g}{unit}</code>"
                )
                self.send_telegram_message(str(chat_id), reply)
                return

            self.send_telegram_message(str(chat_id), "⚠️ Cú pháp: <code>/giulai tien 20 5 0 0</code> hoặc <code>/giulai % 50 50 0 0</code> hoặc <code>/giulai de 30k</code>")
            return

        # J. /toida hoặc /nhanh (Cài đặt mức trần tối đa khi giữ % hoặc mức nhánh khi giữ tiền)
        if cmd_root in ["/toida", "toida", "/nhanh", "nhanh"] or cmd_root.startswith("/toida@") or cmd_root.startswith("/nhanh@"):
            if not self.is_admin(chat_id):
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            r = self.config.setdefault("retain_config", {})
            is_pct = (r.get("retain_type") == "percentage")
            title = "Mức trần Tối đa (k/đ)" if is_pct else "Mức Nhánh"

            if len(parts) >= 2:
                arg1 = parts[1].lower()
                if arg1 in ["tat", "off", "0", "huy", "dong"]:
                    r["retain_use_branch"] = False
                    self.balancer.config = r
                    self.save_config()
                    self.send_telegram_message(str(chat_id), f"✅ Đã <b>TẮT</b> cấu hình {title}.")
                    return
                elif arg1 in ["bat", "on", "1", "mo"]:
                    r["retain_use_branch"] = True
                    self.balancer.config = r
                    self.save_config()
                    self.send_telegram_message(str(chat_id), f"✅ Đã <b>BẬT</b> cấu hình {title}.")
                    return

                # Check if numbers: /toida 20 5 0 0
                nums = []
                for p in parts[1:]:
                    val_str = p.replace(",", ".").replace("%", "").replace("k", "").replace("d", "").replace("đ", "")
                    try:
                        nums.append(float(val_str))
                    except ValueError:
                        pass
                if len(nums) >= 1:
                    r["retain_use_branch"] = True
                    if len(nums) >= 1: r["branch_de"] = nums[0]
                    if len(nums) >= 2: r["branch_lo"] = nums[1]
                    if len(nums) >= 3: r["branch_3c"] = nums[2]
                    if len(nums) >= 4: r["branch_x"] = nums[3]
                    self.balancer.config = r
                    self.save_config()
                    reply = (
                        f"✅ <b>Thành công:</b> Đã BẬT và cập nhật <b>{title}</b>:\n"
                        f"• Đề: <code>{r.get('branch_de', 0):g}k</code> | Lô: <code>{r.get('branch_lo', 0):g}đ</code> | 3C: <code>{r.get('branch_3c', 0):g}k</code> | Xiên: <code>{r.get('branch_x', 0):g}k</code>"
                    )
                    self.send_telegram_message(str(chat_id), reply)
                    return

            cur_st = "BẬT" if r.get("retain_use_branch") else "TẮT"
            self.send_telegram_message(str(chat_id), (
                f"⚙️ <b>{title} hiện tại:</b> <code>{cur_st}</code>\n"
                f"• Đề: <code>{r.get('branch_de', 0):g}k</code> | Lô: <code>{r.get('branch_lo', 0):g}đ</code> | 3C: <code>{r.get('branch_3c', 0):g}k</code> | Xiên: <code>{r.get('branch_x', 0):g}k</code>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"👉 Để sửa: <code>/toida &lt;đề&gt; &lt;lô&gt; &lt;3c&gt; &lt;xiên&gt;</code> (VD: <code>/toida 20 5 0 0</code>)\n"
                f"👉 Hoặc: <code>/toida bat</code> / <code>/toida tat</code>"
            ))
            return

        # J2. /khoagio hoặc /khoa (Cài đặt giờ khóa nhận cược riêng biệt cho Đề và Lô)
        if cmd_root in ["/khoagio", "khoagio", "/khoa", "khoa"] or cmd_root.startswith("/khoagio@") or cmd_root.startswith("/khoa@"):
            if not self.is_admin(chat_id):
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            cc = self.config.setdefault("cutoff_config", {
                "de_enabled": True, "de_hour": 18, "de_minute": 25,
                "lo_enabled": True, "lo_hour": 18, "lo_minute": 10
            })

            if len(parts) >= 2:
                arg1 = parts[1].lower().strip()
                if arg1 in ["de", "đề"]:
                    if len(parts) >= 3:
                        sub = parts[2].lower().strip()
                        if sub in ["tat", "off", "0", "huy", "dong"]:
                            cc["de_enabled"] = False
                            self.save_config()
                            self.send_telegram_message(str(chat_id), "✅ Đã <b>TẮT</b> chặn giờ nhận cược Đề.")
                            return
                        elif sub in ["bat", "on", "1", "mo"]:
                            cc["de_enabled"] = True
                            self.save_config()
                            self.send_telegram_message(str(chat_id), "✅ Đã <b>BẬT</b> chặn giờ nhận cược Đề.")
                            return
                        elif ":" in sub or "h" in sub:
                            time_clean = sub.replace("h", ":")
                            try:
                                h_str, m_str = time_clean.split(":")[:2]
                                cc["de_enabled"] = True
                                cc["de_hour"] = int(h_str)
                                cc["de_minute"] = int(m_str)
                                self.save_config()
                                self.send_telegram_message(str(chat_id), f"✅ Đã đặt giờ khóa nhận <b>ĐỀ</b>: <code>{cc['de_hour']:02d}:{cc['de_minute']:02d}</code> (BẬT)")
                                return
                            except Exception:
                                pass
                elif arg1 in ["lo", "lô"]:
                    if len(parts) >= 3:
                        sub = parts[2].lower().strip()
                        if sub in ["tat", "off", "0", "huy", "dong"]:
                            cc["lo_enabled"] = False
                            self.save_config()
                            self.send_telegram_message(str(chat_id), "✅ Đã <b>TẮT</b> chặn giờ nhận cược Lô.")
                            return
                        elif sub in ["bat", "on", "1", "mo"]:
                            cc["lo_enabled"] = True
                            self.save_config()
                            self.send_telegram_message(str(chat_id), "✅ Đã <b>BẬT</b> chặn giờ nhận cược Lô.")
                            return
                        elif ":" in sub or "h" in sub:
                            time_clean = sub.replace("h", ":")
                            try:
                                h_str, m_str = time_clean.split(":")[:2]
                                cc["lo_enabled"] = True
                                cc["lo_hour"] = int(h_str)
                                cc["lo_minute"] = int(m_str)
                                self.save_config()
                                self.send_telegram_message(str(chat_id), f"✅ Đã đặt giờ khóa nhận <b>LÔ</b>: <code>{cc['lo_hour']:02d}:{cc['lo_minute']:02d}</code> (BẬT)")
                                return
                            except Exception:
                                pass
                elif ":" in arg1 or "h" in arg1:
                    try:
                        h1, m1 = arg1.replace("h", ":").split(":")[:2]
                        cc["de_hour"] = int(h1)
                        cc["de_minute"] = int(m1)
                        cc["de_enabled"] = True
                        if len(parts) >= 3 and (":" in parts[2] or "h" in parts[2]):
                            h2, m2 = parts[2].lower().replace("h", ":").split(":")[:2]
                            cc["lo_hour"] = int(h2)
                            cc["lo_minute"] = int(m2)
                            cc["lo_enabled"] = True
                        self.save_config()
                        self.send_telegram_message(str(chat_id), f"✅ Đã cập nhật giờ khóa:\n• <b>Đề:</b> <code>{cc['de_hour']:02d}:{cc['de_minute']:02d}</code>\n• <b>Lô:</b> <code>{cc['lo_hour']:02d}:{cc['lo_minute']:02d}</code>")
                        return
                    except Exception:
                        pass
                elif arg1 in ["admin", "chubot", "bypass"]:
                    if len(parts) >= 3:
                        sub = parts[2].lower().strip()
                        if sub in ["bat", "on", "1", "mo"]:
                            cc["admin_bypass"] = True
                            self.save_config()
                            self.send_telegram_message(str(chat_id), "✅ Đã <b>BẬT</b> chế độ Chủ Bot & Admin bỏ qua giờ khóa (nhận & hủy tin bất kỳ lúc nào).")
                            return
                        elif sub in ["tat", "off", "0", "huy", "dong"]:
                            cc["admin_bypass"] = False
                            self.save_config()
                            self.send_telegram_message(str(chat_id), "✅ Đã <b>TẮT</b> chế độ Chủ Bot bỏ qua giờ khóa (Chủ Bot cũng bị giới hạn giờ như khách để tiện test).")
                            return
                    else:
                        cur_bp = cc.get("admin_bypass", False)
                        cc["admin_bypass"] = not cur_bp
                        self.save_config()
                        st_txt = "BẬT (Nhận & hủy tự do)" if cc["admin_bypass"] else "TẮT (Áp dụng giới hạn như khách)"
                        self.send_telegram_message(str(chat_id), f"✅ Đã chuyển trạng thái Chủ Bot & Admin bỏ qua giờ khóa sang: <b>{st_txt}</b>")
                        return
                elif arg1 in ["tat", "off", "0"]:
                    cc["de_enabled"] = False
                    cc["lo_enabled"] = False
                    self.save_config()
                    self.send_telegram_message(str(chat_id), "✅ Đã <b>TẮT</b> toàn bộ chặn giờ nhận cược.")
                    return
                elif arg1 in ["bat", "on", "1"]:
                    cc["de_enabled"] = True
                    cc["lo_enabled"] = True
                    self.save_config()
                    self.send_telegram_message(str(chat_id), "✅ Đã <b>BẬT</b> toàn bộ chặn giờ nhận cược.")
                    return

            st_de = "BẬT" if cc.get("de_enabled", True) else "TẮT"
            st_lo = "BẬT" if cc.get("lo_enabled", True) else "TẮT"
            st_bp = "BẬT (Nhận & hủy tự do)" if cc.get("admin_bypass", False) else "TẮT (Áp dụng giới hạn như khách)"
            h_de = cc.get("de_hour", 18)
            m_de = cc.get("de_minute", 25)
            h_lo = cc.get("lo_hour", 18)
            m_lo = cc.get("lo_minute", 10)

            de_dl = (h_de * 60 + m_de) - 1
            lo_dl = (h_lo * 60 + m_lo) - 1
            de_dl_str = f"{(de_dl // 60) % 24:02d}:{de_dl % 60:02d}"
            lo_dl_str = f"{(lo_dl // 60) % 24:02d}:{lo_dl % 60:02d}"

            reply = (
                f"⏰ <b>GIỜ KHÓA NHẬN CƯỢC &amp; HẠN HỦY TIN:</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"• <b>Khóa Đề:</b> <code>{h_de:02d}:{m_de:02d}</code> ({st_de}) — <i>Hạn hủy: trước <code>{de_dl_str}</code></i>\n"
                f"• <b>Khóa Lô:</b> <code>{h_lo:02d}:{m_lo:02d}</code> ({st_lo}) — <i>Hạn hủy: trước <code>{lo_dl_str}</code></i>\n"
                f"• <b>Chủ Bot & Admin:</b> <b>{st_bp}</b>\n"
                f"• <i>(Khách không thể hủy tin có cược loại hình đó từ trước giờ khóa 1 phút)</i>\n"
                f"• <i>(Qua 12h đêm tự động mở nhận cược ngày mới từ Tin #1)</i>\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"👉 <b>Cú pháp điều chỉnh:</b>\n"
                f"• Đặt giờ Đề: <code>/khoagio de 18:25</code>\n"
                f"• Đặt giờ Lô: <code>/khoagio lo 18:10</code>\n"
                f"• Bật/Tắt Đề: <code>/khoagio de bat</code> | <code>/khoagio de tat</code>\n"
                f"• Bật/Tắt Lô: <code>/khoagio lo bat</code> | <code>/khoagio lo tat</code>\n"
                f"• Bật/Tắt Chủ Bot bỏ qua: <code>/khoagio admin bat</code> | <code>/khoagio admin tat</code>\n"
                f"• Đặt cả hai: <code>/khoagio 18:25 18:10</code>"
            )
            self.send_telegram_message(str(chat_id), reply)
            return

        # K1. /nguoinhan hoặc /chuyensang (Xem/Thêm/Sửa/Xóa người nhận cược thừa - Yêu cầu mật khẩu)
        if cmd_root in ["/chuyensang", "chuyensang", "/nguoinhan", "nguoinhan"] or cmd_root.startswith("/chuyensang@") or cmd_root.startswith("/nguoinhan@"):
            if not self.is_admin(chat_id):
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            if len(parts) >= 2:
                sub = parts[1].strip()
                if sub.lower() in ["xoa", "huy", "tat", "delete", "clear", "none", "0"]:
                    self.config["target_recipient"] = ""
                    self.save_config()
                    self.log(f"{sender_label} đã xóa người nhận cược thừa", "INFO")
                    self.send_telegram_message(str(chat_id), "🗑️ <b>Thành công:</b> Đã <b>XÓA</b> người nhận cược thừa!\n<i>(Hệ thống sẽ không bắn cược thừa sang bất kỳ ai cho đến khi bạn cài đặt lại).</i>")
                    return
                else:
                    target = sub
                    # Phân giải thử xem có trong danh bạ không để hiển thị thông tin chi tiết
                    resolved_id, _ = self.resolve_recipient(target)
                    display_target = target
                    if resolved_id and target.startswith("@"):
                        display_target = f"{target} (Chat ID: <code>{resolved_id}</code>)"
                    elif resolved_id:
                        self.known_users = self.load_known_users()
                        user_match = self.known_users.get(str(resolved_id))
                        if user_match and user_match.get("username"):
                            display_target = f"@{user_match['username']} (Chat ID: <code>{resolved_id}</code>)"
                        elif user_match and user_match.get("first_name"):
                            display_target = f"{user_match['first_name']} (Chat ID: <code>{resolved_id}</code>)"
                        else:
                            display_target = f"<code>{target}</code>"

                    self.config["target_recipient"] = target
                    self.save_config()
                    self.log(f"{sender_label} đã đổi người nhận cược thừa sang: {target}", "INFO")
                    self.send_telegram_message(str(chat_id), f"✅ <b>Thành công:</b> Đã cài đặt người nhận cược thừa là:\n👉 <b>{display_target}</b>\n\n💡 <i>Cược vượt định mức sẽ tự động được gửi tới người này.</i>")
                    return
            else:
                cur = self.config.get("target_recipient", "").strip()
                if not cur:
                    cur_display = "<i>(Chưa cài đặt)</i>"
                else:
                    resolved_id, _ = self.resolve_recipient(cur)
                    if resolved_id and cur.startswith("@"):
                        cur_display = f"{cur} (Chat ID: <code>{resolved_id}</code>)"
                    elif resolved_id:
                        self.known_users = self.load_known_users()
                        user_match = self.known_users.get(str(resolved_id))
                        if user_match and user_match.get("username"):
                            cur_display = f"@{user_match['username']} (Chat ID: <code>{resolved_id}</code>)"
                        else:
                            cur_display = f"<code>{cur}</code>"
                    else:
                        cur_display = f"<code>{cur}</code>"

                reply = (
                    f"🛸 <b>NGƯỜI NHẬN CƯỢC THỪA (Thầu trên):</b>\n"
                    f"━━━━━━━━━━━━━━━━━━\n"
                    f"• <b>Hiện tại:</b> {cur_display}\n"
                    f"━━━━━━━━━━━━━━━━━━\n"
                    f"👉 <b>Cài / Sửa người nhận:</b>\n"
                    f"  <code>/nguoinhan &lt;@username hoặc Chat ID&gt;</code>\n"
                    f"  <i>(Ví dụ: <code>/nguoinhan @lalalew</code> hoặc <code>/nguoinhan 7715286942</code>)</i>\n"
                    f"👉 <b>Xóa người nhận:</b> <code>/nguoinhan xoa</code>\n"
                    f"👉 <b>Xem danh bạ đã chat:</b> <code>/danhba</code>"
                )
                self.send_telegram_message(str(chat_id), reply)
                return

        # K2. /khach hoặc /nguoigui (Xem/Thêm/Sửa/Xóa khách được phép cược - Yêu cầu mật khẩu)
        if cmd_root in ["/khach", "khach", "/nguoigui", "nguoigui", "/khachhang", "khachhang"] or cmd_root.startswith("/khach@") or cmd_root.startswith("/nguoigui@"):
            if not self.is_admin(chat_id):
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return

            self.known_users = self.load_known_users()
            allowed = self.config.setdefault("allowed_senders", ["*"])

            if len(parts) >= 2:
                sub_action = parts[1].lower()

                # A. Nhận từ tất cả mọi người
                if sub_action in ["tatca", "all", "*", "tat_ca", "reset", "mohet"]:
                    self.config["allowed_senders"] = ["*"]
                    self.save_config()
                    self.log(f"{sender_label} đã mở nhận cược từ TẤT CẢ mọi người (*)", "INFO")
                    self.send_telegram_message(str(chat_id), "🌐 <b>Thành công:</b> Đã chuyển sang chế độ <b>NHẬN CƯỢC TỪ TẤT CẢ MỌI NGƯỜI (*)</b>.\nBất kỳ ai nhắn tin cược đúng cú pháp bot đều sẽ nhận.")
                    return

                # B. Thêm khách
                if sub_action in ["them", "add", "+", "t"]:
                    if len(parts) < 3:
                        self.send_telegram_message(str(chat_id), "⚠️ Cú pháp: <code>/khach them &lt;@username hoặc Chat ID&gt;</code>\nVí dụ: <code>/khach them @Zeng86</code> hoặc <code>/khach them 1023927138</code>")
                        return
                    new_user = parts[2].strip()
                    allowed_clean = [x for x in allowed if x != "*"]
                    exists = any(x.lower().lstrip("@") == new_user.lower().lstrip("@") for x in allowed_clean)
                    if exists:
                        self.send_telegram_message(str(chat_id), f"⚠️ Khách <b>{new_user}</b> đã có trong danh sách từ trước!")
                        return
                    allowed_clean.append(new_user)
                    self.config["allowed_senders"] = allowed_clean
                    self.save_config()
                    self.log(f"{sender_label} đã thêm khách: {new_user}", "INFO")
                    self.send_telegram_message(str(chat_id), f"✅ <b>Thành công:</b> Đã thêm khách <b>{new_user}</b> vào danh sách cho phép!\n👉 Hiện có: <b>{len(allowed_clean)}</b> khách được chỉ định.")
                    return

                # C. Xóa khách
                if sub_action in ["xoa", "del", "remove", "-", "x"]:
                    if len(parts) < 3:
                        self.send_telegram_message(str(chat_id), "⚠️ Cú pháp: <code>/khach xoa &lt;@username hoặc Chat ID&gt;</code>\nVí dụ: <code>/khach xoa @Zeng86</code>")
                        return
                    target_del = parts[2].strip().lower().lstrip("@")
                    allowed_clean = [x for x in allowed if x.lower().lstrip("@") != target_del]
                    if len(allowed_clean) == len(allowed):
                        self.send_telegram_message(str(chat_id), f"⚠️ Không tìm thấy khách <b>{parts[2]}</b> trong danh sách!")
                        return
                    if len(allowed_clean) == 0:
                        allowed_clean = ["*"]
                        note = "Danh sách trống nên tự động chuyển về nhận từ TẤT CẢ (*)."
                    else:
                        note = f"Hiện còn <b>{len(allowed_clean)}</b> khách được chỉ định."
                    self.config["allowed_senders"] = allowed_clean
                    self.save_config()
                    self.log(f"{sender_label} đã xóa khách: {parts[2]}", "INFO")
                    self.send_telegram_message(str(chat_id), f"🗑️ <b>Thành công:</b> Đã xóa khách <b>{parts[2]}</b> khỏi danh sách!\n{note}")
                    return

            # Hiển thị danh sách khách hiện tại
            is_all = ("*" in allowed or not allowed)
            lines = [
                "👥 <b>DANH SÁCH KHÁCH ĐƯỢC PHÉP ĐẶT CƯỢC:</b>",
                "━━━━━━━━━━━━━━━━━━"
            ]
            if is_all:
                lines.append("🌐 <b>Chế độ:</b> <code>Nhận từ TẤT CẢ mọi người (*)</code>")
                lines.append("<i>Bất kỳ ai nhắn tin cược bot cũng sẽ nhận & phân tích.</i>")
            else:
                lines.append(f"🔒 <b>Chỉ nhận từ {len(allowed)} khách được chỉ định:</b>")
                for idx, u in enumerate(allowed, start=1):
                    u_clean = str(u).lstrip("@").lower()
                    info_extra = ""
                    for uid, k_info in self.known_users.items():
                        if str(uid) == u_clean or (k_info.get("username") or "").lower() == u_clean:
                            fn = k_info.get("first_name", "")
                            un = f"@{k_info.get('username')}" if k_info.get("username") else ""
                            info_extra = f" <i>({fn} {un} - ID: {uid})</i>"
                            break
                    lines.append(f"<b>{idx}.</b> <code>{u}</code>{info_extra}")

            lines.append("━━━━━━━━━━━━━━━━━━")
            lines.append("📝 <b>LỆNH QUẢN LÝ KHÁCH HÀNG:</b>")
            lines.append("• <b>Thêm khách:</b> <code>/khach them &lt;@username hoặc ID&gt;</code>")
            lines.append("  <i>(Ví dụ: <code>/khach them @Zeng86</code> hoặc <code>/khach them 1023927138</code>)</i>")
            lines.append("• <b>Xóa khách:</b> <code>/khach xoa &lt;@username hoặc ID&gt;</code>")
            lines.append("• <b>Nhận từ tất cả:</b> <code>/khach tatca</code>")
            lines.append("• <b>Xem danh bạ đã chat:</b> <code>/danhba</code>")

            self.send_telegram_message(str(chat_id), "\n".join(lines))
            return

        # K3. /danhba (Xem danh sách những người đã từng mở chat hoặc bấm /start với Bot - Yêu cầu mật khẩu)
        if cmd_root in ["/danhba", "danhba", "/users", "users"] or cmd_root.startswith("/danhba@"):
            if not self.is_admin(chat_id):
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return

            self.known_users = self.load_known_users()
            if not self.known_users:
                self.send_telegram_message(str(chat_id), "📒 <b>Danh bạ Bot:</b> Chưa có người dùng nào bấm /start với Bot.\n👉 Hãy bảo khách hoặc người nhận mở Bot bấm <b>/start</b> trước.")
                return

            lines = [
                f"📒 <b>DANH BẠ NGƯỜI DÙNG ĐÃ CHAT VỚI BOT ({len(self.known_users)} người):</b>",
                "━━━━━━━━━━━━━━━━━━"
            ]
            for idx, (uid, info) in enumerate(self.known_users.items(), start=1):
                name = info.get("first_name") or "Khách"
                uname = f"@{info.get('username')}" if info.get("username") else "(Không có username)"
                cid = info.get("chat_id", uid)
                t = info.get("updated_at", "")
                t_str = f" <i>({t})</i>" if t else ""
                lines.append(
                    f"<b>{idx}. {name}</b> - {uname}\n"
                    f"   🆔 Chat ID: <code>{cid}</code>{t_str}"
                )

            lines.append("━━━━━━━━━━━━━━━━━━")
            lines.append("💡 <i>Sao chép Chat ID hoặc @username để:</i>\n"
                         "• Đặt người nhận cược: <code>/nguoinhan &lt;ID hoặc @user&gt;</code>\n"
                         "• Thêm khách cho phép: <code>/khach them &lt;ID hoặc @user&gt;</code>")

            self.send_telegram_message(str(chat_id), "\n".join(lines))
            return

        # K. /chedo (Đổi chế độ chuyển tức thì / gom bảng - Yêu cầu mật khẩu)
        if cmd_root in ["/chedo", "chedo", "/mode", "mode"] or cmd_root.startswith("/chedo@"):
            if not self.is_admin(chat_id):
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            if len(parts) >= 2:
                m_str = parts[1].lower()
                if m_str in ["tucthi", "tuc_thi", "instant", "nhanh", "1"]:
                    self.config["mode"] = "instant"
                    self.save_config()
                    self.send_telegram_message(str(chat_id), "✅ Đã chuyển sang chế độ <b>Chuyển tức thì (instant)</b>: Cược vượt định mức sẽ được bắn ngay lập tức.")
                    return
                elif m_str in ["gomban", "gom_ban", "batch", "gom", "2"]:
                    self.config["mode"] = "batch"
                    self.save_config()
                    self.send_telegram_message(str(chat_id), "✅ Đã chuyển sang chế độ <b>Gom bảng (batch)</b>: Chỉ bắn cược khi bạn gõ lệnh /chuyen hoặc bấm nút trên Web.")
                    return
            cur_m = "Tức thì (instant)" if self.config.get("mode") == "instant" else "Gom bảng (batch)"
            self.send_telegram_message(str(chat_id), f"⚙️ Chế độ chuyển cược hiện tại: <b>{cur_m}</b>\n👉 Để đổi, gõ: <code>/chedo tucthi</code> hoặc <code>/chedo gomban</code>")
            return

        # L. /gia, /banggia (Xem bảng giá - Yêu cầu mật khẩu)
        if cmd in ["/gia", "gia", "/banggia", "bang gia", "/rates"] or cmd.startswith("/gia@"):
            if not self.is_admin(chat_id):
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            summary_msg = format_price_config_summary(self.config.get("price_config"))
            self.send_telegram_message(str(chat_id), summary_msg)
            return

        # M. /giathau hoặc /giachuyen (Sửa bảng giá - Yêu cầu mật khẩu)
        if cmd_root in ["/giathau", "giathau", "/giachuyen", "giachuyen"] or cmd_root.startswith("/giathau@") or cmd_root.startswith("/giachuyen@"):
            if not self.is_admin(chat_id):
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            is_chuyen = "chuyen" in cmd_root
            target_table = "chuyen" if is_chuyen else "thau"
            table_name = "Bảng Chuyển" if is_chuyen else "Bảng Thầu"

            if len(parts) >= 3:
                bet_k = parts[1].lower()
                p_cfg = self.config.setdefault("price_config", {})
                tbl_cfg = p_cfg.setdefault(target_table, {})

                try:
                    val1 = float(parts[2].replace(",", "."))
                    val2 = float(parts[3].replace(",", ".")) if len(parts) >= 4 else None

                    if bet_k in ["de", "đề", "d"]:
                        tbl_cfg["rateDeComm"] = val1
                        if val2 is not None: tbl_cfg["rateDePayout"] = val2
                        self.save_config()
                        self.send_telegram_message(str(chat_id), f"✅ Đã cập nhật <b>Đề ({table_name})</b>: Hoa hồng = <code>{tbl_cfg['rateDeComm']:g}%</code>, Trúng = <code>1 ăn {tbl_cfg.get('rateDePayout', 80):g}</code>")
                        return
                    elif bet_k in ["lo", "lô", "l"]:
                        cost_val = int(val1 * 100) if (0 < val1 < 100) else val1
                        tbl_cfg["rateLoCost"] = cost_val
                        if val2 is not None: tbl_cfg["rateLoPayout"] = val2
                        self.save_config()
                        self.send_telegram_message(str(chat_id), f"✅ Đã cập nhật <b>Lô ({table_name})</b>: Giá vốn = <code>{val1:g}k ({tbl_cfg['rateLoCost']}đ)</code>, Thưởng = <code>1 ăn {tbl_cfg.get('rateLoPayout', 80):g}k</code>")
                        return
                    elif bet_k in ["3c", "3cang", "3_cang", "cang", "bc"]:
                        tbl_cfg["rate3CComm"] = val1
                        if val2 is not None: tbl_cfg["rate3CPayout"] = val2
                        self.save_config()
                        self.send_telegram_message(str(chat_id), f"✅ Đã cập nhật <b>3 Càng ({table_name})</b>: Hoa hồng = <code>{tbl_cfg['rate3CComm']:g}%</code>, Trúng = <code>1 ăn {tbl_cfg.get('rate3CPayout', 400):g}</code>")
                        return
                    elif bet_k in ["xien", "xiên", "x"]:
                        tbl_cfg["rateXienComm"] = val1
                        self.save_config()
                        self.send_telegram_message(str(chat_id), f"✅ Đã cập nhật <b>Xiên ({table_name})</b>: Hoa hồng = <code>{tbl_cfg['rateXienComm']:g}%</code>")
                        return
                except ValueError:
                    pass

            prefix = "/giachuyen" if is_chuyen else "/giathau"
            self.send_telegram_message(str(chat_id), (
                f"⚠️ <b>Cú pháp chỉnh sửa {table_name}:</b>\n"
                f"• Đề: <code>{prefix} de &lt;hoa_hồng&gt; &lt;trúng&gt;</code> (VD: <code>{prefix} de 82 80</code>)\n"
                f"• Lô: <code>{prefix} lo &lt;vốn&gt; &lt;trúng&gt;</code> (VD: <code>{prefix} lo 21.65 80</code>)\n"
                f"• 3 Càng: <code>{prefix} 3c &lt;hoa_hồng&gt; &lt;trúng&gt;</code> (VD: <code>{prefix} 3c 75 400</code>)\n"
                f"• Xiên: <code>{prefix} xien &lt;hoa_hồng&gt;</code> (VD: <code>{prefix} xien 65</code>)"
            ))
            return

        # N. /chuyen (Yêu cầu mật khẩu)
        if cmd_root in ["/chuyen", "chuyen", "bắn cược", "ban cuoc"] or cmd_root.startswith("/chuyen@"):
            if not self.is_admin(chat_id):
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            if len(parts) >= 2:
                arg1 = parts[1].lower()
                if arg1 in ["tat", "off", "0", "huy", "dong", "disable", "pause", "tamdung"]:
                    self.config["auto_forward_excess"] = False
                    self.save_config()
                    self.log(f"{sender_label} đã TẮT chức năng cân chuyển cược", "INFO")
                    self.send_telegram_message(str(chat_id), "🔴 <b>Thành công:</b> Đã <b>TẮT</b> chức năng cân chuyển cược tự động!\n\n💡 <i>Bot vẫn nhận tin của khách nhưng TẠM DỪNG bắn cược thừa sang thầu trên.\n👉 Gõ <code>/chuyen bat</code> để bật lại.</i>")
                    return
                elif arg1 in ["bat", "on", "1", "mo", "enable"]:
                    self.config["auto_forward_excess"] = True
                    self.save_config()
                    self.log(f"{sender_label} đã BẬT chức năng cân chuyển cược", "INFO")
                    mode_txt = "Tức thì (instant)" if self.config.get("mode") == "instant" else "Gom bảng (batch)"
                    self.send_telegram_message(str(chat_id), f"🟢 <b>Thành công:</b> Đã <b>BẬT</b> chức năng cân chuyển cược tự động!\n\n💡 <i>Chế độ hiện tại: <b>{mode_txt}</b>. Cược vượt mức giữ lại sẽ được tự động cân và chuyển sang người nhận.</i>")
                    return

            excess = self.balancer.calculate_excess()
            excess_count = sum(len(v) for v in excess.values())
            if excess_count == 0:
                self.send_telegram_message(str(chat_id), "🛡️ Hiện tại bảng cược không có số nào vượt định mức giữ lại.")
                return
            target_recipient = self.config.get("target_recipient", "").strip()
            if not target_recipient:
                self.send_telegram_message(str(chat_id), "⚠️ Chưa cài đặt người nhận cược thừa (target_recipient) trên Web hoặc bằng /chuyensang!")
                return
            transfer_msg = self.balancer.format_transfer_message(excess, header_prefix="Thầu Chuyển")
            ok, err = self.send_telegram_message(target_recipient, transfer_msg, track_for_cleanup=True, tag="transfer")
            if ok:
                self.balancer.commit_transfers(excess)
                self.stats["transfers_sent"] += 1
                self.pending_recipient_acks = {
                    "timestamp": time.time(),
                    "recipient": target_recipient,
                    "alerted": False
                }
                summary_txt = " ; ".join(transfer_msg.strip().splitlines())
                self.log(f"Gửi chủ thầu {target_recipient}: {summary_txt}", "INFO")
                note = "" if self.config.get("auto_forward_excess", True) else "\n<i>(Lưu ý: Tự động cân chuyển đang TẮT. Gõ <code>/chuyen bat</code> để bật tự động).</i>"
                self.send_telegram_message(str(chat_id), f"🚀 Đã bắn {excess_count} con cược thừa sang {target_recipient} thành công!{note}")
            else:
                self.send_telegram_message(str(chat_id), f"❌ Bắn cược thừa thất bại: {err}")
            return

        # O. /reset (Yêu cầu mật khẩu)
        if cmd in ["/reset", "reset", "xóa cược", "xoa cuoc"] or cmd.startswith("/reset@"):
            if not self.is_admin(chat_id):
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            self.balancer.reset_board()
            self.client_msg_counters = {}
            self.client_bets = {}
            self.save_client_bets()
            self.pending_recipient_acks = None
            self.pending_client_receipts = []
            self.pending_bets = []
            self.save_pending_bets()
            self.is_settled_today = False
            self.log("Đã reset bảng cược, số thứ tự tin và danh sách cược của khách về 0", "INFO")
            self.send_telegram_message(str(chat_id), "🗑️ Đã làm mới (reset) toàn bộ bảng cược, số thứ tự tin và danh sách cược của khách về 0 để bắt đầu ngày mới!")
            return

        # P. /clean (Yêu cầu mật khẩu)
        if cmd in ["/clean", "clean", "/xoadauvet", "xoa dau vet"] or cmd.startswith("/clean@"):
            if not self.is_admin(chat_id):
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            del_c, rem_c = self.check_and_cleanup_traces()
            cur_h = round(self.config.get("cleanup_after_seconds", 86400) / 3600, 1)
            self.send_telegram_message(str(chat_id), f"🧹 Đã rà soát dấu vết: Xóa {del_c} tin nhắn cược cũ, hiện còn {rem_c} tin đang hẹn giờ tự động xóa (chu kỳ {cur_h:g} giờ).")
            return

        # Q. /timer (Yêu cầu mật khẩu)
        if cmd.startswith("/timer") or cmd.startswith("/thoigianxoa") or cmd.startswith("/gio "):
            if not self.is_admin(chat_id):
                self.send_telegram_message(str(chat_id), self.msg_need_auth())
                return
            if len(parts) >= 2:
                try:
                    hours = float(parts[1].replace(",", "."))
                    if hours <= 0:
                        self.send_telegram_message(str(chat_id), "⚠️ Số giờ phải lớn hơn 0.")
                        return
                    secs = int(hours * 3600)
                    self.config["cleanup_after_seconds"] = secs
                    self.config["cleanup_after_hours"] = hours
                    self.save_config()
                    self.log(f"Đã cập nhật thời gian tự động xóa dấu vết sang {hours:g} giờ", "INFO")
                    self.send_telegram_message(str(chat_id), f"⏰ <b>Thành công:</b> Đã cài đặt thời gian tự động xóa vết cược là <b>{hours:g} giờ</b>!")
                    return
                except ValueError:
                    self.send_telegram_message(str(chat_id), "⚠️ Cú pháp không hợp lệ. Ví dụ: <code>/timer 12</code> hoặc <code>/timer 6</code>")
                    return
            else:
                cur_h = round(self.config.get("cleanup_after_seconds", 86400) / 3600, 1)
                self.send_telegram_message(str(chat_id), f"⏰ Thời gian tự động xóa dấu vết hiện tại là: <b>{cur_h:g} giờ</b>.\nĐể đổi, hãy gõ ví dụ: <code>/timer 12</code> hoặc <code>/timer 6</code>")
                return

        # 1. Kiểm tra quyền của khách
        if not self.is_sender_allowed(user_id, username):
            self.log(f"⚠️ Từ chối tin từ '{sender_label}' (ID: {user_id}){group_title}: Người gửi KHÔNG có trong danh sách Khách chỉ định! (Để nhận từ tất cả, hãy điền dấu * vào ô Khách chỉ định)", "WARN")
            return

        # 1b. Kiểm tra nếu khách nhắn yêu cầu HỦY TIN:
        # Cách 1: Gõ lệnh có số tin (VD: "hủy tin 1", "huy tin 1", "hủy t1", "hủy 1", "xóa tin 1"...)
        # Cách 2: Reply lại tin nhắn cần hủy (tin gốc của khách hoặc tin 'Ok tin X' của bot) rồi nhắn "hủy", "huy", "bỏ", "xóa"...
        clean_no_accents = strip_accents(text).lower().strip()
        cancel_kw_match = re.search(
            r"^(?:huy|xoa|bo|cancel)\s*(?:tin\s*(?:cuoc\s*)?(?:so\s*)?|cuoc\s*|so\s*|don\s*|t\s*|\#\s*)?(\d*)(?:\s*(?:nay|di|nhe|nha|gium|giup|ho|oi|e|em|a|anh|c|chi|duoc\s*khong|duoc\s*ko|\.|\!))*$",
            clean_no_accents
        )

        reply_to = message.get("reply_to_message")

        if cancel_kw_match:
            num_str = cancel_kw_match.group(1).strip()
            target_idx = int(num_str) if num_str.isdigit() else None
            reply_mid = reply_to.get("message_id") if reply_to else None
            reply_text = (reply_to.get("text") or reply_to.get("caption") or "").strip() if reply_to else ""

            # Nếu reply tin nhắn "Ok tin 1..." của Bot:
            if target_idx is None and reply_text:
                ok_m = re.search(r"ok\s+tin\s+(\d+)", strip_accents(reply_text).lower())
                if ok_m:
                    target_idx = int(ok_m.group(1))

            self.log(f"Khách {sender_label}: {text} (Yêu cầu hủy tin - target_idx={target_idx}, reply_mid={reply_mid})", "INFO")
            res_cancel = self.cancel_client_bet_by_index(
                chat_id_str=str(chat_id),
                sender_label=sender_label,
                target_msg_idx=target_idx,
                target_msg_id=reply_mid,
                target_raw_text=reply_text,
                is_admin=user_is_admin
            )

            if res_cancel.get("success"):
                reply_out = res_cancel.get("client_reply", f"Đã hủy tin")
                self.send_telegram_message(str(chat_id), reply_out, track_for_cleanup=True, tag="cancel_receipt")
                return
            elif target_idx is not None or reply_to:
                reply_err = res_cancel.get("client_reply", "⚠️ Không tìm thấy tin cược cần hủy.")
                self.send_telegram_message(str(chat_id), reply_err, track_for_cleanup=True, tag="cancel_receipt")
                return
            else:
                self.send_telegram_message(
                    str(chat_id),
                    "⚠️ Vui lòng gõ số tin cần hủy (VD: <code>hủy tin 1</code>) hoặc <b>reply (trả lời)</b> lại tin cược rồi nhắn <code>hủy</code>."
                )
                return

        self.stats["messages_received"] += 1
        self.stats["last_active"] = datetime.now().strftime("%H:%M:%S")

        # 2. Phân tích cược
        user_msg_id = message.get("message_id")
        parsed = parse_bet_message(text)
        summary = parsed.get("summary", {})
        total_bets_count = summary.get("de_count", 0) + summary.get("lo_count", 0) + summary.get("bacang_count", 0) + summary.get("xien_count", 0)

        if total_bets_count == 0:
            if parsed.get('invalid_items') and self.config.get("auto_reply_client", True):
                unique_inv = list(dict.fromkeys(parsed['invalid_items']))
                joined_inv = " ".join(unique_inv) if all(x.isdigit() for x in unique_inv) else ", ".join(unique_inv)
                self.send_telegram_message(str(chat_id), f"Trả lại {joined_inv}", track_for_cleanup=True, tag="invalid_receipt")
                self.log(f"Khách {sender_label}: {text} (trả lại {joined_inv})", "WARN")
            else:
                self.log(f"Khách {sender_label}: {text}", "INFO")

            # Forward tin nhắn không phải cược sang cho Chủ Bot (nếu bật tùy chọn)
            if self.config.get("forward_client_to_owner", False):
                owner_cid = self.get_owner_chat_id()
                if owner_cid:
                    self.send_telegram_message(str(owner_cid), f"📩 Khách {sender_label}: {text}", force=True, tag="owner_alert")
            return

        # 2a. KIỂM TRA GIỜ KHÓA NHẬN CƯỢC (Đề và Lô riêng biệt)
        cutoff_cfg = self.config.get("cutoff_config", {})
        admin_bypass = bool(cutoff_cfg.get("admin_bypass", False))
        should_check_cutoff = not (user_is_admin and admin_bypass)

        if should_check_cutoff:
            de_enabled = cutoff_cfg.get("de_enabled", True)
            try:
                de_hour = int(cutoff_cfg.get("de_hour", 18))
                de_minute = int(cutoff_cfg.get("de_minute", 25))
            except Exception:
                de_hour, de_minute = 18, 25

            lo_enabled = cutoff_cfg.get("lo_enabled", True)
            try:
                lo_hour = int(cutoff_cfg.get("lo_hour", 18))
                lo_minute = int(cutoff_cfg.get("lo_minute", 10))
            except Exception:
                lo_hour, lo_minute = 18, 10

            now_v = now_vn()
            cur_min = now_v.hour * 60 + now_v.minute
            de_cutoff_min = de_hour * 60 + de_minute
            lo_cutoff_min = lo_hour * 60 + lo_minute

            is_de_expired = de_enabled and (cur_min >= de_cutoff_min)
            is_lo_expired = lo_enabled and (cur_min >= lo_cutoff_min)

            has_de = bool(summary.get("de_count", 0) > 0 or summary.get("bacang_count", 0) > 0)
            has_lo = bool(summary.get("lo_count", 0) > 0 or summary.get("xien_count", 0) > 0)

            cutoff_rejected = False
            reject_msg = "Hết giờ"

            all_expired = False
            if de_enabled and lo_enabled:
                all_expired = is_de_expired and is_lo_expired
            elif de_enabled:
                all_expired = is_de_expired
            elif lo_enabled:
                all_expired = is_lo_expired

            if all_expired and (is_de_expired or is_lo_expired):
                cutoff_rejected = True
                reject_msg = "Hết giờ"
            elif has_lo and is_lo_expired:
                cutoff_rejected = True
                reject_msg = "Hết giờ lô"
            elif has_de and is_de_expired:
                cutoff_rejected = True
                reject_msg = "Hết giờ đề"

            if cutoff_rejected:
                if user_msg_id and chat_id:
                    self.track_message(chat_id, user_msg_id, tag="incoming_bet")
                self.send_telegram_message(str(chat_id), reject_msg, track_for_cleanup=True, tag="cutoff_reject")
                self.log(f"Khách {sender_label}: {text} (⛔ {reject_msg})", "WARN")
                if self.config.get("forward_client_to_owner", False):
                    owner_cid = self.get_owner_chat_id()
                    if owner_cid:
                        self.send_telegram_message(str(owner_cid), f"⛔ [HẾT GIỜ] Khách {sender_label}: {text} -> Bot báo: {reject_msg}", force=True, tag="owner_alert")
                return

        filter_return_msg = ""
        # 2b. Kiểm tra Bộ Lọc cược cấm nhận / trả lại khách
        if self.config.get("bet_filter_enabled", False) and self.config.get("bet_filter_keywords", "").strip():
            b2d, b3d = expand_filter_numbers(self.config.get("bet_filter_keywords", ""))
            if b2d or b3d:
                accepted, rejected = filter_parsed_bets(parsed, b2d, b3d)
                rej_summary = rejected.get("summary", {})
                rej_count = rej_summary.get("de_count", 0) + rej_summary.get("lo_count", 0) + rej_summary.get("bacang_count", 0) + rej_summary.get("xien_count", 0)

                if rej_count > 0:
                    filter_return_msg = format_rejected_receipt(rejected)
                    owner_cid = self.get_owner_chat_id()

                    acc_summary = accepted.get("summary", {})
                    acc_count = acc_summary.get("de_count", 0) + acc_summary.get("lo_count", 0) + acc_summary.get("bacang_count", 0) + acc_summary.get("xien_count", 0)

                    # Trường hợp 1: Tất cả các con cược đều bị lọc cấm nhận -> Trả lại toàn bộ ngay lập tức
                    if acc_count == 0:
                        self.send_telegram_message(str(chat_id), filter_return_msg, track_for_cleanup=True, tag="rejected_receipt")
                        self.log(f"Khách {sender_label}: {text} (Bộ lọc: Đã trả lại {filter_return_msg})", "WARN")
                        # Luôn forward thông báo trả lại về cho Chủ Bot
                        if owner_cid and str(chat_id) != str(owner_cid):
                            self.send_telegram_message(str(owner_cid), f"⚠️ [BỘ LỌC CƯỢC] Đã trả lại Khách {sender_label}:\n{filter_return_msg}\n(Tin gốc: {text})")
                        return

                    # Trường hợp 2: Có 1 phần bị lọc, các số còn lại hợp lệ
                    # Forward ngay cảnh báo các số bị lọc cho Chủ bot biết
                    if owner_cid and str(chat_id) != str(owner_cid):
                        self.send_telegram_message(str(owner_cid), f"⚠️ [BỘ LỌC CƯỢC] Khách {sender_label} có số bị lọc trả lại:\n{filter_return_msg}\n(Tin gốc: {text})")
                    self.log(f"Khách {sender_label}: {text} (Bộ lọc: Lọc ra {filter_return_msg})", "INFO")
                    parsed = accepted
                    summary = acc_summary
                    total_bets_count = acc_count

        # 2c. Giới hạn tiền đánh theo con số: phần vượt hạn mức trả lại khách
        limit_text = ""
        if self.config.get("number_limit_enabled", False):
            try:
                limited, limit_text = self.apply_number_limits(parsed, str(chat_id))
            except Exception as e:
                limited, limit_text = parsed, ""
                self.log(f"Lỗi kiểm tra hạn mức số: {e}", "ERROR")
            if limit_text:
                owner_cid = self.get_owner_chat_id()
                parsed = limited
                summary = parsed.get("summary", {})
                total_bets_count = count_bets(parsed)
                if total_bets_count == 0:
                    # Toàn bộ vượt hạn mức -> trả lại hết, không tính tiền
                    if user_msg_id and chat_id:
                        self.track_message(chat_id, user_msg_id, tag="incoming_bet")
                    self.send_telegram_message(str(chat_id), limit_text, track_for_cleanup=True, tag="rejected_receipt")
                    self.log(f"Khách {sender_label}: {text} (Hạn mức số: {limit_text})", "WARN")
                    if owner_cid and str(chat_id) != str(owner_cid):
                        self.send_telegram_message(str(owner_cid), f"⚠️ [HẠN MỨC SỐ] Đã trả lại Khách {sender_label}:\n{limit_text}\n(Tin gốc: {text})", force=True, tag="owner_alert")
                    return
                self.log(f"Khách {sender_label}: {text} (Hạn mức số: {limit_text})", "INFO")
                if owner_cid and str(chat_id) != str(owner_cid):
                    self.send_telegram_message(str(owner_cid), f"⚠️ [HẠN MỨC SỐ] Khách {sender_label} bị trả lại một phần:\n{limit_text}\n(Tin gốc: {text})", force=True, tag="owner_alert")
                filter_return_msg = f"{filter_return_msg}\n{limit_text}".strip() if filter_return_msg else limit_text

        # Lưu vết tin nhắn cược của khách để tự động xóa sau 24h
        if user_msg_id and chat_id:
            self.track_message(chat_id, user_msg_id, tag="incoming_bet")
            self.last_bet_timestamp = time.time()

        # KIỂM TRA TRẠNG THÁI BẬT/TẮT BOT:
        # Nếu bot đang TẮT (bot_mode == "manual"):
        # - Vẫn quản lý tin nhắn và lưu vào danh sách chờ duyệt để Chủ bot xem
        # - KHÔNG gửi Ok cho khách
        # - KHÔNG tự ý tính cược hay cân chuyển ngay
        # - Báo tin đến Chủ bot để xem và duyệt tin
        chat_id_str = str(chat_id)
        is_bot_auto = (self.config.get("bot_mode", "auto") == "auto")
        if not is_bot_auto:
            pending_item = self.add_pending_bet(
                chat_id_str=chat_id_str,
                sender_label=sender_label,
                username=username,
                parsed=parsed,
                raw_text=text,
                user_msg_id=user_msg_id,
                filter_return_msg=filter_return_msg
            )
            self.log(f"Khách {sender_label}: {text} (⚠️ Bot đang TẮT -> Tin #{pending_item['id']} ở trạng thái TREO chờ duyệt)", "WARN")
            self.notify_owner_new_pending_bet(pending_item)
            return

        # Nếu hôm nay đã chốt tiền xong mà có cược mới đến: tự động làm sạch bảng và bắt đầu ca mới từ Tin #1!
        if getattr(self, "is_settled_today", False):
            self.log("🌅 Có tin cược mới sau khi đã chốt tiền -> Bắt đầu bảng mới cho ngày tiếp theo (tính từ Tin #1)...", "INFO")
            self.balancer.reset_board()
            self.client_bets = {}
            self.save_client_bets()
            self.client_msg_counters = {}
            self.shareholder_msg_counter = 0
            self.pending_bets = []
            self.save_pending_bets()
            self.pending_client_receipts = []
            self.last_web_bet_hash = None
            self.last_web_bet_text = ""
            self.last_bet_timestamp = None
            self.cached_kqxs = None
            self.is_settled_today = False

        # Tăng số thứ tự tin của khách (Ok tin 1, Ok tin 2...)
        msg_idx = self.client_msg_counters.get(chat_id_str, 0) + 1
        self.client_msg_counters[chat_id_str] = msg_idx

        # Ghi nhận cược theo từng khách để chốt tiền âm/dương khi có KQXS
        self.record_client_bet(chat_id_str, sender_label, username, parsed, raw_text=text, msg_index=msg_idx, user_msg_id=user_msg_id)
        hist_idx = len(self.client_bets[chat_id_str].get("history", [])) - 1

        # Forward tin nhắn cược của khách sang cho Chủ Bot (nếu bật tùy chọn)
        if self.config.get("forward_client_to_owner", False):
            owner_cid = self.get_owner_chat_id()
            if owner_cid:
                self.send_telegram_message(str(owner_cid), f"📩 Khách {sender_label} (tin #{msg_idx}): {text}", force=True, tag="owner_alert")

        # 3. Cân bảng và tính phần cược thừa
        excess = self.balancer.add_bets(parsed)
        excess_count = sum(len(v) for v in excess.values())
        has_forwarded_excess = False
        transfer_failed = False
        transfer_error_reason = ""

        # 4. Nếu có cược thừa và bật chế độ tự động bắn (instant)
        if self.config.get("auto_forward_excess", True) and self.config.get("mode", "instant") == "instant":
            if excess_count > 0:
                target_recipient = self.config.get("target_recipient", "").strip()
                if target_recipient:
                    transfer_msg = self.balancer.format_transfer_message(excess, header_prefix="Thầu")
                    success, err = self.send_telegram_message(target_recipient, transfer_msg, track_for_cleanup=True, tag="transfer")
                    if success:
                        self.balancer.commit_transfers(
                            excess,
                            client_chat_id=chat_id_str,
                            client_msg_idx=msg_idx,
                            client_history_idx=hist_idx
                        )
                        self.stats["transfers_sent"] += 1
                        self.pending_recipient_acks = {
                            "timestamp": time.time(),
                            "recipient": target_recipient,
                            "alerted": False
                        }
                        has_forwarded_excess = True
                        transfer_summary = " ; ".join(transfer_msg.strip().splitlines())
                        self.log(f"Gửi chủ thầu {target_recipient}: {transfer_summary}", "INFO")
                    else:
                        transfer_failed = True
                        transfer_error_reason = err or "Lỗi gửi Telegram"
                        self.log(f"❌ Thất bại khi gửi cược thừa tới {target_recipient}: {err}", "ERROR")
                else:
                    transfer_failed = True
                    transfer_error_reason = "Chưa thiết lập người nhận cược thừa (target_recipient)"
                    self.log("⚠️ Có cược thừa nhưng chưa thiết lập người nhận (target_recipient)!", "WARN")
            else:
                self.log(f"🛡️ Toàn bộ cược nằm trong định mức giữ lại, không có cược thừa cần chuyển.", "INFO")

        # KIỂM TRA BẢO VỆ CHẶT CHẼ:
        # Nếu CÓ cược thừa (excess_count > 0) mà việc gửi thầu bị THẤT BẠI:
        # TUYỆT ĐỐI KHÔNG tự động nhắn Ok cho khách và KHÔNG tự động ôm giữ lại 100%!
        if excess_count > 0 and not has_forwarded_excess:
            err_desc = transfer_error_reason or "Chủ thầu chặn bot hoặc lỗi kết nối"
            # 1. Rollback khỏi balancer ngay để không bị ôm cược vào bảng giữ lại của chủ bảng
            self.balancer.rollback_bets(parsed)

            # 2. Xóa khỏi client_bets history (vì tin chưa được nhận hợp lệ)
            c_hist = self.client_bets.get(chat_id_str, {}).get("history", [])
            if c_hist and c_hist[-1].get("msg_index") == msg_idx:
                c_hist.pop()
                self.recompute_client_totals(chat_id_str)
                self.client_msg_counters[chat_id_str] = max(0, msg_idx - 1)
                self.save_client_bets()

            # 3. Đưa vào danh sách tin TREO (pending_bets) để Chủ bot kiểm tra và xử lý thủ công
            pending_item = self.add_pending_bet(
                chat_id_str=chat_id_str,
                sender_label=sender_label,
                username=username,
                parsed=parsed,
                raw_text=text,
                user_msg_id=user_msg_id,
                filter_return_msg=f"⚠️ LỖI BẮN THẦU ({err_desc}). ĐÃ CHẶN NHẬN TỰ ĐỘNG!"
            )
            pending_item["transfer_failed"] = True
            pending_item["transfer_error"] = err_desc
            self.save_pending_bets()

            # 4. Gửi thông báo khẩn cấp tới Chủ Bot
            owner_cid = self.get_owner_chat_id()
            alert_msg = (
                f"🚨 BÁO ĐỘNG ĐỎ: LỖI BẮN CƯỢC THỪA SANG CHỦ THẦU!\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"👤 Khách: {sender_label} (@{username or 'không có'})\n"
                f"❌ Lý do: {err_desc}\n"
                f"📝 Nội dung cược: {text}\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"🛡️ HỆ THỐNG ĐÃ TỰ ĐỘNG CHẶN:\n"
                f"• KHÔNG gửi tin Ok cho khách (khách CHƯA được nhận tin này).\n"
                f"• KHÔNG ôm cược thừa vào bảng giữ lại của bạn.\n"
                f"• Đã đưa vào Hàng Đợi Tin Treo #{pending_item['id']} chờ bạn xử lý!"
            )
            self.log(f"🚨 [BÁO ĐỘNG] {alert_msg.replace(chr(10), ' | ')}", "ERROR")
            if owner_cid:
                self.send_telegram_message(str(owner_cid), alert_msg, force=True, tag="owner_alert")
            return

        # Lưu nội dung cân chuyển và giữ lại vào chi tiết tin khách
        single_transfer_txt = self.balancer.format_transfer_message(excess, include_header=False) if excess_count > 0 else ""
        single_retained_txt = self.balancer.calculate_retained_from_single_bet(parsed, excess)
        wait_contractor_ack = bool(self.config.get("check_recipient_ack", True))
        need_wait_contractor = has_forwarded_excess and wait_contractor_ack
        is_bet_ok = not need_wait_contractor
        self.update_last_bet_transfer(chat_id_str, transfer_text=single_transfer_txt, retain_text=single_retained_txt, is_ok=is_bet_ok)

        # 5. Phản hồi xác nhận cho khách (nếu bật):
        # - Nếu cược thừa ĐÃ CHUYỂN cho Chủ thầu VÀ đang bật chờ thầu Ok (check_recipient_ack=True): Bot chờ Chủ thầu Ok mới nhắn Ok cho khách.
        # - Nếu tắt check_recipient_ack (chủ thầu auto nhận hết) HOẶC giữ lại 100%: Nhắn Ok tin X cho khách ngay lập tức.
        if self.config.get("auto_reply_client", True):
            is_contractor_sender = False
            target_rec = str(self.config.get("target_recipient", "")).strip().lstrip("@").lower()
            if target_rec:
                sender_uname = (username or "").strip().lstrip("@").lower()
                if str(chat_id_str).strip().lower() == target_rec or sender_uname == target_rec:
                    is_contractor_sender = True

            ok_detailed = bool(self.config.get("ok_detail_contractor", False)) if is_contractor_sender else bool(self.config.get("ok_detail_client", False))
            if ok_detailed:
                receipt_text = format_ok_receipt_detailed(parsed, msg_idx)
            else:
                receipt_text = format_ok_receipt(parsed, msg_idx)
            if filter_return_msg:
                receipt_text = f"{receipt_text}\n{filter_return_msg}"
            if need_wait_contractor:
                self.pending_client_receipts.append({
                    "chat_id": chat_id_str,
                    "receipt_text": receipt_text,
                    "msg_idx": msg_idx,
                    "sender_label": sender_label,
                    "text": text,
                    "parsed": json.loads(json.dumps(parsed)),
                    "retained_text": single_retained_txt,
                    "created_at": time.time()
                })
                self.log(f"Khách {sender_label}: {text} (Đã chuyển thầu {target_recipient}, chờ thầu Ok mới nhắn khách...)", "INFO")
            else:
                if len(receipt_text) > 3800:
                    chunks = [receipt_text[i:i+3800] for i in range(0, len(receipt_text), 3800)]
                    for chunk in chunks:
                        self.send_telegram_message(chat_id_str, chunk, track_for_cleanup=True, tag="receipt")
                else:
                    self.send_telegram_message(chat_id_str, receipt_text, track_for_cleanup=True, tag="receipt")
                self.notify_shareholders_retained(single_retained_txt, msg_idx=msg_idx)
                if has_forwarded_excess:
                    self.pending_recipient_acks = None
                    self.log(f"Khách {sender_label}: {text} (Đã chuyển thầu {target_recipient} [Auto nhận] -> Đã nhắn ngay Ok tin {msg_idx})", "INFO")
                else:
                    self.log(f"Khách {sender_label}: {text} (Giữ lại 100% -> Đã nhắn lại Ok tin {msg_idx})", "INFO")
        else:
            if not need_wait_contractor:
                if has_forwarded_excess:
                    self.pending_recipient_acks = None
                self.notify_shareholders_retained(single_retained_txt, msg_idx=msg_idx)
            self.log(f"Khách {sender_label}: {text}", "INFO")

    def get_client_price_config(self, chat_id: str, username: str = None) -> dict:
        """
        Lấy cấu hình bảng giá riêng cho khách cược.
        Nếu không có cấu hình riêng, trả về bảng giá Thầu mặc định.
        """
        custom_prices = self.config.get("client_prices", {})
        cid_clean = str(chat_id).strip()
        u_clean = str(username or "").strip().lstrip("@")

        # 1. Tìm theo Chat ID
        if cid_clean in custom_prices:
            return custom_prices[cid_clean]
        # 2. Tìm theo @username hoặc username
        if u_clean:
            if f"@{u_clean}" in custom_prices:
                return custom_prices[f"@{u_clean}"]
            if u_clean in custom_prices:
                return custom_prices[u_clean]

        # 3. Mặc định dùng bảng giá chung
        return self.config.get("price_config", DEFAULT_PRICE_CONFIG)

    def settle_all(self, kqxs: dict, notify_clients: bool = True, notify_recipient: bool = True, notify_owner: bool = True, notify_shareholders: bool = True, requested_by: str = None) -> dict:
        """
        Chốt tiền âm/dương tự động hoặc thủ công dựa trên KQXS.
        - Gửi tin nhắn chốt tiền riêng cho từng khách cược đã đánh trong ngày (theo bảng giá riêng của khách nếu có).
        - Gửi tin nhắn chốt tiền bảng Chuyển cho người nhận cược thừa (thầu trên).
        - Gửi báo cáo tổng hợp (Thầu, Chuyển, Giữ lại) cho Chủ bảng (owner).
        """
        date_str = kqxs.get("date", datetime.now().strftime("%d/%m/%Y"))
        if kqxs:
            self.cached_kqxs = kqxs

        # Trước khi tính tiền chốt sổ: Loại bỏ tất cả các tin cược CHƯA ĐƯỢC OK (chủ thầu chưa Ok lại)
        # Theo đúng quy tắc: "khi đã chốt xong thủ công hay là tự động thì những tin đã ok thì tính tiền, những tin chưa ok thì không tính , cần chủ thầu ok lại làm gì nữa"
        unconfirmed_count = 0
        if hasattr(self, "pending_client_receipts") and self.pending_client_receipts:
            for pending in list(self.pending_client_receipts):
                cid = pending.get("chat_id")
                m_idx = pending.get("msg_idx")
                if cid in self.client_bets:
                    for h_i, h in enumerate(self.client_bets[cid].get("history", [])):
                        if h.get("msg_index") == m_idx and not h.get("voided", False):
                            self._void_history_bet_with_transfers(cid, h_i, "Chưa được thầu Ok trước giờ chốt sổ", rejected=True)
                            unconfirmed_count += 1
                    self.recompute_client_totals(cid)
            self.pending_client_receipts.clear()

        # Kiểm tra thêm trong client_bets nếu còn tin nào is_ok == False mà chưa void
        # + đảm bảo mọi tin đã bị hủy/từ chối đều hủy luôn bước chuyển thầu tương ứng (idempotent)
        for cid_str, cdata in self.client_bets.items():
            recompute_needed = False
            for h_i, h in enumerate(cdata.get("history", [])):
                if h.get("is_ok") is False and not h.get("voided", False):
                    self._void_history_bet_with_transfers(cid_str, h_i, "Chưa được xác nhận Ok trước giờ chốt sổ", rejected=True)
                    recompute_needed = True
                    unconfirmed_count += 1
                elif h.get("voided", False):
                    if self.balancer.void_transfers_for_client_bet(
                        client_chat_id=cid_str, client_history_idx=h_i,
                        client_msg_idx=h.get("msg_index"), voided=True
                    ) > 0:
                        recompute_needed = True
            if recompute_needed:
                self.recompute_client_totals(cid_str)

        # Xóa triệt để các tin treo và xóa theo dõi phản hồi thầu
        self.pending_recipient_acks = None
        if hasattr(self, "pending_bets") and self.pending_bets:
            self.pending_bets.clear()
            self.save_pending_bets()

        # Tái cấu trúc lại balancer từ các tin cược ĐÃ OK
        if unconfirmed_count > 0:
            self.log(f"📋 Đã loại bỏ {unconfirmed_count} tin cược CHƯA OK ra khỏi danh sách tính tiền chốt sổ.", "INFO")
            self.rebuild_board_from_active_bets()
            self.save_client_bets()

        price_cfg = self.config.get("price_config", DEFAULT_PRICE_CONFIG)
        acc = calculate_board_accounting(self.balancer, kqxs, price_cfg)

        settled_clients = 0
        client_reports = {}

        # 1. Tính toán và gửi chốt tiền cho từng khách cược
        for cid_str, cdata in list(self.client_bets.items()):
            c_price_cfg = self.get_client_price_config(cid_str, cdata.get("username"))
            c_res = calculate_single_client_accounting(cdata, kqxs, c_price_cfg)
            c_acc = c_res["accounting"]
            if c_acc.get("totalVon", 0) > 0:
                c_msg = c_res["report_text"]
                client_reports[cid_str] = {
                    "name": cdata.get("name"),
                    "username": cdata.get("username"),
                    "accounting": c_acc,
                    "text": c_msg
                }
                if notify_clients:
                    ok, err = self.send_telegram_message(cid_str, c_msg, track_for_cleanup=True, tag="client_settlement")
                    if ok:
                        settled_clients += 1
                        cdata["last_settled"] = date_str
                        self.log(f"🎯 Đã gửi chốt tiền tới khách {cdata.get('name')} ({cid_str}):\n{c_msg}", "SUCCESS")
                    else:
                        self.log(f"❌ Lỗi gửi chốt tiền tới khách {cid_str}: {err}", "WARN")
                else:
                    settled_clients += 1
        if notify_clients:
            self.save_client_bets()

        # 2. Gửi chốt tiền cho Người nhận cược thừa (target_recipient)
        rec_report_text = ""
        target_recipient = self.config.get("target_recipient", "").strip()
        if notify_recipient and target_recipient:
            chuyen_data = acc.get("chuyen", {})
            if chuyen_data.get("totalVon", 0) > 0:
                rec_report_text = format_accounting_report(acc, "chuyen")
                ok, err = self.send_telegram_message(target_recipient, rec_report_text, track_for_cleanup=True, tag="recipient_settlement")
                if ok:
                    self.log(f"🎯 Đã gửi chốt tiền bảng Chuyển tới người nhận {target_recipient}:\n{rec_report_text}", "SUCCESS")
                else:
                    self.log(f"❌ Lỗi gửi chốt tiền tới người nhận {target_recipient}: {err}", "WARN")

        # 2b. Tính toán & Gửi chốt tiền phần GIỮ LẠI cho từng Cổ đông theo tỷ lệ %
        shareholder_reports = []
        settled_shareholders = 0
        giulai_data = acc.get("giulai", {}) or {}
        shareholders_list = self.get_shareholders()
        if shareholders_list and giulai_data.get("totalVon", 0) > 0:
            for sh in shareholders_list:
                sh_cid = sh.get("chat_id", "").strip()
                sh_name = sh.get("name", "").strip() or sh_cid
                sh_pct = float(sh.get("percent", 0.0) or 0.0)
                if sh_pct <= 0:
                    continue
                sh_acc = calculate_shareholder_accounting(giulai_data, sh_pct)
                sh_msg = format_shareholder_report(acc, sh_name, sh_pct)
                sent_ok = False
                if notify_shareholders:
                    ok, err = self.send_telegram_message(sh_cid, sh_msg, track_for_cleanup=True, tag="shareholder_settlement")
                    if ok:
                        sent_ok = True
                        settled_shareholders += 1
                        self.log(f"🤝 Đã gửi chốt cổ đông ({sh_pct:g}%) tới {sh_name} ({sh_cid}):\n{sh_msg}", "SUCCESS")
                    else:
                        self.log(f"❌ Lỗi gửi chốt cổ đông tới {sh_name} ({sh_cid}): {err}", "WARN")
                else:
                    settled_shareholders += 1
                shareholder_reports.append({
                    "chat_id": sh_cid,
                    "name": sh_name,
                    "percent": sh_pct,
                    "accounting": sh_acc,
                    "net": sh_acc.get("shareNet", 0.0),
                    "text": sh_msg,
                    "sent": sent_ok
                })

        # 3. Gửi Báo Cáo Tổng Hợp cho Chủ Bảng (owner)
        owner_chat_id = self.get_owner_chat_id() or requested_by
        thau_rep = format_accounting_report(acc, "thau")
        giulai_rep = format_accounting_report(acc, "giulai")
        chuyen_rep = format_accounting_report(acc, "chuyen")

        shareholder_summary_block = ""
        if shareholder_reports:
            def _fmt_v(val):
                return f"{round(val):,}".replace(",", ".")
            sh_lines = ["\n🤝 <b>CHIA CỔ ĐÔNG (PHẦN GIỮ LẠI):</b>"]
            total_sh_pct = 0.0
            total_sh_net = 0.0
            for sr in shareholder_reports:
                p = sr["percent"]
                p_str = f"{int(p)}" if float(p).is_integer() else f"{p:g}"
                n_val = sr["net"]
                n_lbl = "Lời" if n_val >= 0 else "Lỗ"
                sh_lines.append(f"• {sr['name']} ({p_str}%): {n_lbl} {_fmt_v(abs(n_val))}")
                total_sh_pct += p
                total_sh_net += n_val
            owner_rem_pct = max(0.0, round(100.0 - total_sh_pct, 2))
            owner_rem_pct_str = f"{int(owner_rem_pct)}" if float(owner_rem_pct).is_integer() else f"{owner_rem_pct:g}"
            owner_rem_net = float(giulai_data.get("totalNet", 0.0) or 0.0) - total_sh_net
            owner_rem_lbl = "Lời" if owner_rem_net >= 0 else "Lỗ"
            sh_lines.append(f"👑 Chủ bảng còn ({owner_rem_pct_str}%): {owner_rem_lbl} {_fmt_v(abs(owner_rem_net))}")
            shareholder_summary_block = "\n".join(sh_lines) + "\n"

        sh_footer = f" | {settled_shareholders} cổ đông" if shareholder_reports else ""
        full_summary = (
            f"🏆 <b>BÁO CÁO TỔNG KẾT NGÀY - {date_str}</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📋 <b>BẢNG THẦU (Nhận khách):</b>\n{thau_rep}\n\n"
            f"🛸 <b>BẢNG CHUYỂN (Thầu trên):</b>\n{chuyen_rep}\n\n"
            f"🛡️ <b>BẢNG GIỮ LẠI (Thực thu):</b>\n{giulai_rep}\n"
            f"{shareholder_summary_block}"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"👑 Đề: <b>{kqxs.get('special_last2', '--')}</b> | 3C: <b>{kqxs.get('special_last3', '---')}</b>\n"
            f"👥 <i>Đã gửi bảng chốt tiền tới: {settled_clients} khách cược{sh_footer}.</i>"
        )

        if notify_owner and owner_chat_id:
            self.send_telegram_message(str(owner_chat_id), full_summary, track_for_cleanup=True, tag="daily_report")
            self.log(f"Đã gửi báo cáo tổng kết ngày {date_str} tới chủ bảng ({owner_chat_id})", "SUCCESS")

        client_messages = []
        for cid_str, rep in client_reports.items():
            acc_c = rep.get("accounting", {})
            net_val = acc_c.get("totalNet", 0)
            client_messages.append({
                "chat_id": cid_str,
                "sender": cid_str,
                "name": rep.get("name") or (f"@{rep.get('username')}" if rep.get("username") else f"Khách {cid_str}"),
                "client_name": rep.get("name"),
                "username": rep.get("username"),
                "text": rep.get("text"),
                "message": rep.get("text"),
                "net": net_val,
                "accounting": acc_c
            })

        db_prize = str(kqxs.get("special_prize") or "").strip()
        db_de = str(kqxs.get("special_last2") or "").strip()
        db_c3 = str(kqxs.get("special_last3") or "").strip()
        if not db_de and len(db_prize) >= 2:
            db_de = db_prize[-2:]
        if not db_c3 and len(db_prize) >= 3:
            db_c3 = db_prize[-3:]

        db_display = f"{db_prize} (Đề: {db_de})" if db_prize and db_de else (db_prize or db_de or "N/A")

        return {
            "success": True,
            "date": date_str,
            "kqxs_date": kqxs.get("date") or date_str,
            "kqxs_special": db_display,
            "special_prize": db_prize,
            "special_last2": db_de,
            "special_last3": db_c3,
            "accounting": acc,
            "settled_clients_count": settled_clients or len(client_messages),
            "settled_shareholders_count": settled_shareholders,
            "shareholder_reports": shareholder_reports,
            "client_reports": client_reports,
            "client_messages": client_messages,
            "client_texts": client_messages,
            "summary_text": full_summary,
            "thau_report": thau_rep,
            "chuyen_report": chuyen_rep,
            "giulai_report": giulai_rep,
            "full_summary": full_summary
        }

    def save_daily_archive(self, date_str: str, settle_result: dict = None, kqxs: dict = None):
        """
        Lưu trữ toàn bộ dữ liệu cược, tin nhắn gốc, lần chuyển thầu và báo cáo chốt tiền theo ngày.
        Giúp chủ bảng luôn có thể tra cứu và đối soát lại bất kỳ lúc nào khách hoặc thầu thắc mắc.
        """
        try:
            archive_dir = os.path.join(os.path.dirname(__file__), "daily_history")
            os.makedirs(archive_dir, exist_ok=True)

            # Chuẩn hóa tên file YYYY-MM-DD
            clean_date = date_str.replace("/", "-").strip() if date_str else now_vn().strftime("%Y-%m-%d")
            parts = clean_date.split("-")
            if len(parts) == 3 and len(parts[0]) == 2 and len(parts[2]) == 4:
                clean_date = f"{parts[2]}-{parts[1]}-{parts[0]}"

            file_path = os.path.join(archive_dir, f"{clean_date}.json")

            archive_data = {
                "date": clean_date,
                "display_date": date_str,
                "saved_at": now_vn().strftime("%H:%M:%S %d/%m/%Y"),
                "client_bets": json.loads(json.dumps(self.client_bets)),
                "raw_messages": self.get_all_raw_messages(),
                "transfer_history": json.loads(json.dumps(self.balancer.transfer_history)),
                "board": {
                    "de_sums": dict(self.balancer.de_sums),
                    "lo_sums": dict(self.balancer.lo_sums),
                    "bacang_sums": dict(self.balancer.bacang_sums),
                    "xien_bets": list(self.balancer.xien_bets),
                    "retained": self.balancer.get_retained_bets()
                },
                "settle_result": settle_result or {},
                "kqxs": kqxs or getattr(self, "cached_kqxs", {})
            }

            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(archive_data, f, ensure_ascii=False, indent=2)

            self.log(f"💾 Đã lưu trữ an toàn toàn bộ dữ liệu cược & chốt tiền ngày {clean_date} để tra cứu đối soát.", "SUCCESS")
        except Exception as e:
            self.log(f"⚠️ Lỗi lưu trữ lịch sử ngày: {e}", "WARN")

    def cleanup_old_history(self, hours: float = None) -> dict:
        """Tự động dọn dẹp các file lịch sử cược cũ trong daily_history/ và tin nhắn cược cũ trong client_bets/pending_bets vượt quá số tiếng (giờ) chỉ định.
        Nếu hours == 0: Giữ vĩnh viễn (không xóa).
        """
        if hours is not None:
            retention_hours = float(hours)
        elif "history_retention_hours" in self.config:
            retention_hours = float(self.config.get("history_retention_hours", 36.0))
        elif "history_retention_days" in self.config:
            retention_hours = float(self.config.get("history_retention_days", 1.5)) * 24.0
        else:
            retention_hours = 36.0

        if retention_hours <= 0:
            return {"deleted_files": 0, "deleted_inbox": 0, "deleted_chats": 0, "total": 0}

        deleted_files = 0
        deleted_inbox = 0
        deleted_chats = 0
        now_ts = now_vn().timestamp()
        retention_seconds = retention_hours * 3600.0

        # 1. Dọn dẹp files trong daily_history
        archive_dir = os.path.join(os.path.dirname(__file__), "daily_history")
        if os.path.exists(archive_dir):
            try:
                for fname in os.listdir(archive_dir):
                    if not fname.endswith(".json"):
                        continue
                    file_p = os.path.join(archive_dir, fname)

                    file_ts = None
                    try:
                        with open(file_p, "r", encoding="utf-8") as f:
                            fdata = json.load(f)
                        saved_at_str = fdata.get("saved_at", "")
                        if saved_at_str:
                            dt = datetime.strptime(saved_at_str, "%H:%M:%S %d/%m/%Y").replace(tzinfo=VN_TZ)
                            file_ts = dt.timestamp()
                    except Exception:
                        pass

                    if not file_ts:
                        try:
                            file_ts = os.path.getmtime(file_p)
                        except Exception:
                            continue

                    age_seconds = now_ts - file_ts
                    if age_seconds >= retention_seconds:
                        try:
                            os.remove(file_p)
                            deleted_files += 1
                            self.log(f"🗑️ [Tự động xóa lịch sử > {retention_hours:g} tiếng] Đã dọn file {fname} (đã lưu được {round(age_seconds/3600, 1):g} tiếng).", "INFO")
                        except Exception as fe:
                            self.log(f"Lỗi khi xóa file {fname}: {fe}", "WARN")
            except Exception as e:
                self.log(f"Lỗi quét dọn dẹp thư mục lịch sử: {e}", "WARN")

        # Helper parse timestamp
        def _parse_msg_ts(item):
            if not isinstance(item, dict):
                return 0.0
            if "created_at" in item and isinstance(item["created_at"], (int, float)):
                return float(item["created_at"])
            ts_str = item.get("timestamp") or ""
            if ts_str:
                try:
                    parts = ts_str.strip().split()
                    if len(parts) == 2:
                        t_parts = list(map(int, parts[0].split(":")))
                        d_parts = list(map(int, parts[1].split("/")))
                        year = d_parts[2] if len(d_parts) >= 3 else now_vn().year
                        month = d_parts[1]
                        day = d_parts[0]
                        h = t_parts[0] if len(t_parts) >= 1 else 0
                        m = t_parts[1] if len(t_parts) >= 2 else 0
                        s = t_parts[2] if len(t_parts) >= 3 else 0
                        return datetime(year, month, day, h, m, s, tzinfo=VN_TZ).timestamp()
                except Exception:
                    pass
            return 0.0

        # 2. Dọn dẹp tin nhắn cược cũ trong client_bets (Hộp Thư)
        client_bets_changed = False
        for cid_str, cdata in list(self.client_bets.items()):
            history = cdata.get("history", [])
            if not history:
                continue
            new_hist = []
            for item in history:
                item_ts = _parse_msg_ts(item)
                if item_ts > 0 and (now_ts - item_ts >= retention_seconds):
                    deleted_inbox += 1
                    client_bets_changed = True
                else:
                    new_hist.append(item)
            cdata["history"] = new_hist
            cdata["msg_count"] = len(new_hist)

        if client_bets_changed:
            self.save_client_bets()

        # 3. Dọn dẹp tin treo pending_bets cũ
        pending_changed = False
        if hasattr(self, "pending_bets") and self.pending_bets:
            new_pending = []
            for pb in self.pending_bets:
                pb_ts = _parse_msg_ts(pb)
                if pb_ts > 0 and (now_ts - pb_ts >= retention_seconds):
                    deleted_inbox += 1
                    pending_changed = True
                else:
                    new_pending.append(pb)
            if pending_changed:
                self.pending_bets = new_pending
                self.save_pending_bets()

        # 4. Dọn dẹp tin nhắn chat cũ trong chat_conversations.json (Khung chat 2 chiều)
        chats_changed = False
        if hasattr(self, "chat_conversations") and isinstance(self.chat_conversations, dict):
            for cid_str, conv in list(self.chat_conversations.items()):
                msgs = conv.get("messages", [])
                if not msgs:
                    continue
                new_msgs = []
                for m in msgs:
                    m_ts = 0.0
                    if isinstance(m, dict):
                        if isinstance(m.get("ts"), (int, float)) and m["ts"] > 0:
                            m_ts = float(m["ts"])
                        else:
                            m_ts = _parse_msg_ts(m)
                    if m_ts > 0 and (now_ts - m_ts >= retention_seconds):
                        deleted_chats += 1
                        chats_changed = True
                    else:
                        new_msgs.append(m)
                if len(new_msgs) != len(msgs):
                    conv["messages"] = new_msgs
            if chats_changed:
                self.save_chat_conversations()

        if deleted_inbox > 0 or deleted_chats > 0:
            self.log(f"🗑️ [Dọn Lịch Sử] Đã xóa {deleted_inbox} tin cược & {deleted_chats} tin nhắn chat cũ hơn {retention_hours:g} tiếng.", "INFO")

        return {
            "deleted_files": deleted_files,
            "deleted_inbox": deleted_inbox,
            "deleted_chats": deleted_chats,
            "total": deleted_files + deleted_inbox + deleted_chats
        }

    def load_daily_archive(self, date_str: str) -> dict:
        """Đọc lại dữ liệu lưu trữ của một ngày cũ để đối soát khi có thắc mắc"""
        try:
            archive_dir = os.path.join(os.path.dirname(__file__), "daily_history")
            if not os.path.exists(archive_dir):
                return None

            clean_date = date_str.replace("/", "-").strip() if date_str else ""
            parts = clean_date.split("-")
            if len(parts) == 3 and len(parts[0]) == 2 and len(parts[2]) == 4:
                clean_date = f"{parts[2]}-{parts[1]}-{parts[0]}"

            candidates = [
                os.path.join(archive_dir, f"{clean_date}.json"),
                os.path.join(archive_dir, f"{date_str.replace('/', '-')}.json")
            ]
            for p in candidates:
                if os.path.exists(p):
                    with open(p, "r", encoding="utf-8") as f:
                        return json.load(f)
        except Exception as e:
            self.log(f"Lỗi đọc file lịch sử ngày {date_str}: {e}", "WARN")
        return None

    def get_settle_status(self, date_str: str = None) -> dict:
        """Kiểm tra trạng thái chốt tiền của ngày chỉ định hoặc ngày hôm nay.
        Trả về dict:
        {
            "is_settled": True/False,
            "settled_date": "17/09/2026",
            "settled_at": "22:52:54 17/09/2026",
            "settled_time": "22:52:54",
            "net_profit": 1000 or None
        }
        """
        now = now_vn()
        today_clean = now.strftime("%Y-%m-%d")
        today_vn = now.strftime("%d/%m/%Y")
        
        target = date_str or getattr(self, "current_date", "") or today_clean
        clean_target = target.replace("/", "-").strip()
        parts = clean_target.split("-")
        if len(parts) == 3 and len(parts[0]) == 2 and len(parts[2]) == 4:
            clean_target = f"{parts[2]}-{parts[1]}-{parts[0]}"
        
        disp_date = f"{parts[2]}/{parts[1]}/{parts[0]}" if (len(parts) == 3 and len(parts[0]) == 4) else (
            f"{parts[0]}/{parts[1]}/{parts[2]}" if (len(parts) == 3 and len(parts[2]) == 4) else target
        )

        is_querying_today = (clean_target == today_clean) or (target in [today_clean, today_vn])

        # 1. Kiểm tra cờ bộ nhớ nếu đang xem hôm nay
        if is_querying_today:
            if getattr(self, "is_settled_today", False):
                return {
                    "is_settled": True,
                    "settled_date": getattr(self, "last_settled_date", "") or disp_date,
                    "settled_at": getattr(self, "last_settled_at", "") or now.strftime("%H:%M:%S %d/%m/%Y"),
                    "settled_time": getattr(self, "last_settled_time", "") or now.strftime("%H:%M:%S"),
                    "net_profit": getattr(self, "last_settle_result", {}).get("net")
                }
            if getattr(self, "last_settled_date", None):
                return {
                    "is_settled": True,
                    "settled_date": self.last_settled_date,
                    "settled_at": getattr(self, "last_settled_at", ""),
                    "settled_time": getattr(self, "last_settled_time", ""),
                    "net_profit": getattr(self, "last_settle_result", {}).get("net")
                }

        # 2. Kiểm tra file lưu trữ trong daily_history
        archive = self.load_daily_archive(clean_target)
        if archive:
            res = archive.get("settle_result") or {}
            saved_at = archive.get("saved_at", "")
            time_str = saved_at.split(" ")[0] if " " in saved_at else ""
            file_disp = archive.get("display_date") or disp_date
            if file_disp and "-" in file_disp:
                fp = file_disp.split("-")
                if len(fp) == 3 and len(fp[0]) == 4:
                    file_disp = f"{fp[2]}/{fp[1]}/{fp[0]}"
            return {
                "is_settled": True,
                "settled_date": file_disp,
                "settled_at": saved_at,
                "settled_time": time_str,
                "net_profit": res.get("net") if isinstance(res, dict) else None
            }

        # 3. Chưa chốt tiền
        return {
            "is_settled": False,
            "settled_date": disp_date,
            "settled_at": "",
            "settled_time": "",
            "net_profit": None
        }

    def _reset_after_settle(self, date_str: str, settle_result: dict = None, kqxs: dict = None):
        """Lưu trữ dữ liệu ngày cũ và đánh dấu ngày hôm nay đã chốt tiền thành công.
        Theo đúng kế hoạch:
        1. Các con số thống kê và tin cược trong ngày vẫn được GIỮ NGUYÊN trên màn hình suốt buổi tối
           để chủ bảng xem lại, kiểm tra lãi/lỗ và đối soát thoải mái.
        2. Toàn bộ số liệu sẽ tự động reset về 0 khi đồng hồ điểm 12h đêm (00:00:00) chuyển sang ngày hôm sau.
        3. Nếu sau khi chốt tiền mà có khách gửi tin cược mới (chuẩn bị ngày mai), hệ thống tự động bắt đầu tính từ Tin #1 cho ngày mới.
        """
        # 1. Lưu trữ an toàn dữ liệu ngày vừa chốt vào kho daily_history
        self.save_daily_archive(date_str, settle_result=settle_result, kqxs=kqxs)
        if kqxs:
            self.cached_kqxs = kqxs

        # 2. Đặt cờ ngày đã chốt
        today_str = now_vn().strftime("%Y-%m-%d")
        self.last_daily_report_date = today_str  # Ngăn check_daily_schedule() chốt lại
        self.is_settled_today = True
        self.last_settled_date = date_str or now_vn().strftime("%d/%m/%Y")
        self.last_settled_at = now_vn().strftime("%H:%M:%S %d/%m/%Y")
        self.last_settled_time = now_vn().strftime("%H:%M:%S")
        self.last_settle_result = settle_result or {}

        # 3. Xóa triệt để hàng đợi theo dõi thầu và tin treo vì đã chốt xong
        self.pending_recipient_acks = None
        self.pending_client_receipts = []
        if hasattr(self, "pending_bets"):
            self.pending_bets = []
            self.save_pending_bets()

        self.log(f"🎯 Đã chốt tiền thành công ngày {date_str}. Dữ liệu được bảo lưu và giữ nguyên trên màn hình đối soát đến 12h đêm.", "SUCCESS")

    def check_and_rollover_date(self) -> bool:
        """Tự động kiểm tra chuyển sang ngày mới khi đồng hồ điểm 12h đêm (00:00:00):
        1. Đưa tất cả các con số thống kê về 0.
        2. Làm sạch bảng cược và bộ đếm tin nhắn khách để đón ngày mới.
        3. Dữ liệu ngày hôm qua được lưu trữ an toàn trong kho lịch sử, xem lại qua nút [⏮️ Hôm trước].
        """
        now = now_vn()
        today_str = now.strftime("%Y-%m-%d")

        if not hasattr(self, "current_date") or not self.current_date:
            self.current_date = today_str
            return False

        if self.current_date != today_str:
            old_date = self.current_date
            self.log(f"⏰ [12H ĐÊM - SANG NGÀY MỚI {today_str}] Tự động reset toàn bộ các con số thống kê về 0...", "INFO")

            # Lưu archive nếu ngày cũ còn dữ liệu chưa lưu
            has_old_data = bool(self.client_bets or (hasattr(self, "balancer") and self.balancer.step_count > 0) or getattr(self, "pending_bets", []))
            if has_old_data and not getattr(self, "is_settled_today", False):
                self.save_daily_archive(old_date)

            # Reset sạch sẽ đón ngày mới
            self.balancer.reset_board()
            self.client_bets = {}
            self.save_client_bets()
            self.client_msg_counters = {}
            self.shareholder_msg_counter = 0
            self.pending_bets = []
            self.save_pending_bets()
            self.pending_client_receipts = []
            self.pending_recipient_acks = None
            self.last_web_bet_hash = None
            self.last_web_bet_text = ""
            self.last_bet_timestamp = None
            self.cached_kqxs = None
            self.is_settled_today = False
            self.last_daily_report_date = None  # Cho phép ngày mới được chốt tiền
            self.last_kqxs_notified_date = ""   # Cho phép ngày mới được gửi KQXS cho Chủ bot

            self.current_date = today_str
            self.log(f"✅ ĐÃ ĐƯA TẤT CẢ VỀ 0 CHO NGÀY MỚI {today_str}. Sẵn sàng nhận tin cược mới bắt đầu từ Tin #1!", "SUCCESS")

            # Tự động dọn dẹp các file lịch sử cược quá hạn lưu trữ
            self.cleanup_old_history()
            return True

        return False

    @staticmethod
    def normalize_date_format(d_str: str) -> str:
        """Chuẩn hóa mọi định dạng ngày (YYYY-MM-DD, DD/MM/YYYY, DD-MM-YYYY, YYYY/MM/DD) về DD/MM/YYYY"""
        if not d_str:
            return ""
        clean = str(d_str).strip().replace("-", "/")
        pts = clean.split("/")
        if len(pts) == 3:
            if len(pts[0]) == 4:  # YYYY/MM/DD
                return f"{int(pts[2]):02d}/{int(pts[1]):02d}/{int(pts[0]):04d}"
            else:  # DD/MM/YYYY
                return f"{int(pts[0]):02d}/{int(pts[1]):02d}/{int(pts[2]):04d}"
        return clean

    def check_daily_schedule(self):
        """Kiểm tra thời gian:
        1. Từ 18h30+: Nếu bật `auto_notify_kqxs_owner`, tự động lấy KQXS đủ 27 giải đúng ngày và nhắn thẳng cho Chủ Bot (1 lần/ngày).
        2. Từ 18h35+: Nếu bật `auto_fetch_kqxs_daily` VÀ có dữ liệu cược trong ngày, tự động chốt tiền.
        """
        now = now_vn()
        today_slash = now.strftime("%d/%m/%Y")

        is_kqxs_time = (now.hour == 18 and now.minute >= 30) or (now.hour > 18)
        is_settle_time = (now.hour == 18 and now.minute >= 35) or (now.hour > 18)

        last_kqxs_notified = getattr(self, "last_kqxs_notified_date", "")
        need_notify_kqxs = (
            bool(self.config.get("auto_notify_kqxs_owner", True))
            and is_kqxs_time
            and (not last_kqxs_notified or self.normalize_date_format(last_kqxs_notified) != today_slash)
        )

        last_daily = getattr(self, "last_daily_report_date", "")
        already_settled_today = bool(last_daily and self.normalize_date_format(last_daily) == today_slash)
        has_client_data = any(
            bool(c.get("de") or c.get("lo") or c.get("bacang") or c.get("xien") or any(not h.get("voided", False) for h in c.get("history", [])))
            for c in (self.client_bets or {}).values()
        )
        has_board_data = bool(
            getattr(self.balancer, "de_sums", None)
            or getattr(self.balancer, "lo_sums", None)
            or getattr(self.balancer, "bacang_sums", None)
            or getattr(self.balancer, "xien_bets", None)
        )
        need_auto_settle = (
            bool(self.config.get("auto_fetch_kqxs_daily", True))
            and is_settle_time
            and not already_settled_today
            and (has_client_data or has_board_data)
        )

        if not need_notify_kqxs and not need_auto_settle:
            return

        # Cứ mỗi 60 giây kiểm tra KQXS 1 lần cho đến khi có đủ 27 giải
        last_check = getattr(self, "_last_kqxs_check_ts", 0)
        if time.time() - last_check < 60:
            return
        self._last_kqxs_check_ts = time.time()

        self.log(f"⏰ [18h30+] Đang kiểm tra KQXS Miền Bắc ({now.strftime('%H:%M:%S')})...", "INFO")
        try:
            kq = fetch_xsmb(today_slash)
            kq_date_norm = self.normalize_date_format(kq.get("date"))
            is_valid_date = bool(kq_date_norm and kq_date_norm == today_slash)
            is_valid_kqxs = kq.get("success") and kq.get("is_complete") and is_valid_date and bool(kq.get("special_last2"))

            if is_valid_kqxs:
                self.cached_kqxs = kq
                date_label = kq.get("date") or today_slash

                # 1. Nhắn bảng KQXS (ảnh mẫu 27 giải + Đầu/Lô tô + văn bản) cho danh sách người nhận đã chọn
                if need_notify_kqxs:
                    targets = self.get_kqxs_notify_recipients()
                    if targets:
                        send_res = self.send_kqxs_to_recipients(kq, targets)
                        if send_res["sent"] > 0:
                            self.last_kqxs_notified_date = today_slash
                            self.log(
                                f"🎯 Đã tự động gửi bảng KQXS ngày {date_label} tới {send_res['sent']}/{send_res['total']} người nhận!",
                                "SUCCESS",
                            )
                        else:
                            errs = "; ".join(f"{d['recipient']}: {d['error']}" for d in send_res["details"] if not d["ok"])
                            self.log(f"⚠️ Lỗi gửi KQXS tới danh sách người nhận: {errs}", "WARN")
                    else:
                        self.last_kqxs_notified_date = today_slash

                # 2. Tự động chốt tiền (nếu bật Tự chốt 18h35 và có dữ liệu cược)
                if need_auto_settle:
                    self.log(f"🎯 ĐÃ CÓ ĐẦY ĐỦ KQXS NGÀY {date_label}! Tiến hành tự động chốt tiền với khách & chủ thầu...", "SUCCESS")
                    res = self.settle_all(kq, notify_clients=True, notify_recipient=True, notify_owner=True)
                    self._reset_after_settle(date_label, settle_result=res, kqxs=kq)
                    self.log("✅ ĐÃ TỰ ĐỘNG CHỐT TIỀN THÀNH CÔNG VÀ ĐƯA TẤT CẢ THỐNG KÊ VỀ 0 CHO NGÀY TIẾP THEO.", "SUCCESS")
            else:
                web_date = kq.get("date", "chưa có")
                self.log(f"⏳ Chưa có đầy đủ KQXS 27 giải ngày {today_slash} (kết quả web là {web_date}). Sẽ kiểm tra lại sau 1 phút...", "WARN")
        except Exception as ex:
            self.log(f"⚠️ Lỗi trong quá trình kiểm tra KQXS tự động: {ex}", "WARN")

    def poll_updates(self):
        """Vòng lặp Long Polling nhận tin nhắn liên tục (Có Process Lock chống xung đột đa tiến trình)"""
        token = self.config.get("bot_token", "").strip()
        if not token:
            self.log("Chưa cài đặt Bot Token!", "ERROR")
            return

        # 1. PROCESS LOCK: Đảm bảo trên Render (nhiều Gunicorn Workers), chỉ DUY NHẤT 1 Worker được gọi getUpdates
        lock_path = os.path.join(os.path.dirname(__file__), "bot_polling.lock")
        lock_file = None
        try:
            lock_file = open(lock_path, "a+")
            try:
                import fcntl
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except (ImportError, AttributeError):
                try:
                    import msvcrt
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                except Exception:
                    raise BlockingIOError("Locked by another process")
        except Exception:
            self.log("ℹ️ Đã có một tiến trình Worker khác đang phụ trách lắng nghe Telegram. Worker này sẽ tạm dừng để tránh lỗi xung đột 409 Conflict.", "INFO")
            if lock_file:
                try:
                    lock_file.close()
                except Exception:
                    pass
            return

        current_gen = getattr(self, "_polling_generation", 0)
        self.log("Bot Telegram bắt đầu lắng nghe tin cược...")

        # Tự động gỡ webhook (nếu có) để tránh xung đột getUpdates 409
        try:
            requests.post(f"https://api.telegram.org/bot{token}/deleteWebhook", json={"drop_pending_updates": False}, timeout=8)
        except Exception:
            pass

        try:
            while self.is_running and getattr(self, "_polling_generation", 0) == current_gen and bool(self.config.get("telegram_enabled", True)):
                try:
                    # Tự động rà soát và xóa dấu vết cược sau 24h (chạy mỗi 60 giây)
                    now_ts = time.time()
                    if now_ts - getattr(self, "last_cleanup_ts", 0) >= 60:
                        self.last_cleanup_ts = now_ts
                        try:
                            self.check_and_cleanup_traces()
                        except Exception as ex:
                            self.log(f"Lỗi tự động xóa dấu vết cược: {ex}", "WARN")

                    if now_ts - getattr(self, "last_history_cleanup_ts", 0) >= 600:
                        self.last_history_cleanup_ts = now_ts
                        try:
                            self.cleanup_old_history()
                        except Exception as ex:
                            self.log(f"Lỗi tự động dọn lịch sử tin cược cũ: {ex}", "WARN")

                    # Tự động kiểm tra chuyển ngày mới qua nửa đêm (00:00)
                    try:
                        self.check_and_rollover_date()
                    except Exception as ex:
                        pass

                    # Tự động kiểm tra lịch KQXS 18h35
                    try:
                        self.check_daily_schedule()
                    except Exception as ex:
                        pass

                    # Tự động kiểm tra timeout 3 phút người nhận cược thừa chưa phản hồi (nếu bật Check phản hồi)
                    # Tuyệt đối không kiểm tra khi đã chốt tiền xong hôm nay hoặc đã reset bảng
                    if not getattr(self, "is_settled_today", False) and self.config.get("check_recipient_ack", True) and self.pending_recipient_acks and not self.pending_recipient_acks.get("alerted"):
                        if time.time() - self.pending_recipient_acks["timestamp"] >= 180:
                            self.pending_recipient_acks["alerted"] = True
                            rec_name = self.pending_recipient_acks.get("recipient", "")
                            owner_cid = self.get_owner_chat_id()
                            if owner_cid:
                                self.send_telegram_message(str(owner_cid), "Chủ thầu chưa Ok lại", force=True, tag="owner_alert")
                            self.log(f"Chủ thầu {rec_name} chưa Ok lại sau 3 phút", "WARN")

                    url = f"https://api.telegram.org/bot{token}/getUpdates"
                    params = {
                        "offset": self.last_update_id + 1,
                        "timeout": 15
                    }
                    resp = requests.get(url, params=params, timeout=20)
                    data = resp.json()

                    if data.get("ok"):
                        self.consecutive_conflicts = 0
                        for update in data.get("result", []):
                            self.last_update_id = update.get("update_id", self.last_update_id)
                            cb = update.get("callback_query")
                            if cb:
                                self.handle_callback_query(cb)
                            message = update.get("message") or update.get("channel_post") or update.get("edited_message")
                            if message:
                                self.handle_incoming_message(message)
                            biz_msg = update.get("business_message") or update.get("edited_business_message")
                            if biz_msg:
                                self.handle_telegram_business_message(biz_msg)
                    else:
                        err = data.get("description", "")
                        if "Conflict" in err:
                            self.consecutive_conflicts = getattr(self, "consecutive_conflicts", 0) + 1
                            now_c = time.time()
                            if now_c - getattr(self, "_last_conflict_log_ts", 0) > 60:
                                self._last_conflict_log_ts = now_c
                                self.log("Xung đột getUpdates: Có tiến trình bot khác đang chạy trùng lặp.", "WARN")
                            
                            # Giãn cách ngẫu nhiên 12s - 20s để tránh 2 tiến trình ping-pong đè nhau
                            import random
                            time.sleep(random.uniform(12, 20))

                            # Nếu bị xung đột liên tiếp: thử giải phóng webhook kẹt
                            if self.consecutive_conflicts >= 3:
                                try:
                                    requests.post(f"https://api.telegram.org/bot{token}/deleteWebhook", json={"drop_pending_updates": True}, timeout=8)
                                except Exception:
                                    pass
                        else:
                            self.consecutive_conflicts = 0
                            self.log(f"Lỗi getUpdates: {err}", "WARN")
                            time.sleep(3)

                except requests.exceptions.Timeout:
                    # Timeout bình thường của Long Polling
                    continue
                except Exception as e:
                    self.log(f"Lỗi kết nối polling: {e}", "ERROR")
                    time.sleep(3)
        finally:
            if lock_file:
                try:
                    import fcntl
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
                except Exception:
                    pass
                try:
                    lock_file.close()
                except Exception:
                    pass

    def _run_scheduler(self):
        """Luồng kiểm tra độc lập tự động chốt tiền 18h35 và chuyển ngày nửa đêm 00:00 (chạy mỗi 30s)"""
        while True:
            try:
                self.check_daily_schedule()
                self.check_and_rollover_date()
            except Exception:
                pass
            time.sleep(30)

    def _run_keep_alive(self):
        """Tự động ping inbound server định kỳ mỗi 8 phút để ngăn Render đưa container vào trạng thái ngủ đông"""
        render_url = os.environ.get("RENDER_EXTERNAL_URL") or "https://z8-jv1z.onrender.com"
        target_url = f"{render_url.rstrip('/')}/api/bot/status"
        while True:
            time.sleep(480)
            try:
                requests.get(target_url, timeout=15)
            except Exception:
                pass

    def handle_zalo_incoming(self, payload: dict) -> dict:
        """Nhận tin nhắn đến từ Zalo Web Bridge và đưa vào luồng xử lý chung song song với Telegram."""
        if not self.config.get("zalo_enabled", True):
            return {"success": False, "ignored": True, "reason": "zalo_disabled"}
        if not isinstance(payload, dict):
            return {"success": False, "error": "Invalid payload"}

        thread_id = str(payload.get("thread_id", "")).strip()
        thread_type = str(payload.get("thread_type", "user")).strip().lower()
        sender_uid = str(payload.get("sender_uid") or thread_id).strip()
        sender_name = str(payload.get("sender_name") or sender_uid).strip()
        peer_name = str(payload.get("peer_name") or "").strip()
        is_self = bool(payload.get("is_self", False))
        is_media = bool(payload.get("is_media", False))
        text = str(payload.get("text") or "").strip()
        reply_text = str(payload.get("reply_text") or "").strip()
        msg_id = payload.get("message_id") or int(time.time() * 1000)

        if not thread_id or not text:
            return {"success": False, "ignored": True, "reason": "empty"}

        zalo_chat_id = format_zalo_chat_id(thread_id, thread_type)
        zalo_from_id = format_zalo_chat_id(sender_uid, "user")
        display_label = f"[Zalo] {sender_name}" if not sender_name.startswith("[Zalo]") else sender_name
        peer_label = f"[Zalo] {peer_name}" if (peer_name and not peer_name.startswith("[Zalo]")) else peer_name

        # 1. Tin nhắn do chính người dùng tự nhắn từ app Zalo (điện thoại / PC): chỉ đồng bộ vào khung chat, KHÔNG parse thành lệnh/cược
        if is_self:
            try:
                if peer_label:
                    if not hasattr(self, "known_users") or not isinstance(self.known_users, dict):
                        self.known_users = {}
                    existing_ku = self.known_users.get(zalo_chat_id) or {}
                    existing_fn = str(existing_ku.get("first_name") or "").strip()
                    if not existing_fn or existing_fn == zalo_chat_id or is_zalo_target(existing_fn):
                        self.known_users[zalo_chat_id] = {
                            "user_id": zalo_chat_id,
                            "chat_id": zalo_chat_id,
                            "username": "",
                            "first_name": peer_label,
                            "updated_at": now_vn().strftime("%H:%M:%S %d/%m"),
                        }
                        self.save_known_users()
                self.record_chat_message(
                    zalo_chat_id,
                    "out",
                    text,
                    sender_name=f"Bạn ({sender_name} - Zalo)" if sender_name else "Bạn (Zalo)",
                    tag="zalo_self_sync",
                    peer_name=peer_label,
                )
            except Exception as e:
                self.log(f"⚠️ Lỗi đồng bộ tin tự nhắn Zalo ({zalo_chat_id}): {e}", "WARN")
            return {"success": True, "chat_id": zalo_chat_id, "synced_self": True}

        # 2. Tin media/ảnh/sticker từ khách Zalo: ghi vào khung chat, không chạy parser cược
        if is_media:
            try:
                self.record_chat_message(
                    zalo_chat_id,
                    "in",
                    text,
                    sender_name=display_label,
                    tag="zalo_media",
                    peer_name=peer_label,
                )
            except Exception as e:
                self.log(f"⚠️ Lỗi ghi nhận media Zalo ({zalo_chat_id}): {e}", "WARN")
            return {"success": True, "chat_id": zalo_chat_id, "media_only": True}

        chat_first_name = (
            peer_label
            if (thread_type != "group" and peer_label and display_label == f"[Zalo] {sender_uid}")
            else display_label
        )

        # Chuẩn hóa sang cùng cấu trúc message của handle_incoming_message để dùng chung toàn bộ parser/balancer/hạn mức/cổ đông
        chat_obj = {
            "id": zalo_chat_id,
            "first_name": chat_first_name,
            "username": "",
            "type": "group" if thread_type == "group" else "private",
        }
        if thread_type == "group" and peer_label:
            chat_obj["title"] = peer_label

        normalized_msg = {
            "message_id": msg_id,
            "channel": "zalo",
            "chat": chat_obj,
            "from": {
                "id": zalo_from_id,
                "first_name": display_label,
                "username": "",
            },
            "text": text,
        }
        if reply_text:
            normalized_msg["reply_to_message"] = {"text": reply_text, "message_id": 0}

        try:
            self.handle_incoming_message(normalized_msg)
            return {"success": True, "chat_id": zalo_chat_id}
        except Exception as e:
            self.log(f"❌ Lỗi xử lý tin nhắn Zalo từ {zalo_chat_id}: {e}", "ERROR")
            return {"success": False, "error": str(e)}

    def start(self) -> dict:
        """Bật bot chạy chế độ tự động (auto) — hỗ trợ chạy song song Telegram + Zalo Web hoặc chạy riêng 1 kênh."""
        self.config["bot_mode"] = "auto"
        ch_mode = str(self.config.get("channel_mode") or "both").strip().lower()
        if ch_mode not in ("zalo", "telegram", "both"):
            ch_mode = "both"
        self.config["channel_mode"] = ch_mode
        tg_enabled = (ch_mode in ("telegram", "both")) and bool(self.config.get("telegram_enabled", True))
        zalo_enabled = (ch_mode in ("zalo", "both")) and bool(self.config.get("zalo_enabled", True))
        self.config["telegram_enabled"] = tg_enabled
        self.config["zalo_enabled"] = zalo_enabled
        self.save_config()

        if not tg_enabled and not zalo_enabled:
            return {"status": "error", "message": "Chưa bật kênh Zalo hoặc Telegram nào."}

        has_tg_token = bool(self.config.get("bot_token", "").strip()) if tg_enabled else False
        tg_check = self.check_bot_token() if has_tg_token else {"valid": False, "error": "Chưa nhập Telegram Bot Token"}
        zalo_st = self.zalo.get_status(auto_start=zalo_enabled) if zalo_enabled else {"connected": False}

        if not tg_enabled:
            self._polling_generation = getattr(self, "_polling_generation", 0) + 1

        if (not tg_enabled or not tg_check.get("valid")) and not zalo_st.get("connected"):
            if zalo_enabled:
                # Vẫn bật chế độ auto để sẵn sàng nhận Zalo ngay khi người dùng quét QR
                self.is_running = True
                self.log("Bot zLo đã BẬT (chờ đăng nhập Zalo Web QR hoặc nhập Telegram Token).", "INFO")
            else:
                return {"status": "error", "message": tg_check.get("error") or "Chưa cấu hình Telegram Token hoặc Zalo Web."}

        if not hasattr(self, "scheduler_thread") or not (self.scheduler_thread and self.scheduler_thread.is_alive()):
            self.scheduler_thread = threading.Thread(target=self._run_scheduler, daemon=True)
            self.scheduler_thread.start()

        if not hasattr(self, "keepalive_thread") or not (self.keepalive_thread and self.keepalive_thread.is_alive()):
            self.keepalive_thread = threading.Thread(target=self._run_keep_alive, daemon=True)
            self.keepalive_thread.start()

        self.is_running = True
        if tg_enabled and tg_check.get("valid") and not (self.polling_thread and self.polling_thread.is_alive()):
            self._polling_generation = getattr(self, "_polling_generation", 0) + 1
            self.polling_thread = threading.Thread(target=self.poll_updates, daemon=True)
            self.polling_thread.start()

        active_channels = []
        if tg_enabled and tg_check.get("valid"):
            active_channels.append("Telegram")
        if zalo_enabled and zalo_st.get("connected"):
            active_channels.append("Zalo Web")
        ch_label = " + ".join(active_channels) if active_channels else "Sẵn sàng (chờ kết nối kênh)"
        self.log(f"Bot zLo đã BẬT (Chế độ Tự Động — Kênh: {ch_label}).", "SUCCESS")

        return {
            "status": "started",
            "bot_mode": "auto",
            "channel_mode": ch_mode,
            "running": True,
            "info": tg_check.get("info"),
            "zalo_status": zalo_st,
            "channels": active_channels,
        }

    def stop(self) -> dict:
        """
        Chuyển sang trạng thái TẮT (Treo chờ duyệt):
        - Bot vẫn duy trì nhận tin nhắn để quản lý và hiển thị cho Chủ xem
        - KHÔNG tự động Ok lại cho khách
        - Các tin cược sẽ ở trạng thái Treo và báo tin về cho Chủ bot
        """
        self.config["bot_mode"] = "manual"
        self.save_config()
        self.log("Bot đã TẮT (Chế độ Treo chờ duyệt): Vẫn quản lý tin nhắn nhưng không Ok khách, chờ Chủ bot duyệt.", "WARN")

        # Đảm bảo luồng lắng nghe tin nhắn vẫn chạy để nhận tin nhắn của khách và chủ thầu
        if not self.is_running and self.config.get("bot_token"):
            check = self.check_bot_token()
            if check.get("valid"):
                self._polling_generation = getattr(self, "_polling_generation", 0) + 1
                self.is_running = True
                self.polling_thread = threading.Thread(target=self.poll_updates, daemon=True)
                self.polling_thread.start()

        return {"status": "stopped", "bot_mode": "manual", "running": self.is_running}

    def stop_polling(self) -> dict:
        """Ngắt kết nối hoàn toàn khỏi Telegram (dừng luồng polling)"""
        self.is_running = False
        self._polling_generation = getattr(self, "_polling_generation", 0) + 1
        if self.polling_thread and self.polling_thread.is_alive():
            self.polling_thread.join(timeout=2)
        self.log("Đã ngắt kết nối hoàn toàn khỏi Telegram Bot API.", "INFO")
        return {"status": "offline", "running": False}


# Singleton instance
bot_service = TelegramBotService()
# Chỉ tự động khởi chạy bot nếu có cờ AUTO_START_BOT=true (ví dụ chạy trên Render / Docker)
if os.environ.get("AUTO_START_BOT", "").lower() in ["true", "1"]:
    if bot_service.config.get("bot_token"):
        try:
            bot_service.start()
        except Exception:
            pass
