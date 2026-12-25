"""SQLite veri katmanı: iletiler, klasör durumu, adres defteri, gruplar, denetim kaydı."""
from __future__ import annotations

import getpass
import re
import sqlite3
import threading
from datetime import datetime

from .utils import email_of, format_address, html_to_text, utc_now_str

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    folder TEXT NOT NULL,
    uid INTEGER,
    message_id TEXT DEFAULT '',
    in_reply_to TEXT DEFAULT '',
    references_hdr TEXT DEFAULT '',
    subject TEXT DEFAULT '',
    sender TEXT DEFAULT '',
    to_addrs TEXT DEFAULT '',
    cc_addrs TEXT DEFAULT '',
    bcc_addrs TEXT DEFAULT '',
    date TEXT,
    body_text TEXT DEFAULT '',
    body_html TEXT DEFAULT '',
    is_read INTEGER DEFAULT 0,
    is_flagged INTEGER DEFAULT 0,
    importance TEXT DEFAULT 'normal',
    classification TEXT DEFAULT '',
    has_attachments INTEGER DEFAULT 0,
    size INTEGER DEFAULT 0,
    raw BLOB,
    preview TEXT DEFAULT '',
    UNIQUE(folder, uid)
);
CREATE INDEX IF NOT EXISTS ix_msg_folder_date ON messages(folder, date DESC);
CREATE INDEX IF NOT EXISTS ix_msg_msgid ON messages(message_id);

