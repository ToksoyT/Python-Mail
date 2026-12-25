"""Dışarıda açılan ekler ve önizlemeler için geçici dosyalar (%TEMP%/KurumsalPosta).

Her dosya kendi alt klasörüne yazılır (aynı adlı ekler birbirinin üzerine yazılmaz). Uygulama kapanınca silinir;
başka programda açık (kilitli) ya da kullanıcının değiştirdiği dosyalar bırakılır ve sonraki açılışlarda
MAX_AGE_DAYS günü geçince temizlenir.
"""
from __future__ import annotations

import logging
import os
import shutil
import tempfile
import time
from pathlib import Path

from .utils import safe_filename

log = logging.getLogger(__name__)

MAX_AGE_DAYS = 3
_written: dict[Path, tuple[int, int]] = {}      # dosya -> yazıldığı andaki (mtime_ns, boyut)


def temp_root() -> Path:
    return Path(tempfile.gettempdir()) / "KurumsalPosta"


def _stamp(path: Path) -> tuple[int, int]:
    st = path.stat()
    return st.st_mtime_ns, st.st_size


def write_temp(filename: str, data: bytes) -> Path:
    root = temp_root()
    root.mkdir(mode=0o700, exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix="kp_", dir=root)) / safe_filename(filename)
    path.write_bytes(data)
    _written[path] = _stamp(path)
    return path


def cleanup_session() -> None:
    """Bu çalıştırmada yazılan ve değiştirilmemiş dosyaları siler."""
    for path, stamp in list(_written.items()):
        try:
            if _stamp(path) != stamp:
                continue                        # kullanıcı üzerinde çalışmış: hemen silinmez
            path.unlink()
            path.parent.rmdir()
        except FileNotFoundError:
            pass
        except OSError as e:
            log.info("Geçici dosya silinemedi (açık olabilir): %s", e)
            continue
        _written.pop(path, None)


def _newest_mtime(entry: Path) -> float:
    times = [entry.lstat().st_mtime]
    if entry.is_dir() and not entry.is_symlink():
        times += [p.lstat().st_mtime for p in entry.rglob("*")]
    return max(times)


def purge_old(max_age_days: float = MAX_AGE_DAYS) -> None:
    """Önceki çalıştırmalardan (eski sürümler dahil) kalan dosyaları siler."""
    limit = time.time() - max_age_days * 86400
    try:
        entries = list(temp_root().iterdir())
    except OSError:
        return
    for entry in entries:
        try:
            if _newest_mtime(entry) > limit:
                continue
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                os.remove(entry)
        except OSError as e:
            log.info("Eski geçici dosya silinemedi: %s", e)
