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
from pathlib import Path

TG = os.environ.get("TG_API", "https://api.telegram.org")
GRAPH = os.environ.get("GRAPH_API", dv.GRAPH)
CHE_DO_ANH = os.environ.get("CHE_DO_ANH", "ngay")                  # ngay: đăng liền khi chạy (lúc 20h) | hen: hẹn giờ theo GIO_DANG
GOP_ANH = os.environ.get("GOP_ANH", "1") == "1"                    # gộp tất cả ảnh nhận được thành 1 bài (tối đa 10 ảnh)
KIEU_BAI = os.environ.get("KIEU_BAI", "cam_on")                    # cam_on: cảm ơn khách + nhờ giới thiệu | gioi_thieu: giới thiệu sản phẩm
CHE_DO = os.environ.get("CHE_DO", "thu")                           # thu: chỉ chuẩn bị + gửi bản xem trước vào Telegram | dang: đăng thật
LAM_LAI = os.environ.get("LAM_LAI", "").lower() == "true"          # true: bỏ bản đã xem trước, làm lại bản mới
KE_HOACH = Path(os.environ.get("KE_HOACH_DIR", "quyetdinh_anh")) / "ke_hoach.json"
GIO_DANG = os.environ.get("GIO_DANG", "09:00,12:00,19:30")        # các khung giờ đăng mỗi ngày (giờ Việt Nam)
LECH_TRANG_PHUT = int(os.environ.get("LECH_TRANG_PHUT", "7"))      # trang sau đăng lệch trang trước ngần này phút
CHO_ALBUM_GIAY = int(os.environ.get("CHO_ALBUM_GIAY", "90"))       # đợi đủ album mới xử lý
SO_ANH_TOI_DA = int(os.environ.get("SO_ANH_TOI_DA", "4"))           # mỗi lần chỉ đăng tối đa ngần này ảnh (chọn ảnh đẹp nhất)
CHIA_ANH = os.environ.get("CHIA_ANH", "1") == "1"                    # 1: mỗi trang đăng bộ ảnh KHÁC NHAU (chia từ các ảnh đạt) | 0: các trang dùng chung ảnh, khác thứ tự
DIEM_TOI_THIEU = int(os.environ.get("DIEM_TOI_THIEU", "6"))         # ảnh dưới điểm này (thang 10) bị loại, không chỉnh, không đăng
SO_ANH_XEM_XET = 30                                                # số ảnh tối đa đưa AI xem mỗi lần
SO_NGAY_TOI_DA = 14
VN = timezone(timedelta(hours=7))
TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
CHAT = str(os.environ.get("TELEGRAM_CHAT_ID", "")).strip()
NGUOI = str(os.environ.get("NGUOI_DUOC_GUI", "")).strip()          # để trống = ai trong nhóm gửi cũng đăng


def tg_goi(method, **params):
    """Gọi Telegram, tự thử lại khi mạng chập chờn (Connection reset...). Lỗi do Telegram từ chối (sai mã...) thì báo ngay."""
    loi = None
    for lan in range(5):
        try:
            r = requests.post(f"{TG}/bot{TOKEN}/{method}", data=params, timeout=60).json()
        except (requests.ConnectionError, requests.Timeout, ValueError) as e:
            loi = e
            log(f"Telegram {method}: mạng lỗi (lần {lan + 1}/5), thử lại…")
            time.sleep(3 * (lan + 1))
            continue
        if not r.get("ok"):
            raise RuntimeError(f"Telegram {method}: {r.get('description')}")
        return r["result"]
    raise ConnectionError(f"Không kết nối được Telegram sau 5 lần thử: {loi}")


def noi(text, chat=None):
    try:
        tg_goi("sendMessage", chat_id=chat or CHAT, text=text[:4000])
    except Exception as e:
        log("Không gửi được Telegram:", e)


_ANH = {}


def tai_anh(file_id):
    if file_id not in _ANH:
        p = tg_goi("getFile", file_id=file_id)["file_path"]
        r = requests.get(f"{TG}/file/bot{TOKEN}/{p}", timeout=120)
        r.raise_for_status()
        _ANH[file_id] = r.content
    return _ANH[file_id]


