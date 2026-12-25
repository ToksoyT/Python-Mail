"""Şirket içi Exchange Server (2013/2016/2019/SE) bağlantısı - EWS + Autodiscover.

E-posta adresi ve parola ile oturum açılır. Sunucu Autodiscover ile bulunur; bulunamazsa
sunucu adı (mail.sirket.com.tr) veya tam EWS adresi elle girilebilir.
"""
from __future__ import annotations

import functools
import logging
import re
import threading
from datetime import datetime, timezone

from email import policy

from .backend_base import AuthError, BaseBackend, MailError
from .database import join_categories
from .utils import DB_DATE_FMT

log = logging.getLogger(__name__)

try:
    from exchangelib import (BASIC, DELEGATE, NTLM, Account, Configuration, Credentials, ExtendedProperty,
                             Message)
    from exchangelib.errors import (AutoDiscoverFailed, ErrorFolderNotFound, ErrorNonExistentMailbox,
                                    TransportError, UnauthorizedError)
    from exchangelib.folders import Messages
    from exchangelib.protocol import BaseProtocol, NoVerifyHTTPAdapter

    class _Credentials(Credentials):
        """Sertifika doğrulama tercihini hesapla birlikte taşır. Tercih, exchangelib'in bağlantı önbelleği
        anahtarına da girer (eşitlik / hash tüm alanlara bakar); doğrulamalı ve doğrulamasız oturumlar karışmaz."""

        def __init__(self, username, password, no_verify=False):
            super().__init__(username, password)
            self.no_verify = bool(no_verify)

    def _no_verify_session(protocol_cls, prefix, **kwargs):
        session = protocol_cls.raw_session(prefix, **kwargs)
        n = protocol_cls.CONNECTIONS_PER_SESSION
        session.mount(prefix, NoVerifyHTTPAdapter(pool_block=True, pool_connections=n, pool_maxsize=n, max_retries=0))
        return session

    _protocol_init = BaseProtocol.__init__

    def _init_protocol(self, config):
        """exchangelib doğrulamayı yalnızca tüm uygulama için kapatabiliyor (HTTP_ADAPTER_CLS); burada yalnızca
        'Sertifika doğrulamasını atla' seçili hesabın bağlantılarında kapatılır."""
        _protocol_init(self, config)
        if getattr(config.credentials, "no_verify", False):
            self.raw_session = functools.partial(_no_verify_session, type(self))

    BaseProtocol.__init__ = _init_protocol

    class _FlagStatus(ExtendedProperty):
        """PidTagFlagStatus (0x1090): 2 = bayraklı, 1 = tamamlandı."""
        property_tag = 0x1090
        property_type = "Integer"

    class _MessageFlags(ExtendedProperty):
        """PidTagMessageFlags (0x0E07): yalnızca oluştururken yazılabilir. 1 = okundu, 8 = gönderilmemiş (taslak).
        MIME ile oluşturulan ileti bu olmadan Outlook'ta 'alınmış ileti' gibi görünür."""
        property_tag = 0x0E07
        property_type = "Integer"

    class _FolderSize(ExtendedProperty):
        """PidTagMessageSizeExtended (0x0E08): klasördeki öğelerin toplam boyutu (bayt)."""
        property_tag = 0x0E08
        property_type = "Long"

    try:
        Message.register("flag_status", _FlagStatus)
    except ValueError:
        pass
    try:
        Message.register("kp_message_flags", _MessageFlags)
    except ValueError:
        pass
    EXCHANGELIB = True
except ImportError:  # pragma: no cover
    EXCHANGELIB = False

_QUOTA_LOCK = threading.Lock()
AUTH_TYPES = ["Otomatik", "NTLM", "Basic"]


def parse_category_xml(xml) -> list[dict]:
    """<categories ...><category name="Satış" color="4" .../></categories> -> [{name, color}]"""
    import html as htmllib
    if isinstance(xml, bytes):
        xml = xml.decode("utf-8", "replace")
    out, seen = [], set()
    for tag in re.findall(r"<category\b[^>]*>", xml or ""):
        m = re.search(r'\bname="([^"]*)"', tag)
        if not m:
            continue
        name = htmllib.unescape(m.group(1)).strip()
        c = re.search(r'\bcolor="(-?\d+)"', tag)
        if name and name.casefold() not in seen:
            seen.add(name.casefold())
            out.append({"name": name, "color": int(c.group(1)) if c else -1})
    return out


def _utc(dt) -> str | None:
    if dt is None:
        return None
    try:
        return datetime.fromtimestamp(dt.timestamp(), timezone.utc).strftime(DB_DATE_FMT)
    except Exception:
        return None


def _db_to_ews(value: str):
    """Veritabanı biçimindeki UTC zaman -> exchangelib EWSDateTime."""
    from exchangelib import EWSDateTime, UTC
    dt = datetime.strptime(str(value)[:19], DB_DATE_FMT)
    return EWSDateTime(dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second, tzinfo=UTC)


