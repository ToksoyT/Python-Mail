"""IMAP eşitleme, SMTP gönderim, MIME ayrıştırma/oluşturma."""
from __future__ import annotations

import imaplib
import logging
import mimetypes
import re
import smtplib
import ssl
import time
from datetime import timezone
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formatdate, make_msgid, parsedate_to_datetime
from pathlib import Path

from .backend_base import LOCAL_FOLDERS, AuthError, BaseBackend, MailError  # noqa: F401
from .config import APP_NAME
from .utils import DB_DATE_FMT, quote_mailbox, text_to_html, utc_now_str

log = logging.getLogger(__name__)

FETCH_BATCH = 25
_UID_RE = re.compile(rb"UID (\d+)")
_FLAGS_RE = re.compile(rb"FLAGS \(([^)]*)\)")


# =============================================================== MIME ayrıştırma
def _decode_part(part) -> str:
    try:
        content = part.get_content()
        if isinstance(content, bytes):
            return content.decode(part.get_content_charset() or "utf-8", "replace")
        return content if isinstance(content, str) else ""
    except Exception:
        payload = part.get_payload(decode=True) or b""
        charset = part.get_content_charset() or "utf-8"
        try:
            return payload.decode(charset, "replace")
        except LookupError:
            return payload.decode("utf-8", "replace")


def _header(msg, name: str) -> str:
    try:
        value = msg.get(name, "")
    except Exception:
        try:
            value = msg.get_all(name, [""])[0]
        except Exception:
            value = ""
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _iter_attachment_parts(msg):
    for part in msg.walk():
        if part.is_multipart():
            continue
        disp = part.get_content_disposition()
        filename = part.get_filename()
        if disp == "attachment" or (filename and disp != "inline" and not part.get("Content-ID")):
            yield part


