"""Uygulama ve şirket ayarları (data/config.json) + parola yönetimi."""
from __future__ import annotations

import json
import logging
import os
import re
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

try:  # Parolayı Windows Kimlik Bilgisi Yöneticisi'nde saklamak için (opsiyonel)
    import keyring  # type: ignore
except Exception:  # pragma: no cover
    keyring = None

APP_NAME = "Kurumsal Posta"
KEYRING_SERVICE = "KurumsalPosta"

FROZEN = bool(getattr(sys, "frozen", False))   # PyInstaller ile derlenmiş .exe


def _default_data_dir() -> Path:
    """Kaynak koddan çalışırken proje/data. Exe'de: yanında 'data' klasörü varsa o (taşınabilir kullanım),
    yoksa %LOCALAPPDATA%/Kurumsal Posta — exe'nin geçici açılım klasörü (_MEIPASS) asla kullanılmaz."""
    if not FROZEN:
        return BASE_DIR / "data"
    portable = BASE_DIR / "data"
    if portable.is_dir():
        return portable
    root = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(root) / APP_NAME


BASE_DIR = (Path(sys.executable).resolve().parent if FROZEN
            else Path(__file__).resolve().parent.parent)
DATA_DIR = Path(os.environ.get("KURUMSAL_POSTA_DATA") or _default_data_dir())
CONFIG_FILE = DATA_DIR / "config.json"
DB_FILE = DATA_DIR / "demo.db"
LOG_FILE = DATA_DIR / "app.log"
MSAL_CACHE_FILE = DATA_DIR / "m365_token.bin"

ACCOUNT_TYPES = {"exchange": "Exchange Server", "m365": "Microsoft 365", "imap": "IMAP / SMTP"}

# Yerel klasör anahtarı -> sunucudaki IMAP klasör adı
DEFAULT_FOLDER_MAP = {
    "INBOX": "INBOX",
    "SENT": "Sent",
    "DRAFTS": "Drafts",
    "ARCHIVE": "Archive",
    "JUNK": "Junk",
    "TRASH": "Trash",
}

# Bilinen genel e-posta sağlayıcıları (alan adı -> IMAP/SMTP ayarları). Hesap eklerken otomatik doldurulur.
_GMAIL = {"label": "Gmail", "imap": ("imap.gmail.com", 993, True), "smtp": ("smtp.gmail.com", 465, "SSL"),
          "folders": {"SENT": "[Gmail]/Sent Mail", "DRAFTS": "[Gmail]/Drafts", "TRASH": "[Gmail]/Trash",
                      "JUNK": "[Gmail]/Spam", "ARCHIVE": "[Gmail]/All Mail"},
          "hint": "Gmail: Google hesabınızda 2 adımlı doğrulamayı açıp bir \"Uygulama şifresi\" oluşturun ve "
                  "parola olarak onu girin."}
_YANDEX = {"label": "Yandex", "imap": ("imap.yandex.com", 993, True), "smtp": ("smtp.yandex.com", 465, "SSL"),
           "folders": {"SENT": "Sent", "DRAFTS": "Drafts", "TRASH": "Trash", "JUNK": "Spam", "ARCHIVE": "Archive"},
           "hint": "Yandex: Ayarlar > E-posta istemcileri bölümünden IMAP erişimini açın; uygulama şifresi kullanın."}
_YAHOO = {"label": "Yahoo", "imap": ("imap.mail.yahoo.com", 993, True), "smtp": ("smtp.mail.yahoo.com", 465, "SSL"),
          "folders": {"SENT": "Sent", "DRAFTS": "Draft", "TRASH": "Trash", "JUNK": "Bulk", "ARCHIVE": "Archive"},
          "hint": "Yahoo: Hesap güvenliği sayfasından bir uygulama şifresi oluşturup onu girin."}
