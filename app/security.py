"""Kimlik avı (phishing) göstergeleri: taklit alan adı, görünen ad taklidi, yanıltıcı bağlantılar, ilk kez yazan.

Sonuçlar okuma bölmesinde uyarı bandı olarak gösterilir; hiçbir şey engellenmez (karar kullanıcıda).
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.parse import urlparse

from .utils import display_name, domain_of, email_of, is_internal

# Görsel olarak karıştırılan karakterler (homoglyph): normalize edildiğinde aynı görünen alan adları
_HOMO = str.maketrans({"0": "o", "1": "l", "|": "l", "3": "e", "5": "s", "а": "a", "е": "e", "о": "o",
                       "р": "p", "с": "c", "х": "x", "у": "y", "і": "i", "ı": "i"})
_URL_IN_TEXT = re.compile(r"(?:https?://)?(?:www\.)?([a-z0-9-]+(?:\.[a-z0-9-]+)+)", re.I)
_IP_URL = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")


def _skeleton(domain: str) -> str:
    d = domain.lower().translate(_HOMO)
    return d.replace("rn", "m").replace("vv", "w").replace("-", "")


def _distance(a: str, b: str, limit: int = 3) -> int:
    """Levenshtein uzaklığı (erken kesmeli)."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > limit:
            return limit + 1
        prev = cur
    return prev[-1]


def lookalike_of(domain: str, internal_domains) -> str | None:
    """Gönderen alan adı bir şirket alan adını taklit ediyorsa o şirket alan adını döndürür."""
    domain = (domain or "").lower()
    if not domain or is_internal("x@" + domain, internal_domains):
        return None
    for d in internal_domains or []:
        d = d.strip().lower().lstrip("@")
        if not d:
            continue
        if _skeleton(domain) == _skeleton(d):
            return d
        base_a, base_b = domain.split(".")[0], d.split(".")[0]
        if len(base_b) >= 4 and _distance(base_a, base_b, 2) <= (1 if len(base_b) < 7 else 2):
            return d
        # alt alan adı hilesi: sirket.com.tr.guvenli-giris.net
        if domain.startswith(d + ".") or f".{d}." in f".{domain}":
            return d
    return None


class _LinkParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self._href, self._text = [], None, []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href") or ""
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append((self._href, "".join(self._text).strip()))
            self._href = None


def _host(url: str) -> str:
    try:
        host = urlparse(url if "://" in url else "http://" + url).hostname or ""
    except ValueError:
        return ""
    return host.lower().removeprefix("www.")


def suspicious_links(html: str, limit: int = 3) -> list[str]:
    """Metni bir alan adı gösterip başka yere giden ve IP adresine giden bağlantılar."""
    if not html or "<a" not in html.lower():
        return []
    p = _LinkParser()
    try:
        p.feed(html[:400_000])
    except Exception:  # noqa: BLE001
        return []
    out = []
    for href, text in p.links:
        if not href.lower().startswith(("http://", "https://")):
            continue
        real = _host(href)
        if not real:
            continue
        if _IP_URL.match(real):
            out.append(f"{text or href[:60]} → IP adresi ({real})")
        else:
            m = _URL_IN_TEXT.fullmatch(text.strip().rstrip("/")) if text else None
            shown = m.group(1).lower().removeprefix("www.") if m else ""
            if shown and "." in shown and not (real == shown or real.endswith("." + shown)
                                                or shown.endswith("." + real)):
                out.append(f"'{shown}' gösteriyor ama '{real}' adresine gidiyor")
        if len(out) >= limit:
            break
    return out


def analyze(row, cfg, db) -> list[tuple[str, str]]:
    """[(tür, metin)] — tür: danger | warning | info."""
    if row["folder"] in ("SENT", "DRAFTS", "OUTBOX"):
        return []
    sender = row["sender"] or ""
    addr = email_of(sender)
    if not addr:
        return []
    domains = cfg.company.internal_domains
    dom = domain_of(addr)
    out = []
    look = lookalike_of(dom, domains)
    if look:
        out.append(("danger", f"TAKLİT ALAN ADI ŞÜPHESİ — Gönderen '{dom}' alan adı, şirketinize ait "
                              f"'{look}' adresine çok benziyor. Bu bir kimlik avı girişimi olabilir; bağlantılara "
                              "tıklamayın, ek açmayın ve BT birimine bildirin."))
    internal_sender = is_internal(addr, domains)
    name = display_name(sender)
    if not internal_sender and name and name.lower() != addr:
        # görünen ad şirket çalışanı ile aynı mı? (şirket dizini önbelleği)
        try:
            from .database import fold_text
            key = fold_text(name.split("|")[0].strip())
            if len(key) >= 5:
                for d in db.list_directory(key, limit=5):
                    if fold_text((d["name"] or "").split("|")[0].strip()) == key and d["email"].lower() != addr:
                        out.append(("danger", f"GÖRÜNEN AD TAKLİDİ ŞÜPHESİ — Gönderen adı şirket çalışanı "
                                              f"'{d['name']}' ile aynı, ancak ileti şirket dışı '{addr}' "
                                              "adresinden geldi."))
                        break
        except Exception:  # noqa: BLE001
            pass
    links = suspicious_links(row["body_html"] or "")
    if links:
        out.append(("warning", "YANILTICI BAĞLANTI — " + "; ".join(links)))
    if not internal_sender and addr not in db.known_addresses() and db.sender_message_count(addr) <= 1:
        out.append(("info", f"{addr} adresinden ilk kez ileti alıyorsunuz."))
    return out