CREATE TABLE IF NOT EXISTS user_folders(
    key TEXT PRIMARY KEY,          -- 'U:<sunucu klasör kimliği>'
    name TEXT NOT NULL,
    parent TEXT NOT NULL,          -- 'INBOX' veya üst klasörün key değeri
    server_id TEXT NOT NULL,
    position INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS directory(
    email TEXT PRIMARY KEY COLLATE NOCASE,
    name TEXT, department TEXT, title TEXT, company TEXT, phone TEXT, mobile TEXT
);

CREATE TABLE IF NOT EXISTS meta(
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS folder_state(
    folder TEXT PRIMARY KEY,
    uidvalidity INTEGER,
    last_uid INTEGER DEFAULT 0,
    last_sync TEXT
);

CREATE TABLE IF NOT EXISTS contacts(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT DEFAULT '',
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    company TEXT DEFAULT '',
    department TEXT DEFAULT '',
    title TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    mobile TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    favorite INTEGER DEFAULT 0,
    use_count INTEGER DEFAULT 0,
    created TEXT
);

CREATE TABLE IF NOT EXISTS contact_groups(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    description TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS group_members(
    group_id INTEGER NOT NULL REFERENCES contact_groups(id) ON DELETE CASCADE,
    contact_id INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    PRIMARY KEY(group_id, contact_id)
);

CREATE TABLE IF NOT EXISTS audit_log(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT,
    user TEXT,
    action TEXT,
    detail TEXT
);
"""

MSG_DEFAULTS = {
    "folder": "INBOX", "uid": None, "message_id": "", "in_reply_to": "", "references_hdr": "",
    "subject": "", "sender": "", "to_addrs": "", "cc_addrs": "", "bcc_addrs": "", "date": None,
    "body_text": "", "body_html": "", "is_read": 0, "is_flagged": 0, "importance": "normal",
    "classification": "", "has_attachments": 0, "size": 0, "raw": None, "preview": "",
}
MSG_COLS = tuple(MSG_DEFAULTS)
LIST_COLS = ("id, folder, uid, subject, sender, to_addrs, cc_addrs, date, is_read, is_flagged, "
             "importance, has_attachments, classification, preview, pinned, snooze_until")
VIEW_COLS = ("id, folder, uid, message_id, in_reply_to, references_hdr, subject, sender, to_addrs, cc_addrs, "
             "bcc_addrs, date, body_text, body_html, is_read, is_flagged, importance, classification, "
             "has_attachments, size, preview, pinned, snooze_until")
# Kategoriler ve konuşma anahtarı küçük bir yan tabloda: ileti satırları büyük ham ileti (raw) içerdiğinden
# onlara sütun eklemek / güncellemek tüm kaydı yeniden yazar (gerçek 800 MB önbellekte ~20 sn). Yan tablo
# birincil anahtarla birleşir; liste sorgusu kapsayan indeksi kullanmaya devam eder.
META_JOIN = " LEFT JOIN msg_meta x ON x.mid = messages.id"
META_COLS = ", COALESCE(x.categories, '') AS categories, x.thread_key AS thread_key"

EXTRA_SCHEMA = """
CREATE TABLE IF NOT EXISTS rules(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    field TEXT NOT NULL,          -- from | subject | to | body | any
    value TEXT NOT NULL,
    action TEXT NOT NULL,         -- move | read | flag | pin | delete | junk
    target TEXT DEFAULT '',
    enabled INTEGER DEFAULT 1,
    stop INTEGER DEFAULT 1,
    position INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS templates(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox(
    msg_id INTEGER PRIMARY KEY,
    send_at TEXT NOT NULL,
    recipients TEXT NOT NULL,
    draft_id INTEGER,
    draft_uid TEXT,
    attachments INTEGER DEFAULT 0,
    state TEXT DEFAULT 'pending',
    error TEXT DEFAULT ''
);
-- takip bayrağı tarihleri / hatırlatıcılar (bayrağın kendisi messages.is_flagged; sunucuyla eşitlenir)
CREATE TABLE IF NOT EXISTS followups(
    mid INTEGER PRIMARY KEY,
    message_id TEXT DEFAULT '',
    subject TEXT DEFAULT '',
    sender TEXT DEFAULT '',
    due_at TEXT,
    remind_at TEXT,
    notified INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_follow_remind ON followups(notified, remind_at);
-- gönderilen iletiler için 'yanıt bekleniyor' takibi
CREATE TABLE IF NOT EXISTS awaiting(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL,
    subject TEXT DEFAULT '',
    recipients TEXT DEFAULT '',
    thread_key TEXT DEFAULT '',
    sent_at TEXT NOT NULL,
    due_at TEXT NOT NULL,
    state TEXT DEFAULT 'open',          -- open | replied | done
    notified INTEGER DEFAULT 0,
    replied_mid INTEGER
);
CREATE INDEX IF NOT EXISTS ix_await_state ON awaiting(state, due_at);
"""

DEFAULT_TEMPLATES = [
    ("Teşekkür", "Merhaba,\n\nBilgilendirme için teşekkür ederim.\n\nİyi çalışmalar."),
    ("Toplantı onayı", "Merhaba,\n\nToplantı davetinizi aldım, belirtilen tarih ve saatte katılım sağlayacağım.\n\n"
                       "Saygılarımla."),
    ("İnceleyip dönüş yapacağım", "Merhaba,\n\nİletinizi aldım. Konuyu inceleyip en kısa sürede size dönüş "
                                  "yapacağım.\n\nİyi çalışmalar."),
    ("Ek gönderimi", "Merhaba,\n\nTalep ettiğiniz dokümanı ekte bilgilerinize sunarım.\n\nSaygılarımla."),
]
SORT_MAP = {"date": "date", "from": "sender", "to": "to_addrs", "subject": "subject",
            "flag": "is_flagged", "att": "has_attachments", "imp": "importance"}
CONTACT_FIELDS = ("name", "email", "company", "department", "title", "phone", "mobile", "notes", "favorite")


PREVIEW_VERSION = "3"
# Düz metin sürümü bozuk mu? (bazı gönderenler text/plain içine HTML etiketi ya da CSS koyuyor)
_BAD_TEXT_RE = re.compile(r"</?(?:p|div|strong|b|em|li|ul|ol|br|span|table|td|tr|h[1-6]|code|a)\b[^>]{0,200}>"
                          r"|\{[^{}]{0,200}:[^{}]{0,200};[^{}]{0,200}\}|v\\:\*", re.I)
_PREVIEW_JUNK_RE = re.compile(r"\[cid:[^\]]*\]|<(?:https?|mailto):[^>\s]*>|\[(?:https?|mailto):[^\]\s]*\]"
                              r"|\((?:https?):[^)\s]*\)|<[^<>@\s]+@[^<>\s]+>")


# Bülten / bildirim kalıpları: "tarayıcıda görüntüle", izleme bağlantıları, resim etiketleri, Jira ayırıcıları
_PREVIEW_PHRASES_RE = re.compile(
    r"bu (?:e-?)?mail[i]? düzgün görüntüleyemiyorsanız[^.!\n]{0,60}?tıklay[ıi]n(?:ız)?"
    r"|e-?posta(?:yı)? (?:düzgün |doğru )?görüntüleyemiyorsanız[^.!\n]{0,60}?(?:tıklay[ıi]n(?:ız)?|ziyaret ed[ie]n(?:iz)?)"
    r"|(?:bu )?(?:e-?postayı|iletiyi|maili) tarayıcıda görüntüle(?:yin|mek için tıklayın)?"
    r"|tarayıcıda görüntüle|web (?:sürümünü|versiyonunu) görüntüle"
    r"|wenn der inhalt dieser e-?mail nicht (?:korrekt )?angezeigt wird,? besuchen sie"
    r"|view (?:this )?(?:e-?mail|message|it)? ?(?:in|on) (?:your |a )?(?:web )?browser"
    r"|if you (?:are having trouble|can'?t|cannot|have trouble) view(?:ing)? this (?:e-?mail|message)[^.]{0,80}\.?"
    r"|[-—]{3,}\s*reply above this line\.?|-#\d#-"
    r"|oder kopieren sie den link und f(?:ue|ü)gen ihn (?:in |im )?(?:ihren )?browser ein\.?"
    r"|eğer bu (?:e-?postayı|e-?maili|maili|mesajı|iletiyi) (?:düzgün )?göremiyorsanız(?: lütfen)?(?:[^.!\n]{0,40}?tıklay[ıi]n(?:ız)?)?"
    r"|(?:bülten|e-?posta|e-?mail|ileti)(?:leri)? almak istemiyorsanız(?: lütfen)? (?:buraya )?tıklay[ıi]n(?:ız)?\.?"
    r"|abone(?:lik)? bilgilerinizi güncelle\w*(?: için)?(?: lütfen)? ?(?:buraya )?(?:tıklay[ıi]n(?:ız)?)?\.?"
    r"|bu ileti size [\w.-]+ e-?posta platformu üzerinden iletilmiştir\.?"
    r"|turn off this request'?s notifications\.?"
    r"|resimleri (?:indirmek|görmek|görüntülemek) için (?:lütfen )?(?:buraya )?tıklay[ıi]n(?:ız)?\.?"
    r"|(?:lütfen )?\S+@\S+ adresini güvenilir (?:adresler|gönderenler|kişiler) listesine (?:kaydedin|ekleyin)(?:iz)?\.?",
    re.I)
_PREVIEW_URL_RE = re.compile(r"\[\s*['\"]?(?:https?:|www\.)[^\]]*\]?|(?:https?://|www\.)\S+|\[\d{1,3}\]"
                             r"|\[[^\]]{0,120}cid:[^\]]*\]|=fi=>.*?<=le=")
_PREVIEW_ALT_RE = re.compile(r"(?<=\S)\s*\[[^\]\s]{1,30}\]")      # metin içindeki tek sözcüklü resim etiketleri


def clean_preview(text: str) -> str:
    out = _PREVIEW_JUNK_RE.sub(" ", text)
    out = _PREVIEW_PHRASES_RE.sub(" ", out)
    out = _PREVIEW_URL_RE.sub(" ", out)
    out = _PREVIEW_ALT_RE.sub(" ", out)
    out = re.sub(r"[\s\u00a0\u200b\u200c\u200d\u034f\ufeff]+", " ", out).strip(" -–—|·:;,.")
    return out


def text_is_broken(text: str) -> bool:
    return bool(text) and len(_BAD_TEXT_RE.findall(text[:20000])) >= 2


def make_preview(text: str, html: str) -> str:
    if html and (not text or text_is_broken(text)):
        body = html_to_text(html)
    else:
        body = text or ""
    lines = []
    for ln in body[:20000].splitlines():
        ln = ln.strip()
        if not ln or ln.startswith(">"):
            continue
        if ln.startswith(("-----Original Message", "-----Özgün İleti", "From: ", "Kimden: ")) and lines:
            break                               # alıntılanan eski ileti önizlemeye girmesin
        lines.append(ln)
        if sum(len(x) for x in lines) > 600:
            break
    out = clean_preview(" ".join(lines))
    if len(out) < 40 and html and text and not text_is_broken(text):
        # metin sürümü yalnızca "tarayıcıda görüntüle" gibi kalıplardan oluşuyorsa (bültenler) HTML'den üret
        alt = make_preview("", html)
        if len(alt) > len(out):
            return alt
    return out[:220]


# Türkçe ve aksan duyarsız arama: "satis" = "SATIŞ" = "Satış", "istanbul" = "İSTANBUL"
_TR_FOLD = str.maketrans({"ı": "i", "ş": "s", "ğ": "g", "ü": "u", "ö": "o", "ç": "c", "̇": None,
                          "â": "a", "î": "i", "û": "u"})


def fold_text(s) -> str:
    return s.casefold().translate(_TR_FOLD) if isinstance(s, str) else ""


def _fold(s):
    return fold_text(s or "")


_THREAD_PREFIX_RE = re.compile(
    r"^\s*(?:(?:re|fw|fwd|ynt|cvp|yanit|ilt|ilet|aw|wg|sv|vs|tr|rv|antw|odp|res|enc)\s*(?:\[\d+\])?\s*[:：]\s*"
    r"|\[(?:genel|sirket ici|gizli|cok gizli|external|harici|dis|ext|disaridan)\]\s*)+")


def thread_key(subject) -> str | None:
    """Konuşma anahtarı: konu katlanır (küçük harf, aksansız), YNT:/RE:/İLT:/FW: önekleri ve [GİZLİ] gibi
    sınıflandırma etiketleri atılır, boşluklar sadeleşir. Konusuz iletiler gruplanmaz (None)."""
    s = _THREAD_PREFIX_RE.sub("", fold_text(subject or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:200] if s else None


def split_categories(value) -> list[str]:
    return [c.strip() for c in (value or "").split(";") if c.strip()]


def join_categories(cats) -> str:
    out, seen = [], set()
    for c in cats or []:
        c = (c or "").strip().replace(";", ",")
        if c and c.casefold() not in seen:
            seen.add(c.casefold())
            out.append(c)
    return "; ".join(out)


def _like(term: str) -> str:
    term = fold_text(term).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{term}%"


_FTS_WORD = re.compile(r"\w+", re.UNICODE)


def fts_query(text: str, max_terms: int = 8) -> str | None:
    """Serbest metin -> güvenli FTS5 sorgusu: her sözcük önek olarak aranır, hepsi aynı ekte geçmeli.
    'Fiyat listesi' -> '"fiyat"* "listesi"*'. Kullanıcı girdisi FTS sözdizimi olarak yorumlanmaz."""
    words = [w for w in _FTS_WORD.findall(fold_text(text or "")) if w.strip("_")][:max_terms]
    return " ".join(f'"{w}"*' for w in words) or None


def att_filter_queries(filters: dict) -> list[str]:
    """ek:<metin> ve tür:<excel|word|...> süzgeçleri için FTS5 sorguları (her biri ayrı koşul)."""
    from .att_index import KIND_EXTS
    out = []
    if filters.get("att"):
        q = fts_query(str(filters["att"]))
        if q:
            out.append(q)
    exts = KIND_EXTS.get(filters.get("kind") or "")
    if exts:
        out.append("name : (" + " OR ".join(f'"{e}"' for e in exts) + ")")
    return out


class Database:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.path = str(path)
        self.conn = self._connect()
        self.user = getpass.getuser()
        # Okumalar iş parçacığı başına ayrı bağlantıyla yapılır (WAL): arka planda büyük bir ileti yazılırken
        # arayüz okumaları kilit beklemez. Bellek içi veritabanında tek bağlantı kullanılır.
        self._local = threading.local()
        self._readers: list = []        # tüm iş parçacıklarının okuma bağlantıları (close() hepsini kapatır)
        self._shared_reads = self.path in (":memory:", "") or self.path.startswith("file::memory:")
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")   # WAL'da güvenli, her yazımda fsync yapmaz
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.executescript(SCHEMA)
            cols = {r[1] for r in self.conn.execute("PRAGMA table_info(messages)")}
            if "preview" not in cols:
                self.conn.execute("ALTER TABLE messages ADD COLUMN preview TEXT DEFAULT ''")
            if "pinned" not in cols:
                self.conn.execute("ALTER TABLE messages ADD COLUMN pinned INTEGER DEFAULT 0")
            if "snooze_until" not in cols:
                self.conn.execute("ALTER TABLE messages ADD COLUMN snooze_until TEXT")
            # Kapsayan indeks: liste ve sayaç sorguları büyük gövde/raw sütunlarını hiç okumaz (~100 kat hızlı)
            self.conn.execute("DROP INDEX IF EXISTS ix_msg_list")
            self.conn.execute("DROP INDEX IF EXISTS ix_msg_list3")
            self.conn.execute("CREATE INDEX IF NOT EXISTS ix_msg_list2 ON messages(folder, date DESC, id, uid, "
                              "subject, sender, to_addrs, cc_addrs, is_read, is_flagged, importance, "
                              "has_attachments, classification, preview, pinned, snooze_until)")
            # yan tablo (kategoriler + konuşma anahtarı) ve onu güncel tutan tetikleyiciler
            self.conn.executescript("""
                CREATE TABLE IF NOT EXISTS msg_meta(
                    mid INTEGER PRIMARY KEY,
                    thread_key TEXT,
                    categories TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS ix_meta_thread ON msg_meta(thread_key);
                CREATE TRIGGER IF NOT EXISTS tr_msg_meta_ins AFTER INSERT ON messages BEGIN
                    INSERT OR REPLACE INTO msg_meta(mid, thread_key, categories)
                    VALUES(new.id, kp_thread_key(new.subject), '');
                END;
                CREATE TRIGGER IF NOT EXISTS tr_msg_meta_subj AFTER UPDATE OF subject ON messages BEGIN
                    UPDATE msg_meta SET thread_key = kp_thread_key(new.subject) WHERE mid = new.id;
                END;
                CREATE TRIGGER IF NOT EXISTS tr_msg_meta_del AFTER DELETE ON messages BEGIN
                    DELETE FROM msg_meta WHERE mid = old.id;
                END;
            """)
            if not self.conn.execute("SELECT 1 FROM meta WHERE key='msg_meta_v1'").fetchone():
                rows = self.conn.execute("SELECT id, subject FROM messages").fetchall()
                self.conn.executemany("INSERT OR IGNORE INTO msg_meta(mid, thread_key) VALUES(?, ?)",
                                      [(r[0], thread_key(r[1])) for r in rows])
                self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('msg_meta_v1', '1')")
            self.conn.executescript(EXTRA_SCHEMA)
            self._ensure_att_schema()
            rcols ={r[1] for r in self.conn.execute("PRAGMA table_info(rules)")}
            if "server" not in rcols:      # 1: kural sunucuda (Exchange / M365) çalışır
                self.conn.execute("ALTER TABLE rules ADD COLUMN server INTEGER DEFAULT 0")
            if "server_id" not in rcols:
                self.conn.execute("ALTER TABLE rules ADD COLUMN server_id TEXT")
            if not self.conn.execute("SELECT 1 FROM templates LIMIT 1").fetchone() and \
                    not self.conn.execute("SELECT 1 FROM meta WHERE key='templates_seeded'").fetchone():
                self.conn.executemany("INSERT INTO templates(name, body) VALUES(?, ?)", DEFAULT_TEMPLATES)
                self.conn.execute("INSERT INTO meta(key, value) VALUES('templates_seeded', '1')")
            self.conn.commit()

    def _ensure_att_schema(self):
        """Ek içi arama indeksi (att_index.py doldurur). rowid = ileti id * 64 + ek sırası.
        İçeriksiz FTS5: metnin kendisi saklanmaz, yalnızca dizin. Eski SQLite'ta içerikli tabloya düşülür."""
        c = self.conn
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='att_fts'").fetchone():
            tok = "tokenize='unicode61 remove_diacritics 2'"
            try:
                c.execute(f"CREATE VIRTUAL TABLE att_fts USING fts5(name, body, content='', contentless_delete=1, {tok})")
            except sqlite3.OperationalError:
                c.execute(f"CREATE VIRTUAL TABLE att_fts USING fts5(name, body, {tok})")
        c.executescript("""
            CREATE TABLE IF NOT EXISTS att_state(
                mid INTEGER PRIMARY KEY,
                names TEXT NOT NULL DEFAULT '[]',     -- özgün ek adları (JSON), sıra = rowid % 64
                state INTEGER NOT NULL DEFAULT 1,     -- 1 indekslendi, 2 çıkarılamadı (yeniden denenmez)
                ver INTEGER NOT NULL DEFAULT 1
            );
            CREATE TRIGGER IF NOT EXISTS tr_att_del AFTER DELETE ON messages BEGIN
                DELETE FROM att_fts WHERE rowid BETWEEN old.id * 64 AND old.id * 64 + 63;
                DELETE FROM att_state WHERE mid = old.id;
            END;
        """)

    def _connect(self):
        conn = sqlite3.connect(self.path, check_same_thread=False, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.create_function("fold", 1, _fold, deterministic=True)
        conn.create_function("kp_thread_key", 1, thread_key, deterministic=True)
        return conn

    def _reader(self):
        if self._shared_reads:
            return None
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._local.conn = self._connect()
            conn.execute("PRAGMA query_only=ON")
            with self.lock:
                self._readers.append(conn)
        return conn

    def close(self):
        with self.lock:
            self.conn.close()
            for c in self._readers:         # açık okuma bağlantısı dosyayı kilitli tutar (Windows'ta silinemez)
                try:
                    c.close()
                except Exception:  # noqa: BLE001
                    pass
            self._readers.clear()

    # ---- düşük seviye -------------------------------------------------------
    def _exec(self, sql, params=()):
        with self.lock:
            cur = self.conn.execute(sql, params)
            self.conn.commit()
            return cur

    def _many(self, sql, seq):
        with self.lock:
            self.conn.executemany(sql, seq)
            self.conn.commit()

    def _all(self, sql, params=()):
        reader = self._reader()
        if reader is not None:
            return reader.execute(sql, params).fetchall()
        with self.lock:
            return self.conn.execute(sql, params).fetchall()

    def _one(self, sql, params=()):
        reader = self._reader()
        if reader is not None:
            return reader.execute(sql, params).fetchone()
        with self.lock:
            return self.conn.execute(sql, params).fetchone()

    @staticmethod
    def _in(ids):
        return ",".join("?" * len(ids))

    # ---- iletiler -----------------------------------------------------------
    def insert_message(self, info: dict) -> int | None:
        """İletiyi ekler; aynı ileti (folder+uid) varsa eklemez.
        Sunucudan gelen kopya, yerelde uid'siz kaydedilmiş aynı Message-ID'li iletiyle eşleşirse birleştirilir."""
        data = {c: info.get(c, MSG_DEFAULTS[c]) for c in MSG_COLS}
        if not data["preview"]:
            data["preview"] = make_preview(data["body_text"], data["body_html"])
        if not data["date"]:
            data["date"] = utc_now_str()
        with self.lock:
            if data["uid"] is not None and data["message_id"]:
                row = self.conn.execute(
                    "SELECT id FROM messages WHERE folder=? AND uid IS NULL AND message_id=?",
                    (data["folder"], data["message_id"])).fetchone()
                if row:
                    self.conn.execute("UPDATE messages SET uid=?, is_read=?, is_flagged=? WHERE id=?",
                                      (data["uid"], data["is_read"], data["is_flagged"], row["id"]))
                    self.conn.commit()
                    return None
            cur = self.conn.execute(
                f"INSERT OR IGNORE INTO messages({','.join(MSG_COLS)}) VALUES({','.join('?' * len(MSG_COLS))})",
                [data[c] for c in MSG_COLS])
            new_id = cur.lastrowid if cur.rowcount else None
            if new_id and info.get("categories"):      # sunucudan gelen kategoriler (yan tablo)
                self.conn.execute("UPDATE msg_meta SET categories=? WHERE mid=?", (info["categories"], new_id))
            self.conn.commit()
            return new_id

    def list_messages(self, folder: str, search: str = "", sort: str = "date", desc: bool = True,
                      limit: int = 5000, unread_only: bool = False, filters: dict | None = None):
        """filters: gelişmiş arama (utils.parse_search): from, to, subject, has_att, unread, flagged,
        before, after (DB tarih biçiminde UTC)."""
        where, params = [], []
        now = utc_now_str()
        if unread_only:
            where.append("is_read=0")
        if folder == "SNOOZED":
            where.append("snooze_until > ?")
            params.append(now)
        else:
            # ertelenmiş iletiler süresi dolana kadar listelerde görünmez
            where.append("(snooze_until IS NULL OR snooze_until <= ?)")
            params.append(now)
        if folder == "UNREAD":
            where.append("is_read=0 AND (folder IN ('INBOX','ARCHIVE') OR folder LIKE 'U:%')")
        elif folder == "FLAGGED":
            where.append("is_flagged=1 AND folder<>'TRASH'")
        elif folder not in ("*", "SNOOZED"):
            where.append("folder=?")
            params.append(folder)
        f = filters or {}
        if search:
            pat = _like(search)
            fts = fts_query(search)
            where.append("(fold(subject) LIKE ? ESCAPE '\\' OR fold(sender) LIKE ? ESCAPE '\\' "
                         "OR fold(to_addrs) LIKE ? ESCAPE '\\' OR fold(cc_addrs) LIKE ? ESCAPE '\\' "
                         "OR fold(body_text) LIKE ? ESCAPE '\\'"
                         + (" OR id IN (SELECT rowid >> 6 FROM att_fts WHERE att_fts MATCH ?)" if fts else "") + ")")
            params += [pat] * 5 + ([fts] if fts else [])
        for q in att_filter_queries(f):                # ek:fiyat  /  tür:excel
            where.append("id IN (SELECT rowid >> 6 FROM att_fts WHERE att_fts MATCH ?)")
            params.append(q)
        for key, col in (("from", "sender"), ("subject", "subject")):
            if f.get(key):
                where.append(f"fold({col}) LIKE ? ESCAPE '\\'")
                params.append(_like(f[key]))
        if f.get("to"):
            where.append("(fold(to_addrs) LIKE ? ESCAPE '\\' OR fold(cc_addrs) LIKE ? ESCAPE '\\')")
            params += [_like(f["to"])] * 2
        if f.get("category"):
            where.append("fold(';' || replace(COALESCE(x.categories, ''), '; ', ';') || ';') LIKE ? ESCAPE '\\'")
            params.append(_like(";" + f["category"].strip() + ";"))
        if f.get("has_att"):
            where.append("has_attachments=1")
        if f.get("unread"):
            where.append("is_read=0")
        if f.get("flagged"):
            where.append("is_flagged=1")
        if f.get("after"):
            where.append("date >= ?")
            params.append(f["after"])
        if f.get("before"):
            where.append("date < ?")
            params.append(f["before"])
        order = SORT_MAP.get(sort, "date")
        sql = f"SELECT {LIST_COLS}{META_COLS} FROM messages{META_JOIN}"
        if where:
            sql += " WHERE " + " AND ".join(where)
        pin_first = "pinned DESC, " if sort == "date" and folder not in ("SNOOZED",) else ""
        sql += f" ORDER BY {pin_first}{order} {'DESC' if desc else 'ASC'}, id DESC LIMIT ?"
        params.append(limit)
        return self._all(sql, params)

    # ---- ek içi arama indeksi (att_index.py) ---------------------------------
    def att_pending(self, limit: int = 25) -> list[int]:
        """İndekslenmemiş, ham verisi indirilmiş ekli iletiler (en yeniden eskiye)."""
        return [r[0] for r in self._all(
            "SELECT m.id FROM messages m LEFT JOIN att_state s ON s.mid = m.id "
            "WHERE m.has_attachments=1 AND m.raw IS NOT NULL AND s.mid IS NULL "
            "ORDER BY m.date DESC LIMIT ?", (limit,))]

    def att_store(self, mid: int, res: dict | None):
        """res None: çıkarılamadı (bir daha denenmez). Ileti bu arada silindiyse hiçbir şey yazılmaz."""
        import json
        with self.lock:
            if not self.conn.execute("SELECT 1 FROM messages WHERE id=?", (mid,)).fetchone():
                return
            base = mid * 64
            self.conn.execute("DELETE FROM att_fts WHERE rowid BETWEEN ? AND ?", (base, base + 63))
            if res is None:
                self.conn.execute("INSERT OR REPLACE INTO att_state(mid, names, state) VALUES(?, '[]', 2)", (mid,))
            else:
                self.conn.executemany("INSERT INTO att_fts(rowid, name, body) VALUES(?, ?, ?)",
                                      [(base + i, n, b) for i, (n, b) in enumerate(res["entries"][:64])])
                self.conn.execute("INSERT OR REPLACE INTO att_state(mid, names, state) VALUES(?, ?, 1)",
                                  (mid, json.dumps(res["names"][:64], ensure_ascii=False)))
            self.conn.commit()

    def att_progress(self) -> tuple[int, int]:
        """(indekslenen, toplam) — ham verisi olan ekli iletiler üzerinden."""
        total = self._one("SELECT COUNT(*) FROM messages WHERE has_attachments=1 AND raw IS NOT NULL")[0]
        done = self._one("SELECT COUNT(*) FROM att_state s JOIN messages m ON m.id = s.mid "
                         "WHERE m.has_attachments=1 AND m.raw IS NOT NULL")[0]
        return done, total

    def att_hits(self, ids, search: str, filters: dict | None = None) -> dict[int, str]:
        """Listede gösterilen iletilerden eki eşleşenler: {ileti id: eşleşen ilk ekin adı}."""
        import json
        parts = [q for q in [fts_query(search) if search else None] + att_filter_queries(filters or {}) if q]
        if not parts or not ids:
            return {}
        query = " AND ".join(f"({p})" for p in parts)
        wanted = set(ids)
        first: dict[int, int] = {}
        for (rowid,) in self._all("SELECT rowid FROM att_fts WHERE att_fts MATCH ? ORDER BY rowid", (query,)):
            mid = rowid >> 6
            if mid in wanted and mid not in first:
                first[mid] = rowid & 63
        out = {}
        mids = list(first)
        for i in range(0, len(mids), 500):
            chunk = mids[i:i + 500]
            for r in self._all(f"SELECT mid, names FROM att_state WHERE mid IN ({self._in(chunk)})", chunk):
                try:
                    names = json.loads(r["names"])
                    out[r["mid"]] = names[first[r["mid"]]]
                except (ValueError, IndexError, KeyError):
                    pass
        return out

    # ---- sabitleme / erteleme ------------------------------------------------
    def set_pinned(self, ids, value: bool):
        self._many("UPDATE messages SET pinned=? WHERE id=?", [(int(value), i) for i in ids])

    def set_snooze(self, ids, until: str | None):
        self._many("UPDATE messages SET snooze_until=? WHERE id=?", [(until, i) for i in ids])

    def due_snoozes(self) -> list:
        return self._all("SELECT id, folder, uid, subject, sender FROM messages "
                         "WHERE snooze_until IS NOT NULL AND snooze_until <= ?", (utc_now_str(),))

    # ---- takip bayrakları (son tarih / hatırlatıcı) ---------------------------
    def set_followup(self, ids, due_at: str | None, remind_at: str | None, keep_due: bool = False):
        """Seçili iletilere son tarih / hatırlatıcı yazar. keep_due: yalnızca hatırlatıcı değişir."""
        rows = self._all(f"SELECT id, message_id, subject, sender FROM messages WHERE id IN ({self._in(ids)})",
                         list(ids))
        with self.lock:
            for r in rows:
                if keep_due:
                    self.conn.execute(
                        "INSERT INTO followups(mid, message_id, subject, sender, remind_at, notified) "
                        "VALUES(?,?,?,?,?,0) ON CONFLICT(mid) DO UPDATE SET remind_at=excluded.remind_at, "
                        "notified=0", (r["id"], r["message_id"] or "", r["subject"] or "", r["sender"] or "",
                                       remind_at))
                else:
                    self.conn.execute(
                        "INSERT OR REPLACE INTO followups(mid, message_id, subject, sender, due_at, remind_at, "
                        "notified) VALUES(?,?,?,?,?,?,0)", (r["id"], r["message_id"] or "", r["subject"] or "",
                                                            r["sender"] or "", due_at, remind_at))
            self.conn.commit()

    def clear_followup(self, ids):
        if ids:
            self._exec(f"DELETE FROM followups WHERE mid IN ({self._in(ids)})", list(ids))

    def followup_map(self) -> dict[int, tuple]:
        """{mid: (due_at, remind_at)} — küçük tablo; liste çiziminde son tarih etiketi için."""
        return {r[0]: (r[1], r[2]) for r in self._all("SELECT mid, due_at, remind_at FROM followups")}

    def get_followup(self, mid):
        return self._one("SELECT * FROM followups WHERE mid=?", (mid,))

    def due_reminders(self) -> list:
        """Zamanı gelmiş, henüz bildirilmemiş hatırlatıcılar (bayrağı hâlâ duran, silinmemiş iletiler)."""
        return self._all("SELECT f.mid, f.due_at, f.remind_at, m.subject, m.sender, m.folder FROM followups f "
                         "JOIN messages m ON m.id = f.mid WHERE f.notified=0 AND f.remind_at IS NOT NULL "
                         "AND f.remind_at <= ? AND m.is_flagged=1 AND m.folder<>'TRASH' ORDER BY f.remind_at",
                         (utc_now_str(),))

    def mark_reminded(self, mids):
        if mids:
            self._exec(f"UPDATE followups SET notified=1 WHERE mid IN ({self._in(mids)})", list(mids))

    def prune_followups(self):
        """İletisi silinmiş ya da bayrağı (başka cihazdan) kaldırılmış takip kayıtlarını temizler."""
        self._exec("DELETE FROM followups WHERE mid NOT IN (SELECT id FROM messages WHERE is_flagged=1)")

    # ---- yanıt bekleniyor ------------------------------------------------------
    def add_awaiting(self, message_id: str, subject: str, recipients, sent_at: str, due_at: str):
        if not message_id:
            return None
        rcpt = "; ".join(recipients) if not isinstance(recipients, str) else recipients
        with self.lock:
            self.conn.execute("DELETE FROM awaiting WHERE message_id=? AND state='open'", (message_id,))
            cur = self.conn.execute(
                "INSERT INTO awaiting(message_id, subject, recipients, thread_key, sent_at, due_at) "
                "VALUES(?,?,?,?,?,?)", (message_id, subject or "", rcpt, thread_key(subject or ""), sent_at, due_at))
            self.conn.commit()
            return cur.lastrowid

    def awaiting_open(self) -> list:
        return self._all("SELECT * FROM awaiting WHERE state='open' ORDER BY due_at")

    def awaiting_due(self) -> list:
        return self._all("SELECT * FROM awaiting WHERE state='open' AND notified=0 AND due_at <= ? ORDER BY due_at",
                         (utc_now_str(),))

    def set_awaiting(self, aid, **fields):
        allowed = {k: v for k, v in fields.items() if k in ("state", "notified", "due_at", "replied_mid")}
        if allowed:
            self._exec(f"UPDATE awaiting SET {', '.join(k + '=?' for k in allowed)} WHERE id=?",
                       [*allowed.values(), aid])

    def remove_awaiting_msgid(self, message_id: str):
        if message_id:
            self._exec("DELETE FROM awaiting WHERE message_id=? AND state='open'", (message_id,))

    def find_reply(self, row, my_addrs: set[str]) -> int | None:
        """Bekleyen iletiye gelen yanıtı arar: In-Reply-To / References eşleşmesi ya da aynı konu dizisinde,
        gönderimden sonra başkasından gelen ileti. Konu anahtarı indeksli olduğundan hızlıdır."""
        mid_hdr = row["message_id"]
        cand = self._all(
            "SELECT m.id, m.sender, m.in_reply_to, m.references_hdr FROM msg_meta x JOIN messages m ON m.id = x.mid "
            "WHERE x.thread_key=? AND m.date > ? AND m.folder NOT IN ('SENT','DRAFTS','OUTBOX','TRASH','JUNK') "
            "ORDER BY m.date LIMIT 200", (row["thread_key"], row["sent_at"])) if row["thread_key"] else []
        fallback = None
        for c in cand:
            sender = email_of(c["sender"] or "").lower()
            if sender in my_addrs:
                continue
            if mid_hdr and (mid_hdr in (c["in_reply_to"] or "") or mid_hdr in (c["references_hdr"] or "")):
                return c["id"]
            if fallback is None:
                fallback = c["id"]
        if fallback is None and mid_hdr:      # konu değiştirilmiş yanıt: başlıktan (indeks yok; yalnızca yeni iletiler)
            r = self._one("SELECT id FROM messages WHERE in_reply_to=? AND date > ? AND folder NOT IN "
                          "('SENT','DRAFTS','OUTBOX','TRASH') LIMIT 1", (mid_hdr, row["sent_at"]))
            fallback = r[0] if r else None
        return fallback

    # ---- yazışma geçmişi (odaklanmış gelen kutusu, güvenlik) --------------------
    def known_addresses(self) -> set[str]:
        """Kişiler + gönderdiğim iletilerin alıcıları (küçük harf). Sonuç, değişene kadar önbellekte tutulur."""
        sig = self._one("SELECT (SELECT COUNT(*) FROM contacts), "
                        "(SELECT COUNT(*) FROM messages WHERE folder='SENT')")
        sig = tuple(sig)
        cache = getattr(self, "_known_cache", None)
        if cache and cache[0] == sig:
            return cache[1]
        from email.utils import getaddresses
        known = {r[0].lower() for r in self._all("SELECT email FROM contacts")}
        for r in self._all("SELECT to_addrs, cc_addrs FROM messages WHERE folder='SENT'"):
            for _, a in getaddresses([r[0] or "", r[1] or ""]):
                if a:
                    known.add(a.lower())
        self._known_cache = (sig, known)
        return known

    def messages_with(self, email: str, limit: int = 8):
        """Kişiyle son yazışmalar: ondan gelenler ve ona gönderilenler (yeniden eskiye)."""
        if not email:
            return []
        pat = f"%{email.strip().lower()}%"      # e-posta adresi ASCII: LIKE büyük/küçük harf duyarsız
        return self._all("SELECT id, folder, subject, sender, date, is_read, has_attachments FROM messages "
                         "WHERE folder NOT IN ('DRAFTS', 'TRASH', 'OUTBOX') AND (sender LIKE ? OR "
                         "to_addrs LIKE ? OR cc_addrs LIKE ?) ORDER BY date DESC LIMIT ?",
                         (pat, pat, pat, limit))

    def correspondence_stats(self, email: str) -> dict:
        if not email:
            return {"received": 0, "sent": 0, "last": None}
        pat = f"%{email.strip().lower()}%"
        r = self._one("SELECT SUM(folder<>'SENT' AND sender LIKE ?) AS rec, "
                      "SUM(folder='SENT' AND (to_addrs LIKE ? OR cc_addrs LIKE ?)) AS snt, "
                      "MAX(date) AS last FROM messages WHERE folder NOT IN ('DRAFTS', 'TRASH', 'OUTBOX') AND "
                      "(sender LIKE ? OR to_addrs LIKE ? OR cc_addrs LIKE ?)",
                      (pat, pat, pat, pat, pat, pat))
        return {"received": r["rec"] or 0, "sent": r["snt"] or 0, "last": r["last"]}

    def sender_message_count(self, email: str) -> int:
        if not email:
            return 0
        return self._one("SELECT COUNT(*) FROM messages WHERE folder NOT IN ('SENT','DRAFTS','OUTBOX') "
                         "AND fold(sender) LIKE ? ESCAPE '\\'", (_like(email),))[0]

    # ---- kurallar ----------------------------------------------------------------
    def list_rules(self, enabled_only=False):
        sql = "SELECT * FROM rules" + (" WHERE enabled=1" if enabled_only else "") + " ORDER BY position, id"
        return self._all(sql)

    def save_rule(self, rule: dict) -> int:
        cols = ("name", "field", "value", "action", "target", "enabled", "stop", "server", "server_id")
        vals = [rule.get(c) for c in cols]
        vals[cols.index("server")] = int(bool(rule.get("server")))
        if rule.get("id"):
            self._exec(f"UPDATE rules SET {', '.join(c + '=?' for c in cols)} WHERE id=?", (*vals, rule["id"]))
            return rule["id"]
        return self._exec(f"INSERT INTO rules({', '.join(cols)}, position) VALUES({', '.join('?' * len(cols))}, "
                          "(SELECT COALESCE(MAX(position), 0) + 1 FROM rules))", vals).lastrowid

    def get_rule(self, rule_id: int):
        return self._one("SELECT * FROM rules WHERE id=?", (rule_id,))

    def delete_rule(self, rule_id: int):
        self._exec("DELETE FROM rules WHERE id=?", (rule_id,))

    # ---- şablonlar (hızlı metinler) -------------------------------------------
    def list_templates(self):
        return self._all("SELECT * FROM templates ORDER BY fold(name)")

    def save_template(self, name: str, body: str, tpl_id: int | None = None) -> int:
        if tpl_id:
            self._exec("UPDATE templates SET name=?, body=? WHERE id=?", (name, body, tpl_id))
            return tpl_id
        return self._exec("INSERT INTO templates(name, body) VALUES(?, ?)", (name, body)).lastrowid

    def delete_template(self, tpl_id: int):
        self._exec("DELETE FROM templates WHERE id=?", (tpl_id,))

    # ---- giden kutusu (geri alınabilir / zamanlanmış gönderim) -------------------
    def outbox_add(self, msg_id: int, send_at: str, recipients: list[str], draft_id=None, draft_uid=None,
                   attachments: int = 0):
        import json
        self._exec("INSERT OR REPLACE INTO outbox(msg_id, send_at, recipients, draft_id, draft_uid, attachments) "
                   "VALUES(?,?,?,?,?,?)", (msg_id, send_at, json.dumps(recipients), draft_id,
                                           None if draft_uid is None else str(draft_uid), attachments))

    def outbox_get(self, msg_id: int):
        return self._one("SELECT * FROM outbox WHERE msg_id=?", (msg_id,))

    def outbox_due(self) -> list:
        return self._all("SELECT o.* FROM outbox o JOIN messages m ON m.id=o.msg_id "
                         "WHERE o.send_at <= ? AND o.state='pending' ORDER BY o.send_at", (utc_now_str(),))

    def outbox_set_state(self, msg_id: int, state: str, error: str = ""):
        self._exec("UPDATE outbox SET state=?, error=? WHERE msg_id=?", (state, error, msg_id))

    def outbox_remove(self, msg_id: int):
        self._exec("DELETE FROM outbox WHERE msg_id=?", (msg_id,))

    def get_message(self, msg_id: int):
        return self._one("SELECT * FROM messages WHERE id=?", (msg_id,))

    def get_message_view(self, msg_id: int):
        """Okuma bölmesi için: ham ileti (raw, ekler dahil MB'larca olabilir) hariç tüm alanlar."""
        return self._one(f"SELECT {VIEW_COLS}{META_COLS} FROM messages{META_JOIN} WHERE id=?", (msg_id,))

    # ---- önizleme satırlarını yeniden üretme (önizleme algoritması değişince bir kez) ----------
    def meta_value(self, key: str) -> str | None:
        r = self._one("SELECT value FROM meta WHERE key=?", (key,))
        return r[0] if r else None

    def set_meta_value(self, key: str, value: str):
        self._exec("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, value))

    def preview_sources(self, after_id: int, limit: int = 150):
        return self._all("SELECT id, body_text, body_html, preview FROM messages WHERE id>? ORDER BY id LIMIT ?",
                         (after_id, limit))

    def update_previews(self, pairs):
        """pairs: [(önizleme, id)]"""
        if pairs:
            self._many("UPDATE messages SET preview=? WHERE id=?", pairs)

    def get_raw(self, msg_id: int) -> bytes | None:
        r = self._one("SELECT raw FROM messages WHERE id=?", (msg_id,))
        return r[0] if r else None

    def get_meta(self, ids):
        if not ids:
            return []
        return self._all(f"SELECT id, folder, uid, is_read, is_flagged, subject FROM messages "
                         f"WHERE id IN ({self._in(ids)})", list(ids))

    def folder_counts(self) -> dict:
        res = {}
        for r in self._all("SELECT folder, COUNT(*) AS total, SUM(is_read=0) AS unread "
                           "FROM messages GROUP BY folder"):
            res[r["folder"]] = (r["total"], r["unread"] or 0)
        now = utc_now_str()
        snoozed = {r["folder"]: (r["n"], r["u"] or 0) for r in self._all(
            "SELECT folder, COUNT(*) AS n, SUM(is_read=0) AS u FROM messages WHERE snooze_until > ? GROUP BY folder",
            (now,))}
        for k, (n, u) in snoozed.items():   # ertelenenler klasör sayılarına dahil edilmez
            if k in res:
                res[k] = (res[k][0] - n, max(0, res[k][1] - u))
        r = self._one("SELECT COUNT(*) FROM messages WHERE is_read=0 AND (folder IN ('INBOX','ARCHIVE') "
                      "OR folder LIKE 'U:%') AND (snooze_until IS NULL OR snooze_until <= ?)", (now,))
        res["UNREAD"] = (r[0], r[0])
        r = self._one("SELECT COUNT(*) FROM messages WHERE is_flagged=1 AND folder<>'TRASH'")
        res["FLAGGED"] = (r[0], 0)
        res["SNOOZED"] = (sum(n for n, _ in snoozed.values()), 0)
        return res

    def set_read(self, ids, value: bool):
        self._many("UPDATE messages SET is_read=? WHERE id=?", [(int(value), i) for i in ids])

    _READ_SCOPE = {
        "UNREAD": "(folder IN ('INBOX','ARCHIVE') OR folder LIKE 'U:%')",
        "FLAGGED": "is_flagged=1 AND folder<>'TRASH'",
    }

    def _read_where(self, key: str, value: bool):
        cond = self._READ_SCOPE.get(key, "folder=?")
        return f"{cond} AND is_read=?", ([] if key in self._READ_SCOPE else [key]) + [int(not value)]

    def read_change_count(self, key: str, value: bool) -> int:
        """Klasörde 'tümünü okundu/okunmadı' ile durumu değişecek ileti sayısı."""
        where, args = self._read_where(key, value)
        return self._one(f"SELECT COUNT(*) FROM messages WHERE {where}", args)[0]

    def read_change_rows(self, key: str, value: bool):
        """Durumu değişecek iletiler: id, folder, uid."""
        where, args = self._read_where(key, value)
        return self._all(f"SELECT id, folder, uid FROM messages WHERE {where}", args)

    def set_flagged(self, ids, value: bool):
        self._many("UPDATE messages SET is_flagged=? WHERE id=?", [(int(value), i) for i in ids])

    def move_local(self, ids, folder: str):
        self._many("UPDATE messages SET folder=?, uid=NULL WHERE id=?", [(folder, i) for i in ids])

    def replace_message(self, msg_id: int, info: dict) -> bool:
        """İleti içeriğini yerinde günceller (klasör ve sunucu kimliği korunur) — taslağın yeniden kaydı."""
        data = {c: info.get(c, MSG_DEFAULTS[c]) for c in MSG_COLS if c not in ("folder", "uid")}
        if not data["preview"]:
            data["preview"] = make_preview(data["body_text"], data["body_html"])
        if not data["date"]:
            data["date"] = utc_now_str()
        cols = list(data)
        with self.lock:
            cur = self.conn.execute(f"UPDATE messages SET {', '.join(c + '=?' for c in cols)} WHERE id=?",
                                    [data[c] for c in cols] + [msg_id])
            self.conn.commit()
            return cur.rowcount > 0

    def set_uid(self, msg_id: int, folder: str, uid) -> int | None:
        """Yerelde kaydedilen iletiye sunucu kimliğini bağlar. Eşitleme sunucu kopyasını zaten indirmişse
        yerel kopya silinir ve sunucu kopyasının kimliği döner. İleti yoksa None."""
        with self.lock:
            row = self.conn.execute("SELECT id FROM messages WHERE id=?", (msg_id,)).fetchone()
            if not row:
                return None
            dup = self.conn.execute("SELECT id FROM messages WHERE folder=? AND uid=? AND id<>?",
                                    (folder, uid, msg_id)).fetchone()
            if dup:
                self.conn.execute("DELETE FROM messages WHERE id=?", (msg_id,))
                self.conn.commit()
                return dup["id"]
            self.conn.execute("UPDATE messages SET uid=? WHERE id=?", (uid, msg_id))
            self.conn.commit()
            return msg_id

    def local_drafts(self) -> list:
        """Sunucuya henüz yüklenmemiş taslaklar."""
        return self._all("SELECT id FROM messages WHERE folder='DRAFTS' AND uid IS NULL ORDER BY id")

    def delete_messages(self, ids):
        if ids:
            self._exec(f"DELETE FROM messages WHERE id IN ({self._in(ids)})", list(ids))

    def delete_folder_contents(self, folder: str):
        self._exec("DELETE FROM messages WHERE folder=?", (folder,))

    def uids_in_folder(self, folder: str) -> dict:
        return {r["uid"]: r["id"] for r in
                self._all("SELECT id, uid FROM messages WHERE folder=? AND uid IS NOT NULL", (folder,))}

    def uid_dates(self, folder: str) -> dict:
        return {r["uid"]: r["date"] for r in
                self._all("SELECT uid, date FROM messages WHERE folder=? AND uid IS NOT NULL", (folder,))}

    def delete_by_uids(self, folder: str, uids):
        if uids:
            self._many("DELETE FROM messages WHERE folder=? AND uid=?", [(folder, u) for u in uids])

    def update_flags_by_uids(self, folder: str, items):
        """items: [(uid, seen, flagged)] ya da [(uid, seen, flagged, kategoriler)] (kategoriler: str)"""
        if not items:
            return
        # Yalnızca değişen satırlar güncellenir: ileti kaydı büyük ham iletiyi içerir, aynı değeri yazmak bile
        # tüm kaydı yeniden yazar (300 iletide ~0,25 sn -> ~0)
        self._many("UPDATE messages SET is_read=?, is_flagged=? WHERE folder=? AND uid=? "
                   "AND (is_read<>? OR is_flagged<>?)",
                   [(int(s), int(f), folder, u, int(s), int(f)) for u, s, f, *_ in items])
        cats = [(c, folder, u, c) for u, _s, _f, *rest in items for c in rest[:1] if c is not None]
        if cats:
            self._many("UPDATE msg_meta SET categories=? WHERE mid=(SELECT id FROM messages WHERE folder=? "
                       "AND uid=?) AND categories<>?", cats)

    # ---- kategoriler -----------------------------------------------------------
    def set_categories(self, ids, categories: list[str]):
        if ids:
            self._exec(f"UPDATE msg_meta SET categories=? WHERE mid IN ({self._in(ids)})",
                       [join_categories(categories)] + list(ids))

    def get_categories(self, ids):
        if not ids:
            return []
        return self._all(f"SELECT mid AS id, categories FROM msg_meta WHERE mid IN ({self._in(ids)})", list(ids))

    def used_categories(self) -> list[str]:
        """Yerel iletilerde kullanılan kategori adları (ana liste dışındakiler dahil)."""
        seen = {}
        for (val,) in self._all("SELECT DISTINCT categories FROM msg_meta WHERE categories<>'' LIMIT 2000"):
            for c in split_categories(val):
                seen.setdefault(c.casefold(), c)
        return sorted(seen.values(), key=str.casefold)

    # ---- konuşmalar ------------------------------------------------------------
    def thread_messages(self, key: str, limit: int = 60):
        """Konuşmadaki iletiler (tüm klasörler; çöp / önemsiz hariç), eskiden yeniye."""
        if not key:
            return []
        rows = self._all(f"SELECT {LIST_COLS}{META_COLS} FROM msg_meta x JOIN messages ON messages.id = x.mid "
                         "WHERE x.thread_key=? AND folder NOT IN ('TRASH', 'JUNK', 'OUTBOX') "
                         "ORDER BY date DESC LIMIT ?", (key, limit))
        return list(reversed(rows))

    def thread_member_ids(self, folder: str, keys) -> list[int]:
        keys = [k for k in keys if k]
        if not keys:
            return []
        return [r[0] for r in self._all(f"SELECT id FROM messages{META_JOIN} WHERE folder=? AND x.thread_key IN "
                                        f"({self._in(keys)})", [folder] + keys)]

    def purge_server_messages(self, folder: str):
        self._exec("DELETE FROM messages WHERE folder=? AND uid IS NOT NULL", (folder,))

    def message_count(self) -> int:
        return self._one("SELECT COUNT(*) FROM messages")[0]

    # ---- klasör durumu -------------------------------------------------------
    def get_folder_state(self, folder: str):
        return self._one("SELECT * FROM folder_state WHERE folder=?", (folder,))

    def set_folder_state(self, folder: str, uidvalidity: int, last_uid: int):
        self._exec("INSERT INTO folder_state(folder, uidvalidity, last_uid, last_sync) VALUES(?,?,?,?) "
                   "ON CONFLICT(folder) DO UPDATE SET uidvalidity=excluded.uidvalidity, "
                   "last_uid=excluded.last_uid, last_sync=excluded.last_sync",
                   (folder, uidvalidity, last_uid, utc_now_str()))

    # ---- şirket dizini önbelleği (GAL) -----------------------------------------
    DIR_FIELDS = ("email", "name", "department", "title", "company", "phone", "mobile")

    def replace_directory(self, rows: list[dict]):
        with self.lock:
            self.conn.execute("DELETE FROM directory")
            self.conn.executemany(
                "INSERT OR REPLACE INTO directory(email, name, department, title, company, phone, mobile) "
                "VALUES(?,?,?,?,?,?,?)", [tuple(r.get(f, "") or "" for f in self.DIR_FIELDS) for r in rows
                                          if r.get("email")])
            self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('directory_updated', ?)",
                              (utc_now_str(),))
            self.conn.commit()

    def get_directory_entry(self, email: str):
        return self._one("SELECT * FROM directory WHERE email=?", (email.strip(),)) if email else None

    def upsert_directory(self, row: dict):
        """Tek kişiyi dizin önbelleğine yazar (kişi kartının anlık sunucu sorgusu)."""
        if row.get("email"):
            self._exec("INSERT OR REPLACE INTO directory(email, name, department, title, company, phone, mobile) "
                       "VALUES(?,?,?,?,?,?,?)", tuple(row.get(f, "") or "" for f in self.DIR_FIELDS))

    def directory_updated(self) -> str | None:
        r = self._one("SELECT value FROM meta WHERE key='directory_updated'")
        return r[0] if r else None

    def list_directory(self, search: str = "", limit: int = 5000):
        if search:
            pat = _like(search)
            return self._all("SELECT * FROM directory WHERE fold(name) LIKE ? ESCAPE '\\' OR fold(email) LIKE ? "
                             "ESCAPE '\\' OR fold(department) LIKE ? ESCAPE '\\' OR fold(title) LIKE ? ESCAPE '\\' "
                             "ORDER BY fold(name) LIMIT ?", (pat, pat, pat, pat, limit))
        return self._all("SELECT * FROM directory ORDER BY fold(name) LIMIT ?", (limit,))

    # ---- kullanıcı klasörleri (Gelen Kutusu alt klasörleri) -------------------
    def list_user_folders(self) -> list:
        return self._all("SELECT * FROM user_folders ORDER BY position")

    def set_user_folders(self, folders: list[dict]) -> bool:
        """Sunucudan gelen klasör listesini kaydeder; sunucuda artık olmayan klasörlerin iletilerini siler.
        Liste değiştiyse True döner."""
        with self.lock:
            old = [tuple(r) for r in self.conn.execute(
                "SELECT key, name, parent, server_id FROM user_folders ORDER BY position")]
            new = [(f["key"], f["name"], f["parent"], f["server_id"]) for f in folders]
            if old == new:
                return False
            keys = {f[0] for f in new}
            for k, *_ in old:
                if k not in keys:
                    self.conn.execute("DELETE FROM messages WHERE folder=?", (k,))
            self.conn.execute("DELETE FROM user_folders")
            self.conn.executemany("INSERT INTO user_folders(key, name, parent, server_id, position) "
                                  "VALUES(?,?,?,?,?)", [(*f, i) for i, f in enumerate(new)])
            self.conn.commit()
            return True

    def reset_sync_state(self):
        with self.lock:
            self.conn.execute("DELETE FROM folder_state")
            self.conn.execute("DELETE FROM messages WHERE uid IS NOT NULL")
            self.conn.commit()

    # ---- adres defteri -------------------------------------------------------
    def list_contacts(self, search: str = "", group_id: int | None = None, favorites_only=False):
        sql = "SELECT c.* FROM contacts c"
        where, params = [], []
        if group_id is not None:
            sql += " JOIN group_members gm ON gm.contact_id=c.id"
            where.append("gm.group_id=?")
            params.append(group_id)
        if favorites_only:
            where.append("c.favorite=1")
        if search:
            pat = _like(search)
            where.append("(fold(c.name) LIKE ? ESCAPE '\\' OR fold(c.email) LIKE ? ESCAPE '\\' "
                         "OR fold(c.company) LIKE ? ESCAPE '\\' OR fold(c.department) LIKE ? ESCAPE '\\' "
                         "OR fold(c.title) LIKE ? ESCAPE '\\')")
            params += [pat] * 5
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY fold(c.name), fold(c.email)"
        return self._all(sql, params)

    def get_contact(self, cid: int):
        return self._one("SELECT * FROM contacts WHERE id=?", (cid,))

    def get_contact_by_email(self, email: str):
        return self._one("SELECT * FROM contacts WHERE email=? COLLATE NOCASE", (email.strip(),))

    def save_contact(self, data: dict, cid: int | None = None) -> int:
        vals = [data.get(f, 0 if f == "favorite" else "") for f in CONTACT_FIELDS]
        if cid:
            sets = ", ".join(f"{f}=?" for f in CONTACT_FIELDS)
            self._exec(f"UPDATE contacts SET {sets} WHERE id=?", vals + [cid])
            return cid
        cur = self._exec(f"INSERT INTO contacts({','.join(CONTACT_FIELDS)}, created) "
                         f"VALUES({','.join('?' * len(CONTACT_FIELDS))}, ?)", vals + [utc_now_str()])
        return cur.lastrowid

    def upsert_contact(self, data: dict) -> None:
        fields_ = [f for f in CONTACT_FIELDS if f != "favorite"]
        vals = [data.get(f, "") or "" for f in fields_]
        updates = ", ".join(f"{f}=CASE WHEN excluded.{f}<>'' THEN excluded.{f} ELSE contacts.{f} END"
                            for f in fields_ if f != "email")
        self._exec(f"INSERT INTO contacts({','.join(fields_)}, created) VALUES({','.join('?' * len(fields_))}, ?) "
                   f"ON CONFLICT(email) DO UPDATE SET {updates}", vals + [utc_now_str()])

    def delete_contacts(self, ids):
        if ids:
            self._exec(f"DELETE FROM contacts WHERE id IN ({self._in(ids)})", list(ids))

    def set_favorite(self, ids, value: bool):
        self._many("UPDATE contacts SET favorite=? WHERE id=?", [(int(value), i) for i in ids])

    def bump_usage(self, emails):
        self._many("UPDATE contacts SET use_count=use_count+1 WHERE email=? COLLATE NOCASE",
                   [(e,) for e in emails])

    def suggest(self, term: str, limit: int = 8):
        """Otomatik tamamlama: [(etiket, değer)]"""
        pat = _like(term)
        out = []
        for g in self._all("SELECT g.id, g.name, COUNT(gm.contact_id) AS n FROM contact_groups g "
                           "LEFT JOIN group_members gm ON gm.group_id=g.id "
                           "WHERE fold(g.name) LIKE ? ESCAPE '\\' GROUP BY g.id ORDER BY g.name LIMIT 3", (pat,)):
            members = self.group_member_addresses(g["id"])
            if members:
                out.append((f"[Grup] {g['name']} ({g['n']} kişi)", ", ".join(members)))
        for c in self._all("SELECT name, email, department FROM contacts "
                           "WHERE fold(name) LIKE ? ESCAPE '\\' OR fold(email) LIKE ? ESCAPE '\\' "
                           "ORDER BY favorite DESC, use_count DESC, fold(name) LIMIT ?", (pat, pat, limit)):
            label = f"{c['name']} <{c['email']}>" if c["name"] else c["email"]
            if c["department"]:
                label += f"  —  {c['department']}"
            out.append((label, format_address(c["name"], c["email"])))
        seen = {v.split("<")[-1].rstrip(">").strip().lower() for _, v in out}
        for d in self.list_directory(term, limit=limit):
            if d["email"].lower() not in seen and len(out) < limit + 4:
                seen.add(d["email"].lower())
                label = f"{d['name']} <{d['email']}>" if d["name"] else d["email"]
                extra = " · ".join(x for x in (d["department"], d["title"]) if x)
                out.append((label + (f"  —  {extra}" if extra else ""), format_address(d["name"], d["email"])))
        for name, email in self.recent_correspondents(term, limit=limit):
            if email.lower() not in seen and len(out) < limit + 4:
                seen.add(email.lower())
                out.append((f"{name} <{email}>" if name else email, format_address(name, email)))
        return out

    def recent_correspondents(self, term: str, limit: int = 8) -> list[tuple[str, str]]:
        """Yazışılan kişiler: gönderilen iletilerin alıcıları ve gelen iletilerin göndericileri (yeniden eskiye)."""
        from email.utils import getaddresses
        pat = _like(term)
        t = fold_text(term)
        out, seen = [], set()
        rows = self._all(
            "SELECT to_addrs || ', ' || COALESCE(cc_addrs,'') AS a FROM messages WHERE folder='SENT' AND "
            "(fold(to_addrs) LIKE ? ESCAPE '\\' OR fold(cc_addrs) LIKE ? ESCAPE '\\') "
            "UNION ALL SELECT a FROM (SELECT sender AS a FROM messages WHERE folder<>'SENT' AND "
            "fold(sender) LIKE ? ESCAPE '\\' ORDER BY date DESC LIMIT 200)", (pat, pat, pat))
        for r in rows:
            for name, email in getaddresses([r["a"] or ""]):
                key = email.lower()
                if not email or "@" not in email or key in seen:
                    continue
                if t in fold_text(name) or t in fold_text(key):
                    seen.add(key)
                    out.append((name, email))
                    if len(out) >= limit:
                        return out
        return out

    # ---- gruplar -------------------------------------------------------------
    def list_groups(self):
        return self._all("SELECT g.*, COUNT(gm.contact_id) AS members FROM contact_groups g "
                         "LEFT JOIN group_members gm ON gm.group_id=g.id GROUP BY g.id ORDER BY fold(g.name)")

    def create_group(self, name: str, description: str = "") -> int:
        return self._exec("INSERT INTO contact_groups(name, description) VALUES(?,?)",
                          (name.strip(), description)).lastrowid

    def rename_group(self, gid: int, name: str, description: str = ""):
        self._exec("UPDATE contact_groups SET name=?, description=? WHERE id=?", (name.strip(), description, gid))

    def delete_group(self, gid: int):
        self._exec("DELETE FROM contact_groups WHERE id=?", (gid,))

    def add_to_group(self, gid: int, contact_ids):
        self._many("INSERT OR IGNORE INTO group_members(group_id, contact_id) VALUES(?,?)",
                   [(gid, c) for c in contact_ids])

    def remove_from_group(self, gid: int, contact_ids):
        self._many("DELETE FROM group_members WHERE group_id=? AND contact_id=?", [(gid, c) for c in contact_ids])

    def group_member_addresses(self, gid: int) -> list[str]:
        return [format_address(r["name"], r["email"]) for r in
                self._all("SELECT c.name, c.email FROM contacts c JOIN group_members gm ON gm.contact_id=c.id "
                          "WHERE gm.group_id=? ORDER BY fold(c.name)", (gid,))]

    # ---- denetim kaydı -------------------------------------------------------
    def log(self, action: str, detail: str = ""):
        self._exec("INSERT INTO audit_log(ts, user, action, detail) VALUES(?,?,?,?)",
                   (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), self.user, action, detail[:2000]))

    def list_audit(self, limit: int = 2000, search: str = ""):
        if search:
            pat = _like(search)
            return self._all("SELECT * FROM audit_log WHERE fold(action) LIKE ? ESCAPE '\\' "
                             "OR fold(detail) LIKE ? ESCAPE '\\' ORDER BY id DESC LIMIT ?", (pat, pat, limit))
        return self._all("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))
