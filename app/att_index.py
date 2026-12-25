"""Ek içinde arama: eklerin adları ve metin içerikleri (Word, Excel, PowerPoint, PDF, metin) arka planda
tam metin indeksine (SQLite FTS5) eklenir.

Performans ve güvenlik:
- Çıkarma işi tek işçili, düşük öncelikli AYRI bir süreçte yapılır: arayüz ve eşitleme hiç yavaşlamaz,
  bozuk / kötü niyetli bir dosya yalnızca o süreci etkiler. Her ileti ayrı görevdir; zaman aşımında süreç
  sonlandırılır, ileti "başarısız" işaretlenir ve bir daha denenmez.
- İşçi ileti ham verisini veritabanından kendisi okur (büyük ekler ana süreçten geçmez).
- İndeks içeriksizdir (content=''): metnin kendisi saklanmaz, yalnızca arama dizini tutulur.
- En yeni iletilerden başlanır; iş bitince işçi süreç kapatılır (bellek boşalır), yeni ileti gelince uyanır.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)

INDEX_VERSION = 1
MAX_ATTS = 63                       # ileti başına (rowid = mid * 64 + sıra)
MAX_ATT_BYTES = 30 * 1024 * 1024    # bundan büyük eklerin yalnızca adı indekslenir
MAX_TEXT_PER_ATT = 150_000          # karakter
MAX_PDF_PAGES = 60
TASK_TIMEOUT = 90                   # sn; tek iletinin eklerini çıkarma süresi sınırı
IDLE_WAIT = 60                      # sn; iş yokken yeni ileti denetimi
BATCH = 25

TEXT_EXTS = {".txt", ".csv", ".tsv", ".log", ".md", ".json", ".xml", ".htm", ".html", ".ics", ".vcf"}

# arama dilindeki tür adları -> dosya uzantıları (FTS 'name' sütununda uzantı ayrı bir sözcüktür)
KIND_EXTS = {
    "excel": ("xlsx", "xls", "xlsm", "xlsb", "csv", "ods"),
    "word": ("docx", "doc", "docm", "rtf", "odt"),
    "powerpoint": ("pptx", "ppt", "pptm", "ppsx", "pps", "odp"),
    "pdf": ("pdf",),
    "resim": ("png", "jpg", "jpeg", "gif", "bmp", "tif", "tiff", "heic", "webp"),
    "arsiv": ("zip", "rar", "7z", "gz"),
}
KIND_LABELS = {"excel": "Excel", "word": "Word", "powerpoint": "PowerPoint", "pdf": "PDF", "resim": "Resim",
               "arsiv": "Arşiv (zip)"}


# ====================================================================== işçi süreç
def _init_worker():
    """İşçi süreç: düşük öncelik + önizlemedeki resim dönüştürmesi kapalı (yalnızca metin gerekir)."""
    if os.name == "nt":
        try:
            import ctypes
            k = ctypes.windll.kernel32
            k.SetPriorityClass(k.GetCurrentProcess(), 0x00004000)        # BELOW_NORMAL_PRIORITY_CLASS
        except Exception:  # noqa: BLE001
            pass
    try:
        from . import office_preview
        office_preview.MAX_IMAGES = 0
    except Exception:  # noqa: BLE001
        pass


_conn_cache: dict[str, sqlite3.Connection] = {}


def _read_raw(db_path: str, mid: int) -> bytes | None:
    conn = _conn_cache.get(db_path)
    if conn is None:
        uri = Path(db_path).resolve().as_uri() + "?mode=ro"
        conn = _conn_cache[db_path] = sqlite3.connect(uri, uri=True, timeout=15)
    row = conn.execute("SELECT raw FROM messages WHERE id=?", (mid,)).fetchone()
    return row[0] if row else None


def _xlsx_text(res: dict) -> str:
    out = []
    for sh in res.get("sheets", []):
        out.append(sh.get("name", ""))
        for row in sh.get("rows", []):
            cells = [c for c in row if c]
            if cells:
                out.append(" ".join(cells))
    return "\n".join(out)


def _pdf_text(data: bytes) -> str:
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(data)
    out, size = [], 0
    try:
        for i in range(min(len(pdf), MAX_PDF_PAGES)):
            page = pdf[i]
            tp = page.get_textpage()
            try:
                t = tp.get_text_range() or ""
            finally:
                tp.close()
                page.close()
            out.append(t)
            size += len(t)
            if size >= MAX_TEXT_PER_ATT:
                break
    finally:
        pdf.close()
    return "\n".join(out)


def attachment_text(name: str, ctype: str, data: bytes) -> str:
    """Ekin aranabilir metni ("" = içerik çıkarılamadı / desteklenmiyor)."""
    if not data or len(data) > MAX_ATT_BYTES:
        return ""
    ext = os.path.splitext(name or "")[1].lower()
    ctype = (ctype or "").lower()
    from .office_preview import convert, office_kind
    kind = office_kind(name or "", data)
    if kind:
        res = convert(kind, data)
        if kind == "xlsx":
            return _xlsx_text(res)
        from .utils import html_to_text
        return html_to_text(res.get("html", ""))
    if ext == ".pdf" or ctype == "application/pdf":
        try:
            return _pdf_text(data)
        except ImportError:
            return ""
    if ext in TEXT_EXTS or ctype.startswith("text/"):
        from .preview import decode_text
        text = decode_text(data, MAX_TEXT_PER_ATT)
        if ext in (".htm", ".html") or ctype == "text/html":
            from .utils import html_to_text
            text = html_to_text(text)
        return text
    return ""


def extract_for_index(source, mid: int | None = None, content: bool = True) -> dict:
    """source: veritabanı yolu (mid ile) ya da ham ileti baytları. Ayrı süreçte çalışır.
    -> {"names": [özgün adlar], "entries": [(katlanmış ad, katlanmış metin)]}"""
    from .database import fold_text
    from .mail_service import extract_attachments
    raw = _read_raw(source, mid) if isinstance(source, str) else source
    names, entries = [], []
    for att in extract_attachments(raw)[:MAX_ATTS]:
        name = att.get("filename") or ""
        text = ""
        if content:
            try:
                text = attachment_text(name, att.get("content_type", ""), att.get("data") or b"")
            except Exception as e:  # noqa: BLE001  (bozuk / şifreli / desteklenmeyen dosya: yalnızca ad)
                log.debug("Ek metni çıkarılamadı (%s): %s", name, e)
        names.append(name)
        # ad: "Fiyat_Listesi-2026.xlsx" -> sözcükler ve uzantı ayrı aranabilsin
        folded_name = fold_text(name).replace("_", " ").replace(".", " ").replace("-", " ")
        entries.append((folded_name, fold_text(text[:MAX_TEXT_PER_ATT])))
    return {"names": names, "entries": entries}


# ====================================================================== ana süreç
class AttachmentIndexer:
    """Arka plan iş parçacığı + tek işçili, düşük öncelikli süreç. Arayüz yalnızca `changed` sayacını okur."""

    def __init__(self, db, content: bool = True):
        self.db = db
        self.content = content
        self.changed = 0                 # her indekslenen iletide artar (arayüz yenilemesi için)
        self._event = threading.Event()
        self._stop = False
        self._pool = None
        self._thread: threading.Thread | None = None
        path = getattr(db, "path", "")
        self._db_path = path if path and path != ":memory:" and not path.startswith("file::memory:") \
            and os.path.exists(path) else None

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="att-index", daemon=True)
            self._thread.start()

    def wake(self):
        self._event.set()

    def stop(self):
        self._stop = True
        self._event.set()
        self._kill_pool()

    # ---- süreç
    def _get_pool(self):
        if self._pool is None:
            from concurrent.futures import ProcessPoolExecutor
            self._pool = ProcessPoolExecutor(max_workers=1, initializer=_init_worker)
        return self._pool

    def _kill_pool(self):
        pool, self._pool = self._pool, None
        if pool is None:
            return
        for p in list(getattr(pool, "_processes", {}).values() or []):
            try:
                p.kill()
            except Exception:  # noqa: BLE001
                pass
        try:
            pool.shutdown(wait=False, cancel_futures=True)
        except Exception:  # noqa: BLE001
            pass

    def _extract(self, mid: int) -> dict:
        from concurrent.futures import TimeoutError as FTimeout
        if self._db_path:
            args = (self._db_path, mid, self.content)
        else:
            args = (self.db.get_raw(mid), None, self.content)
        fut = self._get_pool().submit(extract_for_index, *args)
        try:
            return fut.result(timeout=TASK_TIMEOUT)
        except FTimeout:
            log.warning("Ek indeksleme zaman aşımı (ileti %s); işçi süreç yeniden başlatılıyor", mid)
            self._kill_pool()
            raise

    # ---- döngü
    def _loop(self):
        while not self._stop:
            try:
                mids = self.db.att_pending(BATCH)
            except Exception:  # noqa: BLE001  (veritabanı kapandı vb.)
                log.debug("Ek indeksi: bekleyen iletiler okunamadı", exc_info=True)
                mids = []
            if not mids:
                self._kill_pool()                       # boştayken süreç bellekte durmasın
                self._event.wait(IDLE_WAIT)
                self._event.clear()
                continue
            for mid in mids:
                if self._stop:
                    return
                try:
                    res = self._extract(mid)
                except Exception as e:  # noqa: BLE001
                    if self._stop:
                        return
                    log.info("Ek indekslenemedi (ileti %s): %s", mid, e)
                    res = None
                if self._stop:
                    return
                try:
                    self.db.att_store(mid, res)
                except Exception:  # noqa: BLE001
                    if self._stop:
                        return
                    log.exception("Ek indeksi yazılamadı (ileti %s)", mid)
                    return
                self.changed += 1
            time.sleep(0.02)