def parse_message(raw: bytes) -> dict:
    msg = BytesParser(policy=policy.default).parsebytes(raw)

    try:
        dt = parsedate_to_datetime(_header(msg, "Date"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        date = dt.astimezone(timezone.utc).strftime(DB_DATE_FMT)
    except Exception:
        date = utc_now_str()

    text = html_body = ""
    try:
        part = msg.get_body(preferencelist=("plain",))
        if part is not None:
            text = _decode_part(part)
        part = msg.get_body(preferencelist=("html",))
        if part is not None:
            html_body = _decode_part(part)
    except Exception:
        log.exception("Gövde ayrıştırılamadı")
    if not text and not html_body and not msg.is_multipart():
        text = _decode_part(msg)

    prio = _header(msg, "X-Priority")[:1]
    imp = _header(msg, "Importance").lower()
    if prio in ("1", "2") or imp == "high":
        importance = "high"
    elif prio in ("4", "5") or imp == "low":
        importance = "low"
    else:
        importance = "normal"

    try:
        has_att = any(True for _ in _iter_attachment_parts(msg))
    except Exception:
        has_att = False

    return {
        "message_id": _header(msg, "Message-ID"),
        "in_reply_to": _header(msg, "In-Reply-To"),
        "references_hdr": _header(msg, "References"),
        "subject": _header(msg, "Subject"),
        "sender": _header(msg, "From"),
        "to_addrs": _header(msg, "To"),
        "cc_addrs": _header(msg, "Cc"),
        "bcc_addrs": _header(msg, "Bcc"),
        "date": date,
        "body_text": text.replace("\r\n", "\n"),
        "body_html": html_body,
        "importance": importance,
        "classification": _header(msg, "X-Classification"),
        "has_attachments": int(has_att),
        "size": len(raw),
        "raw": raw,
    }


def extract_attachments(raw: bytes | None) -> list[dict]:
    if not raw:
        return []
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    out = []
    for i, part in enumerate(_iter_attachment_parts(msg), 1):
        data = part.get_payload(decode=True) or b""
        out.append({
            "filename": part.get_filename() or f"ek_{i}.bin",
            "content_type": part.get_content_type(),
            "data": data,
            "size": len(data),
        })
    return out


# =============================================================== MIME oluşturma
def build_message(*, from_name: str, from_email: str, to: list[str], cc: list[str], bcc: list[str],
                  subject: str, body_text: str, attachments: list[dict] | None = None,
                  importance: str = "normal", classification: str = "", read_receipt: bool = False,
                  in_reply_to: str = "", references: str = "", organization: str = "",
                  body_html: str | None = None, inline_images: list | None = None) -> EmailMessage:
    """body_html verilirse HTML sürümü olarak kullanılır (ör. HTML imzalı gövde); inline_images:
    [(cid, bytes, content_type)] — HTML içinde src="cid:..." ile başvurulan satır içi resimler."""
    msg = EmailMessage()
    msg["From"] = f"{from_name} <{from_email}>" if from_name else from_email
    if to:
        msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    if bcc:
        msg["Bcc"] = ", ".join(bcc)
    msg["Subject"] = subject or ""
    msg["Date"] = formatdate(localtime=True)
    domain = from_email.rsplit("@", 1)[-1] if "@" in from_email else "localhost"
    msg["Message-ID"] = make_msgid(domain=domain)
    if importance == "high":
        msg["Importance"] = "High"
        msg["X-Priority"] = "1"
    elif importance == "low":
        msg["Importance"] = "Low"
        msg["X-Priority"] = "5"
    if classification:
        msg["X-Classification"] = classification
    if read_receipt and from_email:
        msg["Disposition-Notification-To"] = from_email
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = f"{references} {in_reply_to}".strip()
    if organization:
        msg["Organization"] = organization
    msg["X-Mailer"] = f"{APP_NAME} (Python)"

    msg.set_content(body_text or "")
    msg.add_alternative(body_html or text_to_html(body_text), subtype="html")
    if body_html and inline_images:
        html_part = msg.get_payload()[-1]
        for cid, data, ctype in inline_images:
            maintype, _, subtype = (ctype or "image/png").partition("/")
            html_part.add_related(data, maintype=maintype, subtype=subtype or "png", cid=f"<{cid}>",
                                  disposition="inline", filename=f"{cid}.{subtype or 'png'}")

    for att in attachments or []:
        data = att.get("data")
        if data is None:
            data = Path(att["path"]).read_bytes()
        name = att.get("filename") or Path(att.get("path", "ek")).name
        ctype = att.get("content_type") or mimetypes.guess_type(name)[0] or "application/octet-stream"
        maintype, _, subtype = ctype.partition("/")
        if maintype in ("message", "multipart") or not subtype:
            maintype, subtype = "application", "octet-stream"
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return msg


# =============================================================== IMAP yanıtları
def parse_quota(data) -> dict | None:
    """GETQUOTAROOT yanıtı -> {used, limit} (bayt). Örn. [[b'"INBOX" ""'], [b'"" (STORAGE 1024 2048)']]."""
    flat = []
    for part in data or []:
        for x in (part if isinstance(part, (list, tuple)) else [part]):
            if isinstance(x, bytes):
                flat.append(x)
    for line in flat:
        m = re.search(rb"STORAGE\s+(\d+)\s+(\d+)", line, re.I)
        if m:
            used, limit = int(m.group(1)) * 1024, int(m.group(2)) * 1024
            return {"used": used, "limit": limit or None}
    return None


def _iter_fetch(data):
    """imaplib FETCH çıktısını (meta, gövde) çiftlerine çevirir."""
    i = 0
    data = data or []
    while i < len(data):
        item = data[i]
        if isinstance(item, tuple):
            meta, body = item[0], item[1]
            if i + 1 < len(data) and isinstance(data[i + 1], bytes):
                meta += data[i + 1]
                i += 1
            yield meta, body
        elif isinstance(item, bytes) and item.strip() != b")":
            yield item, None
        i += 1


def _parse_meta(meta: bytes):
    m = _UID_RE.search(meta)
    uid = int(m.group(1)) if m else None
    f = _FLAGS_RE.search(meta)
    flags = f.group(1).split() if f else []
    return uid, flags


# =============================================================== servis
class ImapBackend(BaseBackend):
    kind = "imap"
    label = "IMAP/SMTP"

    @property
    def acc(self):
        return self.cfg.account

    def server_folder(self, local: str) -> str:
        return (self.acc.folder_map or {}).get(local, local)

    # ---- bağlantılar ----------------------------------------------------------
    def connect_imap(self) -> imaplib.IMAP4:
        a = self.acc
        if not a.imap_host:
            raise MailError("IMAP sunucusu tanımlı değil.")
        if a.imap_ssl:
            imap = imaplib.IMAP4_SSL(a.imap_host, int(a.imap_port), ssl_context=ssl.create_default_context(),
                                     timeout=30)
        else:
            imap = imaplib.IMAP4(a.imap_host, int(a.imap_port), timeout=30)
            try:            # parola asla şifresiz bağlantıdan gönderilmez
                if "STARTTLS" not in imap.capabilities:
                    raise MailError("IMAP sunucusu şifreli bağlantı (STARTTLS) desteklemiyor; parola gönderilmedi.\n"
                                    "Gelişmiş ayarlardan 'SSL' seçeneğini açın (genellikle port 993).")
                imap.starttls(ssl_context=ssl.create_default_context())
            except Exception:
                imap.shutdown()
                raise
        try:
            imap.login(self.cfg.login_user, self._password() or "")
        except imaplib.IMAP4.error as e:
            raise AuthError(f"IMAP oturum açma başarısız: {e}") from e
        return imap

    def verify(self) -> dict:
        imap = self.connect_imap()
        self._logout(imap)
        smtp = self.connect_smtp()
        try:
            smtp.quit()
        except Exception:
            pass
        return {"server": self.acc.imap_host, "display_name": self.acc.display_name}

    def connect_smtp(self) -> smtplib.SMTP:
        a = self.acc
        if not a.smtp_host:
            raise MailError("SMTP sunucusu tanımlı değil.")
        ctx = ssl.create_default_context()
        if a.smtp_security == "SSL":
            smtp = smtplib.SMTP_SSL(a.smtp_host, int(a.smtp_port), context=ctx, timeout=30)
        else:
            smtp = smtplib.SMTP(a.smtp_host, int(a.smtp_port), timeout=30)
            smtp.ehlo()
            if a.smtp_security == "STARTTLS":
                smtp.starttls(context=ctx)
                smtp.ehlo()
        pw = self._password()
        if pw and smtp.has_extn("auth"):
            try:
                smtp.login(self.cfg.login_user, pw)
            except smtplib.SMTPAuthenticationError as e:
                smtp.close()
                raise AuthError(f"SMTP kimlik doğrulama başarısız: {e.smtp_error!r}") from e
        return smtp

    @staticmethod
    def _logout(imap):
        try:
            imap.logout()
        except Exception:
            pass

    def test_connection(self) -> list[str]:
        results = []
        try:
            imap = self.connect_imap()
            typ, data = imap.list()
            results.append(f"✔ IMAP bağlantısı başarılı ({len(data or [])} klasör).")
            self._logout(imap)
        except Exception as e:
            results.append(f"✘ IMAP: {e}")
        try:
            smtp = self.connect_smtp()
            smtp.noop()
            smtp.quit()
            results.append("✔ SMTP bağlantısı başarılı.")
        except Exception as e:
            results.append(f"✘ SMTP: {e}")
        return results

    supports_quota = True

    def get_quota(self) -> dict | None:
        """RFC 2087 GETQUOTAROOT (salt okunur): STORAGE kullanılan / sınır (KB)."""
        imap = self.connect_imap()
        try:
            if "QUOTA" not in getattr(imap, "capabilities", ()):
                return None
            typ, data = imap.getquotaroot("INBOX")
            if typ != "OK":
                return None
            return parse_quota(data)
        except imaplib.IMAP4.error:
            return None
        finally:
            self._logout(imap)

    def list_server_folders(self) -> list[str]:
        imap = self.connect_imap()
        try:
            typ, data = imap.list()
            names = []
            for line in data or []:
                if isinstance(line, bytes):
                    m = re.search(rb'\) "?[^"]*"? (.+)$', line)
                    if m:
                        names.append(m.group(1).decode("utf-8", "replace").strip('"'))
            return names
        finally:
            self._logout(imap)

    # ---- eşitleme -------------------------------------------------------------
    def sync_all(self, progress=None) -> tuple[int, list[str]]:
        new_inbox, errors = 0, []
        imap = self.connect_imap()
        try:
            for local in LOCAL_FOLDERS:
                if progress:
                    progress(f"Eşitleniyor: {self.server_folder(local)} ...")
                try:
                    n = self._sync_folder(imap, local)
                    if local == "INBOX":
                        new_inbox = n
                except (imaplib.IMAP4.error, MailError) as e:
                    errors.append(f"{self.server_folder(local)}: {e}")
                    log.warning("Klasör eşitlenemedi %s: %s", local, e)
        finally:
            self._logout(imap)
        return new_inbox, errors

    def sync_folder(self, local: str) -> int:
        imap = self.connect_imap()
        try:
            return self._sync_folder(imap, local)
        finally:
            self._logout(imap)

    def _select(self, imap, local: str, readonly=False):
        typ, data = imap.select(quote_mailbox(self.server_folder(local)), readonly=readonly)
        if typ != "OK":
            raise MailError(f"Klasör seçilemedi: {self.server_folder(local)}")

    def _sync_folder(self, imap, local: str) -> int:
        self._select(imap, local)
        _, uv_data = imap.response("UIDVALIDITY")
        uidvalidity = int(uv_data[0]) if uv_data and uv_data[0] else 0

        state = self.db.get_folder_state(local)
        last_uid = 0
        if state:
            if (state["uidvalidity"] or 0) != uidvalidity:
                self.db.purge_server_messages(local)
            else:
                last_uid = state["last_uid"] or 0

        typ, data = imap.uid("SEARCH", "ALL")
        server_uids = sorted(int(x) for x in data[0].split()) if typ == "OK" and data and data[0] else []
        server_set = set(server_uids)

        local_map = self.db.uids_in_folder(local)
        self.db.delete_by_uids(local, [u for u in local_map if u not in server_set])

        # Mevcut iletilerin bayraklarını (okundu/bayrak) eşitle
        if any(u in server_set for u in local_map):
            typ, data = imap.uid("FETCH", "1:*", "(FLAGS)")
            updates = []
            for meta, _ in _iter_fetch(data):
                uid, flags = _parse_meta(meta)
                if uid in local_map:
                    updates.append((uid, b"\\Seen" in flags, b"\\Flagged" in flags))
            self.db.update_flags_by_uids(local, updates)

        new = [u for u in server_uids if u > last_uid and u not in local_map]
        if last_uid == 0 and not local_map:
            new = new[-int(self.cfg.company.initial_sync_limit or 300):]

        count = 0
        for i in range(0, len(new), FETCH_BATCH):
            batch = new[i:i + FETCH_BATCH]
            typ, data = imap.uid("FETCH", ",".join(map(str, batch)), "(UID FLAGS BODY.PEEK[])")
            if typ != "OK":
                continue
            for meta, body in _iter_fetch(data):
                if body is None:
                    continue
                uid, flags = _parse_meta(meta)
                if uid is None:
                    continue
                try:
                    info = parse_message(body)
                except Exception:
                    log.exception("İleti ayrıştırılamadı uid=%s", uid)
                    continue
                info.update(folder=local, uid=uid, is_read=int(b"\\Seen" in flags),
                            is_flagged=int(b"\\Flagged" in flags))
                if self.db.insert_message(info):
                    count += 1
        self.db.set_folder_state(local, uidvalidity, max(server_uids, default=last_uid))
        return count

    # ---- sunucuda arama ---------------------------------------------------------
    supports_server_search = True

    @staticmethod
    def search_criteria(text: str, filters: dict) -> tuple[list[str], bytes | None]:
        """IMAP SEARCH ölçütleri. imaplib tek bir literal destekler: ASCII olmayan ilk değer literal olarak sona
        konur, diğer ASCII olmayan değerler atlanır (yerel arama sonuçları zaten tam ölçütle süzer)."""
        from datetime import datetime as _dt
        crit, literal = [], None
        pairs = [("TEXT", w) for w in (text or "").split()]
        pairs += [(k, filters[f]) for f, k in (("from", "FROM"), ("to", "TO"), ("subject", "SUBJECT"))
                  if filters.get(f)]
        for key, val in pairs:
            val = str(val).replace('"', " ").replace("\\", " ").strip()
            if not val:
                continue
            if val.isascii():
                crit += [key, f'"{val}"']
            elif literal is None:
                literal = (key, val.encode("utf-8"))
        months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
        for f, key in (("after", "SINCE"), ("before", "BEFORE")):
            if filters.get(f):
                from .backend_base import local_day
                d = _dt.strptime(local_day(filters[f]), "%Y-%m-%d")
                crit += [key, f"{d.day}-{months[d.month - 1]}-{d.year}"]
        if literal:
            crit.append(literal[0])
            return crit, literal[1]
        return crit, None

    def server_search(self, text, filters, folders, limit=60):
        crit, literal = self.search_criteria(text, filters)
        if not crit:
            return 0, 0
        per = max(10, limit // max(1, len(folders)))
        found = added = 0
        imap = self.connect_imap()
        try:
            for local in folders:
                if self.cancelled:
                    break
                try:
                    self._select(imap, local, readonly=True)
                    if literal is not None:
                        imap.literal = literal
                        typ, data = imap.uid("SEARCH", "CHARSET", "UTF-8", *crit)
                    else:
                        typ, data = imap.uid("SEARCH", *crit)
                except (imaplib.IMAP4.error, MailError, OSError) as e:
                    log.info("IMAP araması (%s): %s", local, e)
                    continue
                if typ != "OK" or not data or not data[0]:
                    continue
                uids = sorted(int(x) for x in data[0].split())[-per:]
                found += len(uids)
                have = self.db.uids_in_folder(local)
                new = [u for u in uids if u not in have]
                for i in range(0, len(new), FETCH_BATCH):
                    typ, data = imap.uid("FETCH", ",".join(map(str, new[i:i + FETCH_BATCH])),
                                         "(UID FLAGS BODY.PEEK[])")
                    if typ != "OK":
                        continue
                    for meta, body in _iter_fetch(data):
                        uid, flags = _parse_meta(meta)
                        if body is None or uid is None:
                            continue
                        try:
                            info = parse_message(body)
                        except Exception:  # noqa: BLE001
                            continue
                        info.update(folder=local, uid=uid, is_read=int(b"\\Seen" in flags),
                                    is_flagged=int(b"\\Flagged" in flags))
                        if self.db.insert_message(info):
                            added += 1
        finally:
            self._logout(imap)
        return found, added

    # ---- sunucu işlemleri ---------------------------------------------------------
    @staticmethod
    def _group(items):
        groups: dict[str, list[int]] = {}
        for folder, uid in items:
            if uid is not None:
                groups.setdefault(folder, []).append(int(uid))
        return groups

    def set_flag(self, items, flag: str, value: bool):
        """items: [(yerel_klasör, uid)]  flag: '\\Seen' veya '\\Flagged'"""
        groups = self._group(items)
        if not groups:
            return
        imap = self.connect_imap()
        try:
            for folder, uids in groups.items():
                self._select(imap, folder)
                for i in range(0, len(uids), 500):    # çok uzun komut satırlarını sunucular reddedebilir
                    imap.uid("STORE", ",".join(map(str, uids[i:i + 500])), "+FLAGS" if value else "-FLAGS",
                             f"({flag})")
        finally:
            self._logout(imap)

    def move(self, items, target: str):
        groups = self._group(items)
        if not groups:
            return
        dest = quote_mailbox(self.server_folder(target))
        imap = self.connect_imap()
        try:
            for folder, uids in groups.items():
                self._select(imap, folder)
                uid_set = ",".join(map(str, uids))
                if "MOVE" in imap.capabilities:
                    typ, data = imap.uid("MOVE", uid_set, dest)
                    if typ != "OK":
                        raise MailError(f"Taşıma başarısız: {data}")
                else:
                    typ, data = imap.uid("COPY", uid_set, dest)
                    if typ != "OK":
                        raise MailError(f"Kopyalama başarısız: {data}")
                    imap.uid("STORE", uid_set, "+FLAGS", "(\\Deleted)")
                    imap.expunge()
        finally:
            self._logout(imap)

    def delete_permanent(self, items):
        groups = self._group(items)
        if not groups:
            return
        imap = self.connect_imap()
        try:
            for folder, uids in groups.items():
                self._select(imap, folder)
                imap.uid("STORE", ",".join(map(str, uids)), "+FLAGS", "(\\Deleted)")
                imap.expunge()
        finally:
            self._logout(imap)

    def append(self, local: str, raw: bytes, flags: str = "(\\Seen)"):
        imap = self.connect_imap()
        try:
            typ, data = imap.append(quote_mailbox(self.server_folder(local)), flags,
                                    imaplib.Time2Internaldate(time.time()), raw)
            if typ != "OK":
                raise MailError(f"Sunucuya eklenemedi: {data}")
        finally:
            self._logout(imap)

    # ---- taslaklar --------------------------------------------------------------
    supports_server_drafts = True

    def save_draft(self, raw: bytes):
        """Taslağı sunucudaki Taslaklar klasörüne ekler. UIDPLUS varsa yeni UID'yi, yoksa None döndürür
        (bu durumda yerel kopya bir sonraki eşitlemede sunucudakiyle birleşir)."""
        imap = self.connect_imap()
        try:
            typ, data = imap.append(quote_mailbox(self.server_folder("DRAFTS")), "(\\Draft \\Seen)",
                                    imaplib.Time2Internaldate(time.time()), raw)
            if typ != "OK":
                raise MailError(f"Taslak sunucuya eklenemedi: {data}")
            text = b" ".join(d for d in data if isinstance(d, bytes)).decode("ascii", "replace")
            m = re.search(r"APPENDUID\s+\d+\s+(\d+)", text, re.I)
            return int(m.group(1)) if m else None
        finally:
            self._logout(imap)

    # ---- gönderim ---------------------------------------------------------------
    def send(self, msg: EmailMessage, recipients: list[str]) -> list[str]:
        """İletiyi gönderir. Uyarı listesi döndürür (ör. Gönderilmiş klasörüne eklenemedi)."""
        warnings = []
        smtp = self.connect_smtp()
        try:
            refused = smtp.send_message(msg, from_addr=self.acc.email, to_addrs=recipients)
        finally:
            try:
                smtp.quit()
            except Exception:
                pass
        if refused:
            warnings.append("Reddedilen alıcılar: " + ", ".join(refused))
        if self.acc.append_sent_to_server:
            try:
                self.append("SENT", msg.as_bytes(policy=policy.SMTP))
            except Exception as e:
                warnings.append(f"İleti Gönderilmiş Öğeler klasörüne kopyalanamadı: {e}")
        return warnings


MailService = ImapBackend  # geriye dönük uyumluluk
