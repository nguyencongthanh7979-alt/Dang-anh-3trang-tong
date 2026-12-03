"""Thử quyền bình luận: đăng 1 bình luận dưới một bài có sẵn, rồi (mặc định) xóa luôn sau vài giây để không để rác trên trang.
Chạy bằng workflow "Thu binh luan" trong tab Actions. Cần: ID bài viết và token trang trong secret FB_PAGE_TOKENS."""
import os
import sys
import time

import requests

import chung as dv
from chung import GRAPH, log

TRANG_ID = os.environ.get("TRANG_ID", "").strip()
BAI_ID = os.environ.get("BAI_ID", "").strip()
NOI_DUNG = os.environ.get("NOI_DUNG", "").strip() or "Bình luận thử hệ thống, sẽ được xóa ngay."
XOA = os.environ.get("XOA_SAU", "true").lower() != "false"


def main():
    pages = dv.doc_trang(can_token=True)
    if not pages:
        sys.exit("Không có trang nào (kiểm tra trang.json và secret FB_PAGE_TOKENS).")
    page = next((p for p in pages if p["id"] == TRANG_ID), None) if TRANG_ID else pages[0]
    if not page:
        sys.exit(f"Không thấy trang có ID {TRANG_ID} trong trang.json / FB_PAGE_TOKENS.")
    if not BAI_ID:
        sys.exit("Chưa nhập ID bài viết (BAI_ID). Lấy từ đường dẫn bài, dạng 123456789_987654321.")
    post = BAI_ID if "_" in BAI_ID else f"{page['id']}_{BAI_ID}"
    log(f"Thử bình luận dưới bài {post} của trang «{page['name']}»…")
    try:
        r = requests.post(f"{GRAPH}/{post}/comments", data={"message": NOI_DUNG, "access_token": page["token"]}, timeout=60)
        cid = dv.kiem_tra_fb(r)["id"]
    except Exception as e:
        log("❌ KHÔNG bình luận được:", e)
        sys.exit("Kết luận: token trang này chưa đủ quyền bình luận (cần pages_manage_engagement) hoặc ID bài không đúng. Lấy lại token trang với quyền đó rồi cập nhật FB_PAGE_TOKENS.")
    log(f"✅ Bình luận được! Mã bình luận: {cid}. Quyền đã đủ, chương trình đăng bài sẽ bình luận đầu được.")
    if XOA:
        time.sleep(20)
        try:
            dv.kiem_tra_fb(requests.delete(f"{GRAPH}/{cid}", params={"access_token": page["token"]}, timeout=60))
            log("🧹 Đã xóa bình luận thử.")
        except Exception as e:
            log("⚠️ Không xóa được bình luận thử, anh xóa tay giúp:", e)


if __name__ == "__main__":
    main()