def doc_tin_nhan(now):
    """Trả về (các nhóm ảnh cần đăng, offset cần xác nhận). Chỉ lấy tin đã đủ 'tuổi' để album gửi đủ."""
    ups = tg_goi("getUpdates", timeout=0, allowed_updates=json.dumps(["message"]))
    log(f"Telegram: nhận {len(ups)} tin chưa đọc" + (" (nếu luôn bằng 0 dù bạn đã gửi tin: mã bot trong secret không phải bot đang ở trong nhóm)" if not ups else ""))
    nhom, thu_tu, offset = {}, [], None
    for u in sorted(ups, key=lambda x: x["update_id"]):
        m = u.get("message") or {}
        if m and now - m.get("date", 0) < CHO_ALBUM_GIAY:
            break                                           # tin còn mới: chờ lần chạy sau
        offset = u["update_id"] + 1
        chat = str((m.get("chat") or {}).get("id", ""))
        txt = (m.get("text") or "").strip()
        if txt.startswith("/id") and not CHAT:                      # chỉ lúc cài đặt; đã có TELEGRAM_CHAT_ID thì bỏ qua để khỏi trả lời lặp
            log(f"Trả lời lệnh /id cho nhóm {chat}")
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


def viet_caption_anh(anh_bytes, ghi_chu, pages, chia=None):
    """AI xem ảnh + ghi chú và viết 1 caption riêng cho mỗi trang."""
    from PIL import Image
    content = []
    for k, b in enumerate(anh_bytes[:12], 1):
        content.append({"type": "text", "text": f"Ảnh số {k}:"})
        im = Image.open(io.BytesIO(b)).convert("RGB")
        im.thumbnail((1100, 1100))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                   "data": base64.b64encode(buf.getvalue()).decode()}})
    ds = "\n".join(f"{i + 1}. Trang \"{p['name']}\"" + (f" – đăng các ảnh số {', '.join(str(x + 1) for x in chia[i])}" if chia else "")
                   + f" – phong cách: {p.get('phong_cach') or 'thân thiện, tự nhiên, gần gũi'}"
                   + (f" – hashtag riêng của trang (nên dùng): {p['hashtag']}" if p.get('hashtag') else "")
                   for i, p in enumerate(pages))
    if KIEU_BAI == "cam_on":
        yeu_cau = (
            f"Viết caption đăng kèm {len(anh_bytes)} ảnh của {dv.THUONG_HIEU}, mỗi trang một caption riêng.\n"
            f"Ghi chú của chủ cửa hàng (nếu có): {ghi_chu or '(không có)'}\n\n"
            f"Danh sách trang:\n{ds}\n(Mỗi trang chỉ đăng các ảnh được ghi cho trang đó: viết caption và chọn hashtag theo đúng những ảnh ấy.)\n\n"
            f"ĐÂY LÀ BÀI CẢM ƠN KHÁCH HÀNG. Viết như CHÍNH CHỦ CỬA HÀNG tự gõ điện thoại, giọng bình dân, giản dị, gần gũi, nói chuyện bình thường như người miền Trung đang nhắn tin cho khách quen. "
            f"Xưng 'em', gọi khách là 'anh chị' hoặc 'quý khách' (chọn cách nào tự nhiên theo ảnh, không biết giới tính thì dùng 'anh chị'). "
            f"RẤT NGẮN: 2–3 câu, phần lời dưới 200 ký tự (không tính hashtag), tối đa 1–2 emoji, KHÔNG xuống dòng nhiều. "
            f"Ý chính: (1) cảm ơn khách đã tin tưởng chọn xe ở {dv.THUONG_HIEU} (nói đơn giản, thật lòng); "
            f"(2) nhờ giới thiệu: ai có người thân, bạn bè cần mua xe chính hãng thì nhắn giới thiệu cho em {dv.THUONG_HIEU} nhé. "
            f"Cuối bài là dòng hashtag gồm 3–4 hashtag, viết liền không dấu: luôn có #{dv.THUONG_HIEU.replace(' ', '')}; "
            f"1 hashtag theo tên trang/địa phương của trang đó (ví dụ trang Quy Nhơn: #XeDienQuyNhon, trang An Khê: #XeDienAnKhe; nếu trang có hashtag riêng ở danh sách thì dùng); "
            f"1–2 hashtag theo nội dung ảnh, chỉ những gì NHÌN THẤY chắc chắn (ví dụ #XeDien, #VinFast nếu thấy logo/kiểu xe VinFast, #BanGiaoXe nếu có bảng 'Lễ bàn giao xe'). "
            f"Mỗi trang chọn bộ hashtag hơi khác nhau, không lặp y hệt, không dùng hashtag chung chung vô nghĩa (#love, #like, #follow).\n"
            f"TUYỆT ĐỐI TRÁNH văn mẫu quảng cáo: không dùng các từ 'tri ân', 'đồng hành', 'trân trọng', 'vô cùng', 'hân hạnh', 'uy tín chất lượng', không câu cảm thán dài, "
            f"không liệt kê, không gạch đầu dòng, không viết hoa lung tung. Đọc lên phải giống người thật nói, không giống AI hay quảng cáo.\n"
            f"QUY TẮC: mỗi trang diễn đạt khác nhau (câu mở khác, cách nhờ giới thiệu khác) nhưng đều đủ 2 ý. "
            f"KHÔNG bịa tên khách, tên xe, giá, khuyến mãi, số điện thoại hay địa chỉ nếu ghi chú không có. Không hứa quà hay giảm giá để đổi lấy giới thiệu. "
            f"Chỉ nhắc điều nhìn thấy trong ảnh khi chắc chắn. 'binh_luan_dau' để chuỗi rỗng.")
    else:
        yeu_cau = (
            f"Viết caption đăng kèm {len(anh_bytes)} ảnh của {dv.THUONG_HIEU}, mỗi trang một caption riêng.\n"
            f"Ghi chú của chủ cửa hàng (nguồn thông tin DUY NHẤT về giá, khuyến mãi, liên hệ): {ghi_chu or '(không có)'}\n\n"
            f"Danh sách trang:\n{ds}\n(Mỗi trang chỉ đăng các ảnh được ghi cho trang đó: viết caption và chọn hashtag theo đúng những ảnh ấy.)\n\n"
            f"CẤU TRÚC (tiếng Việt, tự nhiên, vài emoji): 1) dòng đầu ≤125 ký tự gây chú ý, có từ khóa chính (loại xe/sản phẩm thấy trong ảnh); "
            f"2) 2–3 câu mô tả điều NHÌN THẤY trong ảnh và điều có trong ghi chú; 3) một câu hỏi mở mời người xem nêu ý kiến "
            f"(khác nhau giữa các trang), không xin like/chia sẻ/gắn thẻ, không hứa quà; 4) 3–5 hashtag.\n"
            f"QUY TẮC: mỗi caption khác hẳn về câu mở và cách diễn đạt. KHÔNG bịa giá, khuyến mãi, thông số, số điện thoại, địa chỉ nếu ghi chú "
            f"không có; không công kích hãng khác. 'binh_luan_dau' để chuỗi rỗng.")
    content.append({"type": "text", "text": yeu_cau})
    r = dv.goi_claude(content, dv.SCHEMA_CAPTION,
                      "Bạn là chủ một cửa hàng xe máy điện nhỏ ở Việt Nam, tự viết bài đăng fanpage bằng lời nói thường ngày: ngắn, giản dị, chân thật, không văn vẻ, không quảng cáo.",
                      effort="low")
    ket_qua = []
    for i, p in enumerate(pages):
        f = next((c for c in r["captions"] if c["so_thu_tu"] == i + 1 and c["caption"].strip()), None)
        if not f:
            raise RuntimeError(f"AI thiếu caption cho trang {p['name']}")
        ket_qua.append(f["caption"].strip() + (f"\n\n{dv.LIEN_HE}" if dv.LIEN_HE else ""))
    return ket_qua


