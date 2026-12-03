#!/usr/bin/env python3
"""
ĐĂNG ẢNH LÊN CÁC FANPAGE từ nhóm Telegram, có LÊN LỊCH.

Bạn gửi ảnh (1 ảnh hoặc cả album) + ghi chú vào nhóm Telegram. Chương trình (chạy trên GitHub, 30 phút một lần):
  1. Đọc ảnh mới trong nhóm.  2. AI xem ảnh + ghi chú, viết caption KHÁC NHAU cho từng trang.
  3. Lên lịch đăng bằng chức năng hẹn giờ của Facebook vào các khung giờ cố định (mỗi trang lệch nhau vài phút).
  4. Báo kết quả lại vào nhóm Telegram.
Ghi chú có chữ #ngay thì đăng liền thay vì chờ khung giờ.
Gõ /id trong nhóm để bot báo mã nhóm (dùng khi cài đặt).
"""
import base64
import io
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

import chung as dv
from chung import log

TG = os.environ.get("TG_API", "https://api.telegram.org")
GRAPH = os.environ.get("GRAPH_API", dv.GRAPH)
GIO_DANG = os.environ.get("GIO_DANG", "09:00,12:00,19:30")        # các khung giờ đăng mỗi ngày (giờ Việt Nam)
LECH_TRANG_PHUT = int(os.environ.get("LECH_TRANG_PHUT", "7"))      # trang sau đăng lệch trang trước ngần này phút
CHO_ALBUM_GIAY = int(os.environ.get("CHO_ALBUM_GIAY", "90"))       # đợi đủ album mới xử lý
SO_NGAY_TOI_DA = 14
VN = timezone(timedelta(hours=7))
TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
CHAT = str(os.environ.get("TELEGRAM_CHAT_ID", "")).strip()
NGUOI = str(os.environ.get("NGUOI_DUOC_GUI", "")).strip()          # để trống = ai trong nhóm gửi cũng đăng


def tg_goi(method, **params):
    r = requests.post(f"{TG}/bot{TOKEN}/{method}", data=params, timeout=60).json()
    if not r.get("ok"):
        raise RuntimeError(f"Telegram {method}: {r.get('description')}")
    return r["result"]


def noi(text, chat=None):
    try:
        tg_goi("sendMessage", chat_id=chat or CHAT, text=text[:4000])
    except Exception as e:
        log("Không gửi được Telegram:", e)


def tai_anh(file_id):
    p = tg_goi("getFile", file_id=file_id)["file_path"]
    r = requests.get(f"{TG}/file/bot{TOKEN}/{p}", timeout=120)
    r.raise_for_status()
    return r.content


def doc_tin_nhan(now):
    """Trả về (các nhóm ảnh cần đăng, offset cần xác nhận). Chỉ lấy tin đã đủ 'tuổi' để album gửi đủ."""
    ups = tg_goi("getUpdates", timeout=0, allowed_updates=json.dumps(["message"]))
    nhom, thu_tu, offset = {}, [], None
    for u in sorted(ups, key=lambda x: x["update_id"]):
        m = u.get("message") or {}
        if m and now - m.get("date", 0) < CHO_ALBUM_GIAY:
            break                                           # tin còn mới: chờ lần chạy sau
        offset = u["update_id"] + 1
        chat = str((m.get("chat") or {}).get("id", ""))
        txt = (m.get("text") or "").strip()
        if txt.startswith("/id"):
            noi(f"Chat ID: {chat}\nUser ID của bạn: {(m.get('from') or {}).get('id')}", chat)
            continue
        if not CHAT or chat != CHAT:
            continue
        if NGUOI and str((m.get("from") or {}).get("id", "")) != NGUOI:
            continue
        fid = None
        if m.get("photo"):
            fid = max(m["photo"], key=lambda p: p.get("file_size", 0) or p["width"] * p["height"])["file_id"]
        elif (m.get("document") or {}).get("mime_type", "").startswith("image/"):
            fid = m["document"]["file_id"]
        if not fid:
            continue
        k = m.get("media_group_id") or f"m{m['message_id']}"
        if k not in nhom:
            nhom[k] = {"anh": [], "ghi_chu": ""}
            thu_tu.append(k)
        nhom[k]["anh"].append(fid)
        nhom[k]["ghi_chu"] = nhom[k]["ghi_chu"] or (m.get("caption") or "").strip()
    return [nhom[k] for k in thu_tu], offset


