import os
import re
import urllib.request
from datetime import datetime
from html.parser import HTMLParser

# Default Pricing Config (Khớp với thiết lập trên Web)
DEFAULT_PRICE_CONFIG = {
    "rateDeComm": 82.0,      # Đề giá xác (hoa hồng): 82%
    "rateDePayout": 80.0,    # Đề trúng: 1 ăn 80
    "rateLoCost": 21.65,     # Lô vốn: 21.65k / điểm
    "rateLoPayout": 80.0,    # Lô trúng: 80k / điểm (mỗi nháy)
    "rateXienComm": 65.0,    # Xiên giá xác: 65%
    "rateXien2Payout": 11.0, # Xiên 2: 1 ăn 11
    "rateXien3Payout": 45.0, # Xiên 3: 1 ăn 45
    "rateXien4Payout": 140.0,# Xiên 4: 1 ăn 140
    "rate3CComm": 75.0,      # 3 Càng giá xác: 75%
    "rate3CPayout": 400.0,   # 3 Càng trúng: 1 ăn 400
    "rate3CApMa": 5.0        # 3 Càng áp má: 1 ăn 5
}


class MinhNgocParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.db = None
        self.prizes = []
        self.in_target = False
        self.target_class = None

    def handle_starttag(self, tag, attrs):
        attr_dict = dict(attrs)
        classes = attr_dict.get("class", "").split()
        for c in ["giaidb", "giai1", "giai2", "giai3", "giai4", "giai5", "giai6", "giai7"]:
            if c in classes:
                self.in_target = True
                self.target_class = c
                break

    def handle_endtag(self, tag):
        if tag in ["td", "th", "tr"]:
            self.in_target = False

    def handle_data(self, data):
        if self.in_target:
            nums = re.findall(r"\b\d{2,6}\b", data)
            for n in nums:
                if self.target_class == "giaidb" and not self.db:
                    self.db = n
                self.prizes.append(n)


def fetch_xsmb(date_str: str = None) -> dict:
    """
    Lấy kết quả xổ số Miền Bắc.
    Hỗ trợ cả ngày hôm nay (qua getkqxs/mien-bac.js hoặc lưu trữ) lẫn ngày cụ thể trong quá khứ (minhngoc.net.vn/ket-qua-xo-so/mien-bac/DD-MM-YYYY.html)
    """
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

    # Chuẩn hóa định dạng ngày
    target_date_slash = None
    target_date_dash = None
    is_today = True

    now = datetime.now()
    today_slash = now.strftime("%d/%m/%Y")
    today_dash = now.strftime("%d-%m-%Y")

    if date_str:
        clean_d = str(date_str).strip()
        # Hỗ trợ DD/MM/YYYY, YYYY-MM-DD, DD-MM-YYYY
        if "/" in clean_d:
            pts = clean_d.split("/")
            if len(pts) == 3:
                day, month, year = int(pts[0]), int(pts[1]), int(pts[2])
                target_date_slash = f"{day:02d}/{month:02d}/{year}"
                target_date_dash = f"{day:02d}-{month:02d}-{year}"
            elif len(pts) == 2:
                day, month = int(pts[0]), int(pts[1])
                target_date_slash = f"{day:02d}/{month:02d}/{now.year}"
                target_date_dash = f"{day:02d}-{month:02d}-{now.year}"
        elif "-" in clean_d:
            pts = clean_d.split("-")
            if len(pts) == 3:
                if len(pts[0]) == 4:  # YYYY-MM-DD
                    year, month, day = int(pts[0]), int(pts[1]), int(pts[2])
                else:  # DD-MM-YYYY
                    day, month, year = int(pts[0]), int(pts[1]), int(pts[2])
                target_date_slash = f"{day:02d}/{month:02d}/{year}"
                target_date_dash = f"{day:02d}-{month:02d}-{year}"

        if target_date_dash and target_date_dash != today_dash:
            is_today = False

    if not target_date_slash:
        target_date_slash = today_slash
        target_date_dash = today_dash

    # 1. Nếu là ngày hôm nay, thử lấy từ feed trực tiếp trước (phù hợp lúc đang quay thưởng)
    if is_today:
        try:
            live_url = f"https://www.minhngoc.net.vn/getkqxs/mien-bac.js?t={int(datetime.now().timestamp())}"
            req = urllib.request.Request(live_url, headers=headers)
            with urllib.request.urlopen(req, timeout=8) as resp:
                content = resp.read().decode("utf-8", errors="ignore")

            appends = re.findall(r"\$\(\"#box_kqxs_minhngoc\"\)\.append\('(.*?)'\);", content)
            
            # Tìm riêng chunk chứa bảng giải thưởng (bắt buộc bỏ qua appends[0] chứa select box chọn ngày)
            table_chunk = None
            for app in appends:
                clean_app = app.replace(r"\'", "'").replace(r'\"', '"').replace(r"\/", "/")
                if "giaidb" in clean_app or "bkqtinhmienbac_mini" in clean_app:
                    table_chunk = clean_app
                    break

            if table_chunk:
                # BẮT BUỘC: Ngày phải được lấy từ trong chính bảng kết quả (thẻ <td class="ngay">)
                date_match = re.search(r'class=[\'"]ngay[\'"][^>]*>[\s\S]*?(\d{1,2})[-/](\d{1,2})[-/](\d{4})', table_chunk)
                if not date_match:
                    date_match = re.search(r"(\d{1,2})[-/](\d{1,2})[-/](\d{4})", table_chunk)

                if date_match:
                    d_found = f"{int(date_match.group(1)):02d}/{int(date_match.group(2)):02d}/{int(date_match.group(3))}"
                    # BẮT BUỘC: Ngày in trên bảng kết quả phải khớp đúng ngày hôm nay target_date_slash
                    if d_found == target_date_slash:
                        parser = MinhNgocParser()
                        parser.feed(table_chunk)
                        prizes = parser.prizes
                        if len(prizes) >= 27:
                            db = parser.db or prizes[0]
                            return {
                                "success": True,
                                "date": target_date_slash,
                                "requested_date": target_date_slash,
                                "special_prize": db,
                                "special_last2": db[-2:] if len(db) >= 2 else "",
                                "special_last3": db[-3:] if len(db) >= 3 else "",
                                "prizes": prizes[:27],
                                "all_last2": [p[-2:] for p in prizes[:27] if len(p) >= 2],
                                "is_complete": True,
                                "error": ""
                            }
        except Exception:
            pass

    # 2. Lấy từ trang lưu trữ theo ngày (minhngoc.net.vn/ket-qua-xo-so/mien-bac/DD-MM-YYYY.html)
    try:
        archive_url = f"https://www.minhngoc.net.vn/ket-qua-xo-so/mien-bac/{target_date_dash}.html?t={int(datetime.now().timestamp())}"
        req = urllib.request.Request(archive_url, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as resp:
            final_url = resp.geturl()
            html = resp.read().decode("utf-8", errors="ignore")

        # KIỂM TRA 1: Nếu server Minh Ngọc tự động redirect sang ngày khác (ngày hôm trước khi hôm nay chưa có)
        if target_date_dash not in final_url:
            return {
                "success": False,
                "date": target_date_slash,
                "requested_date": target_date_slash,
                "special_prize": "",
                "special_last2": "",
                "special_last3": "",
                "prizes": [],
                "all_last2": [],
                "is_complete": False,
                "error": f"Chưa có kết quả xổ số ngày {target_date_slash} (đài chưa mở thưởng, máy chủ web trả về ngày cũ). Không được phép lấy kết quả ngày trước để tính toán!"
            }

        boxes = re.findall(r'<div[^>]*class=\"[^\"]*box_kqxs[^\"]*\"[^>]*>.*?(?=<div[^>]*class=\"[^\"]*box_kqxs[^\"]*\"|$)', html, re.DOTALL)
        target_chunk = boxes[0] if boxes else html

        # KIỂM TRA 2: Xác nhận ngày in trong HTML box có đúng là target_date_slash hay không
        date_match = re.search(r'class=[\'"](?:t?ngay)[\'"][^>]*>[\s\S]*?(\d{1,2})[-/](\d{1,2})[-/](\d{4})', target_chunk)
        if not date_match:
            date_match = re.search(r"(\d{1,2})[-/](\d{1,2})[-/](\d{4})", target_chunk)
        if date_match:
            d_found = f"{int(date_match.group(1)):02d}/{int(date_match.group(2)):02d}/{int(date_match.group(3))}"
            if d_found != target_date_slash:
                return {
                    "success": False,
                    "date": target_date_slash,
                    "requested_date": target_date_slash,
                    "special_prize": "",
                    "special_last2": "",
                    "special_last3": "",
                    "prizes": [],
                    "all_last2": [],
                    "is_complete": False,
                    "error": f"Chưa có kết quả xổ số ngày {target_date_slash} (trên web mới chỉ có kết quả ngày cũ {d_found}). Không được dùng kết quả ngày cũ để tính cược!"
                }

        parser = MinhNgocParser()
        parser.feed(target_chunk)
        prizes = parser.prizes
        db = parser.db or (prizes[0] if prizes else "")

        is_complete = len(prizes) >= 27
        valid_prizes = prizes[:27] if is_complete else prizes

        if not valid_prizes or not is_complete:
            return {
                "success": False,
                "date": target_date_slash,
                "requested_date": target_date_slash,
                "special_prize": db,
                "special_last2": db[-2:] if len(db) >= 2 else "",
                "special_last3": db[-3:] if len(db) >= 3 else "",
                "prizes": valid_prizes,
                "all_last2": [p[-2:] for p in valid_prizes if len(p) >= 2],
                "is_complete": False,
                "error": f"Chưa có đầy đủ 27 giải KQXS ngày {target_date_slash} (đang quay hoặc chưa mở thưởng)."
            }

        return {
            "success": True,
            "date": target_date_slash,
            "requested_date": target_date_slash,
            "special_prize": db,
            "special_last2": db[-2:] if len(db) >= 2 else "",
            "special_last3": db[-3:] if len(db) >= 3 else "",
            "prizes": valid_prizes,
            "all_last2": [p[-2:] for p in valid_prizes if len(p) >= 2],
            "is_complete": True,
            "error": ""
        }
    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "date": target_date_slash,
            "special_prize": "",
            "special_last2": "",
            "special_last3": "",
            "prizes": [],
            "all_last2": [],
            "is_complete": False
        }