def xep_anh(anh, i):
    """Mỗi trang một thứ tự ảnh khác nhau: trang 1 giữ nguyên, trang 2 đảo ngược, trang 3 xoay vòng..."""
    n = len(anh)
    if n < 2 or i == 0:
        return list(anh)
    if i == 1:
        return anh[::-1]
    k = (i * max(1, n // 3)) % n or 1
    return anh[k:] + anh[:k]


def chia_anh(n, so_trang):
    """Chia n ảnh đã chọn (xếp từ đẹp nhất) cho các trang. Trả về (danh sách chỉ số ảnh của từng trang, có dùng chung ảnh không).
    Đủ ảnh thì mỗi trang một bộ ảnh riêng (chia luân phiên để trang nào cũng có ảnh đẹp); ít ảnh thì các trang dùng chung, khác thứ tự."""
    if not CHIA_ANH or n < so_trang:
        return [list(range(min(n, SO_ANH_TOI_DA))) for _ in range(so_trang)], True
    ds = [[] for _ in range(so_trang)]
    for r in range(n):
        ds[r % so_trang].append(r)
    return [d[:SO_ANH_TOI_DA] for d in ds], False


def thu_tu_trang(bai, i):
    """Thứ tự (chỉ số) ảnh sẽ đăng lên trang thứ i."""
    d = list(bai["chia"][i])
    return xep_anh(d, i) if bai.get("chung") else d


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


SCHEMA_CHON = {
    "type": "object",
    "properties": {"anh": {"type": "array", "items": {
        "type": "object",
        "properties": {"so_thu_tu": {"type": "integer"}, "diem": {"type": "integer"}, "dat": {"type": "boolean"},
                       "trung_voi": {"type": "integer"}, "ly_do": {"type": "string"}},
        "required": ["so_thu_tu", "diem", "dat", "trung_voi", "ly_do"], "additionalProperties": False}}},
    "required": ["anh"], "additionalProperties": False,
}


def _do_net(b):
    import cv2
    import numpy as np
    g = cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_GRAYSCALE)
    if g is None:
        return 0.0
    g = cv2.resize(g, (640, int(640 * g.shape[0] / g.shape[1])))
    return float(cv2.Laplacian(g, cv2.CV_64F).var())


def chon_anh_dep(file_ids, toi_da=None):
    """Chọn tối đa `toi_da` ảnh đẹp, đạt yêu cầu để chỉnh và đăng. Trả về (danh sách file_id đã chọn, tin nhắn báo cáo)."""
    toi_da = toi_da or SO_ANH_TOI_DA
    ids = file_ids[:SO_ANH_XEM_XET]
    anh = [tai_anh(f) for f in ids]
    kq = None
    try:
        from PIL import Image
        content = []
        for i, b in enumerate(anh):
            im = Image.open(io.BytesIO(b)).convert("RGB")
            im.thumbnail((1000, 1000))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=82)
            content.append({"type": "text", "text": f"Ảnh số {i + 1}:"})
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                       "data": base64.b64encode(buf.getvalue()).decode()}})
        content.append({"type": "text", "text": (
            f"Đây là {len(anh)} ảnh khách nhận xe / giao xe do cửa hàng xe máy điện {dv.THUONG_HIEU} chụp. "
            f"Hãy chấm từng ảnh như một biên tập viên ảnh quảng cáo khó tính, thang 1–10: "
            f"ảnh rõ nét (không rung, không out nét), bố cục đẹp, thấy rõ khách + xe (+ biển hiệu nếu có), nét mặt tự nhiên, ánh sáng tốt, "
            f"không bị che mặt, không cắt cụt người/xe, nền gọn. 'dat' = true chỉ khi ảnh đủ đẹp để đăng công khai lên fanpage "
            f"(ảnh mờ, nhắm mắt/ nét mặt xấu, tư thế khó coi, thiếu xe, lộ thông tin nhạy cảm như biển số rõ hoặc giấy tờ, ảnh chụp màn hình thì dat=false). "
            f"Nếu nhiều ảnh gần giống nhau (cùng khoảnh khắc), chỉ cho ảnh đẹp nhất dat=true, các ảnh còn lại dat=false và 'trung_voi' = số thứ tự ảnh đẹp hơn (0 nếu không trùng). "
            f"'ly_do' ≤ 12 từ tiếng Việt. Trả về đủ {len(anh)} ảnh.")})
        r = dv.goi_claude(content, SCHEMA_CHON,
                          "Bạn là biên tập viên ảnh thương mại, chọn ảnh đăng fanpage bán xe, khắt khe, công bằng.", effort="low")
        kq = {a["so_thu_tu"]: a for a in r["anh"] if 1 <= a["so_thu_tu"] <= len(anh)}
    except Exception as e:
        log("AI chọn ảnh lỗi, chọn theo độ nét:", str(e)[:150])
    chon, bo = [], []
    if kq:
        ds = sorted(kq.values(), key=lambda a: -a["diem"])
        for a in ds:
            if a["dat"] and a["diem"] >= DIEM_TOI_THIEU and len(chon) < toi_da:
                chon.append(a["so_thu_tu"])
            else:
                bo.append(f"ảnh {a['so_thu_tu']} ({a['diem']}/10: {a['ly_do'] or 'không đạt'})")
    else:
        nets = sorted(range(1, len(anh) + 1), key=lambda i: -_do_net(anh[i - 1]))
        chon = [i for i in nets if _do_net(anh[i - 1]) > 60][:toi_da]
        bo = [f"ảnh {i}" for i in nets if i not in chon]
    bc = f"🖼️ Đã xem {len(ids)} ảnh → chọn {len(chon)} ảnh đạt: " + (", ".join(map(str, chon)) or "không có") + "."
    if bo:
        bc += "\nBỏ: " + "; ".join(bo[:12])
    return [ids[i - 1] for i in chon], bc