_ICLOUD = {"label": "iCloud", "imap": ("imap.mail.me.com", 993, True), "smtp": ("smtp.mail.me.com", 587, "STARTTLS"),
           "folders": {"SENT": "Sent Messages", "DRAFTS": "Drafts", "TRASH": "Deleted Messages", "JUNK": "Junk",
                       "ARCHIVE": "Archive"},
           "hint": "iCloud: appleid.apple.com üzerinden uygulamaya özel parola oluşturup onu girin."}
_OUTLOOK = {"label": "Outlook.com", "imap": ("outlook.office365.com", 993, True),
            "smtp": ("smtp-mail.outlook.com", 587, "STARTTLS"),
            "folders": {"SENT": "Sent", "DRAFTS": "Drafts", "TRASH": "Deleted", "JUNK": "Junk", "ARCHIVE": "Archive"},
            "hint": "Outlook.com / Hotmail: Microsoft kişisel hesaplarda parola ile IMAP erişimini kısıtlamış "
                    "olabilir; bağlanamazsanız hesabın güvenlik ayarlarını kontrol edin."}
EMAIL_PROVIDERS = {
    "gmail.com": _GMAIL, "googlemail.com": _GMAIL,
    "yandex.com": _YANDEX, "yandex.com.tr": _YANDEX, "yandex.ru": _YANDEX,
    "yahoo.com": _YAHOO, "ymail.com": _YAHOO,
    "icloud.com": _ICLOUD, "me.com": _ICLOUD, "mac.com": _ICLOUD,
    "outlook.com": _OUTLOOK, "hotmail.com": _OUTLOOK, "live.com": _OUTLOOK, "msn.com": _OUTLOOK,
    "outlook.com.tr": _OUTLOOK, "hotmail.com.tr": _OUTLOOK,
}
PUBLIC_DOMAINS = set(EMAIL_PROVIDERS) | {"mynet.com", "windowslive.com", "aol.com", "gmx.com", "proton.me",
                                         "protonmail.com"}


def provider_for(email: str) -> dict | None:
    return EMAIL_PROVIDERS.get((email or "").rsplit("@", 1)[-1].strip().lower())


DEFAULT_SIGNATURE = (
    "Saygılarımla,\n\n"
    "{name}\n"
    "{title} | {department}\n"
    "{company}\n"
    "Tel: {phone} | Cep: {mobile}\n"
    "E-posta: {email} | Web: {website}\n"
    "{address}"
)
_OLD_DEFAULT_SIGNATURE = (
    "Saygılarımla,\n\n"
    "{name}\n"
    "{title}\n"
    "{company}\n"
    "E-posta: {email} | Tel: {phone}"
)

DEFAULT_DISCLAIMER = (
    "UYARI: Bu e-posta ve ekleri yalnızca alıcısına özeldir ve gizli bilgi içerebilir. "
    "Bu iletiyi yanlışlıkla aldıysanız lütfen gönderene bildirip siliniz. "
    "{company} bu iletinin içeriğinden doğabilecek zararlardan sorumlu tutulamaz."
)


@dataclass
class AccountSettings:
    account_type: str = "exchange"  # exchange | m365 | imap
    display_name: str = ""
    email: str = ""
    username: str = ""
    title: str = ""
    phone: str = ""
    # imza bilgileri (yalnızca yerel; sunucuya yazılmaz)
    department: str = ""
    mobile: str = ""
    website: str = ""
    address: str = ""
    imap_host: str = ""
    imap_port: int = 993
    imap_ssl: bool = True
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_security: str = "STARTTLS"  # SSL | STARTTLS | NONE
    remember_password: bool = False
    append_sent_to_server: bool = True
    folder_map: dict = field(default_factory=lambda: dict(DEFAULT_FOLDER_MAP))
    # Exchange Server (EWS)
    ews_server: str = ""          # boş = Autodiscover; "mail.sirket.com.tr" veya tam EWS adresi
    ews_auth: str = "Otomatik"    # Otomatik | NTLM | Basic
    ignore_ssl: bool = False      # İç sertifika otoritesi kullanan sunucular için
    # Microsoft 365 (Graph) - BT biriminin Azure/Entra uygulama kaydı
    m365_client_id: str = ""
    m365_tenant: str = "organizations"