def format_xsmb_message(kq: dict) -> str:
    if not kq.get("success"):
        return f"⚠️ <b>Chưa lấy được KQXS:</b> {kq.get('error', 'Lỗi không xác định')}"

    db = kq.get("special_prize", "Đang cập nhật...")
    de = kq.get("special_last2", "--")
    c3 = kq.get("special_last3", "---")
    date_str = kq.get("date", datetime.now().strftime("%d/%m"))
    count = len(kq.get("prizes", []))

    status = "✅ Đủ 27 giải" if kq.get("is_complete") else f"⏳ Đang quay ({count}/27 giải)"

    lines = [
        f"🎯 <b>KẾT QUẢ XỔ SỐ MIỀN BẮC - {date_str}</b>",
        f"<i>Trạng thái: {status}</i>",
        "━━━━━━━━━━━━━━━━━━",
        f"👑 <b>Giải Đặc Biệt:</b> <code>{db}</code>",
        f"🔴 <b>ĐỀ (2 số cuối):</b> <b>{de}</b>",
        f"🟣 <b>3 CÀNG:</b> <b>{c3}</b>",
        "━━━━━━━━━━━━━━━━━━",
        "🔵 <b>Lô 2 số (27 giải):</b>"
    ]

    all_lotto = kq.get("all_last2", [])
    chunks = [all_lotto[i:i + 5] for i in range(0, len(all_lotto), 5)]
    for chunk in chunks:
        lines.append("  " + " - ".join(chunk))

    return "\n".join(lines)