def chuan_bi_anh(file_ids):
    """Tải ảnh từ Telegram và chỉnh đẹp. Nếu không chỉnh được thì BÁO LỖI (không lặng lẽ đăng ảnh gốc)."""
    try:
        import lam_dep
    except Exception as e:
        raise RuntimeError(f"Không có file lam_dep.py hoặc thiếu thư viện chỉnh ảnh ({str(e)[:150]}). Hãy tải lam_dep.py và requirements.txt mới lên repo.")
    lam_dep.GHI.clear()
    ket_qua, tong_mat = [], 0
    for i, f in enumerate(file_ids, 1):
        try:
            b, so_mat = lam_dep.lam_dep(tai_anh(f))
        except Exception as e:
            raise RuntimeError(f"Chỉnh ảnh số {i} bị lỗi: {str(e)[:200]}")
        tong_mat += so_mat
        ket_qua.append(b)
    global BAO_CAO_ANH
    BAO_CAO_ANH = (f"🛠️ Chỉnh ảnh bản {lam_dep.VERSION}: đã chỉnh {len(ket_qua)} ảnh, {tong_mat} khuôn mặt"
                   + (("\n⚠️ Có bước bị bỏ qua: " + "; ".join(sorted(lam_dep.GHI))) if lam_dep.GHI else " – đủ các bước."))
    log(BAO_CAO_ANH.replace("\n", " | "))
    return ket_qua