# Eski sürümlerin yer tutucu değerleri: kayıtlı ayarlarda hâlâ duruyorsa yenileriyle değiştirilir
_OLD_COMPANY_DEFAULTS = {"company_name": "Şirketim A.Ş.", "it_support": "BT Destek: destek@sirketim.com.tr"}


def _migrate_blocked(c, saved: dict) -> None:
    """Kayıtlı engel listesine sonradan eklenen türleri bir kez ekler. Sonradan listeden çıkarılan türler geri
    gelmez; bilerek boşaltılmış liste boş kalır."""
    if not saved.get("blocked_extensions") or (saved.get("blocked_ext_version") or 0) >= 2:
        return
    have = {e.lower() for e in c.blocked_extensions}
    c.blocked_extensions = c.blocked_extensions + [e for e in _BLOCKED_ADDED_V2 if e not in have]
    c.blocked_ext_version = 2


def _migrate_company(c) -> None:
    for key, old in _OLD_COMPANY_DEFAULTS.items():
        if getattr(c, key) == old:
            setattr(c, key, getattr(CompanySettings, key))
    if c.internal_domains == ["sirketim.com.tr"]:
        c.internal_domains = []          # ilk oturum açmada e-posta adresinin alan adı eklenir
    if c.signature == _OLD_DEFAULT_SIGNATURE:
        c.signature = DEFAULT_SIGNATURE
    # Arayüzden değiştirilemez; kullanıcı ayar dosyasında kalmış eski adresler geçersiz sayılır
    c.feedback_email = CompanySettings.feedback_email
    c.mailbox_quota_mb = CompanySettings.mailbox_quota_mb


# 1.1.1 sonrasında engel listesine eklenen türler: disk kalıpları, eklentiler, kısayollar, kurulum paketleri
_BLOCKED_ADDED_V2 = (
    ".iso", ".img", ".vhd", ".vhdx", ".xll", ".wll", ".chm", ".url", ".one", ".onepkg", ".msc", ".msp", ".mst",
    ".scf", ".sct", ".wsc", ".inf", ".jnlp", ".application", ".appref-ms", ".appinstaller", ".appx", ".msix",
    ".msixbundle", ".settingcontent-ms", ".search-ms", ".library-ms", ".diagcab",
)


@dataclass
class CompanySettings:
    company_name: str = ""               # boş: arayüzde şirket adı gösterilmez
    brand_color: str = "#0F6CBD"
    it_support: str = ""                 # ör. "BT Destek: destek.sirket.com" (boş: destek bağlantısı gizlenir)
    # Yardım > Geri bildirim gönder alıcısı. Kişisel değil, ekip/kurum adresi yazın (ör. yazilim@sirket.com).
    # Boşsa geri bildirim penceresi "adres tanımlanmamış" uyarısı verir. Değer her açılışta koddan alınır.
    feedback_email: str = ""
    # Dosya > Bilgi'deki posta kutusu kota sınırı (MB). Exchange EWS sınırı çoğu sunucuda paylaşmaz; o zaman bu
    # değer kullanılır (ör. 2048 = 2 GB; Exchange'teki ProhibitSendQuota). 0 = bilinmiyor (yalnızca kullanılan
    # boyut gösterilir). Sunucu sınırı verirse sunucudaki değer önceliklidir. Değer her açılışta koddan alınır.
    mailbox_quota_mb: int = 0
    internal_domains: list = field(default_factory=list)   # boşsa ilk oturum açmada adresin alan adı
    signature: str = DEFAULT_SIGNATURE
    auto_signature: bool = True
    external_disclaimer: str = DEFAULT_DISCLAIMER
    add_disclaimer_external: bool = True
    warn_external: bool = True
    show_external_banner: bool = True
    block_confidential_external: bool = True
    forgotten_attachment_check: bool = True
    search_attachment_content: bool = True   # Word/Excel/PowerPoint/PDF eklerinin içeriği aramaya dahil
    max_attachment_mb: int = 20
    blocked_extensions: list = field(default_factory=lambda: [
        ".exe", ".bat", ".cmd", ".com", ".scr", ".pif", ".vbs", ".vbe", ".js", ".jse",
        ".wsf", ".wsh", ".ps1", ".msi", ".hta", ".jar", ".lnk", ".reg", ".cpl", *_BLOCKED_ADDED_V2,
    ])
    blocked_ext_version: int = 2     # kayıtlı listeye yeni riskli türlerin bir kez eklenmesi için (_migrate_blocked)
    auto_sync_minutes: int = 5
    initial_sync_limit: int = 300


