"""Posta arka uçlarının (Exchange / Microsoft 365 / IMAP) ortak arayüzü."""
from __future__ import annotations

import logging
import threading
from contextlib import contextmanager

log = logging.getLogger(__name__)

LOCAL_FOLDERS = ["INBOX", "SENT", "DRAFTS", "ARCHIVE", "JUNK", "TRASH"]
OPTIONAL_FOLDERS = {"ARCHIVE", "JUNK"}


class MailError(Exception):
    pass


class RuleBlobExists(Exception):
    """Exchange: posta kutusunda Outlook'un kural kaydı var; üzerine yazmak Outlook'taki yalnızca istemci
    tarafında çalışan kuralları silebilir. Kullanıcı onayıyla force=True ile yeniden denenir."""


class AuthError(MailError):
    """Kimlik doğrulama hatası: oturum yeniden açılmalı."""


class ReadOnlyError(MailError):
    """Sunucudaki kişi / grup / dizin verisini değiştirecek bir istek engellendi."""


# Adres defteri, kişiler ve gruplar yalnızca yereldir; sunucudaki şirket dizini SALT OKUNUR kullanılır.
# Bu yollara GET dışında bir istek (ekleme, güncelleme, silme, gruptan çıkarma...) asla gönderilmez.
_DIRECTORY_PATHS = ("/me/contacts", "/me/contactfolders", "/users", "/groups", "/me/people", "/people",
                    "/directoryobjects", "/me/memberof", "/me/manager", "/me/directreports", "/contacts",
                    "/orgcontact", "/$batch")


def guard_directory_write(method: str, path: str) -> None:
    if (method or "GET").upper() in ("GET", "HEAD"):
        return
    p = (path or "").split("?", 1)[0].lower()
    if p.startswith("http"):
        p = "/" + p.split("/", 4)[-1] if p.count("/") >= 4 else p   # https://host/v1.0/xxx -> /xxx
    if any(p == x or p.startswith(x + "/") or p.startswith(x + "(") for x in _DIRECTORY_PATHS):
        logging.getLogger(__name__).warning("Engellenen sunucu yazma isteği: %s %s", method, p)
        raise ReadOnlyError("Kişi, grup ve şirket dizini salt okunurdur; sunucuda değişiklik yapılamaz.")


