"""Các hàm dùng chung cho chương trình đăng ảnh (đọc cấu hình trang, gọi Claude, kiểm tra phản hồi Facebook)."""
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TRANG_JSON = ROOT / "trang.json"
MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-5-5")
GRAPH = "https://graph.facebook.com/v26.0"
THUONG_HIEU = os.environ.get("THUONG_HIEU", "TP BIKER")
LIEN_HE = os.environ.get("LIEN_HE", "")


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def goi_claude(content, schema, system, effort="medium"):
    import anthropic
    client = anthropic.Anthropic()
    kw = dict(model=MODEL, max_tokens=16000, system=system,
              messages=[{"role": "user", "content": content}],
              output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}})
    try:
        # Nếu bộ lọc an toàn từ chối, API tự chuyển sang model dự phòng
        r = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kw)
    except (TypeError, anthropic.BadRequestError) as e:
        log("Chạy không dùng fallbacks:", str(e)[:150])
        r = client.messages.create(**kw)
    if r.stop_reason == "refusal":
        raise RuntimeError("AI từ chối nội dung này.")
    if r.stop_reason == "max_tokens":
        raise RuntimeError("AI trả lời bị cắt ngang.")
    return json.loads("".join(b.text for b in r.content if b.type == "text"))


SCHEMA_CAPTION = {
    "type": "object",
    "properties": {"captions": {"type": "array", "items": {
        "type": "object",
        "properties": {"so_thu_tu": {"type": "integer"}, "caption": {"type": "string"}, "binh_luan_dau": {"type": "string"}},
        "required": ["so_thu_tu", "caption", "binh_luan_dau"], "additionalProperties": False}}},
    "required": ["captions"], "additionalProperties": False,
}


def kiem_tra_fb(r):
    try:
        j = r.json()
    except Exception:
        raise RuntimeError(f"Facebook trả về không đọc được (HTTP {r.status_code}): {r.text[:200]}")
    if "error" in j:
        raise RuntimeError("Facebook: " + str(j["error"].get("message")))
    if r.status_code >= 400:
        raise RuntimeError(f"Facebook HTTP {r.status_code}: {r.text[:200]}")
    return j


def doc_json(txt, ten, mong_doi):
    """Đọc JSON, chịu được lỗi dán thường gặp (dấu nháy bao ngoài, dấu nháy đơn, ký tự BOM). Lỗi thì báo rõ tên chỗ sai."""
    t = (txt or "").replace("\ufeff", "").strip()
    if len(t) > 1 and t[0] == t[-1] and t[0] in "'\"" and t[1] in "{[":
        t = t[1:-1].strip()
    try:
        kq = json.loads(t)
    except ValueError as e1:
        try:
            import ast
            kq = ast.literal_eval(t)
        except Exception:
            dau = repr(t[:12]) if t else "(rỗng)"
            raise RuntimeError(f"{ten} không phải JSON hợp lệ ({e1}). Phần đầu nội dung đang là: {dau}. "
                               f"Nội dung đúng phải bắt đầu bằng {mong_doi}.")
    if not isinstance(kq, (list if mong_doi == "[" else dict)):
        raise RuntimeError(f"{ten} sai dạng: cần bắt đầu bằng {mong_doi}.")
    return kq


def doc_trang(can_token=True):
    cfg = doc_json(TRANG_JSON.read_text(encoding="utf-8") if TRANG_JSON.exists() else "[]", "File trang.json", "[")
    tokens = {}
    if can_token:
        tokens = doc_json(os.environ.get("FB_PAGE_TOKENS", "{}"), "Secret FB_PAGE_TOKENS", "{")
        if not tokens:
            raise RuntimeError("Secret FB_PAGE_TOKENS đang trống. Hãy tạo secret này (dán dòng JSON mã trang từ Colab).")
    pages, thieu = [], []
    for p in cfg:
        if "id" not in p or not p.get("bat", True):      # dòng cấu hình như {"so_ban": 3} không phải trang
            continue
        if not can_token:
            pages.append({**p, "id": str(p["id"]), "token": None})
        elif str(p["id"]) in tokens:
            pages.append({**p, "id": str(p["id"]), "token": tokens[str(p["id"])]})
        else:
            thieu.append(p["name"])
    if thieu:
        log("Bỏ qua trang chưa có mã truy cập:", ", ".join(thieu))
    return pages
