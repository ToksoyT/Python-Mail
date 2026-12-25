"""PST veri dosyaları: bilgisayardaki .pst dosyalarının bulunması, listesi ve önbelleğe indekslenmesi.

- Her PST'nin ayrı önbelleği vardır: data/pst/<anahtar>.db (hesap önbellekleriyle karışmaz, sunucuya gitmez)
- İndeksleme ayrı bir süreçte (daemon) çalışır: arayüz hiç beklemez; uygulama kapanınca süreç de sonlanır,
  bir sonraki açılışta kaldığı yerden devam eder
- 1. aşama: klasörler + içerik tablosu (konu, gönderen, tarih) -> liste hemen görünür
- 2. aşama: ileti gövdeleri ve ekler MIME'a çevrilir (en yeniden eskiye); açılan ileti beklemeden çevrilir
- PST dosyası yalnızca okunur; değişirse (boyut / tarih) önbellek yeniden oluşturulur
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path

from .config import DATA_DIR

log = logging.getLogger(__name__)

PST_DIR = DATA_DIR / "pst"
REGISTRY_FILE = DATA_DIR / "pst_files.json"
BATCH = 20
UPDATE_COLS = ("message_id", "in_reply_to", "references_hdr", "subject", "sender", "to_addrs", "cc_addrs",
               "bcc_addrs", "body_text", "body_html", "importance", "classification", "has_attachments", "size",
               "preview")


# ===================================================================== liste
def norm(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def pst_key(path) -> str:
    return hashlib.sha1(norm(path).encode("utf-8")).hexdigest()[:16]


def cache_path(path) -> Path:
    return PST_DIR / f"{pst_key(path)}.db"


def open_cache(path):
    """Arayüz tarafı önbellek bağlantısı (yoksa boş oluşturulur; indeksleyici doldurur)."""
    from .database import Database
    PST_DIR.mkdir(parents=True, exist_ok=True)
    db = Database(cache_path(path))
    get_meta(db)
    return db


def load_registry() -> dict:
    try:
        data = json.loads(REGISTRY_FILE.read_text(encoding="utf-8"))
        return {"files": list(data.get("files", [])), "hidden": list(data.get("hidden", []))}
    except (OSError, ValueError):
        return {"files": [], "hidden": []}


def save_registry(reg: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = REGISTRY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(REGISTRY_FILE)


def candidate_dirs() -> list[Path]:
    home = Path.home()
    out = []
    for docs in [home / "Documents", home / "Belgeler"] + list(home.glob("OneDrive*/Documents")) + \
            list(home.glob("OneDrive*/Belgeler")):
        out += [docs / "Outlook Files", docs / "Outlook Dosyaları", docs]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        out.append(Path(local) / "Microsoft" / "Outlook")
    out += [home / "Desktop", home / "Masaüstü", home / "Downloads"]
    seen, res = set(), []
    for d in out:
        k = norm(d)
        if k not in seen:
            seen.add(k)
            res.append(d)
    return res


def discover() -> list[str]:
    """Bilinen konumlarda .pst arar (yalnızca dosya adları; içerik okunmaz, alt klasörlere inilmez)."""
    found = []
    for d in candidate_dirs():
        try:
            with os.scandir(d) as it:
                for e in it:
                    if e.is_file() and e.name.lower().endswith(".pst"):
                        found.append(e.path)
        except OSError:
            continue
    return found


def refresh_registry() -> list[str]:
    """Kayıtlı + yeni bulunan (kullanıcının kaldırmadıkları) PST'ler; artık olmayan dosyalar listeden düşer."""
    reg = load_registry()
    hidden = {norm(p) for p in reg["hidden"]}
    files, seen = [], set()
    for p in reg["files"] + discover():
        k = norm(p)
        if k in seen or k in hidden or not os.path.isfile(p):
            continue
        seen.add(k)
        files.append(p)
    if files != reg["files"]:
        reg["files"] = files
        save_registry(reg)
    return files


def add_file(path) -> None:
    reg = load_registry()
    k = norm(path)
    reg["hidden"] = [p for p in reg["hidden"] if norm(p) != k]
    if k not in {norm(p) for p in reg["files"]}:
        reg["files"].append(str(path))
    save_registry(reg)