class BaseBackend:
    kind = "base"
    label = ""
    saves_sent_copy = False      # Sunucu gönderilen iletiyi kendisi Gönderilmiş Öğeler'e kaydediyor mu?
    supports_directory = False   # Şirket dizini (GAL) araması
    needs_password = True

    def __init__(self, cfg, db, password_getter):
        self.cfg = cfg
        self.db = db
        self._password = password_getter
        # Arka plan iş parçacığından çağrılır: on_progress(local, indirilen, toplam), on_batch(local)
        self.on_progress = None
        self.on_batch = None
        self.on_folders = None       # kullanıcı klasörü listesi değişti
        self.on_new = None           # on_new(local, [yeni ileti id], initial) — kurallar ve bildirimler (arka planda)
        self._tls = threading.local()        # iş parçacığına özel ayarlar (yoklama ile tam eşitleme aynı anda)
        self._folder_locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self.cancelled = False               # pencere kapanınca süren tam eşitleme yarıda bırakılır

    @property
    def _limit_override(self):
        return getattr(self._tls, "limit", None)

    @_limit_override.setter
    def _limit_override(self, value):
        self._tls.limit = value

    def _lock_for(self, local: str) -> threading.Lock:
        with self._locks_guard:
            return self._folder_locks.setdefault(local, threading.Lock())

    @contextmanager
    def folder_lock(self, local: str, wait: bool = True):
        """Aynı klasörün iki iş parçacığında aynı anda eşitlenmesini önler. wait=False iken klasör meşgulse
        False verir (yoklama o turu atlar)."""
        lock = self._lock_for(local)
        ok = lock.acquire() if wait else lock.acquire(blocking=False)
        try:
            yield ok
        finally:
            if ok:
                lock.release()

    def sync_folder_locked(self, local: str) -> int:
        with self.folder_lock(local):
            return self.sync_folder(local)

    # ---- alt sınıfların uygulaması gerekenler
    def verify(self) -> dict:
        """Bağlanır, kimliği doğrular. {'display_name', 'server', ...} döndürür."""
        raise NotImplementedError

    def sync_folder(self, local: str) -> int:
        raise NotImplementedError

    def set_flag(self, items, flag: str, value: bool):
        raise NotImplementedError

    def move(self, items, target: str):
        raise NotImplementedError

    def delete_permanent(self, items):
        raise NotImplementedError

    def send(self, msg, recipients) -> list[str]:
        raise NotImplementedError

    def list_server_folders(self) -> list[str]:
        return []

    # ---- renkli kategoriler (Outlook ile ortak)
    supports_categories = False

    def category_master(self) -> list[dict]:
        """Sunucudaki ana kategori listesi: [{name, color}] — color: Outlook ön ayar numarası (0-24, -1 yok)."""
        return []

    def set_categories(self, items, categories: list[str]) -> None:
        raise MailError("Bu hesap türünde kategoriler sunucuya yazılamıyor.")

    # ---- sunucu taslakları (Outlook / telefonla ortak Taslaklar klasörü)
    supports_server_drafts = False

    def save_draft(self, raw: bytes):
        """Taslağı sunucuya yeni öğe olarak yazar; sunucu kimliğini (uid) döndürür."""
        raise MailError("Bu hesap türünde taslaklar sunucuya kaydedilemiyor.")

    # ---- kullanıcı klasörleri (Gelen Kutusu alt klasörleri)
    supports_user_folders = False

    def list_user_folders(self) -> list[dict]:
        """[{key: 'U:<id>', name, parent: 'INBOX' | 'U:<id>', server_id}] — üst klasör önce gelir."""
        return []

    def create_folder(self, name: str, parent: str) -> None:
        raise MailError("Bu hesap türünde klasör oluşturma desteklenmiyor.")

    def rename_folder(self, key: str, name: str) -> None:
        raise MailError("Bu hesap türünde klasör yeniden adlandırma desteklenmiyor.")

    def delete_folder(self, key: str) -> None:
        raise MailError("Bu hesap türünde klasör silme desteklenmiyor.")

    def _server_id(self, key: str) -> str | None:
        if not key.startswith("U:"):
            return None
        for f in self.db.list_user_folders():
            if f["key"] == key:
                return f["server_id"]
        return key[2:]

    def refresh_user_folders(self) -> list[dict]:
        if not self.supports_user_folders:
            return []
        folders = self.list_user_folders()
        if self.db.set_user_folders(folders) and self.on_folders:
            self.on_folders()
        return folders

    def search_directory(self, term: str) -> list[dict]:
        return []

    # ---- otomatik yanıtlar (izin / ofis dışı)
    # ---- sunucu kuralları (Exchange / Microsoft 365: uygulama kapalıyken ve telefonda da çalışır)
    supports_server_rules = False
    SERVER_RULE_ACTIONS = ("move", "read", "junk", "delete")     # bayrak / sabitleme yalnızca yerel

    def list_server_rules(self, folder_label=None) -> list[dict]:
        """Sunucudaki tüm gelen kutusu kuralları (Outlook'takiler dahil), öncelik sırasıyla:
        [{'id', 'name', 'enabled', 'priority', 'error', 'unsupported', 'conditions': [metin],
          'actions': [metin], 'exceptions': [metin], 'simple': uygulama kural sözlüğü veya None}]
        'simple' doluysa kural uygulamanın düzenleyicisinde birebir düzenlenebilir."""
        return []

    def set_server_rule_enabled(self, server_id: str, enabled: bool, force: bool = False) -> None:
        raise MailError("Bu hesap türünde sunucu kuralları desteklenmiyor.")

    def save_server_rule(self, rule: dict, force: bool = False) -> str:
        """Kuralı sunucuda oluşturur / günceller; sunucu kimliğini döndürür."""
        raise MailError("Bu hesap türünde sunucu kuralları desteklenmiyor.")

    def delete_server_rule(self, server_id: str, force: bool = False) -> None:
        raise MailError("Bu hesap türünde sunucu kuralları desteklenmiyor.")

    @staticmethod
    def rule_values(rule) -> list[str]:
        return [v.strip() for v in (rule["value"] or "").split(";") if v.strip()]

    supports_oof = False

    # ---- posta kutusu kotası (yalnızca okuma) ------------------------------------
    supports_quota = False

    def get_quota(self) -> dict | None:
        """{'used': bayt, 'limit': bayt | None} ya da sunucu bilgi vermiyorsa None. Sunucuda değişiklik yapmaz."""
        return None

    def get_oof(self) -> dict:
        """{'state': off|on|scheduled, 'audience': None|Known|All, 'internal', 'external', 'start', 'end'}"""
        raise MailError("Bu hesap türünde otomatik yanıtlar desteklenmiyor.")

    def set_oof(self, settings: dict):
        raise MailError("Bu hesap türünde otomatik yanıtlar desteklenmiyor.")

    def fetch_full_directory(self, progress=None) -> list[dict]:
        """Şirket dizininin tamamı. Varsayılan yöntem: harf önekleriyle arama (EWS ResolveNames tek seferde en
        fazla 100 sonuç döndürür; 100'e ulaşan önekler bir harf daha uzatılarak taranır)."""
        from concurrent.futures import ThreadPoolExecutor
        letters = "abcçdefgğhıijklmnoöprsştuüvyz0123456789"
        found: dict[str, dict] = {}
        level = list(letters[:29])
        done = 0
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="gal") as pool:
            while level:
                nxt = []
                for q, rows in zip(level, pool.map(self._safe_dir_search, level)):
                    done += 1
                    for r in rows:
                        found.setdefault(r["email"].lower(), r)
                    if len(rows) >= 100 and len(q) < 3:
                        nxt += [q + c for c in letters]
                    if progress and done % 10 == 0:
                        progress(len(found))
                level = nxt
        return sorted(found.values(), key=lambda r: (r.get("name") or r["email"]).casefold())

    def _safe_dir_search(self, term):
        try:
            return self.search_directory(term)
        except AuthError:
            raise
        except Exception as e:  # noqa: BLE001
            log.info("Dizin önek araması başarısız %s: %s", term, e)
            return []

    # ---- sunucuda arama (önbellekte olmayan eski iletiler; Outlook'taki "sunucudan daha fazla sonuç")
    supports_server_search = False

    def _search_hits(self, text: str, filters: dict, folders: list[str], limit: int) -> dict:
        """{yerel_klasör: (window, fetch)} — window/fetch biçimi _apply_window ile aynı."""
        return {}

    def server_search(self, text: str, filters: dict, folders: list[str], limit: int = 60) -> tuple[int, int]:
        """Sunucuda arar; önbellekte olmayan sonuçları indirip ilgili klasöre ekler (bildirim / kural yok).
        (sunucudaki sonuç sayısı, önbelleğe yeni eklenen) döndürür."""
        found = added = 0
        for local, (window, fetch) in self._search_hits(text, filters, folders, limit).items():
            if self.cancelled:
                break
            found += len(window)
            added += self._insert_found(local, window, fetch)
        return found, added

    def _insert_found(self, local: str, window: list[dict], fetch) -> int:
        from .parsing import parse_many
        have = self.db.uid_dates(local)
        new = [w for w in window if w["uid"] not in have]
        by_uid = {w["uid"]: w for w in new}
        count = 0
        for i in range(0, len(new), 10):
            if self.cancelled:
                break
            fetched = [(uid, raw) for uid, raw in fetch(new[i:i + 10]) if raw and uid in by_uid]
            for (uid, _), info in zip(fetched, parse_many([raw for _, raw in fetched])):
                if info is None:
                    continue
                w = by_uid[uid]
                info.update(folder=local, uid=uid, is_read=int(w["is_read"]), is_flagged=int(w["flagged"]))
                if w.get("categories"):
                    info["categories"] = w["categories"]
                if w.get("received"):
                    info["date"] = w["received"]
                if self.db.insert_message(info):
                    count += 1
        return count

    def reset(self):
        """Önbelleğe alınmış bağlantıyı bırakır (parola değiştiğinde vb.)."""

    # ---- ortak
    def folder_name(self, key: str) -> str:
        if key in FOLDER_NAMES:
            return FOLDER_NAMES[key]
        for f in (self.db.list_user_folders() if self.db is not None else ()):
            if f["key"] == key:
                return f["name"]
        return key

    def sync_all(self, progress=None) -> tuple[int, list[str]]:
        new_inbox, errors = 0, []

        def one(local):
            nonlocal new_inbox
            if self.cancelled:
                return
            if progress:
                progress(f"Eşitleniyor: {self.folder_name(local)} ...")
            try:
                with self.folder_lock(local):
                    n = self.sync_folder(local)
                if local == "INBOX" or local.startswith("U:"):
                    new_inbox += n
            except AuthError:
                raise
            except Exception as e:  # noqa: BLE001
                if local not in OPTIONAL_FOLDERS:
                    errors.append(f"{self.folder_name(local)}: {e}")
                if not self.cancelled:
                    log.warning("Klasör eşitlenemedi %s: %s", local, e)

        one("INBOX")
        user = []
        try:
            user = [f["key"] for f in self.refresh_user_folders()]
        except AuthError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("Klasör listesi alınamadı: %s", e)
            user = [f["key"] for f in self.db.list_user_folders()]
        for local in ["SENT", "DRAFTS"] + user + ["ARCHIVE", "JUNK", "TRASH"]:
            one(local)
        return new_inbox, errors

    def sync_recent(self, local: str, n: int = 30) -> int:
        """Hızlı yoklama: yalnızca en yeni n iletiyi kontrol eder (yeni gelenler canlı düşsün diye).
        Klasör o anda tam eşitlemedeyse beklemeden atlanır (tam eşitleme yeni iletileri zaten getirir)."""
        with self.folder_lock(local, wait=False) as ok:
            if not ok:
                return 0
            self._limit_override = n
            try:
                return self.sync_folder(local)
            finally:
                self._limit_override = None

    def test_connection(self) -> list[str]:
        try:
            info = self.verify()
            return [f"✔ {self.label} bağlantısı başarılı.",
                    f"Sunucu: {info.get('server', '-')}", f"Kullanıcı: {info.get('display_name') or '-'}"]
        except Exception as e:  # noqa: BLE001
            return [f"✘ {e}"]

    def _limit(self) -> int:
        if self._limit_override:
            return self._limit_override
        return max(10, int(self.cfg.company.initial_sync_limit or 300))

    def _apply_window(self, local: str, window: list[dict], fetch) -> int:
        """Sunucudaki en yeni N iletinin özetini (window) yerel önbellekle karşılaştırır.
        window öğeleri: {uid, is_read, flagged, received}; fetch(batch) -> [(uid, raw_bytes)]"""
        from .parsing import parse_many

        local_info = self.db.uid_dates(local)
        ids = {w["uid"] for w in window}
        complete = len(window) < self._limit()
        oldest = min((w["received"] for w in window if w.get("received")), default=None)
        gone = [u for u, d in local_info.items()
                if u not in ids and (complete or (oldest and d and d >= oldest))]
        self.db.delete_by_uids(local, gone)
        self.db.update_flags_by_uids(local, [(w["uid"], w["is_read"], w["flagged"], w.get("categories"))
                                             for w in window if w["uid"] in local_info])
        new = [w for w in window if w["uid"] not in local_info]
        by_uid = {w["uid"]: w for w in new}
        if gone and self.on_batch:
            self.on_batch(local)
        count = 0
        new_ids = []
        step = 10
        for i in range(0, len(new), step):
            if self.on_progress:
                self.on_progress(local, i, len(new))
            fetched = [(uid, raw) for uid, raw in fetch(new[i:i + step]) if raw and uid in by_uid]
            # Ayrıştırma ayrı süreçte: arayüz iş parçacığı GIL beklemez
            for (uid, _), info in zip(fetched, parse_many([raw for _, raw in fetched])):
                if info is None:
                    continue
                w = by_uid[uid]
                info.update(folder=local, uid=uid, is_read=int(w["is_read"]), is_flagged=int(w["flagged"]))
                if w.get("categories"):
                    info["categories"] = w["categories"]
                if w.get("received"):
                    info["date"] = w["received"]
                new_id = self.db.insert_message(info)
                if new_id:
                    count += 1
                    new_ids.append(new_id)
            if self.on_batch:
                self.on_batch(local)
        if new_ids and self.on_new:
            try:
                # initial=True: klasör ilk kez indiriliyor (bildirim gösterilmez)
                self.on_new(local, new_ids, not local_info)
            except Exception:  # noqa: BLE001
                log.exception("Yeni ileti işleyicisi hata verdi")
        return count


