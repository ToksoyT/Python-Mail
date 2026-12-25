"""İleti yazma için HTML yardımcıları (arayüzden bağımsız, test edilebilir).

Gönderilen / taslak HTML'i bölümleri işaretlerle tutar; taslak yeniden açıldığında parçalar geri alınır:
  <!--KP:BODY--> ...editör içeriği (imza dahil: <!--KP:SIG id-->...<!--KP:/SIG-->)... <!--KP:/BODY-->
  <!--KP:QUOTE--> ...alıntılanan özgün ileti (HTML'i olduğu gibi)... <!--KP:/QUOTE-->
"""
from __future__ import annotations

import html as htmllib
import re
from email import policy
from email.parser import BytesParser

from .utils import format_date_long, html_to_text, text_to_html_fragment

BODY_STYLE = "font-family:Calibri,'Segoe UI',Arial,sans-serif;font-size:11pt;color:#000000"
QUOTE_MARK = "-----Özgün İleti-----"
MAX_QUOTE_HTML = 2_000_000          # bundan büyük özgün HTML düz metin olarak alıntılanır

_BODY_RE = re.compile(r"<!--KP:BODY-->(.*?)<!--KP:/BODY-->", re.S)
_QUOTE_RE = re.compile(r"<!--KP:QUOTE-->(.*?)<!--KP:/QUOTE-->", re.S)
_SIG_RE = re.compile(r"<!--KP:SIG ([^>]*?)-->(?:<div class=\"signature\">)?(.*?)(?:</div>)?<!--KP:/SIG-->", re.S)
_CID_RE = re.compile(r"""src\s*=\s*["']?cid:([^"'>\s]+)""", re.I)
_DANGEROUS_RE = re.compile(r"<(script|iframe|object|embed|form)\b.*?(</\1\s*>|$)", re.I | re.S)
_DANGEROUS_TAG_RE = re.compile(r"<(?:/?(?:script|iframe|object|embed|form|base|meta|link|title)\b)[^>]*>", re.I)
_EVENT_ATTR_RE = re.compile(r"""\s+on[a-z]+\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)""", re.I)


# ---------------------------------------------------------------- alıntı
def inner_html(source: str) -> str:
    """Tam HTML belgesinden alıntılanabilir parça: <head> içindeki <style> blokları korunur (biçim bozulmasın),
    <body> içeriği alınır; betik, form, iframe ve olay öznitelikleri temizlenir."""
    source = source or ""
    styles = "".join(re.findall(r"<style\b[^>]*>.*?</style\s*>", source, re.I | re.S)[:20])
    m = re.search(r"<body\b[^>]*>(.*?)(?:</body\s*>|$)", source, re.I | re.S)
    body = m.group(1) if m else re.sub(r"(?is)<head\b.*?</head\s*>", "", source)
    if m:
        body = re.sub(r"<style\b[^>]*>.*?</style\s*>", "", body, flags=re.I | re.S)
    body = re.sub(r"(?is)</?(html|body)\b[^>]*>", "", body)
    body = _DANGEROUS_RE.sub("", body)
    body = _DANGEROUS_TAG_RE.sub("", body)
    body = _EVENT_ATTR_RE.sub("", body)
    return styles + body


def quote_header(row, forward: bool = False) -> list[tuple[str, str]]:
    head = [("Kimden", row["sender"] or ""), ("Gönderildi", format_date_long(row["date"])),
            ("Kime", row["to_addrs"] or "")]
    if row["cc_addrs"]:
        head.append(("Bilgi", row["cc_addrs"]))
    head.append(("Konu", row["subject"] or ""))
    return head