BAO_CAO_ANH = ""


def tg_album(anh_bytes, caption):
    """Gửi ảnh vào nhóm Telegram để xem trước (1 ảnh hoặc album)."""
    try:
        if len(anh_bytes) == 1:
            requests.post(f"{TG}/bot{TOKEN}/sendPhoto", data={"chat_id": CHAT, "caption": caption[:1000]},
                          files={"photo": ("anh.jpg", anh_bytes[0])}, timeout=120)
        else:
            media = [{"type": "photo", "media": f"attach://p{i}"} for i in range(len(anh_bytes))]
            media[0]["caption"] = caption[:1000]
            requests.post(f"{TG}/bot{TOKEN}/sendMediaGroup", data={"chat_id": CHAT, "media": json.dumps(media)},
                          files={f"p{i}": (f"p{i}.jpg", b) for i, b in enumerate(anh_bytes)}, timeout=300)
    except Exception as e:
        log("Không gửi được ảnh xem trước:", e)


def doc_ke_hoach(pages):
    """Bản xem trước đã lưu (ảnh + caption + thứ tự). Không có, đã đăng rồi, hoặc đổi danh sách trang thì trả về None."""
    try:
        k = json.loads(KE_HOACH.read_text(encoding="utf-8"))
    except Exception:
        return None
    if k.get("da_dang"):
        return None
    if k.get("trang") != [p["id"] for p in pages]:
        log("Danh sách trang đã đổi so với bản xem trước → làm lại.")
        return None
    return k


