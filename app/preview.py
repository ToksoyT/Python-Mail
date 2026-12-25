"""Ek önizleme: resim ve PDF sayfalarını PNG'ye çevirir.

Ekler güvenilmeyen veridir; çözümleme ayrı süreçte (parsing havuzu) yapılır, böylece bozuk / kötü
niyetli bir dosya arayüzü dondurup çökertemez. PDF için isteğe bağlı 'pypdfium2' kütüphanesi kullanılır.
"""
from __future__ import annotations

import io
from pathlib import Path

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".ico"}
TEXT_EXT = {".txt", ".log", ".csv", ".json", ".xml", ".md", ".ini", ".cfg", ".yaml", ".yml", ".sql"}
MAX_PREVIEW_BYTES = 60 * 1024 * 1024
MAX_PIXELS = 60_000_000            # açılan resim için üst sınır (sıkıştırma bombası koruması)
MAX_RENDER = 4000                  # üretilen görüntünün en uzun kenarı


def kind_of(att: dict) -> str | None:
    """'image' | 'pdf' | 'text' | 'office' | 'legacy' | None"""
    ext = Path(att.get("filename") or "").suffix.lower()
    ctype = (att.get("content_type") or "").lower()
    data = att.get("data") or b""
    from .office_preview import legacy_kind, office_kind
    if office_kind(att.get("filename") or "", data[:4] if ext else data):
        return "office"
    if legacy_kind(att.get("filename") or ""):
        return "legacy"
    if ext == ".pdf" or ctype == "application/pdf" or data[:5] == b"%PDF-":
        return "pdf"
    if ext in IMAGE_EXT or (ctype.startswith("image/") and ctype not in ("image/svg+xml",)):
        return "image"
    if ext in TEXT_EXT or ctype.startswith("text/plain") or ctype == "text/csv":
        return "text"
    return None


def pdf_supported() -> bool:
    try:
        import pypdfium2  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _png(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=False, compress_level=1)
    return buf.getvalue()


def render_image(data: bytes, width: int | None, height: int | None, zoom: float = 0.0) -> dict:
    """width/height: sığdırılacak alan. zoom>0 ise özgün boyutun katı olarak ölçeklenir."""
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    img = Image.open(io.BytesIO(data))
    frames = getattr(img, "n_frames", 1)
    img.seek(0)
    img = ImageOps.exif_transpose(img)
    ow, oh = img.size
    if zoom > 0:
        scale = zoom
    else:
        scale = min(1.0, (width or ow) / ow, (height or oh) / oh)
    scale = min(scale, MAX_RENDER / max(ow, oh))
    w, h = max(1, round(ow * scale)), max(1, round(oh * scale))
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGBA" if "A" in img.mode or "transparency" in img.info else "RGB")
    if (w, h) != (ow, oh):
        img = img.resize((w, h), Image.LANCZOS if scale < 1 else Image.NEAREST if scale >= 3 else Image.BICUBIC)
    return {"png": _png(img), "w": w, "h": h, "orig": (ow, oh), "scale": scale, "frames": frames,
            "format": (Image.open(io.BytesIO(data)).format or "")}


def render_pdf_page(data: bytes, page: int, width: int | None, zoom: float = 0.0) -> dict:
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(data)
    try:
        count = len(pdf)
        page = max(0, min(page, count - 1))
        pg = pdf[page]
        pw, ph = pg.get_size()                     # pt (1/72 inç)
        scale = zoom * 96 / 72 if zoom > 0 else (width or pw) / pw
        scale = max(0.1, min(scale, MAX_RENDER / max(pw, ph)))
        img = pg.render(scale=scale).to_pil()
        pg.close()
        title = ""
        try:
            title = (pdf.get_metadata_dict() or {}).get("Title", "")
        except Exception:  # noqa: BLE001
            pass
        return {"png": _png(img), "w": img.width, "h": img.height, "page": page, "pages": count,
                "scale": scale * 72 / 96, "title": title}
    finally:
        pdf.close()