def _quote_term(v: str) -> str:
    v = v.replace('"', " ").strip()
    return f'"{v}"' if any(c.isspace() for c in v) else v


def build_kql(text: str, filters: dict, dates: bool = True) -> str:
    """Exchange AQS / Microsoft 365 KQL sorgusu: 'bütçe from:ali subject:"yıllık plan" hasattachments:true'."""
    parts = [_quote_term(w) for w in (text or "").split() if w.strip('"')]
    for key, kw in (("from", "from"), ("to", "to"), ("subject", "subject")):
        if filters.get(key):
            parts.append(f"{kw}:{_quote_term(str(filters[key]))}")
    if filters.get("has_att"):
        parts.append("hasattachments:true")
    if dates:
        if filters.get("after"):
            parts.append(f"received>={local_day(filters['after'])}")
        if filters.get("before"):
            parts.append(f"received<{local_day(filters['before'])}")
    return " ".join(parts)


def local_day(db_value: str) -> str:
    """Arama filtresindeki UTC zamanı (yerel gece yarısı) yerel güne çevirir: '2026-11-01'."""
    from datetime import datetime, timezone
    try:
        dt = datetime.strptime(str(db_value)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        return dt.astimezone().strftime("%Y-%m-%d")
    except ValueError:
        return str(db_value)[:10]


def server_searchable(text: str, filters: dict) -> bool:
    """Sunucuya gönderilecek kadar seçici bir ölçüt var mı? (yalnızca 'okunmamış' gibi bayraklar yetmez)"""
    return len((text or "").strip()) >= 2 or any(filters.get(k) for k in ("from", "to", "subject"))


FOLDER_NAMES = {"INBOX":"Gelen Kutusu", "SENT": "Gönderilmiş Öğeler", "DRAFTS": "Taslaklar",
                "ARCHIVE": "Arşiv", "JUNK": "Önemsiz E-posta", "TRASH": "Silinmiş Öğeler"}


def create_backend(cfg, db, password_getter) -> BaseBackend:
    kind = cfg.account.account_type
    if kind == "m365":
        from .graph_backend import GraphBackend
        return GraphBackend(cfg, db, password_getter)
    if kind == "imap":
        from .mail_service import ImapBackend
        return ImapBackend(cfg, db, password_getter)
    from .exchange_backend import ExchangeBackend
    return ExchangeBackend(cfg, db, password_getter)