def luu_ke_hoach(k):
    KE_HOACH.parent.mkdir(parents=True, exist_ok=True)
    KE_HOACH.write_text(json.dumps(k, ensure_ascii=False, indent=1), encoding="utf-8")


def main():
    if not TOKEN:
        sys.exit("Thiếu secret TELEGRAM_BOT_TOKEN.")
    now = int(time.time())
    try:
        log("Đang dùng bot: @" + tg_goi("getMe").get("username", "?"))
    except ConnectionError as e:
        sys.exit(f"Mạng GitHub không kết nối được Telegram lúc này (không phải lỗi mã bot): {e}. Chạy lại (Re-run) sau vài phút.")
    except Exception as e:
        sys.exit(f"Mã bot trong secret TELEGRAM_BOT_TOKEN không dùng được: {e}. Lấy mã mới bằng /token trong BotFather.")
    pages = dv.doc_trang(can_token=(CHE_DO == "dang"))
    if not pages:
        sys.exit("Không có trang nào (kiểm tra trang.json và secret FB_PAGE_TOKENS).")
    if not CHAT:
        log("Chưa có TELEGRAM_CHAT_ID: chỉ trả lời lệnh /id. Gõ /id trong nhóm, rồi tạo secret TELEGRAM_CHAT_ID.")

    ke_hoach = doc_ke_hoach(pages) if (CHE_DO == "dang" and not LAM_LAI) else None
    if ke_hoach:
        log("Dùng đúng bản đã xem trước (ảnh và caption như đã gửi vào nhóm).")
        offset, cac_bai = ke_hoach["offset"], ke_hoach["bai"]
    else:
        nhom, offset = doc_tin_nhan(now)
        if not CHAT and offset:                                   # chưa có mã nhóm: chỉ trả lời /id rồi xác nhận, khỏi trả lời lặp lại
            tg_goi("getUpdates", offset=offset, limit=1, timeout=0)
        if GOP_ANH:                                               # gộp mọi ảnh nhận được rồi chọn ra ảnh đẹp nhất (tối đa SO_ANH_TOI_DA)
            tat_ca = [f for b in nhom for f in b["anh"]]
            ghi_chu = " | ".join(dict.fromkeys(b["ghi_chu"] for b in nhom if b["ghi_chu"]))
            nhom = [{"anh": tat_ca, "ghi_chu": ghi_chu}] if tat_ca else []
        cac_bai = [{"anh": b["anh"], "ghi_chu": b["ghi_chu"], "caps": None, "da_chon": False} for b in nhom]
    if not cac_bai:
        log("Không có ảnh mới.")
        if offset and CHE_DO == "dang":
            tg_goi("getUpdates", offset=offset, limit=1, timeout=0)
        if CHE_DO == "dang" and CHE_DO_ANH == "ngay" and os.environ.get("GITHUB_EVENT_NAME") == "schedule":
            noi("ℹ️ Hôm nay chưa có ảnh nào trong nhóm để đăng. Gửi ảnh vào nhóm, ngày mai 20h mình sẽ đăng.")
        return 0

    for bai in cac_bai:
        ghi = bai["ghi_chu"]
        ngay = CHE_DO_ANH == "ngay" or bool(re.search(r"#ngay\b", ghi, re.I))
        ghi = re.sub(r"#ngay\b", "", ghi, flags=re.I).strip()
        anh = bai["anh"]
        if not bai.get("da_chon") and not ke_hoach:
            try:
                anh, bc = chon_anh_dep(anh, SO_ANH_TOI_DA * len(pages) if CHIA_ANH else SO_ANH_TOI_DA)
            except Exception as e:
                log("LỖI chọn ảnh:", e)
                noi(f"❌ Không chọn được ảnh: {str(e)[:400]}")
                bai["loi"] = True
                continue
            log(bc.replace("\n", " | "))
            noi(bc)
            bai["anh"], bai["da_chon"] = anh, True
            if anh:
                bai["chia"], bai["chung"] = chia_anh(len(anh), len(pages))
            if not anh:
                bai["bo_qua"] = True
                noi("ℹ️ Không có ảnh nào đủ đẹp để đăng lần này. Gửi thêm ảnh rõ nét hơn nhé.")
                continue
        log(f"Bài: {len(anh)} ảnh, ghi chú: {ghi[:80]!r}, {'đăng ngay' if ngay else 'hẹn giờ'}, chế độ {CHE_DO}")
        try:
            data = chuan_bi_anh(anh)
            if not bai.get("caps"):
                bai["caps"] = viet_caption_anh(data, ghi, pages, bai["chia"])
        except Exception as e:
            log("LỖI chuẩn bị bài:", e)
            noi(f"❌ Không xử lý được bộ ảnh ({len(anh)} ảnh): {str(e)[:500]}")
            bai["loi"] = True
            continue
        caps = bai["caps"]

        if CHE_DO != "dang":                                       # ---- XEM TRƯỚC: chưa đăng gì ----
            noi(BAO_CAO_ANH)
            for i, (p, c) in enumerate(zip(pages, caps)):
                idx = thu_tu_trang(bai, i)
                tg_album([data[j] for j in idx], f"📄 {p['name']} – {len(idx)} ảnh (XEM TRƯỚC, CHƯA ĐĂNG)\n\n{c}")
            if bai.get("chung"):
                noi("ℹ️ Ít ảnh đạt hơn số trang nên các trang dùng chung ảnh (khác thứ tự).")
            continue

        bao = []                                                   # ---- ĐĂNG THẬT ----
        for i, (p, cap) in enumerate(zip(pages, caps)):
            try:
                if ngay and i > 0:                                  # cách nhau vài phút giữa các trang để tránh bị coi là spam
                    cho = (LECH_TRANG_PHUT + (i % 2) * 0.5) * 60
                    log(f"Chờ {cho / 60:.1f} phút trước khi đăng trang kế tiếp…")
                    time.sleep(cho)
                t = None if ngay else chon_gio(i, gio_da_hen(p), now)
                pid = dang_anh_trang(p, [data[j] for j in thu_tu_trang(bai, i)], cap, t)
                gio = "đã đăng" if not t else "hẹn " + datetime.fromtimestamp(t, VN).strftime("%H:%M %d/%m")
                bao.append(f"✅ {p['name']}: {gio}")
                log(f"[{p['name']}] {gio} ({pid})")
            except Exception as e:
                log(f"[{p['name']}] LỖI: {e}")
                bao.append(f"❌ {p['name']}: {str(e)[:200]}")
        noi(f"📸 Bộ ảnh {len(anh)} ảnh" + (f" – «{ghi[:60]}»" if ghi else "") + "\n" + "\n".join(bao) +
            "\n\nCaption trang đầu:\n" + caps[0][:600])

    if CHE_DO == "dang":
        if offset:
            tg_goi("getUpdates", offset=offset, limit=1, timeout=0)          # xác nhận đã dùng các ảnh này
        luu_ke_hoach({"da_dang": True, "trang": [p["id"] for p in pages], "offset": offset, "bai": []})
    else:
        tot = [b for b in cac_bai if not b.get("loi") and b.get("caps")]
        if all(b.get("bo_qua") for b in cac_bai):
            noi("ℹ️ Chưa có ảnh đạt để lưu bản xem trước.")
            return 0
        if len(tot) == len([b for b in cac_bai if not b.get("bo_qua")]) and tot:
            luu_ke_hoach({"da_dang": False, "trang": [p["id"] for p in pages], "offset": offset, "bai": tot})
            noi("✅ Nếu ổn, vào GitHub → Actions → Dang anh len Fanpage → Run workflow, chọn che_do = dang để ĐĂNG ĐÚNG bản này.")
        else:
            noi("⚠️ Có lỗi ở bước chuẩn bị, CHƯA lưu bản xem trước. Sửa lỗi rồi chạy lại che_do = thu (ảnh vẫn còn trong nhóm).")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