def quote_html(row, forward: bool = False) -> str:
    """Outlook tarzı alıntı: ayırıcı çizgi + başlık bloğu + özgün iletinin HTML'i."""
    head = "<br>\n".join(f"<b>{htmllib.escape(k)}:</b> {htmllib.escape(v)}" for k, v in quote_header(row, forward))
    src = row["body_html"] or ""
    if src and len(src) <= MAX_QUOTE_HTML:
        original = inner_html(src)
    else:
        original = f'<div style="{BODY_STYLE}">{text_to_html_fragment(row["body_text"] or html_to_text(src))}</div>'
    return ('<div style="border:none;border-top:solid #E1E1E1 1.0pt;padding:3.0pt 0cm 0cm 0cm">'
            f'<p style="{BODY_STYLE};margin:0 0 12pt 0">{head}</p></div>\n'
            f"{original}")


def quote_text(row, forward: bool = False) -> str:
    body = row["body_text"] or html_to_text(row["body_html"] or "")
    head = [QUOTE_MARK] + [f"{k}: {v}" for k, v in quote_header(row, forward)]
    return "\n".join(head) + "\n\n" + (body or "").strip()


# ---------------------------------------------------------------- satır içi resimler
def cid_images(raw: bytes | None, wanted=None) -> dict:
    """İletideki satır içi resimler: {cid: (bayt, tür)}. wanted verilirse yalnızca o cid'ler."""
    if not raw:
        return {}
    want = {w.lower() for w in wanted} if wanted is not None else None
    if want is not None and not want:
        return {}
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    out = {}
    for part in msg.walk():
        if part.is_multipart() or part.get_content_maintype() != "image":
            continue
        cid = str(part.get("Content-ID") or "").strip().strip("<>")
        if not cid:
            continue
        if want is not None and cid.lower() not in want and cid.lower().split("@")[0] not in want:
            continue
        out[cid] = (part.get_payload(decode=True) or b"", part.get_content_type())
    return out


def referenced_cids(fragment: str) -> list[str]:
    return list(dict.fromkeys(_CID_RE.findall(fragment or "")))


# ---------------------------------------------------------------- belge
def build_document(body: str, quote: str | None = None, disclaimer: str = "") -> str:
    parts = ['<html><head><meta charset="utf-8"></head><body>',
             f'<div style="{BODY_STYLE}"><!--KP:BODY-->{body}<!--KP:/BODY-->']
    if disclaimer:
        parts.append(f'<div style="color:#595959;font-size:9pt;margin-top:12pt;border-top:1px solid #D0D0D0;'
                     f'padding-top:6pt">{text_to_html_fragment(disclaimer)}</div>')
    parts.append("</div>")
    if quote:
        parts.append(f'<br><!--KP:QUOTE--><div class="kp-quote">{quote}</div><!--KP:/QUOTE-->')
    parts.append("</body></html>")
    return "".join(parts)


def build_text(body: str, quote: str | None = None, disclaimer: str = "") -> str:
    out = body.rstrip()
    if disclaimer:
        out += "\n\n" + "─" * 40 + "\n" + disclaimer
    if quote:
        out += "\n\n" + quote
    return out


def split_document(source: str) -> dict:
    """Kendi ürettiğimiz taslak HTML'ini parçalar: {"body", "quote", "sig": (id, html) | None, "marked"}.
    İşaret yoksa tüm <body> içeriği gövde kabul edilir (Outlook'ta / telefonda yazılmış taslak)."""
    source = source or ""
    m = _BODY_RE.search(source)
    q = _QUOTE_RE.search(source)
    quote = q.group(1) if q else None
    if quote is not None:
        quote = re.sub(r'^<div class="kp-quote">(.*)</div>$', r"\1", quote, flags=re.S)
    if not m:
        return {"body": inner_html(source), "quote": quote, "sig": None, "marked": False}
    body = m.group(1)
    sig = None
    s = _SIG_RE.search(body)
    if s:
        sig = (s.group(1).strip(), s.group(2))
    return {"body": body, "quote": quote, "sig": sig, "marked": True}


def split_body_at_signature(body: str) -> tuple[str, str]:
    """İşaretli gövdeyi imzadan önce ve sonra diye ayırır (imza hariç)."""
    s = _SIG_RE.search(body)
    if not s:
        return body, ""
    return body[:s.start()], body[s.end():]