def viet_caption_anh(anh_bytes, ghi_chu, pages):
    """AI xem ảnh + ghi chú và viết 1 caption riêng cho mỗi trang."""
    from PIL import Image
    content = []
    for b in anh_bytes[:6]:
        im = Image.open(io.BytesIO(b)).convert("RGB")
        im.thumbnail((1400, 1400))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                   "data": base64.b64encode(buf.getvalue()).decode()}})
    ds = "\n".join(f"{i + 1}. Trang \"{p['name']}\" – phong cách: {p.get('phong_cach') or 'thân thiện, tự nhiên, gần gũi'}"
                   for i, p in enumerate(pages))
    content.append({"type": "text", "text": (
        f"Viết caption đăng kèm {len(anh_bytes)} ảnh của {dv.THUONG_HIEU}, mỗi trang một caption riêng.\n"
        f"Ghi chú của chủ cửa hàng (nguồn thông tin DUY NHẤT về giá, khuyến mãi, liên hệ): {ghi_chu or '(không có)'}\n\n"
        f"Danh sách trang:\n{ds}\n\n"
        f"CẤU TRÚC (tiếng Việt, tự nhiên, vài emoji): 1) dòng đầu ≤125 ký tự gây chú ý, có từ khóa chính (loại xe/sản phẩm thấy trong ảnh); "
        f"2) 2–3 câu mô tả điều NHÌN THẤY trong ảnh và điều có trong ghi chú; 3) một câu hỏi mở mời người xem nêu ý kiến "
        f"(khác nhau giữa các trang), không xin like/chia sẻ/gắn thẻ, không hứa quà; 4) 3–5 hashtag.\n"
        f"QUY TẮC: mỗi caption khác hẳn về câu mở và cách diễn đạt. KHÔNG bịa giá, khuyến mãi, thông số, số điện thoại, địa chỉ nếu ghi chú "
        f"không có; không công kích hãng khác. 'binh_luan_dau' để chuỗi rỗng.")})
    r = dv.goi_claude(content, dv.SCHEMA_CAPTION,
                      "Bạn là người viết nội dung mạng xã hội cho cửa hàng xe máy điện tại Việt Nam, giỏi viết caption hấp dẫn, trung thực.",
                      effort="low")
    ket_qua = []
    for i, p in enumerate(pages):
        f = next((c for c in r["captions"] if c["so_thu_tu"] == i + 1 and c["caption"].strip()), None)
        if not f:
            raise RuntimeError(f"AI thiếu caption cho trang {p['name']}")
        ket_qua.append(f["caption"].strip() + (f"\n\n{dv.LIEN_HE}" if dv.LIEN_HE else ""))
    return ket_qua


def gio_da_hen(page):
    """Các mốc giờ (giây) trang này đã có bài hẹn, để không đăng chồng lên nhau."""
    try:
        r = requests.get(f"{GRAPH}/{page['id']}/scheduled_posts", timeout=60,
                         params={"fields": "scheduled_publish_time", "limit": 100, "access_token": page["token"]})
        j = dv.kiem_tra_fb(r)
        return {int(x["scheduled_publish_time"]) for x in j.get("data", []) if x.get("scheduled_publish_time")}
    except Exception as e:
        log(f"[{page['name']}] Không đọc được các bài đã hẹn (tạm coi là chưa có):", str(e)[:150])
        return set()