def remove_file(path, delete_cache: bool = True) -> None:
    reg = load_registry()
    k = norm(path)
    reg["files"] = [p for p in reg["files"] if norm(p) != k]
    if k not in {norm(p) for p in reg["hidden"]}:
        reg["hidden"].append(str(path))
    save_registry(reg)
    if delete_cache:
        delete_cache_files(path)


def delete_cache_files(path, attempts: int = 1) -> bool:
    """Önbelleği siler. Pencere / indeksleme süreci dosyayı kısa süre açık tutuyor olabilir: yeniden dener."""
    import time
    base = cache_path(path)
    ok = True
    for suffix in ("-wal", "-shm", ""):
        f = f"{base}{suffix}"
        for i in range(attempts):
            try:
                if os.path.exists(f):
                    os.remove(f)
                break
            except OSError:
                if i == attempts - 1:
                    ok = False
                else:
                    time.sleep(0.2)
    return ok


# ===================================================================== önbellek durumu
META_SQL = "CREATE TABLE IF NOT EXISTS pst_meta(key TEXT PRIMARY KEY, value TEXT)"


def file_sig(path) -> str:
    st = os.stat(path)
    return f"{st.st_size}:{int(st.st_mtime)}"


def get_meta(db) -> dict:
    with db.lock:
        db.conn.execute(META_SQL)
    return {r[0]: r[1] for r in db._all("SELECT key, value FROM pst_meta")}


def set_meta(db, **kv) -> None:
    with db.lock:
        db.conn.execute(META_SQL)
        db.conn.executemany("INSERT OR REPLACE INTO pst_meta(key, value) VALUES(?, ?)",
                            [(k, str(v)) for k, v in kv.items()])
        db.conn.commit()


def progress(db) -> dict:
    """{'state': 'new'|'listing'|'bodies'|'done'|'error', 'total', 'done', 'error', 'name'}"""
    m = get_meta(db)
    total = int(m.get("total") or 0)
    done = total - int(db._one("SELECT COUNT(*) FROM messages WHERE raw IS NULL")[0]) if total else 0
    return {"state": m.get("state", "new"), "total": total, "done": max(0, done), "error": m.get("error", ""),
            "name": m.get("store_name", "")}


def _db_date(dt) -> str | None:
    from .utils import DB_DATE_FMT
    return dt.strftime(DB_DATE_FMT) if dt else None


def _update_from_mime(db, mid: int, raw: bytes | None, info: dict | None):
    """Çevrilmiş iletiyi satıra yazar (çağıran kilidi / işlemi yönetir)."""
    if info is None:
        db.conn.execute("UPDATE messages SET raw=?, body_text=?, preview=? WHERE id=?",
                        (b"", "(Bu ileti PST dosyasından okunamadı.)", "(okunamadı)", mid))
        return
    vals = [info.get(c) if info.get(c) is not None else "" for c in UPDATE_COLS]
    db.conn.execute(f"UPDATE messages SET {', '.join(c + '=?' for c in UPDATE_COLS)}, raw=? WHERE id=?",
                    vals + [raw, mid])


def convert_message(reader, nid: int):
    """(raw, info) ya da (None, None). Ayrıştırma bu süreçte yapılır."""
    from .parsing import parse_for_db
    try:
        raw = reader.message_mime(nid)
        info = parse_for_db(raw)
        if info is not None:
            info["has_attachments"] = int(bool(info.get("has_attachments")))
            info["size"] = len(raw)
        return raw, info
    except Exception:  # noqa: BLE001
        log.exception("PST iletisi çevrilemedi (nid=%s)", nid)
        return None, None


