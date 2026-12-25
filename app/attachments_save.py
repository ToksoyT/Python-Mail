"""Ekleri toplu kaydetme (arka plan iş parçacığında çağrılır; arayüze dokunmaz)."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

from .utils import safe_filename

log = logging.getLogger(__name__)


def unique_path(folder: Path, filename: str, taken: set) -> Path:
    """Klasörde ve bu kayıt turunda kullanılmamış ad: 'rapor.pdf', 'rapor (1).pdf'…"""
    name = safe_filename(filename)
    p = Path(name)
    stem, suffix = p.stem or "dosya", p.suffix
    target, n = folder / name, 1
    while target.exists() or str(target).casefold() in taken:
        target = folder / f"{stem} ({n}){suffix}"
        n += 1
    taken.add(str(target).casefold())
    return target


def is_blocked(filename: str, blocked_exts) -> bool:
    """Uzantı, diske yazılacak (temizlenmiş) ada göre denetlenir: 'evil.exe.' diske 'evil.exe' olarak yazılır."""
    ext = Path(safe_filename(filename or "")).suffix.lower()
    return bool(ext) and ext in {e.lower() for e in blocked_exts or ()}


def mark_from_internet(path) -> None:
    """Dosyaya Windows'un 'internetten geldi' işaretini (Mark of the Web) koyar; Office Korumalı Görünüm ve
    SmartScreen buna bakar. NTFS olmayan disklerde (ör. FAT32 USB bellek) işaret konamaz, dosya yine kullanılır."""
    if sys.platform != "win32":
        return
    try:
        with open(f"{path}:Zone.Identifier", "w", encoding="ascii", newline="") as f:
            f.write("[ZoneTransfer]\r\nZoneId=3\r\n")
    except OSError as e:
        log.warning("İnternet işareti konamadı: %s", e)


def save_attachments(atts: list[dict], folder, blocked_exts, taken: set | None = None) -> tuple[list[Path], list[str]]:
    """Ekleri klasöre yazar. Şirket politikasınca engelli uzantılar yazılmaz.
    (kaydedilen yollar, atlanan dosya adları) döndürür."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    taken = set() if taken is None else taken
    saved, skipped = [], []
    for att in atts:
        if is_blocked(att.get("filename", ""), blocked_exts):
            skipped.append(att.get("filename", ""))
            continue
        target = unique_path(folder, att.get("filename") or "ek.bin", taken)
        target.write_bytes(att.get("data") or b"")
        mark_from_internet(target)
        saved.append(target)
    return saved, skipped


def save_message_attachments(db, ids, folder, blocked_exts, extract) -> tuple[int, list[str], int]:
    """Birden çok iletinin ekleri: (kaydedilen, atlanan adlar, eki olan ileti sayısı)."""
    taken: set = set()
    total, skipped, msgs = 0, [], 0
    for mid in ids:
        atts = extract(db.get_raw(mid))
        if not atts:
            continue
        msgs += 1
        s, k = save_attachments(atts, folder, blocked_exts, taken)
        total += len(s)
        skipped += k
    return total, skipped, msgs
