"""Yardımcı fonksiyonlar: adres ayrıştırma, tarih biçimleme, HTML/metin dönüşümü."""
from __future__ import annotations

import base64
import html
import re
from datetime import datetime, timezone
from functools import lru_cache
from email.utils import getaddresses, parseaddr
from html.parser import HTMLParser

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-'!#$&*/=?^`{|}~]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}$")
URL_RE = re.compile(r"(https?://[^\s<>\"']+|www\.[^\s<>\"']+)")
TR_MONTHS = ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]
TR_DAYS = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"]
DB_DATE_FMT = "%Y-%m-%d %H:%M:%S"


# ---------------------------------------------------------------- adresler --
def is_valid_email(addr: str) -> bool:
    return bool(addr) and bool(EMAIL_RE.match(addr.strip()))


def parse_recipients(text: str) -> list[tuple[str, str]]:
    """'Ali <ali@x.com>; veli@y.com' -> [('Ali','ali@x.com'), ('','veli@y.com')]"""
    if not text or not text.strip():
        return []
    text = text.replace(";", ",").replace("\n", ",")
    result, seen = [], set()
    for name, addr in getaddresses([text]):
        addr = addr.strip()
        if not addr and name:
            addr, name = name.strip(), ""
        if not addr:
            continue
        key = addr.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append((name.strip(), addr))
    return result


def format_address(name: str, addr: str) -> str:
    """Okunabilir 'Ad Soyad <adres>' biçimi (MIME kodlaması başlık atanırken yapılır)."""
    name = (name or "").strip().replace('"', "'")
    if not name:
        return addr
    if re.search(r'[,;<>@()\[\]:]', name):
        return f'"{name}" <{addr}>'
    return f"{name} <{addr}>"


# Liste her yenilendiğinde yüzlerce başlık ayrıştırılır; email.utils yavaş olduğundan sonuçlar önbelleklenir.
@lru_cache(maxsize=16384)
def display_name(header_value: str) -> str:
    """'Ali Veli <ali@x.com>' -> 'Ali Veli'"""
    name, addr = parseaddr(header_value or "")
    return name or addr or (header_value or "")


@lru_cache(maxsize=8192)
def display_names(header_value: str, limit: int = 3) -> str:
    items = parse_recipients(header_value or "")
    names = [n or a for n, a in items]
    if len(names) > limit:
        return "; ".join(names[:limit]) + f" (+{len(names) - limit})"
    return "; ".join(names)


@lru_cache(maxsize=16384)
def email_of(header_value: str) -> str:
    return parseaddr(header_value or "")[1].lower()


def domain_of(addr: str) -> str:
    return addr.rsplit("@", 1)[-1].lower() if "@" in addr else ""


def is_internal(addr: str, internal_domains) -> bool:
    dom = domain_of(addr)
    if not dom:
        return False
    for d in internal_domains or []:
        d = d.strip().lower().lstrip("@")
        if d and (dom == d or dom.endswith("." + d)):
            return True
    return False


# ------------------------------------------------------------------ tarih --
def utc_now_str() -> str:
    return datetime.now(timezone.utc).strftime(DB_DATE_FMT)


@lru_cache(maxsize=16384)
def _to_local(db_date: str) -> datetime | None:
    try:
        # fromisoformat (C) strptime'tan ~10 kat hızlıdır; DB biçimi 'YYYY-AA-GG SS:DD:ss'
        return datetime.fromisoformat(db_date).replace(tzinfo=timezone.utc).astimezone()
    except (TypeError, ValueError):
        return None


def format_date_short(db_date: str) -> str:
    dt = _to_local(db_date)
    if not dt:
        return ""
    now = datetime.now().astimezone()
    if dt.date() == now.date():
        return dt.strftime("%H:%M")
    delta = (now.date() - dt.date()).days
    if 0 < delta < 7:
        return f"{TR_DAYS[dt.weekday()]} {dt:%H:%M}"
    if dt.year == now.year:
        return f"{dt.day:02d} {TR_MONTHS[dt.month - 1]} {dt:%H:%M}"
    return dt.strftime("%d.%m.%Y")