@dataclass
class UiSettings:
    """Kullanıcıya özel görünüm ve çalışma tercihleri."""
    theme: str = "light"                 # light | dark
    undo_send_seconds: int = 10          # Gönderimi geri al süresi (0 = kapalı)
    desktop_notifications: bool = True   # Yeni posta masaüstü bildirim kartı (sağ alt)
    notify_center: bool = True           # Ekran ortasında yanıp sönen e-posta simgesi
    notify_center_seconds: int = 4       # Orta uyarının ekranda kalma süresi (3-5 sn)
    notify_sound: bool = True            # Sesli bildirim
    notify_sound_name: str = "chime"     # chime | mail | default | reminder | custom (notify.SOUNDS)
    notify_sound_file: str = ""          # custom için .wav dosyası
    notify_taskbar: bool = True          # Uygulama arka plandayken görev çubuğu simgesini yanıp söndür
    notify_other_accounts: bool = True   # Diğer hesaplara gelen iletilerde de uyar
    security_warnings: bool = True       # Kimlik avı / taklit alan adı uyarıları
    show_preview: bool = True            # Listede önizleme satırı
    html_view: bool = True               # Okuma bölmesinde biçimli (HTML) görünüm
    conversation_view: bool = False      # Aynı konudaki iletiler listede tek satır, okuma bölmesinde alt alta
    trusted_image_senders: list = field(default_factory=list)   # uzak resimleri her zaman gösterilecek adresler
    quick_steps: list | None = None      # Hızlı Adımlar (None = hazır adımlar; bkz. quick_steps.py)


@dataclass
class SignatureSettings:
    """Kullanıcının imzaları: her biri {id, name, text, html, images{cid: {type, data(base64)}}}."""
    items: list = field(default_factory=list)
    default_new: str = ""        # yeni iletilerde eklenecek imza kimliği ("" = yok)
    default_reply: str = ""      # yanıt / iletmede eklenecek imza kimliği
    migrated: bool = False       # eski tek şablon imzası taşındı mı
    field_order: list = field(default_factory=list)    # imza alanlarının sırası (boş = varsayılan)
    hidden_fields: list = field(default_factory=list)  # imzada gösterilmeyen alanlar


def account_key(a: "AccountSettings") -> str:
    """Hesabın kalıcı kimliği (tür + adres)."""
    return f"{a.account_type}:{(a.email or '').strip().lower()}"


def is_technical_name(name: str) -> bool:
    """Sunucunun dizindeki teknik kaydı (ör. 'KUM.ad.soyad.sirket.com', 'KUM\\ad.soyad', 'ad@sirket.com')
    gerçek ad değildir: boşluk içermeyen ve nokta / @ / ters eğik çizgi taşıyan değerler."""
    name = (name or "").strip()
    return bool(name) and not any(ch.isspace() for ch in name) and any(ch in name for ch in ".@\\")


def clean_display_name(name: str) -> str:
    """Gösterilecek / iletiye yazılacak ad; teknik kayıtsa boş (yerine e-posta adresi kullanılır)."""
    name = (name or "").strip()
    return "" if is_technical_name(name) else name


def account_label(a: "AccountSettings") -> str:
    """Arayüzde hesabı tanıtan metin: gerçek ad varsa o, yoksa e-posta adresi."""
    return clean_display_name(a.display_name) or a.email