class ExchangeBackend(BaseBackend):
    kind = "exchange"
    label = "Exchange Server"
    saves_sent_copy = True
    supports_directory = True
    supports_user_folders = True

    def __init__(self, cfg, db, password_getter):
        super().__init__(cfg, db, password_getter)
        self._acc = None
        self._folders: dict = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ bağlantı
    def reset(self):
        with self._lock:
            self._acc = None
            self._folders = {}

    def account(self):
        with self._lock:
            if self._acc is None:
                self._acc = self._connect()
            return self._acc

    def _connect(self):
        # Paralel işlemler (dizin indirme, eşitleme, okundu işaretleme) için en fazla 4 eşzamanlı HTTP oturumu
        if EXCHANGELIB and getattr(BaseProtocol, "SESSION_POOLSIZE", 1) < 4:
            BaseProtocol.SESSION_POOLSIZE = 4
        if not EXCHANGELIB:
            raise MailError("Exchange desteği için 'exchangelib' paketi gerekli:\n  pip install exchangelib")
        a = self.cfg.account
        pw = self._password()
        if not pw:
            raise AuthError("Parola girilmedi.")
        creds = _Credentials((a.username or a.email).strip(), pw, no_verify=a.ignore_ssl)
        auth = {"NTLM": NTLM, "Basic": BASIC}.get(a.ews_auth)
        try:
            if a.ews_server:
                server = a.ews_server.strip()
                if server.lower().startswith("http"):
                    conf = Configuration(service_endpoint=server, credentials=creds, auth_type=auth)
                else:
                    conf = Configuration(server=server, credentials=creds, auth_type=auth)
                acc = Account(primary_smtp_address=a.email, config=conf, autodiscover=False, access_type=DELEGATE)
            else:
                acc = Account(primary_smtp_address=a.email, credentials=creds, autodiscover=True,
                              access_type=DELEGATE)
            acc.inbox.total_count  # kimlik doğrulamayı ve posta kutusu erişimini doğrula
        except UnauthorizedError as e:
            raise AuthError("Kullanıcı adı veya parola hatalı.\n\nİpucu: Bazı şirketlerde kullanıcı adı "
                            "'ALANADI\\kullanici' biçimindedir (Gelişmiş ayarlar).") from e
        except AutoDiscoverFailed as e:
            raise MailError("Exchange sunucusu otomatik bulunamadı (Autodiscover).\nGelişmiş ayarlardan "
                            "sunucu adresini girin, ör: mail.sirketiniz.com.tr") from e
        except ErrorNonExistentMailbox as e:
            raise MailError(f"'{a.email}' için posta kutusu bulunamadı.") from e
        except TransportError as e:
            msg = str(e)
            if "CERTIFICATE" in msg.upper() or "SSL" in msg.upper():
                raise MailError("Sunucu sertifikası doğrulanamadı. Şirketiniz iç sertifika kullanıyorsa "
                                "Gelişmiş ayarlardan 'Sertifika doğrulamasını atla' seçeneğini açın "
                                "veya BT biriminize danışın.") from e
            raise MailError(f"Sunucuya ulaşılamadı: {msg}") from e
        except (AuthError, MailError):
            raise
        except Exception as e:  # noqa: BLE001
            raise MailError(f"Exchange bağlantı hatası: {e}") from e
        endpoint = str(getattr(acc.protocol, "service_endpoint", "") or "")
        if "office365.com" in endpoint.lower() or "outlook.com" in endpoint.lower():
            log.warning("Exchange Online hesabı EWS ile bağlandı: %s", endpoint)
        return acc

    def verify(self) -> dict:
        acc = self.account()
        name = ""
        try:
            for r in acc.protocol.resolve_names([self.cfg.account.email]):
                if not isinstance(r, Exception):
                    name = getattr(r, "name", "") or ""
                    break
        except Exception:
            pass
        endpoint = str(getattr(acc.protocol, "service_endpoint", "") or "")
        server = endpoint.split("/")[2] if "://" in endpoint else endpoint
        return {"display_name": name, "server": server, "endpoint": endpoint}

    # ------------------------------------------------------------------ klasörler
    def _folder(self, local: str, create: bool = False):
        if local in self._folders:
            return self._folders[local]
        if local.startswith("U:"):
            self.list_user_folders()          # klasör nesnelerini önbelleğe alır
            return self._folders.get(local)
        acc = self.account()
        folder = None
        getters = {"INBOX": lambda: acc.inbox, "SENT": lambda: acc.sent, "DRAFTS": lambda: acc.drafts,
                   "TRASH": lambda: acc.trash, "JUNK": lambda: acc.junk}
        try:
            folder = getters[local]() if local in getters else self._archive(acc, create)
        except Exception as e:  # noqa: BLE001
            log.info("Klasör bulunamadı %s: %s", local, e)
        if folder is not None:
            self._folders[local] = folder
        return folder

    @staticmethod
    def _archive(acc, create: bool):
        for name in ("Arşiv", "Archive", "Arsiv"):
            try:
                return acc.msg_folder_root / name
            except (ErrorFolderNotFound, Exception):  # noqa: BLE001
                continue
        if create:
            f = Messages(parent=acc.msg_folder_root, name="Arşiv")
            f.save()
            return f
        return None

    # ------------------------------------------------------------------ eşitleme
    def sync_folder(self, local: str) -> int:
        folder = self._folder(local)
        if folder is None:
            raise MailError("klasör sunucuda yok")
        acc = self.account()
        qs = folder.all().order_by("-datetime_received")
        try:
            items = list(qs.only("id", "changekey", "is_read", "datetime_received", "flag_status",
                                 "categories")[:self._limit()])
        except Exception:  # noqa: BLE001  (bazı öğe türleri genişletilmiş özelliği desteklemez)
            items = list(qs.only("id", "changekey", "is_read", "datetime_received", "categories")[:self._limit()])
        window, keys = [], {}
        for it in items:
            if isinstance(it, Exception) or not getattr(it, "id", None):
                continue
            keys[it.id] = it.changekey
            window.append({"uid": it.id, "is_read": bool(getattr(it, "is_read", True)),
                           "flagged": getattr(it, "flag_status", None) == 2,
                           "categories": join_categories(getattr(it, "categories", None) or []),
                           "received": _utc(getattr(it, "datetime_received", None))})

        def fetch(batch):
            res = acc.fetch(ids=[(w["uid"], keys.get(w["uid"])) for w in batch], only_fields=["mime_content"])
            for w, item in zip(batch, res):
                if isinstance(item, Exception):
                    continue
                raw = item.mime_content
                if isinstance(raw, str):
                    raw = raw.encode("utf-8", "replace")
                yield w["uid"], raw
        return self._apply_window(local, window, fetch)

    # ------------------------------------------------------------------ sunucuda arama
    supports_server_search = True

    def _search_hits(self, text, filters, folders, limit):
        """Tek FindItem isteğiyle seçili klasörlerde arama (AQS; eski sunucularda kısıtlamaya düşer)."""
        from exchangelib import Q
        from exchangelib.folders import FolderCollection
        from .backend_base import build_kql
        acc = self.account()
        fobjs = {}
        for local in folders:
            try:
                f = self._folder(local)
            except Exception:  # noqa: BLE001
                f = None
            if f is not None:
                fobjs[local] = f
        if not fobjs:
            return {}
        by_id = {f.id: local for local, f in fobjs.items()}
        coll = FolderCollection(account=acc, folders=list(fobjs.values()))
        fields = ["id", "changekey", "is_read", "datetime_received", "categories", "parent_folder_id"]

        def run(q, with_flag=True):
            qs = coll.filter(q).only(*(fields + (["flag_status"] if with_flag else [])))
            return list(qs.order_by("-datetime_received")[:limit])

        aqs = build_kql(text, filters)
        try:
            try:
                items = run(Q(aqs))
            except Exception:  # noqa: BLE001  (bazı öğe türleri bayrak özelliğini desteklemez)
                items = run(Q(aqs), with_flag=False)
        except Exception as e:  # noqa: BLE001  (sorgu dizesi desteklenmiyor / dizin yok)
            log.info("AQS araması başarısız (%s); kısıtlamalı aramaya geçiliyor", e)
            q = Q()
            for w in (text or "").split():
                q &= Q(subject__contains=w) | Q(body__contains=w)
            if filters.get("subject"):
                q &= Q(subject__contains=filters["subject"])
            if filters.get("has_att"):
                q &= Q(has_attachments=True)
            if filters.get("after"):
                q &= Q(datetime_received__gte=_db_to_ews(filters["after"]))
            if filters.get("before"):
                q &= Q(datetime_received__lt=_db_to_ews(filters["before"]))
            if q.is_empty():
                return {}
            items = run(q, with_flag=False)
        hits: dict = {}
        keys = {}
        for it in items:
            if isinstance(it, Exception) or not getattr(it, "id", None):
                continue
            local = by_id.get(getattr(getattr(it, "parent_folder_id", None), "id", None))
            if local is None:
                continue
            keys[it.id] = it.changekey
            hits.setdefault(local, []).append(
                {"uid": it.id, "is_read": bool(getattr(it, "is_read", True)),
                 "flagged": getattr(it, "flag_status", None) == 2,
                 "categories": join_categories(getattr(it, "categories", None) or []),
                 "received": _utc(getattr(it, "datetime_received", None))})

        def fetch(batch):
            res = acc.fetch(ids=[(w["uid"], keys.get(w["uid"])) for w in batch], only_fields=["mime_content"])
            for w, item in zip(batch, res):
                if isinstance(item, Exception):
                    continue
                raw = item.mime_content
                yield w["uid"], raw.encode("utf-8", "replace") if isinstance(raw, str) else raw
        return {local: (window, fetch) for local, window in hits.items()}

    # ------------------------------------------------------------------ işlemler
    def _items(self, items, fields=("is_read",)):
        uids = [u for _, u in items if u is not None]
        if not uids:
            return []
        acc = self.account()
        return [i for i in acc.fetch(ids=[(u, None) for u in uids], only_fields=list(fields))
                if not isinstance(i, Exception)]

    @staticmethod
    def _raise_errors(results):
        errors = [r for r in results or [] if isinstance(r, Exception)]
        if errors:
            raise MailError(str(errors[0]))

    def set_flag(self, items, flag: str, value: bool):
        acc = self.account()
        if flag == "\\Seen":
            objs = self._items(items, ("is_read",))
            for o in objs:
                o.is_read = value
            if objs:
                self._raise_errors(acc.bulk_update(items=[(o, ["is_read"]) for o in objs]))
        elif flag == "\\Flagged":
            objs = [o for o in self._items(items, ("subject",)) if isinstance(o, Message)]
            for o in objs:
                o.flag_status = 2 if value else None
                o.save(update_fields=["flag_status"])

    def move(self, items, target: str):
        dest = self._folder(target, create=True)
        if dest is None:
            raise MailError("Hedef klasör bulunamadı")
        objs = self._items(items, ("subject",))
        if objs:
            self._raise_errors(self.account().bulk_move(ids=objs, to_folder=dest))

    def delete_permanent(self, items):
        objs = self._items(items, ("subject",))
        if objs:
            self._raise_errors(self.account().bulk_delete(ids=objs, delete_type="HardDelete"))

    @staticmethod
    def _mime_item(acc, folder, raw: bytes):
        """MIME'den öğe. exchangelib, MIME'den sonra işlenen Importance=Normal varsayılanını da yazdığından
        önem derecesi MIME başlığından aktarılır (aksi hâlde 'Yüksek önem' kaybolur)."""
        m = Message(account=acc, folder=folder, mime_content=raw)
        end = raw.find(b"\r\n\r\n")
        head = raw[:end] if end >= 0 else raw[:8000]
        imp = re.search(rb"(?im)^(?:Importance|X-Priority):\s*(\w+)", head)
        val = (imp.group(1).decode("ascii", "replace").lower() if imp else "")
        m.importance = "High" if val in ("high", "1", "2") else "Low" if val in ("low", "4", "5") else "Normal"
        return m

    def send(self, msg, recipients) -> list[str]:
        acc = self.account()
        raw = msg.as_bytes(policy=policy.SMTP)
        m = self._mime_item(acc, acc.sent, raw)
        m.send_and_save()
        return []

    # ------------------------------------------------------------------ kategoriler
    supports_categories = True

    def category_master(self) -> list[dict]:
        """Outlook'un ana kategori listesi: takvim klasöründeki 'CategoryList' kullanıcı yapılandırması (salt okunur)."""
        acc = self.account()
        try:
            xml = acc.calendar.get_user_configuration("CategoryList").xml_data
        except Exception as e:  # noqa: BLE001
            log.info("Kategori listesi okunamadı: %s", e)
            return []
        return parse_category_xml(xml)

    def set_categories(self, items, categories: list[str]) -> None:
        objs = [o for o in self._items(items, ("categories",)) if isinstance(o, Message)]
        for o in objs:
            o.categories = list(categories) or None
        if objs:
            self._raise_errors(self.account().bulk_update(items=[(o, ["categories"]) for o in objs]))

    # ------------------------------------------------------------------ taslaklar
    supports_server_drafts = True

    def draft_message(self, raw: bytes):
        """Sunucuya yazılacak taslak öğe (çevrimdışı XML denetimi için ayrı)."""
        acc = self.account()
        m = self._mime_item(acc, acc.drafts, raw)
        m.is_read = True
        m.kp_message_flags = 9                 # okundu + gönderilmemiş => Outlook / telefon taslak olarak gösterir
        return m

    def save_draft(self, raw: bytes) -> str:
        m = self.draft_message(raw)
        m.save()
        if not m.id:
            raise MailError("Taslak sunucuya kaydedilemedi")
        return m.id

    # ------------------------------------------------------------------ kullanıcı klasörleri
    def list_user_folders(self) -> list[dict]:
        acc = self.account()
        try:
            acc.root.clear_cache()            # yeni/silinen klasörleri görmek için hiyerarşiyi tazele
        except Exception:  # noqa: BLE001
            pass
        inbox = acc.inbox
        found = []
        for f in inbox.walk():
            if isinstance(f, Exception) or not getattr(f, "id", None):
                continue
            fc = getattr(f, "folder_class", None) or "IPF.Note"
            if not fc.startswith("IPF.Note"):
                continue
            found.append(f)
        children: dict[str, list] = {}
        for f in found:
            pid = getattr(getattr(f, "parent_folder_id", None), "id", None)
            parent = "INBOX" if pid == inbox.id else f"U:{pid}"
            children.setdefault(parent, []).append(f)
        out = []

        def add(parent):
            for f in sorted(children.get(parent, []), key=lambda x: (x.name or "").casefold()):
                key = f"U:{f.id}"
                self._folders[key] = f
                out.append({"key": key, "name": f.name or "(adsız)", "parent": parent, "server_id": f.id})
                add(key)
        add("INBOX")
        return out

    def _user_folder(self, key: str):
        f = self._folder(key)
        if f is None:
            raise MailError("Klasör sunucuda bulunamadı. Eşitleyip yeniden deneyin.")
        return f

    def create_folder(self, name: str, parent: str) -> None:
        parent_folder = self.account().inbox if parent == "INBOX" else self._user_folder(parent)
        try:
            Messages(parent=parent_folder, name=name).save()
        except Exception as e:  # noqa: BLE001
            raise MailError(f"Klasör oluşturulamadı: {e}") from e

    def rename_folder(self, key: str, name: str) -> None:
        f = self._user_folder(key)
        try:
            f.name = name
            f.save(update_fields=["name"])
        except Exception as e:  # noqa: BLE001
            raise MailError(f"Klasör yeniden adlandırılamadı: {e}") from e

    def delete_folder(self, key: str) -> None:
        """Outlook gibi: klasör (içindekilerle) Silinmiş Öğeler'e taşınır."""
        f = self._user_folder(key)
        try:
            f.move(self.account().trash)
        except Exception as e:  # noqa: BLE001
            raise MailError(f"Klasör silinemedi: {e}") from e
        self._folders = {k: v for k, v in self._folders.items() if not k.startswith("U:")}

    # ------------------------------------------------------------------ otomatik yanıtlar
    supports_oof = True

    def get_oof(self) -> dict:
        from .utils import html_to_text
        try:
            s = self.account().oof_settings
        except Exception as e:  # noqa: BLE001
            raise MailError(f"Otomatik yanıt ayarları okunamadı: {e}") from e
        return {"state": {"Enabled": "on", "Scheduled": "scheduled"}.get(s.state, "off"),
                "audience": s.external_audience or "All",
                "internal": html_to_text(s.internal_reply or "").strip(),
                "external": html_to_text(s.external_reply or "").strip(),
                "start": s.start, "end": s.end}

    def set_oof(self, d: dict):
        import html as _html

        from exchangelib import UTC, EWSDateTime, OofSettings

        def to_html(t):
            return _html.escape(t or " ").replace("\n", "<br>")
        kw = {"state": {"on": OofSettings.ENABLED, "scheduled": OofSettings.SCHEDULED}.get(d["state"],
                                                                                          OofSettings.DISABLED),
              "external_audience": d.get("audience") or "All",
              "internal_reply": to_html(d["internal"]), "external_reply": to_html(d["external"] or d["internal"])}
        if d["state"] == "scheduled":
            kw["start"] = EWSDateTime.from_datetime(d["start"].astimezone(UTC))
            kw["end"] = EWSDateTime.from_datetime(d["end"].astimezone(UTC))
        try:
            self.account().oof_settings = OofSettings(**kw)
        except Exception as e:  # noqa: BLE001
            raise MailError(f"Otomatik yanıt ayarlanamadı: {e}") from e

    # ------------------------------------------------------------------ sunucu kuralları
    supports_server_rules = True
    # uygulamanın kural modeli <-> EWS koşul alanı
    _RULE_COND = {"from": "contains_sender_strings", "subject": "contains_subject_strings",
                  "to": "contains_recipient_strings", "body": "contains_body_strings",
                  "any": "contains_subject_or_body_strings", "from_addr": "from_addresses",
                  "to_addr": "sent_to_addresses"}
    _COND_LABELS = {
        "from_addresses": "Gönderen şu kişiyse", "sent_to_addresses": "Şu kişiye gönderilmişse",
        "contains_sender_strings": "Gönderen şunu içeriyorsa", "contains_subject_strings": "Konu şunu içeriyorsa",
        "contains_recipient_strings": "Alıcılar şunu içeriyorsa", "contains_body_strings": "İleti metni şunu içeriyorsa",
        "contains_subject_or_body_strings": "Konu veya metin şunu içeriyorsa",
        "contains_header_strings": "İleti üst bilgisi şunu içeriyorsa", "sent_to_me": "Bana gönderilmişse",
        "sent_only_to_me": "Yalnızca bana gönderilmişse", "sent_cc_me": "Bilgi (CC) satırında bensem",
        "sent_to_or_cc_me": "Kime veya Bilgi satırında bensem", "not_sent_to_me": "Bana gönderilmemişse",
        "has_attachments": "Ek içeriyorsa", "importance": "Önem derecesi", "sensitivity": "Gizlilik düzeyi",
        "flagged_for_action": "Şu işlem için bayraklıysa", "categories": "Kategorisi",
        "is_automatic_reply": "Otomatik yanıtsa", "is_automatic_forward": "Otomatik iletilmişse",
        "is_meeting_request": "Toplantı isteğiyse", "is_meeting_response": "Toplantı yanıtıysa",
        "is_encrypted": "Şifreliyse", "is_signed": "İmzalıysa", "is_ndr": "Teslim edilemedi raporuysa",
        "is_read_receipt": "Okundu bilgisiyse", "is_approval_request": "Onay isteğiyse",
        "is_voicemail": "Sesli postaysa", "is_permission_controlled": "İzin denetimliyse",
        "item_classes": "İleti sınıfı", "message_classifications": "Sınıflandırma",
        "within_size_range": "Boyut aralığında", "within_date_range": "Tarih aralığında",
        "from_connected_accounts": "Bağlı hesaptan geldiyse"}
    _ACT_LABELS = {
        "move_to_folder": "Klasöre taşı", "copy_to_folder": "Klasöre kopyala", "delete": "Sil (Silinmiş Öğeler)",
        "permanent_delete": "Kalıcı olarak sil", "mark_as_read": "Okundu olarak işaretle",
        "mark_importance": "Önem derecesini ayarla", "assign_categories": "Kategori ata", "forward_to_recipients": "İlet",
        "forward_as_attachment_to_recipients": "Ek olarak ilet", "redirect_to_recipients": "Yönlendir",
        "send_sms_alert_to_recipients": "SMS uyarısı gönder", "server_reply_with_message": "Şablonla yanıtla",
        "stop_processing_rules": "Diğer kuralları işleme"}

    def _server_rules(self):
        from exchangelib.services import GetInboxRules
        acc = self.account()
        return [r for r in GetInboxRules(account=acc).call() if not isinstance(r, Exception) and r is not None]

    @staticmethod
    def _used(obj) -> list[str]:
        if obj is None:
            return []
        out = []
        for f in obj.FIELDS:
            v = getattr(obj, f.name, None)
            if v is None or v is False or (isinstance(v, list) and not v):
                continue
            out.append(f.name)
        return out

    def _folder_keys(self) -> dict:
        """Sunucu klasör kimliği -> uygulama klasör anahtarı (INBOX, U:..., JUNK...)."""
        out = {}
        for key in ("INBOX", "SENT", "DRAFTS", "ARCHIVE", "JUNK", "TRASH"):
            f = self._folder(key)
            if f is not None and getattr(f, "id", None):
                out[f.id] = key
        try:
            self.list_user_folders()
        except Exception as e:  # noqa: BLE001
            log.info("Klasör listesi alınamadı: %s", e)
        for key, f in list(self._folders.items()):
            if f is not None and getattr(f, "id", None):
                out.setdefault(f.id, key)
        return out

    def _mailbox_entry(self, m) -> tuple[str, str]:
        """(ad, adres). Exchange iç adresleri (X500) şirket dizininden ada göre SMTP adresine çevrilir."""
        name, addr = (m.name or "").strip(), (m.email_address or "").strip()
        if not addr or "@" in addr:
            return name, addr
        cache = self.__dict__.setdefault("_x500_cache", {})
        if addr in cache:
            return cache[addr] or (name, addr)
        found = None
        try:                                   # 1) Exchange ad çözümleme (X500 -> SMTP)
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                res = self.account().protocol.resolve_names([addr], return_full_contact_data=False,
                                                             search_scope="ActiveDirectory")
            got = [x for x in res or [] if not isinstance(x, Exception)]
            if len(got) == 1 and "@" in (got[0].email_address or ""):
                found = (got[0].name or name, got[0].email_address)
        except Exception as e:  # noqa: BLE001
            log.info("İç adres çözülemedi: %s", e)
        if found is None and name and self.db is not None:      # 2) şirket dizini önbelleği (ad eşleşmesi)
            from .database import fold_text
            key = fold_text(name)
            try:
                for d in self.db.list_directory(name, limit=10):
                    if fold_text(d["name"] or "") == key:
                        found = (d["name"], d["email"])
                        break
            except Exception:  # noqa: BLE001
                pass
        cache[addr] = found
        return found or (name, addr)

    def _render(self, name, value, fmap, folder_label) -> str:
        from exchangelib.properties import Mailbox
        if value is True:
            return ""
        if isinstance(value, list):
            parts = []
            for v in value:
                if isinstance(v, Mailbox):
                    n, a = self._mailbox_entry(v)
                    parts.append(f"{n} <{a}>" if n and a and "@" in a else (n or a))
                else:
                    parts.append(f"'{v}'")
            return ", ".join(parts)
        fid = getattr(getattr(value, "folder_id", None), "id", None)
        if fid is not None or getattr(value, "distinguished_folder_id", None) is not None:
            key = fmap.get(fid)
            return folder_label(key) if key else "(klasör bulunamadı)"
        return str(getattr(value, "value", value))[:200]

    def _describe_rule(self, r, fmap, folder_label) -> dict:
        def lines(obj, labels):
            out = []
            for f in self._used(obj):
                text = self._render(f, getattr(obj, f), fmap, folder_label)
                out.append(f"{labels.get(f, f)}: {text}" if text else labels.get(f, f))
            return out
        conds, acts, excs = self._used(r.conditions), self._used(r.actions), self._used(r.exceptions)
        info = {"id": r.id, "name": r.display_name or "(adsız)", "enabled": bool(r.is_enabled),
                "priority": r.priority or 0, "error": bool(r.is_in_error),
                "unsupported": bool(r.is_not_supported),
                "conditions": lines(r.conditions, self._COND_LABELS) or (
                    ["Tüm iletiler"] if not r.is_not_supported else []),
                "actions": lines(r.actions, self._ACT_LABELS), "exceptions": lines(r.exceptions, self._COND_LABELS),
                "simple": None}
        # uygulamanın düzenleyicisinde birebir gösterilebilen kural mı?
        field = next((k for k, v in self._RULE_COND.items() if conds == [v]), None)
        main = [a for a in acts if a != "stop_processing_rules"]
        if r.is_not_supported or excs or field is None or len(main) != 1:
            return info
        cval = getattr(r.conditions, self._RULE_COND[field])
        if field in ("from_addr", "to_addr"):
            entries = [self._mailbox_entry(m) for m in cval]
            value = "; ".join(f"{n} <{a}>" if n else a for n, a in entries)
        else:
            value = "; ".join(cval)
        simple = {"name": info["name"], "field": field, "value": value, "enabled": int(info["enabled"]),
                  "stop": int("stop_processing_rules" in acts), "target": "", "server": 1, "server_id": r.id}
        if main[0] == "mark_as_read":
            simple["action"] = "read"
        elif main[0] == "delete":
            simple["action"] = "delete"
        elif main[0] == "move_to_folder":
            key = fmap.get(getattr(getattr(r.actions.move_to_folder, "folder_id", None), "id", None))
            if not key:
                return info
            simple.update(action="junk") if key == "JUNK" else simple.update(action="move", target=key)
        else:
            return info
        info["simple"] = simple
        return info

    def list_server_rules(self, folder_label=None) -> list[dict]:
        try:
            rules = self._server_rules()
            fmap = self._folder_keys() if any(r.actions and r.actions.move_to_folder for r in rules) else {}
        except (AuthError, MailError):
            raise
        except Exception as e:  # noqa: BLE001
            raise MailError(f"Sunucu kuralları okunamadı: {e}") from e
        label = folder_label or self.folder_name
        return [self._describe_rule(r, fmap, label) for r in sorted(rules, key=lambda r: r.priority or 0)]

    def _update_rule(self, service, rule, force):
        from exchangelib.errors import ErrorOutlookRuleBlobExists

        from .backend_base import RuleBlobExists
        try:
            # Outlook'un kural kaydı (rule blob) varsayılan olarak SİLİNMEZ: silinirse Outlook'taki yalnızca
            # istemci tarafında çalışan kurallar kaybolur. Kullanıcı onay verirse force=True ile silinir.
            service(account=self.account()).get(rule=rule, remove_outlook_rule_blob=bool(force))
        except ErrorOutlookRuleBlobExists as e:
            raise RuleBlobExists(str(e)) from e

    @staticmethod
    def _clean_rule(r, **changes):
        """Sunucudan okunan kuralı geri yazmak için: salt okunur durum alanları (IsNotSupported, IsInError)
        gönderilmez; koşullar, özel durumlar ve eylemler olduğu gibi korunur."""
        from exchangelib.properties import Rule
        kw = {"id": r.id, "display_name": r.display_name, "priority": r.priority or 1,
              "is_enabled": bool(r.is_enabled), "conditions": r.conditions, "exceptions": r.exceptions,
              "actions": r.actions}
        kw.update(changes)
        return Rule(**kw)

    def save_server_rule(self, rule: dict, force: bool = False) -> str:
        from exchangelib.properties import Actions, Conditions, Mailbox, Rule
        from exchangelib.services import CreateInboxRule, SetInboxRule

        from .backend_base import RuleBlobExists
        from .rules import ADDRESS_FIELDS, address_entries
        action = rule["action"]
        if action not in self.SERVER_RULE_ACTIONS:
            raise MailError("Bu eylem sunucu kuralı olarak desteklenmiyor (yalnızca bu bilgisayarda çalışır).")
        if rule["field"] in ADDRESS_FIELDS:
            values = [Mailbox(name=n or None, email_address=a, routing_type="SMTP" if "@" in a else "EX")
                      for n, a in address_entries(rule["value"])]
        else:
            values = self.rule_values(rule)
        if not values:
            raise MailError("Kural koşulu boş olamaz.")
        act = {}
        if action == "read":
            act["mark_as_read"] = True
        elif action == "delete":
            act["delete"] = True
        else:
            target = "JUNK" if action == "junk" else rule["target"]
            folder = self._folder(target)
            if folder is None:
                raise MailError("Hedef klasör sunucuda bulunamadı.")
            act["move_to_folder"] = folder
        if rule.get("stop"):
            act["stop_processing_rules"] = True
        cond = Conditions(**{self._RULE_COND.get(rule["field"], "contains_sender_strings"): values})
        existing = self._server_rules()
        sid = rule.get("server_id") or ""
        current = next((r for r in existing if r.id == sid), None) if sid else None
        # aynı adlı başka kural varsa ad benzersizleştirilir (oluşturulan kural adıyla bulunur)
        taken = {r.display_name for r in existing if current is None or r.id != current.id}
        name, n = (rule["name"] or "Kural").strip(), 2
        base = name
        while name in taken:
            name, n = f"{base} ({n})", n + 1
        try:
            if current is not None:
                # yalnızca uygulamanın yönettiği alanlar değişir; özel durumlar (exceptions) korunur
                self._update_rule(SetInboxRule, self._clean_rule(
                    current, display_name=name, is_enabled=bool(rule.get("enabled", 1)), conditions=cond,
                    actions=Actions(**act)), force)
                return current.id
            r = Rule(display_name=name, priority=len(existing) + 1, is_enabled=bool(rule.get("enabled", 1)),
                     conditions=cond, actions=Actions(**act))
            self._update_rule(CreateInboxRule, r, force)
        except (MailError, AuthError, RuleBlobExists):
            raise
        except Exception as e:  # noqa: BLE001
            raise MailError(f"Kural sunucuya kaydedilemedi: {e}") from e
        created = next((x for x in self._server_rules() if x.display_name == name), None)
        if created is None:
            raise MailError("Kural oluşturuldu ancak sunucuda bulunamadı.")
        return created.id

    def set_server_rule_enabled(self, server_id: str, enabled: bool, force: bool = False) -> None:
        from exchangelib.services import SetInboxRule

        from .backend_base import RuleBlobExists
        r = next((x for x in self._server_rules() if x.id == server_id), None)
        if r is None:
            raise MailError("Kural sunucuda bulunamadı.")
        if r.is_not_supported:
            raise MailError("Bu kural Outlook'a özgü ayarlar içeriyor; yalnızca Outlook'tan değiştirilebilir.")
        try:
            self._update_rule(SetInboxRule, self._clean_rule(r, is_enabled=bool(enabled)), force)
        except (MailError, AuthError, RuleBlobExists):
            raise
        except Exception as e:  # noqa: BLE001
            raise MailError(f"Kural güncellenemedi: {e}") from e

    def delete_server_rule(self, server_id: str, force: bool = False) -> None:
        from exchangelib.properties import Rule
        from exchangelib.services import DeleteInboxRule

        from .backend_base import RuleBlobExists
        if not server_id or not any(r.id == server_id for r in self._server_rules()):
            return                                    # sunucuda zaten yok
        try:
            self._update_rule(DeleteInboxRule, Rule(id=server_id), force)
        except RuleBlobExists:
            raise
        except Exception as e:  # noqa: BLE001
            raise MailError(f"Sunucu kuralı silinemedi: {e}") from e

    supports_quota = True

    def get_quota(self) -> dict | None:
        """Posta kutusu kotası, salt okunur. Önce sunucunun OWA servisinden (Outlook'taki değerler: kullanılan,
        gönderme sınırı, uyarı eşiği); OWA kapalıysa / oturum açılamazsa EWS ile yalnızca boyut (sınır None)."""
        from .owa_quota import read_quota
        acc = self.account()
        a = self.cfg.account
        endpoint = str(getattr(acc.protocol, "service_endpoint", "") or a.ews_server or "")
        q = read_quota(endpoint, (a.username or a.email).strip(), self._password() or "", verify=not a.ignore_ssl)
        if q:
            return q
        used = self._ews_mailbox_size(acc)
        return {"used": used, "limit": None, "warning": None, "source": "ews"} if used else None

    def _ews_mailbox_size(self, acc) -> int:
        """Tüm klasörlerin boyut toplamı (PR_MESSAGE_SIZE_EXTENDED). FindFolder ek MAPI özelliği döndürmez:
        önce derin aramayla klasör kimlikleri, sonra boyutlar toplu GetFolder ile."""
        from exchangelib.fields import FieldPath
        from exchangelib.folders import DEEP, Folder, FolderCollection
        with _QUOTA_LOCK:                          # özellik yalnızca bu sorgu süresince kayıtlı kalır
            try:
                Folder.register("kp_size", _FolderSize)
            except ValueError:
                pass
            try:
                fields = {FieldPath(field=Folder.get_field_by_fieldname("kp_size"))}
                root = acc.msg_folder_root
                folders = [root] + [f for f in FolderCollection(account=acc, folders=[root]).find_folders(
                    depth=DEEP, additional_fields=set()) if not isinstance(f, Exception)]
                return sum(int(getattr(f, "kp_size", 0) or 0)
                           for f in FolderCollection(account=acc, folders=folders).get_folders(
                               additional_fields=fields) if not isinstance(f, Exception))
            finally:
                try:
                    Folder.deregister("kp_size")
                except ValueError:
                    pass

    def list_server_folders(self) -> list[str]:
        acc = self.account()
        return sorted(f.name for f in acc.msg_folder_root.children)

    def search_directory(self, term: str) -> list[dict]:
        """Şirket Genel Adres Listesi (GAL / Active Directory) araması."""
        acc = self.account()
        import warnings
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")      # "en fazla 100 aday" uyarısı
                results = acc.protocol.resolve_names([term], return_full_contact_data=True,
                                                     search_scope="ActiveDirectory")
        except Exception as e:  # noqa: BLE001
            if "NoResults" in type(e).__name__:
                return []
            raise MailError(f"Dizin araması başarısız: {e}") from e
        out = []
        for r in results or []:
            if isinstance(r, Exception):
                continue
            mailbox, contact = r if isinstance(r, tuple) else (r, None)
            email = getattr(mailbox, "email_address", "") or ""
            if not email:
                continue
            phones = getattr(contact, "phone_numbers", None) or []

            def phone(label):
                return next((p.phone_number for p in phones if getattr(p, "label", "") == label
                             and getattr(p, "phone_number", None)), "")
            out.append({
                # mailbox.name çoğu zaman 'KUM.ad.soyad.domain' biçiminde takma addır; görünen ad kişi kaydındadır
                "name": getattr(contact, "display_name", "") or getattr(mailbox, "name", "") or "",
                "email": email,
                "department": getattr(contact, "department", "") or "",
                "title": getattr(contact, "job_title", "") or "",
                "company": getattr(contact, "company_name", "") or "",
                "phone": phone("BusinessPhone"),
                "mobile": phone("MobilePhone"),
            })
        return out
