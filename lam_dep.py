"""Chỉnh ảnh theo cách của nhiếp ảnh gia bán hàng:
cân trắng, cân sáng, bù sáng cho người/xe, hạ nhẹ hậu cảnh, làm mờ rất nhẹ, bố cục lại theo tỷ lệ 4:5 (chuẩn feed Facebook),
làm da khách mịn tự nhiên, tăng nét ở kích thước cuối cùng."""
import io
import os

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

VERSION = "v7 (đo độ sâu + xóa phông DSLR + hoàn thiện)"
GHI = set()                                                          # các bước bị lỗi/bỏ qua trong lần chỉnh này
CANH_MAX = 2400
DO_MIN_DA = float(os.environ.get("LAM_DEP_DA", "0.6"))               # 0 = không làm mịn da
DO_MO_NEN = float(os.environ.get("LAM_MO_HAU_CANH", "0.3"))         # 0 = không làm mờ; 0.3 = nhẹ, 0.5 = vừa, 1 = mờ nhiều
TY_LE = os.environ.get("ANH_TY_LE", "4:5")                           # 4:5 | 1:1 | goc (giữ nguyên tỷ lệ gốc)
RONG_RA = int(os.environ.get("ANH_RONG", "1080"))                    # chiều rộng ảnh xuất ra
LUC = {"s": None}
_W = np.array([0.299, 0.587, 0.114], np.float32)


def tach_chu_the(arr_u8):
    """Mặt nạ vật thể chính (người + xe), giá trị 0..1. Không có thư viện hoặc tách hỏng thì trả về None."""
    try:
        import cv2
        from rembg import new_session, remove
        if LUC["s"] is None:
            LUC["s"] = new_session("u2net")
        m = np.asarray(remove(Image.fromarray(arr_u8), session=LUC["s"], only_mask=True), np.float32) / 255.0
    except Exception as e:
        print("Không tách được chủ thể:", str(e)[:100], flush=True)
        GHI.add("không tách được người/xe: " + str(e)[:80])
        return None
    ty = float((m > 0.5).mean())
    if ty < 0.03 or ty > 0.92:
        return None
    h, w = m.shape
    to = max(h, w)
    m = cv2.dilate(m, np.ones((3, 3), np.uint8), iterations=max(1, int(to * 0.004)))
    k = int(to * 0.012) | 1
    return cv2.GaussianBlur(m, (k, k), 0)


def can_trang(x):
    """Cân trắng nhẹ (gray-world, giới hạn) để bỏ ám xanh/vàng của ánh sáng."""
    tb = x.reshape(-1, 3).mean(0)
    g = np.clip(tb.mean() / np.maximum(tb, 1e-3), 0.96, 1.04)
    return np.clip(x * (0.55 * g + 0.45), 0, 1)


def tone(x):
    luma = x @ _W
    lo, hi = np.percentile(luma, 1.0), np.percentile(luma, 99.5)
    if hi - lo > 0.2:
        x = 0.7 * x + 0.3 * np.clip((x - lo) / (hi - lo), 0, 1)
    m = float(np.clip((x @ _W).mean(), 0.05, 0.95))
    g = float(np.clip(np.log(0.47) / np.log(m), 0.8, 1.25))
    x = np.power(np.clip(x, 0, 1), g)
    s = 3 * x ** 2 - 2 * x ** 3
    return np.clip(0.9 * x + 0.1 * s, 0, 1)


def nhan_chu_the(x, m):
    """Bù sáng nhẹ cho người và xe."""
    h, w = x.shape[:2]
    m3 = m[..., None]
    x = np.power(np.clip(x, 0, 1), 1 - 0.12 * m3)                       # bù sáng chủ thể
    return np.clip(x, 0, 1)