def account_login(a: "AccountSettings") -> str:
    return a.username or a.email


def db_file_for(a: "AccountSettings") -> Path:
    if not a.email:
        return DB_FILE
    slug = re.sub(r"[^a-z0-9]+", "_", f"{a.account_type}_{a.email}".lower())
    return DATA_DIR / f"mail_{slug}.db"


def _from_dict(cls, data: dict):
    obj = cls()
    if not isinstance(data, dict):
        return obj
    names = {f.name for f in fields(cls)}
    for k, v in data.items():
        if k in names:
            setattr(obj, k, v)
    return obj


@dataclass
class AppConfig:
    account: AccountSettings = field(default_factory=AccountSettings)
    company: CompanySettings = field(default_factory=CompanySettings)
    ui: UiSettings = field(default_factory=UiSettings)
    signatures: SignatureSettings = field(default_factory=SignatureSettings)
    other_accounts: list = field(default_factory=list)     # etkin olmayan diğer hesaplar (AccountSettings)
    account_order: list = field(default_factory=list)      # gezinti bölmesindeki sıra (account_key listesi)

    @property
    def is_configured(self) -> bool:
        a = self.account
        if not a.email:
            return False
        if a.account_type == "imap":
            return bool(a.imap_host and a.smtp_host)
        if a.account_type == "m365":
            return bool(a.m365_client_id)
        return True

    @property
    def db_file(self) -> Path:
        return db_file_for(self.account)

    # ---- çoklu hesap -------------------------------------------------------
    def all_accounts(self) -> list:
        """Etkin hesap dahil tüm hesaplar, kullanıcının sırasıyla."""
        accs = ([self.account] if self.account.email else []) + [a for a in self.other_accounts if a.email]
        order = {k: i for i, k in enumerate(self.account_order)}
        return sorted(accs, key=lambda a: order.get(account_key(a), len(order)))

    def find_account(self, key: str):
        for a in self.all_accounts():
            if account_key(a) == key:
                return a
        return None

    def _normalize_accounts(self):
        """Tekrarlananları ayıkla (etkin hesap önceliklidir), sıra listesini güncelle."""
        active = account_key(self.account) if self.account.email else None
        seen, others = {active}, []
        for a in self.other_accounts:
            k = account_key(a)
            if a.email and k not in seen:
                seen.add(k)
                others.append(a)
        self.other_accounts = others
        keys = [account_key(a) for a in ([self.account] if active else []) + others]
        self.account_order = [k for k in self.account_order if k in keys] + \
            [k for k in keys if k not in self.account_order]

    def switch_to(self, key: str) -> bool:
        for i, a in enumerate(self.other_accounts):
            if account_key(a) == key:
                cur = self.account
                self.other_accounts.pop(i)
                if cur.email:
                    self.other_accounts.append(cur)
                self.account = a
                self._normalize_accounts()
                return True
        return False

    def begin_new_account(self):
        """Yeni hesap ekleme: etkin hesap diğerlerine alınır, boş hesapla giriş ekranı açılır."""
        if self.account.email:
            self.other_accounts.append(self.account)
        self.account = AccountSettings()

    def remove_account(self, key: str) -> None:
        """Hesabı listeden çıkarır; etkin hesapsa sıradaki hesap etkin olur (yoksa boş)."""
        self.other_accounts = [a for a in self.other_accounts if account_key(a) != key]
        if self.account.email and account_key(self.account) == key:
            rest = [a for a in self.all_accounts() if account_key(a) != key]
            self.account = rest[0] if rest else AccountSettings()
            self.other_accounts = [a for a in self.other_accounts if a is not self.account]
        self._normalize_accounts()

    @property
    def login_user(self) -> str:
        return self.account.username or self.account.email

    def render_signature(self) -> str:
        a, c = self.account, self.company
        values = dict(name=a.display_name, email=a.email, title=a.title,
                      phone=a.phone, company=c.company_name)
        out = []
        for line in (c.signature or "").splitlines():
            if "{" not in line:
                out.append(line)
                continue
            # "E-posta: {email} | Tel: {phone}" gibi satırlarda boş kalan parçaları at
            parts = []
            for seg in line.split(" | "):
                keys = re.findall(r"\{(\w+)\}", seg)
                if keys and not any(values.get(k) for k in keys):
                    continue
                try:
                    parts.append(seg.format(**values))
                except (KeyError, IndexError, ValueError):
                    parts.append(seg)
            if parts:
                out.append(" | ".join(parts))
        return "\n".join(out).strip("\n")

    @property
    def my_address(self) -> str:
        if self.account.email:
            return self.account.email
        dom = (self.company.internal_domains or ["sirket.local"])[0]
        return f"demo@{dom}"

    def render_disclaimer(self) -> str:
        try:
            return self.company.external_disclaimer.format(
                company=(self.company.company_name or "").strip() or "Gönderen")
        except (KeyError, IndexError, ValueError):
            return self.company.external_disclaimer

    # ---- kalıcılık -------------------------------------------------------
    @classmethod
    def load(cls) -> "AppConfig":
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if not CONFIG_FILE.exists():
            cfg = cls()
            cfg.save()
            return cfg
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            logging.exception("config.json okunamadı, varsayılanlar kullanılıyor")
            return cls()
        cfg = cls(account=_from_dict(AccountSettings, data.get("account", {})),
                  company=_from_dict(CompanySettings, data.get("company", {})),
                  ui=_from_dict(UiSettings, data.get("ui", {})),
                  signatures=_from_dict(SignatureSettings, data.get("signatures", {})),
                  other_accounts=[_from_dict(AccountSettings, d) for d in data.get("other_accounts", []) or []],
                  account_order=list(data.get("account_order", []) or []))
        _migrate_company(cfg.company)
        _migrate_blocked(cfg.company, data.get("company") or {})
        for a in [cfg.account, *cfg.other_accounts]:       # eski sürümlerin kaydettiği teknik adlar temizlenir
            a.display_name = clean_display_name(a.display_name)
        for a in [cfg.account, *cfg.other_accounts]:
            fmap = dict(DEFAULT_FOLDER_MAP)
            fmap.update(a.folder_map or {})
            a.folder_map = fmap
        cfg._normalize_accounts()
        return cfg

    def save(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self._normalize_accounts()
        data = {"account": asdict(self.account), "company": asdict(self.company), "ui": asdict(self.ui),
                "signatures": asdict(self.signatures),
                "other_accounts": [asdict(a) for a in self.other_accounts], "account_order": self.account_order}
        tmp = CONFIG_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(CONFIG_FILE)


# ---- Parola (yalnızca keyring varsa diske/kasaya yazılır) -------------------
def keyring_available() -> bool:
    return keyring is not None


def load_password(user: str) -> str | None:
    if not keyring or not user:
        return None
    try:
        return keyring.get_password(KEYRING_SERVICE, user)
    except Exception:
        logging.exception("keyring okunamadı")
        return None


def save_password(user: str, password: str) -> bool:
    if not keyring or not user:
        return False
    try:
        keyring.set_password(KEYRING_SERVICE, user, password)
        return True
    except Exception:
        logging.exception("keyring yazılamadı")
        return False


def delete_password(user: str) -> None:
    if not keyring or not user:
        return
    try:
        keyring.delete_password(KEYRING_SERVICE, user)
    except Exception:
        pass


# ---- Windows DPAPI: belirteç önbelleğini kullanıcı hesabına bağlı şifreleme ----------
def protect_bytes(data: bytes) -> bytes:
    return _dpapi(data, True)


def unprotect_bytes(data: bytes) -> bytes:
    return _dpapi(data, False)


def _dpapi(data: bytes, encrypt: bool) -> bytes:
    import sys
    if sys.platform != "win32":
        return data
    import ctypes
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    blob_out = _Blob()
    fn = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(blob_in), None, None, None, None, 0x01, ctypes.byref(blob_out)):
        raise OSError("DPAPI işlemi başarısız")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))