def _load_vietnamese_font(size: int, bold: bool = False):
    """Tải font hỗ trợ tiếng Việt trên cả Windows và Linux (Render/Docker)."""
    from PIL import ImageFont

    candidates = (
        [
            "C:/Windows/Fonts/arialbd.ttf",
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/tahomabd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "arialbd.ttf",
            "DejaVuSans-Bold.ttf",
        ]
        if bold
        else [
            "C:/Windows/Fonts/arial.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/tahoma.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "arial.ttf",
            "DejaVuSans.ttf",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _format_vietnamese_date_header(date_str: str) -> str:
    """Chuyển '08/12/2026' -> 'Thứ ba ngày 08-12-2026'."""
    weekdays = ["Thứ hai", "Thứ ba", "Thứ tư", "Thứ năm", "Thứ sáu", "Thứ bảy", "Chủ nhật"]
    clean = str(date_str or "").strip().replace("/", "-")
    dt = None
    for fmt in ("%d-%m-%Y", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(clean, fmt)
            break
        except ValueError:
            continue
    if dt:
        return f"{weekdays[dt.weekday()]} ngày {dt.strftime('%d-%m-%Y')}"
    return f"Kết quả XSMB ngày {clean}" if clean else "Kết quả XSMB"


def render_xsmb_image(kq: dict) -> bytes:
    """Tạo ảnh PNG bảng kết quả XSMB 27 giải kèm bảng Đầu - Lô tô (giống mẫu truyền thống).
    Trả về bytes PNG, hoặc b'' nếu thiếu thư viện Pillow / dữ liệu không hợp lệ.
    """
    if not kq or not kq.get("success"):
        return b""
    try:
        from io import BytesIO
        from PIL import Image, ImageDraw
    except Exception:
        return b""

    prizes_raw = kq.get("prizes") or []
    if isinstance(prizes_raw, dict):
        # Phòng trường hợp dữ liệu dạng dict theo tên giải
        flat = []
        for key in ("ĐB", "G1", "G2", "G3", "G4", "G5", "G6", "G7"):
            vals = prizes_raw.get(key) or []
            if isinstance(vals, list):
                flat.extend(str(x) for x in vals)
        prizes = flat
    else:
        prizes = [str(x) for x in prizes_raw]

    if len(prizes) < 27:
        prizes = prizes + [""] * (27 - len(prizes))

    db_val = str(kq.get("special_prize") or prizes[0] or "")
    de_last2 = str(kq.get("special_last2") or (db_val[-2:] if len(db_val) >= 2 else ""))
    all_last2 = [str(x).zfill(2) for x in (kq.get("all_last2") or [p[-2:] for p in prizes[:27] if len(p) >= 2])]

    # Cấu trúc bảng trái: (label, list_of_rows_of_numbers, row_height, is_special)
    left_sections = [
        ("Đặc biệt", [[db_val]], 64, True),
        ("Giải nhất", [[prizes[1]]], 44, False),
        ("Giải nhì", [prizes[2:4]], 44, False),
        ("Giải ba", [prizes[4:7], prizes[7:10]], 42, False),
        ("Giải tư", [prizes[10:14]], 44, False),
        ("Giải năm", [prizes[14:17], prizes[17:20]], 42, False),
        ("Giải sáu", [prizes[20:23]], 44, False),
        ("Giải bảy", [prizes[23:27]], 44, False),
    ]

    # Kích thước tổng thể
    margin = 16
    gap = 24
    left_label_w = 132
    left_val_w = 468
    left_w = left_label_w + left_val_w  # 600
    header_h = 46

    left_body_h = sum(len(rows) * rh for _, rows, rh, _ in left_sections)
    left_h = header_h + left_body_h

    right_col0_w = 84
    right_col1_w = 296
    right_w = right_col0_w + right_col1_w  # 380
    right_header_h = 46
    right_row_h = max(40, (left_h - right_header_h) // 10)
    right_h = right_header_h + right_row_h * 10

    canvas_w = margin * 2 + left_w + gap + right_w
    canvas_h = margin * 2 + max(left_h, right_h)

    img = Image.new("RGB", (canvas_w, canvas_h), "#FFFFFF")
    draw = ImageDraw.Draw(img)

    # Fonts
    f_header = _load_vietnamese_font(20, bold=False)
    f_label = _load_vietnamese_font(19, bold=False)
    f_db = _load_vietnamese_font(40, bold=True)
    f_num = _load_vietnamese_font(25, bold=True)
    f_r_header = _load_vietnamese_font(20, bold=False)
    f_dau = _load_vietnamese_font(22, bold=True)
    f_loto = _load_vietnamese_font(21, bold=True)

    c_outer = "#777777"
    c_grid = "#CCCCCC"
    c_text = "#1A1A1A"
    c_red = "#E60000"
    c_darkred = "#A00000"

    def draw_centered(box, text, font, fill):
        x0, y0, x1, y1 = box
        bbox = draw.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        tx = x0 + (x1 - x0 - tw) / 2 - bbox[0]
        ty = y0 + (y1 - y0 - th) / 2 - bbox[1]
        draw.text((tx, ty), text, font=font, fill=fill)

    # ================= BẢNG TRÁI (27 GIẢI) =================
    lx0, ly0 = margin, margin
    lx1, ly1 = lx0 + left_w, ly0 + left_h

    # Header ngày
    header_text = _format_vietnamese_date_header(kq.get("date", ""))
    draw_centered((lx0, ly0, lx1, ly0 + header_h), header_text, f_header, c_text)
    draw.line([(lx0, ly0 + header_h), (lx1, ly0 + header_h)], fill=c_grid, width=1)

    # Đường dọc ngăn cột tên giải & cột số
    draw.line([(lx0 + left_label_w, ly0 + header_h), (lx0 + left_label_w, ly1)], fill=c_grid, width=1)

    cur_y = ly0 + header_h
    for sec_idx, (label, rows, rh, is_special) in enumerate(left_sections):
        sec_h = len(rows) * rh
        label_color = c_red if is_special else c_text
        draw_centered((lx0, cur_y, lx0 + left_label_w, cur_y + sec_h), label, f_label, label_color)

        for r_idx, row_vals in enumerate(rows):
            ry0 = cur_y + r_idx * rh
            ry1 = ry0 + rh
            cols = max(1, len(row_vals))
            col_w = left_val_w / cols
            for c_idx, val in enumerate(row_vals):
                cx0 = lx0 + left_label_w + c_idx * col_w
                cx1 = cx0 + col_w
                if c_idx > 0:
                    draw.line([(cx0, ry0), (cx0, ry1)], fill=c_grid, width=1)
                font_use = f_db if is_special else f_num
                color_use = c_red if is_special else c_text
                draw_centered((cx0, ry0, cx1, ry1), str(val), font_use, color_use)
            if r_idx < len(rows) - 1:
                draw.line([(lx0 + left_label_w, ry1), (lx1, ry1)], fill=c_grid, width=1)

        cur_y += sec_h
        if sec_idx < len(left_sections) - 1:
            draw.line([(lx0, cur_y), (lx1, cur_y)], fill=c_grid, width=1)

    # Viền ngoài bảng trái
    draw.rectangle([lx0, ly0, lx1, ly1], outline=c_outer, width=3)

    # ================= BẢNG PHẢI (ĐẦU - LÔ TÔ) =================
    rx0 = lx1 + gap
    ry0 = margin
    rx1 = rx0 + right_w
    ry1 = ry0 + right_h

    # Header Đầu | Lô tô
    draw_centered((rx0, ry0, rx0 + right_col0_w, ry0 + right_header_h), "Đầu", f_r_header, c_darkred)
    # Lô tô căn trái có padding
    bbox_lt = draw.textbbox((0, 0), "Lô tô", font=f_r_header)
    lt_ty = ry0 + (right_header_h - (bbox_lt[3] - bbox_lt[1])) / 2 - bbox_lt[1]
    draw.text((rx0 + right_col0_w + 14, lt_ty), "Lô tô", font=f_r_header, fill=c_darkred)

    draw.line([(rx0, ry0 + right_header_h), (rx1, ry0 + right_header_h)], fill=c_grid, width=1)
    draw.line([(rx0 + right_col0_w, ry0), (rx0 + right_col0_w, ry1)], fill=c_grid, width=1)

    # Gom nhóm theo đầu 0..9, sắp xếp tăng dần
    heads = {str(d): [] for d in range(10)}
    for num in all_last2:
        if len(num) >= 2 and num[0] in heads:
            heads[num[0]].append(num[-2:])
    for d in heads:
        heads[d].sort()

    for d_idx in range(10):
        d_str = str(d_idx)
        row_y0 = ry0 + right_header_h + d_idx * right_row_h
        row_y1 = row_y0 + right_row_h
        draw_centered((rx0, row_y0, rx0 + right_col0_w, row_y1), d_str, f_dau, c_darkred)

        nums = heads[d_str]
        if nums:
            # Tính vị trí y chuẩn cho dòng số
            sample_bb = draw.textbbox((0, 0), "08;", font=f_loto)
            text_y = row_y0 + (right_row_h - (sample_bb[3] - sample_bb[1])) / 2 - sample_bb[1]
            cur_x = rx0 + right_col0_w + 14
            for n_idx, num in enumerate(nums):
                is_de = bool(de_last2 and num == de_last2)
                # Vẽ số (đỏ nếu là Đề)
                draw.text((cur_x, text_y), num, font=f_loto, fill=(c_red if is_de else c_text))
                cur_x += draw.textlength(num, font=f_loto)
                sep = "; " if n_idx < len(nums) - 1 else ";"
                draw.text((cur_x, text_y), sep, font=f_loto, fill=c_text)
                cur_x += draw.textlength(sep, font=f_loto)

        if d_idx < 9:
            draw.line([(rx0, row_y1), (rx1, row_y1)], fill=c_grid, width=1)

    # Viền ngoài bảng phải
    draw.rectangle([rx0, ry0, rx1, ry1], outline=c_outer, width=3)

    buf = BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def parse_rate_item(cfg_dict: dict) -> dict:
    """Chuẩn hóa giá trị tỷ lệ giá (hỗ trợ cả dạng thô từ Web như 2165đ lẫn 21.65k)"""
    c = cfg_dict or {}
    lo_cost = float(c.get("rateLoCost", 21.65))
    if lo_cost > 100:  # Ví dụ web nhập 2165đ -> đổi ra 21.65k
        lo_cost = lo_cost / 100.0
    return {
        "de_comm": float(c.get("rateDeComm", 82.0)) / 100.0,
        "de_payout": float(c.get("rateDePayout", 80.0)),
        "lo_cost": lo_cost,
        "lo_payout": float(c.get("rateLoPayout", 80.0)),
        "xien_comm": float(c.get("rateXienComm", 65.0)) / 100.0,
        "x2_payout": float(c.get("rateXien2Payout", 11.0)),
        "x3_payout": float(c.get("rateXien3Payout", 45.0)),
        "x4_payout": float(c.get("rateXien4Payout", 140.0)),
        "c3_comm": float(c.get("rate3CComm", 75.0)) / 100.0,
        "c3_payout": float(c.get("rate3CPayout", 400.0)),
        "c3_apma": float(c.get("rate3CApMa", 5.0)),
    }


def format_price_config_summary(price_config: dict = None) -> str:
    """Tạo bảng báo cáo hiển thị cấu hình giá thầu & giá chuyển"""
    cfg = price_config or DEFAULT_PRICE_CONFIG
    thau_raw = cfg.get("thau") if isinstance(cfg.get("thau"), dict) else cfg
    chuyen_raw = cfg.get("chuyen") if isinstance(cfg.get("chuyen"), dict) else cfg

    t = parse_rate_item(thau_raw)
    c = parse_rate_item(chuyen_raw)

    lines = [
        "⚙️ <b>CẤU HÌNH BẢNG GIÁ & HOA HỒNG:</b>",
        "━━━━━━━━━━━━━━━━━━",
        "📊 <b>1. BẢNG THẦU (Nhận của khách):</b>",
        f"• Đề: Giá xác <b>{t['de_comm']*100:.1f}%</b>, Trúng 1 ăn <b>{t['de_payout']:g}</b>",
        f"• Lô: Vốn <b>{t['lo_cost']:g}k/đ</b> ({t['lo_cost']*1000:g}đ), Thưởng <b>{t['lo_payout']:g}k/đ</b>",
        f"• 3 Càng: Giá xác <b>{t['c3_comm']*100:.1f}%</b>, Trúng 1 ăn <b>{t['c3_payout']:g}</b>",
        f"• Xiên: Giá xác <b>{t['xien_comm']*100:.1f}%</b> (X2: 1 ăn {t['x2_payout']:g}, X3: 1 ăn {t['x3_payout']:g}, X4: 1 ăn {t['x4_payout']:g})",
        "",
        "🔄 <b>2. BẢNG CHUYỂN (Bắn thầu trên):</b>",
        f"• Đề: Giá xác <b>{c['de_comm']*100:.1f}%</b>, Trúng 1 ăn <b>{c['de_payout']:g}</b>",
        f"• Lô: Vốn <b>{c['lo_cost']:g}k/đ</b> ({c['lo_cost']*1000:g}đ), Thưởng <b>{c['lo_payout']:g}k/đ</b>",
        f"• 3 Càng: Giá xác <b>{c['c3_comm']*100:.1f}%</b>, Trúng 1 ăn <b>{c['c3_payout']:g}</b>",
        f"• Xiên: Giá xác <b>{c['xien_comm']*100:.1f}%</b> (X2: 1 ăn {c['x2_payout']:g}, X3: 1 ăn {c['x3_payout']:g}, X4: 1 ăn {c['x4_payout']:g})",
        "━━━━━━━━━━━━━━━━━━",
        "📝 <b>ĐỂ SỬA BẢNG GIÁ TRÊN TELEGRAM:</b>",
        "• <b>Giá Thầu:</b> <code>/giathau &lt;món&gt; &lt;giá&gt;</code>",
        "  - Đề: <code>/giathau de 82 80</code> <i>(Xác 82%, trúng 80)</i>",
        "  - Lô: <code>/giathau lo 21.65 80</code> <i>(Vốn 21.65k, trúng 80)</i>",
        "  - 3C: <code>/giathau 3c 75 400</code> <i>(Xác 75%, trúng 400)</i>",
        "  - Xiên: <code>/giathau xien 65</code> <i>(Xác 65%)</i>",
        "• <b>Giá Chuyển:</b> <code>/giachuyen &lt;món&gt; &lt;giá&gt;</code>",
        "  - Đề: <code>/giachuyen de 80 80</code>",
        "  - Lô: <code>/giachuyen lo 21.6 80</code>",
        "  - 3C: <code>/giachuyen 3c 70 400</code>",
        "  - Xiên: <code>/giachuyen xien 62</code>"
    ]
    return "\n".join(lines)


def format_retain_config_summary(config: dict) -> str:
    """Tạo bảng báo cáo hiển thị cấu hình Cân chuyển & Mức giữ lại"""
    r = config.get("retain_config", {})
    r_type = r.get("retain_type", "percentage")
    if r_type == "percentage":
        type_str = "Phần trăm (%)"
        unit_de = unit_lo = unit_3c = unit_x = "%"
    elif r_type == "de_money_lo_percent":
        type_str = "Đề tiền (k) - Lô %"
        unit_de = unit_3c = unit_x = "k"
        unit_lo = "%"
    elif r_type == "de_percent_lo_money":
        type_str = "Đề % - Lô tiền (đ)"
        unit_de = unit_3c = unit_x = "%"
        unit_lo = "đ"
    else:
        type_str = "Số tiền (k / đ)"
        unit_de = unit_3c = unit_x = "k"
        unit_lo = "đ"

    de_val = r.get("retain_de", 0)
    lo_val = r.get("retain_lo", 0)
    c3_val = r.get("retain_3c", 0)
    x_val = r.get("retain_x", 0)

    mode = config.get("mode", "instant")
    mode_str = "Tức thì (cược thừa bắn ngay)" if mode == "instant" else "Gom bảng (chờ lệnh mới bắn)"
    recipient = config.get("target_recipient", "(Chưa cài đặt)")
    clean_h = config.get("cleanup_after_hours", 24)
    auto_reply = "Bật" if config.get("auto_reply_client", True) else "Tắt"
    auto_fwd = "Bật" if config.get("auto_forward_excess", True) else "Tắt"

    use_branch = bool(r.get("retain_use_branch", False))
    b_de = r.get("branch_de", 0)
    b_lo = r.get("branch_lo", 0)
    b_3c = r.get("branch_3c", 0)
    b_x = r.get("branch_x", 0)
    branch_title = "Mức trần Tối Đa (k/đ)" if is_pct else "Mức định mức Nhánh"
    branch_val_str = f"BẬT (Đề: {b_de:g}k, Lô: {b_lo:g}đ, 3C: {b_3c:g}k, X: {b_x:g}k)" if use_branch else "TẮT"

    is_fwd_on = config.get("auto_forward_excess", True)
    fwd_status_str = "🟢 <b>BẬT (Đang hoạt động)</b>" if is_fwd_on else "🔴 <b>TẮT (Đang tạm dừng)</b>"

    lines = [
        "⚙️ <b>CẤU HÌNH CÂN CHUYỂN & MỨC GIỮ LẠI:</b>",
        "━━━━━━━━━━━━━━━━━━",
        f"• <b>Chức năng Cân Chuyển:</b> {fwd_status_str}",
        f"• <b>Hình thức giữ:</b> <code>{'Phần trăm (%)' if is_pct else 'Tiền mặt (k/đ)'}</code>",
        f"• <b>Giữ Đề:</b> <code>{de_val:g}{unit_de}</code>",
        f"• <b>Giữ Lô:</b> <code>{lo_val:g}{unit_lo}</code>",
        f"• <b>Giữ 3 Càng:</b> <code>{c3_val:g}{unit_3c}</code>",
        f"• <b>Giữ Xiên:</b> <code>{x_val:g}{unit_x}</code>",
        f"• <b>{branch_title}:</b> <code>{branch_val_str}</code>",
        f"• <b>Người nhận cược thừa:</b> <code>{recipient}</code>",
        f"• <b>Chế độ chuyển:</b> {mode_str}",
        f"• <b>Tự động xác nhận:</b> {auto_reply} | <b>Tự động bắn:</b> {auto_fwd}",
        f"• <b>Tự động xóa vết:</b> {clean_h:g} giờ",
        "━━━━━━━━━━━━━━━━━━",
        "📝 <b>ĐỂ SỬA THIẾT LẬP CÂN CHUYỂN TRÊN TELEGRAM:</b>",
        "• <b>Bật / Tắt Cân Chuyển:</b>",
        "  <code>/canchuyen bat</code> hoặc <code>/canchuyen tat</code>",
        "  <i>(Hoặc dùng: <code>/chuyen bat</code> / <code>/chuyen tat</code>)</i>",
        "• <b>Đặt theo Tiền:</b>",
        "  <code>/giulai tien &lt;đề&gt; &lt;lô&gt; &lt;3c&gt; &lt;xiên&gt;</code>",
        "  <i>(Ví dụ: <code>/giulai tien 20 5 0 0</code>)</i>",
        "• <b>Đặt theo Phần trăm:</b>",
        "  <code>/giulai % &lt;đề&gt; &lt;lô&gt; &lt;3c&gt; &lt;xiên&gt;</code>",
        "  <i>(Ví dụ: <code>/giulai % 50 50 0 0</code>)</i>",
        "• <b>Cài đặt Mức trần Tối đa (k/đ) khi giữ %:</b>",
        "  <code>/toida &lt;đề&gt; &lt;lô&gt; &lt;3c&gt; &lt;xiên&gt;</code>",
        "  <i>(Ví dụ: <code>/toida 20 5 0 0</code> hoặc <code>/toida tat</code> / <code>/toida bat</code>)</i>",
        "• <b>Sửa từng món riêng lẻ:</b>",
        "  <code>/giulai de 30k</code> hoặc <code>/giulai de 50%</code>",
        "  <code>/giulai lo 10d</code> hoặc <code>/giulai lo 40%</code>",
        "  <code>/giulai 3c 10k</code> hoặc <code>/giulai x 20k</code>",
        "• <b>Đổi người nhận cược thừa:</b>",
        "  <code>/chuyensang &lt;chat_id hoặc @username&gt;</code>",
        "• <b>Đổi chế độ chuyển:</b> <code>/chedo tucthi</code> hoặc <code>/chedo gomban</code>",
        "• <b>Đổi giờ xóa vết cược:</b> <code>/timer &lt;giờ&gt;</code>"
    ]
    return "\n".join(lines)


def calculate_board_accounting(balancer, kqxs: dict, price_config: dict = None) -> dict:
    cfg = price_config or DEFAULT_PRICE_CONFIG

    thau_raw = cfg.get("thau") if isinstance(cfg.get("thau"), dict) else cfg
    chuyen_raw = cfg.get("chuyen") if isinstance(cfg.get("chuyen"), dict) else cfg

    t = parse_rate_item(thau_raw)
    c = parse_rate_item(chuyen_raw)

    special_last2 = kqxs.get("special_last2", "")
    special_last3 = kqxs.get("special_last3", "")
    all_last2 = kqxs.get("all_last2", [])

    de_sums = balancer.de_sums
    lo_sums = balancer.lo_sums
    bacang_sums = balancer.bacang_sums
    xien_bets = balancer.xien_bets

    # 1. BẢNG THẦU (Áp dụng giá Thầu)
    thau_de_xac = sum(de_sums.values())
    thau_de_von = thau_de_xac * t["de_comm"]
    thau_de_win_xac = de_sums.get(special_last2, 0) if special_last2 else 0
    thau_de_trung = thau_de_win_xac * t["de_payout"]
    thau_de_net = thau_de_von - thau_de_trung

    thau_lo_xac = sum(lo_sums.values())
    thau_lo_von = thau_lo_xac * t["lo_cost"]
    thau_lo_win_xac = 0
    if all_last2:
        for num, amt in lo_sums.items():
            hits = all_last2.count(num)
            if hits > 0:
                thau_lo_win_xac += hits * amt
    thau_lo_trung = thau_lo_win_xac * t["lo_payout"]
    thau_lo_net = thau_lo_von - thau_lo_trung

    thau_3c_xac = sum(bacang_sums.values())
    thau_3c_von = thau_3c_xac * t["c3_comm"]
    thau_3c_win_xac = 0
    thau_3c_trung = 0
    if special_last3:
        for num, amt in bacang_sums.items():
            if num == special_last3:
                thau_3c_win_xac += amt
                thau_3c_trung += amt * t["c3_payout"]
            elif special_last2 and num[-2:] == special_last2:
                thau_3c_win_xac += amt
                thau_3c_trung += amt * t["c3_apma"]
    thau_3c_net = thau_3c_von - thau_3c_trung

    thau_xien_xac = sum(b.get("amount", 0) for b in xien_bets)
    thau_xien_von = thau_xien_xac * t["xien_comm"]
    thau_xien_win_xac = 0
    thau_xien_trung = 0
    if all_last2:
        for b in xien_bets:
            nums = b.get("numbers", [])
            amt = b.get("amount", 0)
            if all(n in all_last2 for n in nums):
                thau_xien_win_xac += amt
                size = len(nums)
                win_rate = t["x2_payout"] if size == 2 else (t["x3_payout"] if size == 3 else t["x4_payout"])
                thau_xien_trung += amt * win_rate
    thau_xien_net = thau_xien_von - thau_xien_trung

    thau_total_von = thau_de_von + thau_lo_von + thau_3c_von + thau_xien_von
    thau_total_trung = thau_de_trung + thau_lo_trung + thau_3c_trung + thau_xien_trung
    thau_total_net = thau_total_von - thau_total_trung

    thau = {
        "deXac": thau_de_xac, "deVon": thau_de_von, "deWinXac": thau_de_win_xac, "deTrung": thau_de_trung, "deNet": thau_de_net,
        "loXac": thau_lo_xac, "loVon": thau_lo_von, "loWinXac": thau_lo_win_xac, "loTrung": thau_lo_trung, "loNet": thau_lo_net,
        "baCangXac": thau_3c_xac, "baCangVon": thau_3c_von, "baCangWinXac": thau_3c_win_xac, "baCangTrung": thau_3c_trung, "baCangNet": thau_3c_net,
        "xienXac": thau_xien_xac, "xienVon": thau_xien_von, "xienWinXac": thau_xien_win_xac, "xienTrung": thau_xien_trung, "xienNet": thau_xien_net,
        "totalVon": thau_total_von, "totalTrung": thau_total_trung, "totalNet": thau_total_net
    }

    # 2. BẢNG CHUYỂN (Áp dụng giá Chuyển)
    chuyen_de = balancer.cumulative_de_transfers
    chuyen_lo = balancer.cumulative_lo_transfers
    chuyen_3c = balancer.cumulative_bacang_transfers
    chuyen_xien = balancer.cumulative_xien_transfers

    chuyen_de_xac = sum(chuyen_de.values())
    chuyen_de_von = chuyen_de_xac * c["de_comm"]
    chuyen_de_win_xac = chuyen_de.get(special_last2, 0) if special_last2 else 0
    chuyen_de_trung = chuyen_de_win_xac * c["de_payout"]
    chuyen_de_net = chuyen_de_von - chuyen_de_trung

    chuyen_lo_xac = sum(chuyen_lo.values())
    chuyen_lo_von = chuyen_lo_xac * c["lo_cost"]
    chuyen_lo_win_xac = 0
    if all_last2:
        for num, amt in chuyen_lo.items():
            hits = all_last2.count(num)
            if hits > 0:
                chuyen_lo_win_xac += hits * amt
    chuyen_lo_trung = chuyen_lo_win_xac * c["lo_payout"]
    chuyen_lo_net = chuyen_lo_von - chuyen_lo_trung

    chuyen_3c_xac = sum(chuyen_3c.values())
    chuyen_3c_von = chuyen_3c_xac * c["c3_comm"]
    chuyen_3c_win_xac = 0
    chuyen_3c_trung = 0
    if special_last3:
        for num, amt in chuyen_3c.items():
            if num == special_last3:
                chuyen_3c_win_xac += amt
                chuyen_3c_trung += amt * c["c3_payout"]
            elif special_last2 and num[-2:] == special_last2:
                chuyen_3c_win_xac += amt
                chuyen_3c_trung += amt * c["c3_apma"]
    chuyen_3c_net = chuyen_3c_von - chuyen_3c_trung

    chuyen_xien_xac = 0
    chuyen_xien_von = 0
    chuyen_xien_win_xac = 0
    chuyen_xien_trung = 0
    for idx_str, amt in chuyen_xien.items():
        try:
            idx = int(idx_str)
            bet = xien_bets[idx]
            nums = bet.get("numbers", [])
            chuyen_xien_xac += amt
            chuyen_xien_von += amt * c["xien_comm"]
            if all_last2 and all(n in all_last2 for n in nums):
                chuyen_xien_win_xac += amt
                size = len(nums)
                win_rate = c["x2_payout"] if size == 2 else (c["x3_payout"] if size == 3 else c["x4_payout"])
                chuyen_xien_trung += amt * win_rate
        except Exception:
            pass
    chuyen_xien_net = chuyen_xien_von - chuyen_xien_trung

    chuyen_total_von = chuyen_de_von + chuyen_lo_von + chuyen_3c_von + chuyen_xien_von
    chuyen_total_trung = chuyen_de_trung + chuyen_lo_trung + chuyen_3c_trung + chuyen_xien_trung
    chuyen_total_net = chuyen_total_von - chuyen_total_trung

    chuyen = {
        "deXac": chuyen_de_xac, "deVon": chuyen_de_von, "deWinXac": chuyen_de_win_xac, "deTrung": chuyen_de_trung, "deNet": chuyen_de_net,
        "loXac": chuyen_lo_xac, "loVon": chuyen_lo_von, "loWinXac": chuyen_lo_win_xac, "loTrung": chuyen_lo_trung, "loNet": chuyen_lo_net,
        "baCangXac": chuyen_3c_xac, "baCangVon": chuyen_3c_von, "baCangWinXac": chuyen_3c_win_xac, "baCangTrung": chuyen_3c_trung, "baCangNet": chuyen_3c_net,
        "xienXac": chuyen_xien_xac, "xienVon": chuyen_xien_von, "xienWinXac": chuyen_xien_win_xac, "xienTrung": chuyen_xien_trung, "xienNet": chuyen_xien_net,
        "totalVon": chuyen_total_von, "totalTrung": chuyen_total_trung, "totalNet": chuyen_total_net
    }

    giulai = {
        "deXac": max(0.0, thau["deXac"] - chuyen["deXac"]),
        "deVon": thau["deVon"] - chuyen["deVon"],
        "deWinXac": max(0.0, thau["deWinXac"] - chuyen["deWinXac"]),
        "deTrung": thau["deTrung"] - chuyen["deTrung"],
        "deNet": thau["deNet"] - chuyen["deNet"],

        "loXac": max(0.0, thau["loXac"] - chuyen["loXac"]),
        "loVon": thau["loVon"] - chuyen["loVon"],
        "loWinXac": max(0.0, thau["loWinXac"] - chuyen["loWinXac"]),
        "loTrung": thau["loTrung"] - chuyen["loTrung"],
        "loNet": thau["loNet"] - chuyen["loNet"],

        "baCangXac": max(0.0, thau["baCangXac"] - chuyen["baCangXac"]),
        "baCangVon": thau["baCangVon"] - chuyen["baCangVon"],
        "baCangWinXac": max(0.0, thau["baCangWinXac"] - chuyen["baCangWinXac"]),
        "baCangTrung": thau["baCangTrung"] - chuyen["baCangTrung"],
        "baCangNet": thau["baCangNet"] - chuyen["baCangNet"],

        "xienXac": max(0.0, thau["xienXac"] - chuyen["xienXac"]),
        "xienVon": thau["xienVon"] - chuyen["xienVon"],
        "xienWinXac": max(0.0, thau["xienWinXac"] - chuyen["xienWinXac"]),
        "xienTrung": thau["xienTrung"] - chuyen["xienTrung"],
        "xienNet": thau["xienNet"] - chuyen["xienNet"],

        "totalVon": thau["totalVon"] - chuyen["totalVon"],
        "totalTrung": thau["totalTrung"] - chuyen["totalTrung"],
        "totalNet": thau["totalNet"] - chuyen["totalNet"]
    }

    return {
        "thau": thau,
        "chuyen": chuyen,
        "giulai": giulai,
        "date": kqxs.get("date", datetime.now().strftime("%d/%m"))
    }


def format_accounting_report(report_data: dict, tab: str = "thau") -> str:
    """
    Định dạng tin nhắn báo cáo chốt tiền theo chuẩn tiếng Việt có dấu:
    ngày 08/09:
    Đề 5.770(60)= 278
    Lô 280(20)= 4.532
    Khách bù: 4.810 (hoặc Thầu bù / Nộp / Lấy về / Lời / Lỗ)
    trong ngoặc là xác trúng
    """
    import re
    data = report_data.get(tab, {})
    raw_date = report_data.get("date", "")
    day, month = "", ""
    if raw_date:
        m_ymd = re.search(r"(\d{4})[/\-](\d{1,2})[/\-](\d{1,2})", raw_date)
        m_dmy = re.search(r"(\d{1,2})[/\-](\d{1,2})(?:[/\-](\d{2,4}))?", raw_date)
        if m_ymd:
            day, month = m_ymd.group(3).zfill(2), m_ymd.group(2).zfill(2)
        elif m_dmy:
            day, month = m_dmy.group(1).zfill(2), m_dmy.group(2).zfill(2)
    if not day or not month:
        now = datetime.now()
        day, month = f"{now.day:02d}", f"{now.month:02d}"

    lines = [f"ngày {day}/{month}:"]

    def fmt_num(val):
        return f"{round(val):,}".replace(",", ".")

    def fmt_net(val):
        n = round(val)
        formatted = f"{abs(n):,}".replace(",", ".")
        return f"-{formatted}" if n < 0 else formatted

    if data.get("deXac", 0) > 0:
        win_xac = data.get("deWinXac", 0)
        net_val = data.get("deNet", 0)
        lines.append(f"Đề {fmt_num(data['deXac'])}({fmt_num(win_xac)})= {fmt_net(net_val)}")

    if data.get("loXac", 0) > 0:
        win_xac = data.get("loWinXac", 0)
        net_val = data.get("loNet", 0)
        lines.append(f"Lô {fmt_num(data['loXac'])}({fmt_num(win_xac)})= {fmt_net(net_val)}")

    if data.get("baCangXac", 0) > 0:
        win_xac = data.get("baCangWinXac", 0)
        net_val = data.get("baCangNet", 0)
        lines.append(f"3C {fmt_num(data['baCangXac'])}({fmt_num(win_xac)})= {fmt_net(net_val)}")

    if data.get("xienXac", 0) > 0:
        win_xac = data.get("xienWinXac", 0)
        net_val = data.get("xienNet", 0)
        lines.append(f"Xiên {fmt_num(data['xienXac'])}({fmt_num(win_xac)})= {fmt_net(net_val)}")

    net_val = data.get("totalNet", 0)
    net_val_abs = fmt_num(abs(net_val))

    if tab == "thau":
        net_label = "Khách bù" if net_val >= 0 else "Thầu bù"
    elif tab == "chuyen":
        net_label = "Nộp" if net_val >= 0 else "Lấy về"
    else:
        net_label = "Lời" if net_val >= 0 else "Lỗ"

    lines.append(f"{net_label}: {net_val_abs}")
    return "\n".join(lines)


def calculate_single_client_accounting(client_bets: dict, kqxs: dict, price_config: dict = None) -> dict:
    """
    Tính toán chi tiết tài chính cho riêng một khách cược theo giá Thầu (bảng nhận của khách).
    client_bets: dict chứa:
      'de': {num: amt}
      'lo': {num: amt}
      'bacang': {num: amt}
      'xien': [{'numbers': [...], 'amount': ...}]
    """
    cfg = price_config or DEFAULT_PRICE_CONFIG
    thau_raw = cfg.get("thau") if isinstance(cfg.get("thau"), dict) else cfg
    t = parse_rate_item(thau_raw)

    special_last2 = kqxs.get("special_last2", "")
    special_last3 = kqxs.get("special_last3", "")
    all_last2 = kqxs.get("all_last2", [])

    de_sums = client_bets.get("de", {})
    lo_sums = client_bets.get("lo", {})
    bacang_sums = client_bets.get("bacang", {})
    xien_bets = client_bets.get("xien", [])

    de_xac = sum(de_sums.values())
    de_von = de_xac * t["de_comm"]
    de_win_xac = de_sums.get(special_last2, 0) if special_last2 else 0
    de_trung = de_win_xac * t["de_payout"]
    de_net = de_von - de_trung

    lo_xac = sum(lo_sums.values())
    lo_von = lo_xac * t["lo_cost"]
    lo_win_xac = 0
    if all_last2:
        for num, amt in lo_sums.items():
            hits = all_last2.count(num)
            if hits > 0:
                lo_win_xac += hits * amt
    lo_trung = lo_win_xac * t["lo_payout"]
    lo_net = lo_von - lo_trung

    c3_xac = sum(bacang_sums.values())
    c3_von = c3_xac * t["c3_comm"]
    c3_win_xac = 0
    c3_trung = 0
    if special_last3:
        for num, amt in bacang_sums.items():
            if num == special_last3:
                c3_win_xac += amt
                c3_trung += amt * t["c3_payout"]
            elif special_last2 and num[-2:] == special_last2:
                c3_win_xac += amt
                c3_trung += amt * t["c3_apma"]
    c3_net = c3_von - c3_trung

    xien_xac = sum(b.get("amount", 0) for b in xien_bets)
    xien_von = xien_xac * t["xien_comm"]
    xien_win_xac = 0
    xien_trung = 0
    if all_last2:
        for b in xien_bets:
            nums = b.get("numbers", [])
            amt = b.get("amount", 0)
            if all(n in all_last2 for n in nums):
                xien_win_xac += amt
                size = len(nums)
                win_rate = t["x2_payout"] if size == 2 else (t["x3_payout"] if size == 3 else t["x4_payout"])
                xien_trung += amt * win_rate
    xien_net = xien_von - xien_trung

    total_von = de_von + lo_von + c3_von + xien_von
    total_trung = de_trung + lo_trung + c3_trung + xien_trung
    total_net = total_von - total_trung

    acc = {
        "deXac": de_xac, "deVon": de_von, "deWinXac": de_win_xac, "deTrung": de_trung, "deNet": de_net,
        "loXac": lo_xac, "loVon": lo_von, "loWinXac": lo_win_xac, "loTrung": lo_trung, "loNet": lo_net,
        "baCangXac": c3_xac, "baCangVon": c3_von, "baCangWinXac": c3_win_xac, "baCangTrung": c3_trung, "baCangNet": c3_net,
        "xienXac": xien_xac, "xienVon": xien_von, "xienWinXac": xien_win_xac, "xienTrung": xien_trung, "xienNet": xien_net,
        "totalVon": total_von, "totalTrung": total_trung, "totalNet": total_net
    }
    date_val = kqxs.get("date", datetime.now().strftime("%d/%m/%Y"))
    report_text = format_accounting_report({"thau": acc, "date": date_val}, "thau")
    return {
        "accounting": acc,
        "report_text": report_text,
        "date": date_val
    }


def calculate_shareholder_accounting(giulai_data: dict, percent: float) -> dict:
    """
    Tính toán phần ăn chia thắng/thua của 1 cổ đông dựa trên bảng giữ lại (giulai) và tỷ lệ %.
    """
    pct = max(0.0, min(100.0, float(percent or 0.0)))
    ratio = pct / 100.0
    g = giulai_data or {}

    total_von = float(g.get("totalVon", 0.0) or 0.0)
    total_trung = float(g.get("totalTrung", 0.0) or 0.0)
    total_net = float(g.get("totalNet", 0.0) or 0.0)

    return {
        "percent": pct,
        "board_totalVon": total_von,
        "board_totalTrung": total_trung,
        "board_totalNet": total_net,
        "shareVon": total_von * ratio,
        "shareTrung": total_trung * ratio,
        "shareNet": total_net * ratio,
        "deNet": float(g.get("deNet", 0.0) or 0.0) * ratio,
        "loNet": float(g.get("loNet", 0.0) or 0.0) * ratio,
        "baCangNet": float(g.get("baCangNet", 0.0) or 0.0) * ratio,
        "xienNet": float(g.get("xienNet", 0.0) or 0.0) * ratio,
    }


def format_shareholder_report(report_data: dict, shareholder_name: str, percent: float) -> str:
    """
    Định dạng tin nhắn chốt tiền cuối ngày cho từng cổ đông theo tỷ lệ % ăn chia bảng giữ lại.
    """
    giulai = report_data.get("giulai", {}) or {}
    pct = max(0.0, min(100.0, float(percent or 0.0)))
    pct_str = f"{int(pct)}" if float(pct).is_integer() else f"{pct:g}"
    sh_acc = calculate_shareholder_accounting(giulai, pct)

    def fmt_num(val):
        return f"{round(val):,}".replace(",", ".")

    base_report = format_accounting_report(report_data, "giulai")
    share_net = sh_acc["shareNet"]
    share_label = "Lời (Nhận về)" if share_net >= 0 else "Lỗ (Bù thêm)"
    name_part = f" - {shareholder_name}" if shareholder_name else ""

    lines = [
        f"🤝 <b>CHỐT CỔ ĐÔNG ({pct_str}%){name_part}</b>",
        "━━━━━━━━━━━━━━━━━━",
        "🛡️ <b>Bảng giữ lại toàn hệ thống:</b>",
        base_report,
        "━━━━━━━━━━━━━━━━━━",
        f"💰 <b>Phần cổ đông ({pct_str}%): {share_label}: {fmt_num(abs(share_net))}</b>",
    ]
    return "\n".join(lines)