# ===================================================================== indeksleme (ayrı süreç)
def index_pst(path: str, db_path: str) -> None:
    """Ayrı süreçte çalışır. Kesilirse bir sonraki çalıştırmada kaldığı yerden devam eder."""
    from .database import Database
    from .pst import PSTError, PSTReader
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    db = Database(db_path)
    try:
        sig = file_sig(path)
        meta = get_meta(db)
        if meta.get("sig") != sig:
            with db.lock:
                db.conn.execute("DELETE FROM messages")
                db.conn.execute("DELETE FROM user_folders")
                db.conn.execute("DELETE FROM pst_meta")
                db.conn.commit()
            set_meta(db, sig=sig, path=path, state="listing", total=0, error="")
            meta = get_meta(db)
        try:
            reader = PSTReader(path)
        except (PSTError, OSError) as e:
            set_meta(db, state="error", error=str(e))
            return
        with reader:
            if meta.get("listed") != sig:
                set_meta(db, state="listing", store_name=reader.store_name())
                folders = reader.folders()
                db.set_user_folders([{"key": f"P:{f['nid']}", "name": f["name"],
                                      "parent": f"P:{f['parent']}" if f["parent"] else "ROOT",
                                      "server_id": str(f["nid"])} for f in folders])
                total = 0
                for f in folders:
                    try:
                        rows = reader.contents(f["nid"])
                    except PSTError as e:
                        log.warning("PST klasörü okunamadı: %s", e)
                        continue
                    data = [(f"P:{f['nid']}", m["nid"], m["subject"], m["sender"], m["to"], _db_date(m["date"]),
                             int(m["is_read"]), int(m["has_att"]), int(m["size"] or 0),
                             {2: "high", 0: "low"}.get(m["importance"], "normal")) for m in rows]
                    with db.lock:
                        db.conn.executemany(
                            "INSERT OR IGNORE INTO messages(folder, uid, subject, sender, to_addrs, date, is_read, "
                            "has_attachments, size, importance, raw, preview) VALUES(?,?,?,?,?,?,?,?,?,?,NULL,'')",
                            data)
                        db.conn.commit()
                    total += len(data)
                set_meta(db, listed=sig, total=total, state="bodies")
            set_meta(db, state="bodies")
            while True:
                rows = db._all("SELECT id, uid FROM messages WHERE raw IS NULL ORDER BY date DESC LIMIT ?",
                               (BATCH,))
                if not rows:
                    break
                done = [(r["id"], *convert_message(reader, r["uid"])) for r in rows]   # kilit dışında
                with db.lock:
                    for mid, raw, info in done:
                        # arayüz bu sırada iletiyi kendisi çevirmiş olabilir
                        if db.conn.execute("SELECT raw IS NULL FROM messages WHERE id=?", (mid,)).fetchone()[0]:
                            _update_from_mime(db, mid, raw, info)
                    db.conn.commit()
            set_meta(db, state="done")
    except Exception as e:  # noqa: BLE001
        log.exception("PST indekslenemedi: %s", path)
        try:
            set_meta(db, state="error", error=str(e)[:300])
        except Exception:  # noqa: BLE001
            pass
    finally:
        db.close()


class Indexer:
    """Arayüz tarafı: PST'leri sırayla ayrı süreçte indeksler."""

    def __init__(self):
        self.queue: list[str] = []
        self.proc = None
        self.current: str | None = None

    def request(self, path: str, front: bool = False):
        k = norm(path)
        if self.current and norm(self.current) == k:
            return
        self.queue = [p for p in self.queue if norm(p) != k]
        self.queue.insert(0, path) if front else self.queue.append(path)
        self.pump()

    def pump(self) -> str | None:
        """Bitmiş süreci toplar, sıradakini başlatır. Biten dosyanın yolunu döndürür."""
        finished = None
        if self.proc is not None and not self.proc.is_alive():
            self.proc.join(timeout=0)
            finished, self.proc, self.current = self.current, None, None
        if self.proc is None and self.queue:
            import multiprocessing as mp
            path = self.queue.pop(0)
            ctx = mp.get_context("spawn")
            self.proc = ctx.Process(target=index_pst, args=(path, str(cache_path(path))), daemon=True,
                                    name="pst-index")
            self.current = path
            try:
                self.proc.start()
            except Exception:  # noqa: BLE001
                log.exception("PST indeksleme süreci başlatılamadı")
                self.proc, self.current = None, None
        return finished

    @property
    def busy(self) -> bool:
        return self.proc is not None

    def stop(self):
        self.queue.clear()
        if self.proc is not None and self.proc.is_alive():
            try:
                self.proc.terminate()
            except Exception:  # noqa: BLE001
                pass
        self.proc = None
        self.current = None