def decode_text(data: bytes, limit: int = 400_000) -> str:
    raw = data[:limit]
    for enc in ("utf-8-sig", "cp1254", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    text = text.replace("\r\n", "\n").replace("\x00", "")
    if len(data) > limit:
        text += "\n\n[… dosyanın devamı önizlemede gösterilmiyor …]"
    return text


MAX_INLINE_IMAGES = 40
REMOTE_MAX_BYTES = 4 * 1024 * 1024       # tek uzak resim
REMOTE_TOTAL_BYTES = 40 * 1024 * 1024    # ileti başına toplam
REMOTE_TIMEOUT = 8


def fetch_remote_images(requests: list[dict], workers: int = 6) -> dict:
    """Uzak (http/https) resimleri indirir: {n: bayt}. Yalnızca kullanıcı isteyince çağrılır.
    Çerez / kimlik bilgisi gönderilmez; boyut ve süre sınırlıdır; aynı adres bir kez indirilir."""
    import threading
    from concurrent.futures import ThreadPoolExecutor
    import requests as rq
    total = [0]
    lock = threading.Lock()
    by_url: dict[str, list[int]] = {}
    for r in requests:
        by_url.setdefault(r["src"], []).append(r["n"])
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept": "image/*"}

    def one(url):
        if not url.lower().startswith(("http://", "https://")):
            return url, None
        try:
            with rq.get(url, headers=headers, timeout=REMOTE_TIMEOUT, stream=True, allow_redirects=True) as resp:
                if resp.status_code != 200:
                    return url, None
                ctype = resp.headers.get("Content-Type", "").lower()
                if ctype and not ctype.startswith(("image/", "application/octet-stream", "binary/")):
                    return url, None
                buf = bytearray()
                for chunk in resp.iter_content(65536):
                    buf += chunk
                    if len(buf) > REMOTE_MAX_BYTES:
                        return url, None
                with lock:
                    if total[0] + len(buf) > REMOTE_TOTAL_BYTES:
                        return url, None
                    total[0] += len(buf)
                return url, bytes(buf)
        except Exception:  # noqa: BLE001  (erişilemeyen resim: yer tutucu kalır)
            return url, None

    out = {}
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="img") as pool:
        for url, data in pool.map(one, list(by_url)):
            if data:
                for n in by_url[url]:
                    out[n] = data
    return out


def render_inline_images(raw: bytes | None, requests: list[dict], max_w: int, blobs: dict | None = None) -> dict:
    """E-postadaki satır içi resimleri (cid: ve data:) ya da indirilmiş uzak resimleri (blobs: {n: bayt})
    PNG'ye çevirir: {n: png}. Ayrı süreçte çalışır."""
    import base64
    from email import policy
    from email.parser import BytesParser
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    parts = {}
    if raw and any(r["src"].lower().startswith("cid:") for r in requests):
        msg = BytesParser(policy=policy.default).parsebytes(raw)
        for part in msg.walk():
            if part.is_multipart() or part.get_content_maintype() != "image":
                continue
            data = None
            for key in (part.get("Content-ID"), part.get_filename(), part.get("Content-Location")):
                if key:
                    key = str(key).strip().strip("<>").lower()
                    if key not in parts:
                        if data is None:
                            data = part.get_payload(decode=True) or b""
                        parts[key] = data
    out = {}
    limit = MAX_INLINE_IMAGES + (len(blobs) if blobs else 0)
    for r in requests[:limit]:
        src = r["src"]
        if blobs is not None:
            data = blobs.get(r["n"])
        elif src.lower().startswith("cid:"):
            key = src[4:].strip().strip("<>").lower()
            data = parts.get(key) or parts.get(key.split("@")[0])
        else:
            try:
                data = base64.b64decode(src.split(";base64,", 1)[1]) if ";base64," in src[:200] else None
            except ValueError:
                data = None
        if not data:
            continue
        try:
            img = Image.open(io.BytesIO(data))
            img.seek(0)
            img = ImageOps.exif_transpose(img)
            if img.width <= 3 and img.height <= 3:     # izleme pikseli
                continue
            w, h = r.get("w") or 0, r.get("h") or 0
            if w and not h:
                h = round(img.height * w / img.width)
            elif h and not w:
                w = round(img.width * h / img.height)
            if not w:
                w, h = img.size
            if w > max_w:
                h, w = round(h * max_w / w), max_w
            w, h = max(1, min(w, MAX_RENDER)), max(1, min(h, MAX_RENDER))
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGBA" if "A" in img.mode or "transparency" in img.info else "RGB")
            if img.mode == "RGBA":                 # e-posta zemini beyaz
                bg = Image.new("RGB", img.size, "#FFFFFF")
                bg.paste(img, mask=img.split()[3])
                img = bg
            if (w, h) != img.size:
                img = img.resize((w, h), Image.LANCZOS)
            out[r["n"]] = _png(img)
        except Exception:  # noqa: BLE001  (bozuk resim: yer imi boş kalır)
            continue
    return out