def date_group(db_date: str) -> str:
    """Outlook tarzı tarih grubu başlığı."""
    dt = _to_local(db_date)
    if not dt:
        return "Tarihsiz"
    today = datetime.now().astimezone().date()
    d = dt.date()
    days = (today - d).days
    if days <= 0:
        return "Bugün"
    if days == 1:
        return "Dün"
    week_start = today.toordinal() - today.weekday()
    if d.toordinal() >= week_start:
        return "Bu hafta"
    if d.toordinal() >= week_start - 7:
        return "Geçen hafta"
    if d.year == today.year and d.month == today.month:
        return "Bu ay"
    prev_month = (today.month - 2) % 12 + 1
    prev_year = today.year if today.month > 1 else today.year - 1
    if d.year == prev_year and d.month == prev_month:
        return "Geçen ay"
    if d.year == today.year:
        return "Bu yıl"
    return "Daha eski"


def format_date_long(db_date: str) -> str:
    dt = _to_local(db_date)
    if not dt:
        return ""
    return f"{TR_DAYS[dt.weekday()]} {dt.day:02d} {TR_MONTHS[dt.month - 1]} {dt.year} {dt:%H:%M}"


# ------------------------------------------------------------- HTML/metin --
class _HTMLToText(HTMLParser):
    BLOCK = {"p", "div", "tr", "table", "h1", "h2", "h3", "h4", "h5", "h6",
             "blockquote", "ul", "ol", "section", "article", "header", "footer", "hr"}
    SKIP = {"script", "style", "head", "title"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0
        self.href_stack: list[str | None] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "br":
            self.parts.append("\n")
        elif tag == "li":
            self.parts.append("\n  • ")
        elif tag in ("td", "th"):
            self.parts.append("  ")
        elif tag in self.BLOCK:
            self.parts.append("\n")
        if tag == "a":
            self.href_stack.append(dict(attrs).get("href"))

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK:
            self.parts.append("\n")
        elif tag == "a" and self.href_stack:
            href = self.href_stack.pop()
            if href and href.startswith("http") and self.parts and href not in self.parts[-1]:
                self.parts.append(f" <{href}>")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(re.sub(r"\s+", " ", data))


def html_to_text(source: str) -> str:
    if not source:
        return ""
    parser = _HTMLToText()
    try:
        parser.feed(source)
        parser.close()
        text = "".join(parser.parts)
    except Exception:
        text = html.unescape(re.sub(r"<[^>]+>", " ", source))
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"•[ \t]*\n\s*", "• ", text)        # <li><p>…</p></li>: madde işareti ile metin aynı satırda
    text = re.sub(r"\n[ \t]+(?=\S)", lambda m: "\n" + ("  " if "•" in m.group(0) else ""), text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def text_to_html_fragment(text: str) -> str:
    return html.escape(text or "").replace("\n", "<br>\n")


def text_to_html(text: str) -> str:
    body = text_to_html_fragment(text)
    return ('<html><head><meta charset="utf-8"></head>'
            '<body style="font-family:Calibri,Segoe UI,Arial,sans-serif;font-size:11pt">'
            f"{body}</body></html>")


SAFE_HTML_CSP = ('<meta http-equiv="Content-Security-Policy" '
                 "content=\"default-src 'none'; img-src data: cid:; style-src 'unsafe-inline'\">"
                 '<meta charset="utf-8">')


def safe_html_document(source: str) -> str:
    """Tarayıcıda gösterim için: betikleri ve uzak içeriği (izleme pikselleri) engeller."""
    cleaned = re.sub(r"(?is)<script.*?</script>", "", source or "")
    return SAFE_HTML_CSP + cleaned


# ------------------------------------------------------------------ diğer --
def human_size(n: int) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def safe_filename(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "dosya").strip(" .")
    return name or "dosya"


def imap_utf7_encode(name: str) -> str:
    """IMAP klasör adlarını 'modified UTF-7' olarak kodlar (RFC 3501, ör. 'Gönderilmiş Öğeler')."""
    out, buf = [], []

    def flush():
        if buf:
            raw = "".join(buf).encode("utf-16-be")
            out.append("&" + base64.b64encode(raw).decode("ascii").rstrip("=").replace("/", ",") + "-")
            buf.clear()

    for ch in name:
        if 0x20 <= ord(ch) <= 0x7E:
            flush()
            out.append("&-" if ch == "&" else ch)
        else:
            buf.append(ch)
    flush()
    return "".join(out)


def quote_mailbox(name: str) -> str:
    enc = imap_utf7_encode(name)
    return '"' + enc.replace("\\", "\\\\").replace('"', '\\"') + '"'


REPLY_PREFIXES = ("ynt:", "re:", "cvp:", "yanıt:")
FORWARD_PREFIXES = ("ilt:", "i̇lt:", "fw:", "fwd:", "ilet:")


def prefixed_subject(subject: str, prefix: str, known: tuple) -> str:
    s = (subject or "").strip()
    if s.lower().startswith(known):
        return s
    return f"{prefix} {s}".strip()


# ------------------------------------------------------------- gelişmiş arama --
_SEARCH_KEYS = {
    "kimden": "from", "from": "from", "gönderen": "from",
    "kime": "to", "to": "to", "alıcı": "to",
    "konu": "subject", "subject": "subject",
    "kategori": "category", "category": "category",
    "önce": "before", "before": "before", "sonra": "after", "after": "after",
    "ek": "att", "ekte": "att", "dosya": "att", "attachment": "att",
    "tür": "kind", "tur": "kind", "type": "kind",
}
_SEARCH_FLAGS = {
    "ek:var": "has_att", "has:attachment": "has_att", "has:ek": "has_att", "ekli": "has_att",
    "okunmamış": "unread", "okunmamis": "unread", "is:unread": "unread",
    "bayraklı": "flagged", "bayrakli": "flagged", "is:flagged": "flagged",
}
SEARCH_HELP = ("kimden:ali   kime:ayse   konu:teklif   ek:fiyat   tür:excel   geçen ay   ek:var   okunmamış   "
               "bayraklı   sonra:01.11.2026   önce:30.11.2026")

# tür:<değer> ve serbest metindeki dosya türü sözcükleri (katlanmış biçim) -> att_index.KIND_EXTS anahtarı
_KIND_ALIASES = {
    "excel": "excel", "xlsx": "excel", "xls": "excel", "csv": "excel", "tablo": "excel",
    "word": "word", "docx": "word", "doc": "word", "belge": "word",
    "powerpoint": "powerpoint", "pptx": "powerpoint", "ppt": "powerpoint", "sunum": "powerpoint",
    "pdf": "pdf",
    "resim": "resim", "gorsel": "resim", "foto": "resim", "fotograf": "resim", "png": "resim", "jpg": "resim",
    "zip": "arsiv", "rar": "arsiv", "arsiv": "arsiv",
}
# serbest metinde kendiliğinden tür süzgecine dönüşen sözcükler (gündelik anlamı olan "tablo", "sunum",
# "belge", "resim" gibi sözcükler konu araması sayılır; bunlar için tür:sunum yazılmalı)
_KIND_FREE = {"excel", "xlsx", "xls", "word", "docx", "pdf", "powerpoint", "pptx"}
_KIND_SUFFIXES = ("", "i", "u", "e", "a", "de", "da", "den", "dan", "ler", "lar", "leri", "lari", "ini", "si")
# tarih / tür ifadesi bulunduğunda atılan dolgu sözcükleri ("geçen ay gelen fiyat listesi Excel'i")
_FILLER = {"gelen", "giden", "gonderilen", "gonderdigim", "aldigim", "dosya", "dosyasi", "dosyalari", "eki",
           "ekleri", "olan", "ile"}


def _fold_word(w: str) -> str:
    w = w.casefold().replace("̇", "")
    return w.translate(str.maketrans("ışğüöçâîû", "isguocaiu"))


def _kind_of_word(word: str) -> str | None:
    """"Excel'i", "PDF'leri", "exceli" -> "excel" / "pdf"; tanınmazsa None."""
    w = _fold_word(word).replace("’", "'")
    base = w.split("'", 1)[0]
    if base in _KIND_FREE:
        return _KIND_ALIASES[base]
    for k in _KIND_FREE:
        if w.startswith(k) and w[len(k):] in _KIND_SUFFIXES:
            return _KIND_ALIASES[k]
    return None


def _local_midnight(d) -> datetime:
    return datetime(d.year, d.month, d.day)


def _to_db(local_naive: datetime) -> str:
    return local_naive.astimezone().astimezone(timezone.utc).strftime(DB_DATE_FMT)


def _period(words: list[str], i: int, now: datetime):
    """words[i:] bir tarih ifadesiyle başlıyorsa (kullanılan sözcük sayısı, after, before, etiket)."""
    from datetime import timedelta
    w = words[i]
    nxt = words[i + 1] if i + 1 < len(words) else ""
    today = _local_midnight(now)
    if w == "bugun":
        return 1, today, None, "bugün"
    if w == "dun":
        return 1, today - timedelta(days=1), today, "dün"
    if w in ("bu", "gecen") and nxt in ("hafta", "haftaki"):
        monday = today - timedelta(days=today.weekday())
        if w == "bu":
            return 2, monday, None, "bu hafta"
        return 2, monday - timedelta(days=7), monday, "geçen hafta"
    if w in ("bu", "gecen") and nxt in ("ay", "ayki", "ayin"):
        first = today.replace(day=1)
        if w == "bu":
            return 2, first, None, "bu ay"
        prev = (first - timedelta(days=1)).replace(day=1)
        return 2, prev, first, "geçen ay"
    if w in ("bu", "gecen") and nxt in ("yil", "yilki", "sene", "seneki"):
        jan = today.replace(month=1, day=1)
        if w == "bu":
            return 2, jan, None, "bu yıl"
        return 2, jan.replace(year=jan.year - 1), jan, "geçen yıl"
    if w == "son" and nxt.isdigit() and i + 2 < len(words):
        n, unit = int(nxt), words[i + 2]
        days = next((dd for u, dd in (("gun", 1), ("hafta", 7), ("ay", 30), ("yil", 365)) if unit.startswith(u)),
                    None)
        if days and 0 < n <= 3650:
            label = {1: "gün", 7: "hafta", 30: "ay", 365: "yıl"}[days]
            return 3, today - timedelta(days=n * days - 1 if days == 1 else n * days), None, f"son {n} {label}"
    return None


def _natural(free: list[str], filters: dict) -> list[str]:
    """Serbest sözcüklerdeki tarih ifadeleri ve dosya türlerini süzgece çevirir; kalan sözcükleri döndürür."""
    folded = [_fold_word(w) for w in free]
    keep, found, i = [], False, 0
    now = datetime.now()
    while i < len(free):
        per = _period(folded, i, now)
        if per:
            used, after, before, label = per
            if "after" not in filters and "before" not in filters:
                filters["after"] = _to_db(after)
                if before is not None:
                    filters["before"] = _to_db(before)
                filters["period"] = label
            found = True
            i += used
            continue
        kind = _kind_of_word(free[i])
        if kind and "kind" not in filters:
            filters["kind"] = kind
            found = True
            i += 1
            continue
        keep.append(i)
        i += 1
    if found:
        keep = [k for k in keep if folded[k] not in _FILLER]
    return [free[k] for k in keep]


def _parse_day(text: str) -> str | None:
    for fmt in ("%d.%m.%Y", "%d/%m/%Y", "%Y-%m-%d", "%d.%m.%y"):
        try:
            local = datetime.strptime(text, fmt).astimezone()
            return local.astimezone(timezone.utc).strftime(DB_DATE_FMT)
        except ValueError:
            continue
    return None


def parse_search(query: str) -> tuple[str, dict]:
    """'kimden:ali ek:var bütçe' -> ('bütçe', {'from': 'ali', 'has_att': True}). Tırnaklı değer desteklenir:
    konu:"yıllık plan". Tanınmayan sözcükler serbest metin aramasına kalır."""
    import shlex
    # sözcük içi kesme işareti (Excel'i, PDF'leri) tırnak sayılmasın
    q = re.sub(r"(\w)'(\w)", "\\1\u2019\\2", query or "")
    try:
        tokens = shlex.split(q, posix=True)
    except ValueError:
        tokens = q.split()
    tokens = [t.replace("\u2019", "'") for t in tokens]
    free, filters = [], {}
    for tok in tokens:
        low = tok.casefold()
        if low in _SEARCH_FLAGS:
            filters[_SEARCH_FLAGS[low]] = True
            continue
        if ":" in tok:
            key, _, val = tok.partition(":")
            k = _SEARCH_KEYS.get(key.casefold())
            if k and val:
                if k in ("before", "after"):
                    day = _parse_day(val)
                    if day:
                        if k == "before":   # 'önce:30.11' o gün dahil değil
                            filters[k] = day
                        else:
                            filters[k] = day
                        continue
                elif k == "kind":
                    kind = _KIND_ALIASES.get(_fold_word(val).split("'", 1)[0])
                    if kind:
                        filters[k] = kind
                        continue
                else:
                    filters[k] = val
                    continue
        free.append(tok)
    free = _natural(free, filters)
    return " ".join(free), filters
