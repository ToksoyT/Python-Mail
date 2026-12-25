"""CPU-yoğun MIME ayrıştırmayı ayrı bir süreçte (process) yapar.

Python'da arka plan iş parçacığı saf-Python ayrıştırma yaparken GIL'i tutar; Tk arayüzü her çağrıda GIL için
beklediğinden eşitleme sırasında arayüz 40-50 kat yavaşlar (ölçüldü). Ayrı süreçte ayrıştırma bu etkiyi kaldırır.
Süreç başlatılamazsa (ör. kısıtlı ortam) aynı iş parçacığında ayrıştırmaya geri dönülür.
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ProcessPoolExecutor

log = logging.getLogger(__name__)

_pool: ProcessPoolExecutor | None = None
_lock = threading.Lock()
_disabled = False


def parse_for_db(raw: bytes) -> dict | None:
    """Ham iletiyi veritabanı kaydına çevirir (önizleme dahil). Ham veri geri gönderilmez (gereksiz kopya)."""
    from .database import make_preview
    from .mail_service import parse_message
    try:
        info = parse_message(raw)
        info.pop("raw", None)
        if not info.get("preview"):
            info["preview"] = make_preview(info.get("body_text", ""), info.get("body_html", ""))
        return info
    except Exception:  # noqa: BLE001
        log.exception("İleti ayrıştırılamadı")
        return None


def _get_pool() -> ProcessPoolExecutor | None:
    global _pool
    with _lock:
        if _pool is None and not _disabled:
            _pool = ProcessPoolExecutor(max_workers=2)
        return _pool


def _disable(reason):
    global _pool, _disabled
    log.warning("Ayrı süreçte ayrıştırma kapatıldı, iş parçacığında devam: %s", reason)
    with _lock:
        _disabled = True
        if _pool is not None:
            _pool.shutdown(wait=False, cancel_futures=True)
        _pool = None


def parse_many(raws: list[bytes]) -> list[dict | None]:
    """Sırayı koruyarak ayrıştırır; ayrıştırılamayanlar için None. Dönen kayıtlara 'raw' eklenir."""
    results = None
    pool = _get_pool()
    if pool is not None:
        try:
            results = list(pool.map(parse_for_db, raws))
        except Exception as e:  # noqa: BLE001  (BrokenProcessPool, pickle hataları vb.)
            _disable(e)
    if results is None:
        results = [parse_for_db(r) for r in raws]
    for info, raw in zip(results, raws):
        if info is not None:
            info["raw"] = raw
            info["size"] = len(raw)
    return results


def shutdown():
    global _pool
    with _lock:
        if _pool is not None:
            _pool.shutdown(wait=False, cancel_futures=True)
        _pool = None


def run_isolated(fn, *args):
    """Güvenilmeyen veriyi işleyen bir işlevi ayrı süreçte çalıştırır (çökme / donma arayüzü etkilemez)."""
    from concurrent.futures.process import BrokenProcessPool
    global _pool
    pool = _get_pool()
    if pool is None:
        return fn(*args)
    try:
        return pool.submit(fn, *args).result()
    except BrokenProcessPool:
        # Dosya işçi süreci çökertti: aynı veriyi ana süreçte denemek tehlikeli -> havuzu yenile, hata ver
        with _lock:
            if _pool is pool:
                _pool = None
        pool.shutdown(wait=False, cancel_futures=True)
        raise RuntimeError("Dosya işlenirken önizleme süreci beklenmedik biçimde kapandı "
                           "(dosya bozuk olabilir).") from None


def extract_attachments_isolated(raw: bytes | None) -> list[dict]:
    """Ekleri ayrı süreçte çözer (büyük eklerde arayüz donmasın); olmazsa aynı iş parçacığında."""
    from .mail_service import extract_attachments
    if not raw:
        return []
    pool = _get_pool()
    if pool is not None:
        try:
            return pool.submit(extract_attachments, raw).result()
        except Exception as e:  # noqa: BLE001
            _disable(e)
    return extract_attachments(raw)


def make_previews(items: list[tuple]) -> list[str]:
    """[(body_text, body_html)] -> önizleme satırları (ayrı süreçte toplu üretim için)."""
    from .database import make_preview
    out = []
    for text, html in items:
        try:
            out.append(make_preview(text or "", html or ""))
        except Exception:  # noqa: BLE001
            out.append(None)
    return out