def _dia(r):
    import cv2
    n = int(r) * 2 + 1
    k = np.zeros((n, n), np.float32)
    cv2.circle(k, (n // 2, n // 2), max(1, int(round(r))), 1.0, -1, cv2.LINE_AA)
    return k / k.sum()


def mo_nen_theo_mask(arr_u8, m, do):
    """Xóa phông kiểu máy DSLR: vùng nét sát chủ thể, nền mờ dần theo khoảng cách, mờ bằng ống kính tròn (bokeh)
    làm trong ánh sáng tuyến tính nên điểm sáng ở nền nở thành đốm tròn mềm."""
    import cv2
    h, w = arr_u8.shape[:2]
    to = max(h, w)
    k = do / 0.5                                                  # do = 0.5 là mức vừa
    lin = np.power(arr_u8.astype(np.float32) / 255.0, 2.2)
    wt = 1.0 + 5.0 * np.clip(lin.max(2, keepdims=True) - 0.75, 0, 1)   # điểm sáng nở bokeh
    lop = [arr_u8.astype(np.float32)]
    for f in (0.0025, 0.0050, 0.0075, 0.0100):
        r = max(1.5, to * f * k)
        ker = _dia(r)
        num = cv2.filter2D(lin * wt, -1, ker, borderType=cv2.BORDER_REFLECT)
        den = cv2.filter2D(wt[..., 0], -1, ker, borderType=cv2.BORDER_REFLECT)[..., None]
        lop.append(np.power(np.clip(num / den, 0, 1), 1 / 2.2) * 255.0)
    ngoai = (m < 0.5).astype(np.uint8)
    d = cv2.distanceTransform(ngoai, cv2.DIST_L2, 5)
    t = np.clip((d - to * 0.03) / (to * 0.28), 0, 1)
    t = t * t * (3 - 2 * t)                                       # chuyển tiếp mượt
    t = cv2.GaussianBlur(t, (0, 0), to * 0.012) * 4
    i0 = np.clip(np.floor(t).astype(int), 0, 3)
    fr = (t - i0)[..., None]
    st = np.stack(lop, 0)
    yy, xx = np.mgrid[0:h, 0:w]
    out = st[i0, yy, xx] * (1 - fr) + st[i0 + 1, yy, xx] * fr
    return np.clip(out, 0, 255).astype(np.uint8)


DEPTH_URL = "https://github.com/fabio-sim/Depth-Anything-ONNX/releases/download/v2.0.0/depth_anything_v2_vits.onnx"
DEPTH_FILE = os.environ.get("DEPTH_MODEL", os.path.expanduser("~/.cache/tp_biker/depth_anything_v2_vits.onnx"))


def do_do_sau(arr_u8):
    """Bản đồ độ sâu (1 = gần máy, 0 = xa) bằng Depth Anything V2. Lỗi thì trả về None."""
    try:
        import cv2
        import onnxruntime as ort
        if "d" not in LUC:
            if not os.path.exists(DEPTH_FILE) or os.path.getsize(DEPTH_FILE) < 50_000_000:
                import time
                import urllib.request
                os.makedirs(os.path.dirname(DEPTH_FILE), exist_ok=True)
                for lan in range(4):
                    try:
                        urllib.request.urlretrieve(DEPTH_URL, DEPTH_FILE)
                        break
                    except Exception:
                        if lan == 3:
                            raise
                        time.sleep(5 * (lan + 1))
            LUC["d"] = ort.InferenceSession(DEPTH_FILE, providers=["CPUExecutionProvider"])
        h, w = arr_u8.shape[:2]
        x = cv2.resize(arr_u8, (518, 518), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
        x = ((x - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]).astype(np.float32).transpose(2, 0, 1)[None]
        d = LUC["d"].run(None, {LUC["d"].get_inputs()[0].name: x})[0][0]
        d = cv2.resize(d, (w, h), interpolation=cv2.INTER_CUBIC)
        lo, hi = np.percentile(d, 1), np.percentile(d, 99)
        return np.clip((d - lo) / max(hi - lo, 1e-6), 0, 1).astype(np.float32)
    except Exception as e:
        print("Không đo được độ sâu:", str(e)[:100], flush=True)
        GHI.add("không đo được độ sâu: " + str(e)[:80])
        return None


def mo_nen_nhe(arr_u8, m, do):
    """Xóa phông bằng bản đồ độ sâu như ống kính thật: mặt phẳng nét đặt đúng chỗ người và xe, thứ gì càng xa càng mờ,
    ánh sáng ở nền nở thành đốm tròn mềm (bokeh). Không đo được độ sâu thì dùng cách mờ theo khoảng cách từ chủ thể."""
    import cv2
    d = do_do_sau(arr_u8)
    if d is None:                                                 # không có bản đồ độ sâu thì KHÔNG làm mờ (mờ theo viền người nhìn rất giả)
        GHI.add("bỏ qua xóa phông vì chưa có mô hình độ sâu")
        return arr_u8
    h, w = arr_u8.shape[:2]
    to = max(h, w)
    k = do / 0.5
    vung = m > 0.5
    f = float(np.percentile(d[vung], 35)) if vung.sum() > 100 else float(d.mean())   # độ sâu của chủ thể = mặt phẳng nét
    # làm mượt bản đồ độ sâu theo biên ảnh để không lộ ranh giới
    g = cv2.cvtColor(arr_u8, cv2.COLOR_RGB2GRAY)
    d = cv2.bilateralFilter(d, 9, 0.08, to * 0.01)
    sau = np.clip((f - d - 0.12) / 0.6, 0, 1)                  # xa hơn chủ thể: mờ tăng dần
    gan = np.clip((d - f - 0.12) / 0.5, 0, 1) * 0.5              # sát máy hơn chủ thể (nền đường phía trước): mờ nhẹ
    coc = np.maximum(sau, gan)
    coc = coc * (1 - cv2.GaussianBlur(np.clip(m * 1.0, 0, 1), (0, 0), to * 0.004))        # người và xe luôn nét
    coc = cv2.GaussianBlur(coc, (0, 0), to * 0.006) * 3.2
    lin = np.power(arr_u8.astype(np.float32) / 255.0, 2.2)
    wt = 1.0 + 5.0 * np.clip(lin.max(2, keepdims=True) - 0.75, 0, 1)
    lop = [arr_u8.astype(np.float32)]
    for fr in (0.0018, 0.0036, 0.0054, 0.0075):
        ker = _dia(max(1.5, to * fr * k))
        num = cv2.filter2D(lin * wt, -1, ker, borderType=cv2.BORDER_REFLECT)
        den = cv2.filter2D(wt[..., 0], -1, ker, borderType=cv2.BORDER_REFLECT)[..., None]
        lop.append(np.power(np.clip(num / den, 0, 1), 1 / 2.2) * 255.0)
    i0 = np.clip(np.floor(coc).astype(int), 0, 3)
    fr_ = np.clip(coc - i0, 0, 1)[..., None]
    st = np.stack(lop, 0)
    yy, xx = np.mgrid[0:h, 0:w]
    out = st[i0, yy, xx] * (1 - fr_) + st[i0 + 1, yy, xx] * fr_
    return np.clip(out, 0, 255).astype(np.uint8)


def hoan_thien(arr_u8, m):
    """Bước hoàn thiện như phần mềm chuyên nghiệp: kéo lại vùng tối/vùng cháy sáng, tăng tương phản cục bộ (chi tiết),
    tăng độ tươi (vibrance, chỉ tăng ở màu đang nhạt nên không bị gắt), ấm nhẹ, tăng nét riêng cho chủ thể."""
    import cv2
    lab = cv2.cvtColor(arr_u8, cv2.COLOR_RGB2LAB)
    L = lab[..., 0].astype(np.float32) / 255.0
    nen = cv2.GaussianBlur(L, (0, 0), max(arr_u8.shape[:2]) * 0.03)
    L = L + 0.30 * (1 - nen) * (1 - L) * 0.5 - 0.20 * nen * L * 0.5          # nâng vùng tối, hạ vùng cháy sáng
    cl = cv2.createCLAHE(clipLimit=1.2, tileGridSize=(6, 6)).apply((np.clip(L, 0, 1) * 255).astype(np.uint8)).astype(np.float32) / 255.0
    lab[..., 0] = (np.clip(0.85 * L + 0.15 * cl, 0, 1) * 255).astype(np.uint8)
    x = cv2.cvtColor(lab, cv2.COLOR_LAB2RGB).astype(np.float32) / 255.0
    g = (x @ _W)[..., None]
    sat = np.abs(x - g).max(2, keepdims=True)
    x = g + (x - g) * (1 + 0.08 * (1 - np.clip(sat * 2.2, 0, 1)))              # vibrance
    out = np.clip(x, 0, 1)
    if m is not None:
        bl = cv2.GaussianBlur(out, (0, 0), 1.6)
        det = (out - bl) * 0.30                                                 # tăng nét chi tiết, chỉ ở chủ thể
        out = np.clip(out + det * cv2.GaussianBlur(np.clip(m, 0, 1), (0, 0), 3)[..., None], 0, 1)
    return (out * 255).astype(np.uint8)


def bo_cuc(im, m):
    """Cắt lại theo tỷ lệ chuẩn (4:5 hoặc 1:1): chủ thể có khoảng trống phía trên vừa phải, bỏ bớt trời/tường thừa,
    chủ thể chiếm khoảng 60% chiều cao khung (nhưng không cắt quá 18% để còn thấy biển hiệu)."""
    if TY_LE == "goc":
        return im
    a, b = (4, 5) if TY_LE == "4:5" else (1, 1)
    ar = a / b
    w, h = im.size
    if m is not None:
        ys, xs = np.where(m > 0.5)
        y0, y1 = np.percentile(ys, 0.5), np.percentile(ys, 99.8)
        x0, x1 = np.percentile(xs, 0.2), np.percentile(xs, 99.8)
    else:
        x0, x1, y0, y1 = w * 0.15, w * 0.85, h * 0.2, h * 0.9
    bh = max(y1 - y0, 1)
    if w / h < ar and bh * 1.08 > w / ar:                     # người/xe chiếm gần hết chiều cao: cắt 4:5 sẽ mất đầu hoặc chân, giữ nguyên khung gốc
        return im
    # kích thước khung cắt
    if w / h < ar:                                            # ảnh "cao" hơn khung: giữ nguyên bề rộng, cắt bớt chiều cao
        cw = w
        ch = cw / ar
    else:                                                     # ảnh "rộng" hơn khung: giữ chiều cao, cắt bớt chiều ngang
        ch = h
        cw = ch * ar
    zoom = float(np.clip(bh / (0.60 * ch), 0.96, 1.0))        # chủ thể nhỏ trong khung thì phóng nhẹ vào (tối đa 10%, để còn thấy biển hiệu)
    cw, ch = cw * zoom, ch * zoom
    if cw < (x1 - x0) * 1.08:                                  # luôn chừa lề hai bên chủ thể, không cắt sát mép xe hoặc biển
        cw = min(w, (x1 - x0) * 1.08)
        ch = cw / ar
        if ch > h:
            ch, cw = h, h * ar
    cx = float(np.clip((x0 + x1) / 2 - cw / 2, 0, w - cw))
    top = min(y0 - 0.10 * ch, (h - ch) * 0.25)                 # chừa 10% khung phía trên đầu người; bớt phần sàn phía dưới trước, giữ biển hiệu phía trên
    top = float(np.clip(top, 0, h - ch))
    if y1 > top + ch:                                          # đảm bảo không cắt chân bánh xe
        top = float(np.clip(y1 - ch + 0.02 * ch, 0, h - ch))
    return im.crop((int(cx), int(top), int(cx + cw), int(top + ch)))


def bao_ve_nguoi(arr_u8, m):
    """Mặt nạ đôi khi bỏ sót người đứng sau xe: tìm khuôn mặt rồi thêm vùng mặt + thân vào mặt nạ để luôn được giữ nét."""
    try:
        import cv2
    except ImportError:
        return m
    h, w = arr_u8.shape[:2]
    sc = min(1.0, 1000.0 / max(h, w))
    gray = cv2.equalizeHist(cv2.cvtColor(cv2.resize(arr_u8, None, fx=sc, fy=sc), cv2.COLOR_RGB2GRAY))
    bo = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    mat = bo.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=6, minSize=(max(14, int(gray.shape[1] * 0.04)),) * 2)
    thm = np.zeros((h, w), np.float32)
    for (x, y, fw, fh) in mat:
        x, y, fw, fh = (int(v / sc) for v in (x, y, fw, fh))
        cv2.ellipse(thm, (x + fw // 2, y + int(fh * 0.5)), (int(fw * 0.75), int(fh * 0.85)), 0, 0, 360, 1.0, -1)
        cv2.ellipse(thm, (x + fw // 2, y + int(fh * 2.6)), (int(fw * 1.5), int(fh * 2.0)), 0, 0, 360, 1.0, -1)
    if thm.max() == 0:
        return m
    thm = cv2.GaussianBlur(thm, (0, 0), max(h, w) * 0.006)
    return np.maximum(m, thm)


def lam_mat(img_u8, do=DO_MIN_DA):
    """Tìm khuôn mặt và làm mịn + sáng da nhẹ, chỉ ở vùng da. Không thấy mặt thì giữ nguyên."""
    try:
        import cv2
    except ImportError:
        return img_u8, 0
    h, w = img_u8.shape[:2]
    scale = min(1.0, 1000.0 / max(h, w))
    gray = cv2.equalizeHist(cv2.cvtColor(cv2.resize(img_u8, None, fx=scale, fy=scale), cv2.COLOR_RGB2GRAY))
    bo = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    mat = bo.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=6, minSize=(max(14, int(gray.shape[1] * 0.04)),) * 2)
    out, so = img_u8.astype(np.float32), 0
    for (x, y, fw, fh) in mat:
        bx, by, bw_, bh_ = (int(v / scale) for v in (x, y, fw, fh))
        m = np.zeros((h, w), np.float32)
        cv2.ellipse(m, (int(bx + bw_ / 2), int(by + bh_ * 0.52)), (int(bw_ * 0.52), int(bh_ * 0.62)), 0, 0, 360, 1.0, -1)
        k = int(max(bw_, bh_) * 0.18) | 1
        m = cv2.GaussianBlur(m, (k, k), 0)
        ycc = cv2.cvtColor(img_u8, cv2.COLOR_RGB2YCrCb)
        da = ((ycc[..., 1] > 133) & (ycc[..., 1] < 175) & (ycc[..., 2] > 75) & (ycc[..., 2] < 128)).astype(np.float32)
        m = (m * cv2.GaussianBlur(da, (9, 9), 0))[..., None]
        muot = cv2.bilateralFilter(img_u8, int(max(5, bw_ / 25)) | 1, 32, max(6, bw_ / 14)).astype(np.float32)
        a = m * do
        out = out * (1 - a) + muot * a
        out = 255.0 * np.power(np.clip(out / 255.0, 0, 1), 1 - 0.14 * m * do)      # da sáng hơn, đều màu
        out = out + m * do * np.array([1.5, 0.5, 0], np.float32)                  # ấm rất nhẹ
        so += 1
    return np.clip(out, 0, 255).astype(np.uint8), so


def lam_dep(data, do_da=DO_MIN_DA):
    """Nhận byte ảnh gốc, trả về (byte JPEG đã chỉnh, số khuôn mặt đã làm đẹp)."""
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    im.thumbnail((CANH_MAX, CANH_MAX), Image.LANCZOS)
    x = tone(can_trang(np.asarray(im, np.float32) / 255.0))
    arr = (x * 255).astype(np.uint8)
    m = tach_chu_the(arr)
    if m is not None:
        m = bao_ve_nguoi(arr, m)
        x = nhan_chu_the(x, m)
        arr = (x * 255).astype(np.uint8)
        if DO_MO_NEN > 0:
            arr = mo_nen_nhe(arr, m, DO_MO_NEN)
    arr = hoan_thien(arr, m)
    im = Image.fromarray(arr)
    # bố cục: cắt theo tỷ lệ chuẩn rồi đưa về kích thước đăng
    mm = None
    if m is not None:
        mm = m
    im = bo_cuc(im, mm)
    if TY_LE != "goc":
        w = RONG_RA
        h = int(round(w * im.height / im.width))
        im = im.resize((w, h), Image.LANCZOS)
    im = im.filter(ImageFilter.UnsharpMask(radius=1.0, percent=25, threshold=4))        # tăng nét ở kích thước cuối
    arr, so_mat = lam_mat(np.asarray(im), do_da) if do_da > 0 else (np.asarray(im), 0)
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, "JPEG", quality=92, subsampling=0)
    return buf.getvalue(), so_mat