def chon_gio(idx, da_hen, now):
    """Khung giờ trống gần nhất (giờ VN), trang thứ idx lệch idx*LECH_TRANG_PHUT phút. Trả về timestamp."""
    khung = sorted(g.strip() for g in GIO_DANG.split(",") if re.fullmatch(r"\d{1,2}:\d{2}", g.strip()))
    if not khung:
        raise RuntimeError("GIO_DANG sai, ví dụ đúng: 09:00,12:00,19:30")
    hom_nay = datetime.fromtimestamp(now, VN).replace(hour=0, minute=0, second=0, microsecond=0)
    for d in range(SO_NGAY_TOI_DA):
        for g in khung:
            h, m = map(int, g.split(":"))
            t = int((hom_nay + timedelta(days=d, hours=h, minutes=m + idx * LECH_TRANG_PHUT)).timestamp())
            if t >= now + 20 * 60 and t not in da_hen:
                return t
    raise RuntimeError("Không còn khung giờ trống trong 14 ngày tới.")


def dang_anh_trang(page, anh_bytes, caption, thoi_diem):
    """Tải ảnh lên trang (chưa công khai) rồi tạo bài; thoi_diem=None thì đăng ngay, ngược lại hẹn giờ."""
    ids = []
    for b in anh_bytes:
        r = requests.post(f"{GRAPH}/{page['id']}/photos", timeout=300,
                          data={"published": "false", "access_token": page["token"]}, files={"source": ("anh.jpg", b)})
        ids.append(dv.kiem_tra_fb(r)["id"])
    data = {"message": caption, "access_token": page["token"]}
    for i, pid in enumerate(ids):
        data[f"attached_media[{i}]"] = json.dumps({"media_fbid": pid})
    if thoi_diem:
        data.update({"published": "false", "scheduled_publish_time": str(thoi_diem)})
    return dv.kiem_tra_fb(requests.post(f"{GRAPH}/{page['id']}/feed", data=data, timeout=120))["id"]


def main():
    if not TOKEN:
        sys.exit("Thiếu secret TELEGRAM_BOT_TOKEN.")
    now = int(time.time())
    nhom, offset = doc_tin_nhan(now)
    if not CHAT:
        log("Chưa có TELEGRAM_CHAT_ID: chỉ trả lời lệnh /id. Gõ /id trong nhóm, rồi tạo secret TELEGRAM_CHAT_ID.")
    if offset:
        tg_goi("getUpdates", offset=offset, limit=1, timeout=0)          # xác nhận đã đọc
    if not nhom:
        log("Không có ảnh mới.")
        return 0
    pages = dv.doc_trang(can_token=True)
    if not pages:
        sys.exit("Không có trang nào (kiểm tra trang.json và secret FB_PAGE_TOKENS).")
    for bai in nhom:
        ghi = bai["ghi_chu"]
        ngay = bool(re.search(r"#ngay\b", ghi, re.I))
        ghi = re.sub(r"#ngay\b", "", ghi, flags=re.I).strip()
        anh = bai["anh"][:10]
        log(f"Bài mới: {len(anh)} ảnh, ghi chú: {ghi[:80]!r}, {'đăng ngay' if ngay else 'hẹn giờ'}")
        try:
            data = [tai_anh(f) for f in anh]
            caps = viet_caption_anh(data, ghi, pages)
        except Exception as e:
            log("LỖI chuẩn bị bài:", e)
            noi(f"❌ Không xử lý được bộ ảnh ({len(anh)} ảnh): {str(e)[:500]}")
            continue
        bao = []
        for i, (p, cap) in enumerate(zip(pages, caps)):
            try:
                t = None if ngay else chon_gio(i, gio_da_hen(p), now)
                pid = dang_anh_trang(p, data, cap, t)
                gio = "đã đăng ngay" if not t else "hẹn " + datetime.fromtimestamp(t, VN).strftime("%H:%M %d/%m")
                bao.append(f"✅ {p['name']}: {gio}")
                log(f"[{p['name']}] {gio} ({pid})")
            except Exception as e:
                log(f"[{p['name']}] LỖI: {e}")
                bao.append(f"❌ {p['name']}: {str(e)[:200]}")
        noi(f"📸 Bộ ảnh {len(anh)} ảnh" + (f" – «{ghi[:60]}»" if ghi else "") + "\n" + "\n".join(bao) +
            "\n\nCaption trang đầu:\n" + caps[0][:600])
    return 0


if __name__ == "__main__":
    sys.exit(main())
