"""E-posta imzaları: her imzanın düz metin ve HTML sürümü, yer tutucular, satır içi logo (cid) ve
gönderimde HTML gövdesinin oluşturulması.

Yer tutucular: {name} {title} {department} {company} {email} {phone} {mobile} {website} {address} {brand}
[[ ... ]] içindeki bölüm, içindeki alanlardan biri boşsa tamamen gizlenir (ör. "[[Tel: {phone}]]").
Düz metinde ayrıca " | " ile ayrılmış parçalardan alanı boş olanlar atılır; yalnızca boş alan içeren satır silinir.

Alan değerleri kullanıcının elle yazdığı imza bilgileridir (Ayarlar > İmza ya da İmza düzenleyici); sunucudan
gelen teknik ad (ör. 'KUM.ad.soyad') yerine e-posta adresinden üretilen ad kullanılır.
"""
from __future__ import annotations

import base64
import html
import re
import uuid

from .config import clean_display_name
from .utils import text_to_html_fragment

FIELDS = {"name": "Ad Soyad", "title": "Unvan", "department": "Departman", "company": "Şirket",
          "email": "E-posta", "phone": "Telefon", "mobile": "Cep telefonu", "website": "Web sitesi",
          "address": "Adres", "brand": "Kurumsal renk"}
_HIDDEN = ("web_url", "tel_url", "mobile_url")          # şablonların bağlantılar için kullandığı türetilmiş alanlar
_DERIVED_FROM = {"web_url": "website", "tel_url": "phone", "mobile_url": "mobile"}
_KEY_RE = re.compile(r"\{(" + "|".join([*FIELDS, *_HIDDEN]) + r")\}")
_SECTION_RE = re.compile(r"\[\[(.*?)\]\]", re.S)
_CID_IMG_RE = re.compile(r"<img\b[^>]*?src\s*=\s*[\"']cid:([^\"'>\s]+)[\"'][^>]*>", re.I)
_EMPTY_DIV_RE = re.compile(r"<div\b(?![^>]*(?:border|height|width|background))[^>]*>\s*</div>\s*", re.I)
MAX_IMAGE_BYTES = 400_000
QUOTE_MARK = "-----Özgün İleti-----"

FONT = "font-family:Calibri,'Segoe UI',Arial,sans-serif"

# Kullanıcının düzenleyebildiği imza bilgileri: (ham anahtar, etiket, yer) — yer: account | company
PROFILE_FIELDS = [
    ("display_name", "Ad Soyad", "account"),
    ("title", "Unvan", "account"),
    ("department", "Departman", "account"),
    ("company_name", "Şirket", "company"),
    ("phone", "Telefon", "account"),
    ("mobile", "Cep telefonu", "account"),
    ("website", "Web sitesi", "account"),
    ("address", "Adres", "account"),
]


# ---------------------------------------------------------------- alan değerleri
def _cap_tr(word: str) -> str:
    low = word.replace("I", "ı").replace("İ", "i").lower()
    first = {"i": "İ", "ı": "I"}.get(low[:1], low[:1].upper())
    return first + low[1:]


def name_from_email(email: str) -> str:
    """'ayse.yilmaz@sirket.com' -> 'Ayşe Yılmaz' (ad girilmemişse imzada boş satır kalmasın)."""
    local = (email or "").split("@", 1)[0]
    parts = [p for p in re.split(r"[._\-+]+", local) if p and p.isalpha()]
    return " ".join(_cap_tr(p) for p in parts)


def raw_from_cfg(cfg) -> dict:
    """Ayarlardaki ham imza bilgileri (form alanlarının başlangıç değerleri)."""
    a, c = cfg.account, cfg.company
    raw = {key: (getattr(a if where == "account" else c, key, "") or "") for key, _l, where in PROFILE_FIELDS}
    raw["email"] = a.email or getattr(cfg, "my_address", "")
    raw["brand_color"] = c.brand_color or "#0F6CBD"
    return raw


def apply_raw(cfg, raw: dict) -> None:
    """Formda elle yazılan imza bilgilerini ayarlara yazar (kaydetmez)."""
    a, c = cfg.account, cfg.company
    for key, _l, where in PROFILE_FIELDS:
        if key in raw:
            setattr(a if where == "account" else c, key, (raw[key] or "").strip())


def _url(value: str, scheme: str = "https://") -> str:
    v = (value or "").strip()
    if not v:
        return ""
    if scheme == "tel:":
        digits = re.sub(r"[^\d+]", "", v)
        return f"tel:{digits}" if digits else ""
    return v if re.match(r"(?i)https?://", v) else scheme + v


def build_values(raw: dict) -> dict:
    """Ham bilgilerden yer tutucu değerleri."""
    g = lambda k: (raw.get(k) or "").strip()  # noqa: E731
    name = clean_display_name(g("display_name"))
    website = re.sub(r"(?i)^https?://", "", g("website")).rstrip("/")
    vals = dict(name=name or name_from_email(g("email")), title=g("title"), department=g("department"),
                company=g("company_name"), email=g("email"), phone=g("phone"), mobile=g("mobile"),
                website=website, address=g("address"), brand=g("brand_color") or "#0F6CBD")
    vals.update(web_url=_url(g("website")), tel_url=_url(vals["phone"], "tel:"),
                mobile_url=_url(vals["mobile"], "tel:"))
    return vals


def values(cfg, raw: dict | None = None) -> dict:
    return build_values(raw if raw is not None else raw_from_cfg(cfg))


def _fill(template: str, vals: dict, escape: bool) -> str:
    conv = (lambda s: html.escape(s, quote=True)) if escape else (lambda s: s)

    def section(m):
        keys = [_DERIVED_FROM.get(k, k) for k in _KEY_RE.findall(m.group(1)) if k != "brand"]
        if any(not vals.get(k) for k in keys):
            return ""
        return m.group(1)
    out = _SECTION_RE.sub(section, template or "")
    return _KEY_RE.sub(lambda m: conv(vals.get(m.group(1), "")), out)


def render_text(template: str, vals: dict) -> str:
    out = []
    for line in _SECTION_RE.sub(lambda m: m.group(0).replace("\n", "\x00"), template or "").splitlines():
        line = line.replace("\x00", "\n")
        if "{" not in line and "[[" not in line:
            out.append(line)
            continue
        parts = []
        for seg in line.split(" | "):
            keys = [_DERIVED_FROM.get(k, k) for k in _KEY_RE.findall(_SECTION_RE.sub("", seg)) if k != "brand"]
            if keys and not all(vals.get(k) for k in keys):
                continue
            parts.append(_fill(seg, vals, escape=False))
        joined = " | ".join(p for p in parts if p.strip())
        if joined.strip() or not line.strip():
            out.append(joined)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip("\n")


def render_html(template: str, vals: dict, images: dict | None = None) -> str:
    """HTML imzayı doldurur; imzada olmayan cid: resimlerini ve boş kalan satırları kaldırır."""
    out = _fill(template, vals, escape=True)
    images = images or {}
    out = _CID_IMG_RE.sub(lambda m: m.group(0) if m.group(1) in images else "", out)
    for _ in range(2):                                   # alanı boş kalan satırlar yer kaplamasın
        out = _EMPTY_DIV_RE.sub("", out)
    out = re.sub(r"(<div\b[^>]*>)\s*(?:" + re.escape(_SEP) + "|" + re.escape(_DOT) + ")", r"\1", out)
    out = re.sub(r"\n\s*\n", "\n", out)
    return out.strip()


# ---------------------------------------------------------------- şablonlar
def html_from_text(template: str) -> str:
    """Metin imzasından biçimli HTML üretir (ad satırı kalın + kurumsal renk, unvan gri)."""
    rows = []
    for line in (template or "").splitlines():
        esc = html.escape(line)
        if not line.strip():
            rows.append("<br>")
        elif "{name}" in line:
            rows.append(f'<div style="font-size:12pt;font-weight:bold;color:{{brand}}">{esc}</div>')
        elif "{title}" in line or "{department}" in line or "{address}" in line:
            rows.append(f'<div style="color:#605E5C">{esc}</div>')
        elif "{company}" in line:
            rows.append(f'<div style="font-weight:bold">{esc}</div>')
        else:
            rows.append(f"<div>{esc}</div>")
    return f'<div style="{FONT};font-size:10.5pt;color:#242424">\n' + "\n".join(rows) + "\n</div>"


_LBL = 'style="color:{brand};font-weight:bold"'
_MUTED = "color:#605E5C"
_LINK = 'style="color:#242424;text-decoration:none"'

_CONTACT_LINES = (
    '[[<div><span ' + _LBL + '>T</span>&nbsp; <a href="{tel_url}" ' + _LINK + '>{phone}</a></div>]]\n'
    '[[<div><span ' + _LBL + '>M</span>&nbsp; <a href="{mobile_url}" ' + _LINK + '>{mobile}</a></div>]]\n'
    '[[<div><span ' + _LBL + '>E</span>&nbsp; <a href="mailto:{email}" ' + _LINK + '>{email}</a></div>]]\n'
    '[[<div><span ' + _LBL + '>W</span>&nbsp; <a href="{web_url}" style="color:{brand};text-decoration:none">'
    '{website}</a></div>]]\n'
)

# Önceki sürümlerin sabit şablonları: yalnızca "hiç değiştirilmemiş imza" tanımak için
_LEGACY_TEMPLATES = {
    "Kurumsal (renk çubuğu)": (
        f'<table cellpadding="0" cellspacing="0" style="{FONT};font-size:10pt;color:#242424">\n'
        '<tr><td style="border-left:4px solid {brand};padding-left:12px">\n'
        '<div style="font-size:13pt;font-weight:bold;color:{brand}">{name}</div>\n'
        f'[[<div style="{_MUTED}">{{title}}</div>]]\n'
        f'[[<div style="{_MUTED}">{{department}}</div>]]\n'
        '[[<div style="font-weight:bold;margin-top:6px">{company}</div>]]\n'
        '<div style="margin-top:4px;font-size:9.5pt">\n' + _CONTACT_LINES + '</div>\n'
        f'[[<div style="{_MUTED};font-size:9pt;margin-top:4px">{{address}}</div>]]\n'
        '</td></tr></table>'),
    "Logolu (iki sütun)": (
        f'<table cellpadding="0" cellspacing="0" style="{FONT};font-size:10pt;color:#242424">\n'
        '<tr><td style="padding-right:14px;vertical-align:middle"><img src="cid:logo" alt="Logo" width="96"></td>\n'
        '<td style="border-left:2px solid {brand};padding-left:14px;vertical-align:middle">\n'
        '<div style="font-size:12pt;font-weight:bold">{name}</div>\n'
        '[[<div style="color:{brand}">{title}</div>]]\n'
        f'[[<div style="{_MUTED}">{{department}}</div>]]\n'
        '[[<div style="font-weight:bold;margin-top:4px">{company}</div>]]\n'
        '<div style="margin-top:4px;font-size:9.5pt">\n' + _CONTACT_LINES + '</div>\n'
        f'[[<div style="{_MUTED};font-size:9pt">{{address}}</div>]]\n'
        '</td></tr></table>'),
    "Modern (ayırıcı çizgi)": (
        f'<table cellpadding="0" cellspacing="0" style="{FONT};font-size:10pt;color:#242424">\n'
        '<tr><td style="padding-bottom:6px">\n'
        '<div style="font-size:14pt;font-weight:bold;color:#242424">{name}</div>\n'
        '[[<div style="color:{brand};font-weight:bold">{title}</div>]]\n'
        f'[[<div style="{_MUTED}">{{department}}</div>]]\n'
        '</td></tr>\n'
        '<tr><td style="border-top:2px solid {brand};padding-top:6px;font-size:9.5pt">\n'
        '[[<div style="font-weight:bold;letter-spacing:1px">{company}</div>]]\n'
        '<div>[[<span ' + _LBL + '>T</span> {phone}&nbsp;&nbsp; ]]'
        '[[<span ' + _LBL + '>M</span> {mobile}]]</div>\n'
        '<div>[[<a href="mailto:{email}" ' + _LINK + '>{email}</a>]]'
        '[[&nbsp;&nbsp;|&nbsp;&nbsp;<a href="{web_url}" style="color:{brand};text-decoration:none">{website}</a>]]</div>\n'
        f'[[<div style="{_MUTED};font-size:9pt">{{address}}</div>]]\n'
        '</td></tr></table>'),
    "Kompakt (iki satır)": (
        f'<div style="{FONT};font-size:10pt;color:#242424">\n'
        '<div><b style="color:{brand}">{name}</b>[[ &nbsp;|&nbsp; {title}]][[ &nbsp;|&nbsp; {department}]]'
        '[[ &nbsp;|&nbsp; <b>{company}</b>]]</div>\n'
        f'<div style="{_MUTED};font-size:9pt">[[Tel: {{phone}}]][[ &nbsp;·&nbsp; Cep: {{mobile}}]]'
        '[[ &nbsp;·&nbsp; {email}]][[ &nbsp;·&nbsp; {website}]]</div>\n'
        '</div>'),
    "Sade": (
        f'<div style="{FONT};font-size:10.5pt;color:#242424">\n'
        'Saygılarımla,<br><br>\n'
        '<b>{name}</b><br>\n'
        '[[{title}<br>]]\n'
        '[[{department}<br>]]\n'
        '[[{company}<br>]]\n'
        f'[[<span style="{_MUTED}">Tel: {{phone}}</span><br>]]\n'
        f'[[<span style="{_MUTED}">Cep: {{mobile}}</span><br>]]\n'
        f'[[<span style="{_MUTED}">{{email}}</span><br>]]\n'
        '[[<a href="{web_url}" style="color:{brand}">{website}</a><br>]]\n'
        f'[[<span style="{_MUTED};font-size:9pt">{{address}}</span>]]\n'
        '</div>'),
}


# ---------------------------------------------------------------- sıralanabilir tasarımlar
# Tasarımlı imzalarda alanların sırası sabit değildir: kullanıcı "Bilgilerim" listesinde sürükleyerek
# değiştirir (ör. şirket başa, ad soyad sona). Kaynak, tasarım adı + alan sırasından her seferinde üretilir.
DEFAULT_ORDER = ["name", "title", "department", "company", "phone", "mobile", "email", "website", "address"]
IDENTITY = ("name", "title", "department", "company")
STYLES = ["Kurumsal (renk çubuğu)", "Logolu (iki sütun)", "Modern (ayırıcı çizgi)", "Kompakt (iki satır)", "Sade"]
CLOSING = "Saygılarımla,"
_TEXT_LABEL = {"phone": "Tel: ", "mobile": "Cep: ", "email": "E-posta: ", "website": "Web: "}
_LETTER = {"phone": "T", "mobile": "M", "email": "E", "website": "W"}
_HREF = {"phone": "{tel_url}", "mobile": "{mobile_url}", "email": "mailto:{email}", "website": "{web_url}"}
_SEP = '<span style="color:#A19F9D"> &nbsp;|&nbsp; </span>'
_DOT = '<span style="color:#A19F9D"> &nbsp;·&nbsp; </span>'


def norm_order(order) -> list:
    """Bilinmeyenleri atar, eksikleri varsayılan yerlerine göre sona ekler."""
    out = []
    for k in order or []:
        if k in DEFAULT_ORDER and k not in out:
            out.append(k)
    return out + [k for k in DEFAULT_ORDER if k not in out]


def layout_text(order) -> str:
    lines = [CLOSING, ""]
    for k in norm_order(order):
        lines.append(_TEXT_LABEL.get(k, "") + "{" + k + "}")
    return "\n".join(lines)


def _contact(k, link_color="#242424"):
    color = "{brand}" if k == "website" else link_color
    return (f'[[<div><span {_LBL}>{_LETTER[k]}</span>&nbsp; <a href="{_HREF[k]}" '
            f'style="color:{color};text-decoration:none">{{{k}}}</a></div>]]')


def _row(k, style, head=False):
    if k in _LETTER:
        return _contact(k)
    if head:
        return f'[[<div style="font-size:14pt;font-weight:bold;color:#242424">{{{k}}}</div>]]'
    if k == "name":
        if style == "Logolu (iki sütun)":
            return '[[<div style="font-size:12pt;font-weight:bold">{name}</div>]]'
        return '[[<div style="font-size:13pt;font-weight:bold;color:{brand}">{name}</div>]]'
    if k == "title" and style in ("Logolu (iki sütun)", "Modern (ayırıcı çizgi)"):
        return '[[<div style="color:{brand};font-weight:bold">{title}</div>]]' if style.startswith("Modern") \
            else '[[<div style="color:{brand}">{title}</div>]]'
    if k == "company":
        ls = ";letter-spacing:1px" if style.startswith("Modern") else ""
        return f'[[<div style="font-weight:bold{ls}">{{company}}</div>]]'
    if k == "address":
        return f'[[<div style="{_MUTED};font-size:9pt">{{address}}</div>]]'
    return f'[[<div style="{_MUTED}">{{{k}}}</div>]]'


def layout_html(style, order) -> str:
    order = norm_order(order)
    table = f'<table cellpadding="0" cellspacing="0" style="{FONT};font-size:10pt;color:#242424">\n'
    if style == "Logolu (iki sütun)":
        return (table + '<tr><td style="padding-right:14px;vertical-align:middle">'
                '<img src="cid:logo" alt="Logo" width="96"></td>\n'
                '<td style="border-left:2px solid {brand};padding-left:14px;vertical-align:middle">\n'
                + "\n".join(_row(k, style) for k in order) + '\n</td></tr></table>')
    if style == "Modern (ayırıcı çizgi)":
        ident = [k for k in order if k in IDENTITY]
        rest = [k for k in order if k not in IDENTITY]
        top = [_row(k, style, head=(i == 0)) for i, k in enumerate(ident)]
        return (table + '<tr><td style="padding-bottom:6px">\n' + "\n".join(top) + '\n</td></tr>\n'
                '<tr><td style="border-top:2px solid {brand};padding-top:6px;font-size:9.5pt">\n'
                + "\n".join(_row(k, style) for k in rest) + '\n</td></tr></table>')
    if style == "Kompakt (iki satır)":
        def item(k, first_bold):
            v = "{" + k + "}"
            if k == "name":
                v = '<b style="color:{brand}">{name}</b>'
            elif k == "company":
                v = "<b>{company}</b>"
            elif k in _TEXT_LABEL and k not in ("email", "website"):
                v = _TEXT_LABEL[k] + v
            return v
        ident = [k for k in order if k in IDENTITY]
        rest = [k for k in order if k not in IDENTITY]
        line1 = "".join(f"[[{_SEP}{item(k, True)}]]" for k in ident)
        line2 = "".join(f"[[{_DOT}{item(k, False)}]]" for k in rest)
        return (f'<div style="{FONT};font-size:10pt;color:#242424">\n<div>{line1}</div>\n'
                f'<div style="{_MUTED};font-size:9pt">{line2}</div>\n</div>')
    if style == "Sade":
        rows = []
        for k in order:
            if k == "name":
                rows.append("[[<b>{name}</b><br>]]")
            elif k in ("phone", "mobile"):
                rows.append(f'[[<span style="{_MUTED}">{_TEXT_LABEL[k]}{{{k}}}</span><br>]]')
            elif k == "email":
                rows.append(f'[[<span style="{_MUTED}">{{email}}</span><br>]]')
            elif k == "website":
                rows.append('[[<a href="{web_url}" style="color:{brand}">{website}</a><br>]]')
            elif k == "address":
                rows.append(f'[[<span style="{_MUTED};font-size:9pt">{{address}}</span><br>]]')
            else:
                rows.append("[[{" + k + "}<br>]]")
        return (f'<div style="{FONT};font-size:10.5pt;color:#242424">\n{CLOSING}<br><br>\n'
                + "\n".join(rows) + "\n</div>")
    # Kurumsal (renk çubuğu)
    return (table + '<tr><td style="border-left:4px solid {brand};padding-left:12px">\n'
            + "\n".join(_row(k, style) for k in order) + '\n</td></tr></table>')


TEMPLATES = {name: layout_html(name, DEFAULT_ORDER) for name in STYLES}


def sources(sig: dict, order=None) -> tuple[str, str]:
    """İmzanın (metin, html) kaynağı: tasarımlıysa güncel alan sırasından üretilir."""
    style = sig.get("style")
    if style in STYLES:
        return layout_text(order), layout_html(style, order)
    return sig.get("text") or "", sig.get("html") or ""


def hide(vals: dict, hidden) -> dict:
    """'İmzada gösterme' denilen alanlar boş sayılır: [[...]] bölümleri ve satırları kaybolur."""
    vals = dict(vals)
    for k in hidden or ():
        vals[k] = ""
        for d, src in _DERIVED_FROM.items():
            if src == k:
                vals[d] = ""
    return vals


def layout_of(cfg) -> tuple[list, list]:
    s = cfg.signatures
    return norm_order(getattr(s, "field_order", None)), list(getattr(s, "hidden_fields", None) or [])


# ---------------------------------------------------------------- yapılandırma
def new_signature(name: str, text: str = "", html_src: str = "") -> dict:
    return {"id": uuid.uuid4().hex[:8], "name": name, "text": text, "html": html_src, "images": {}}


def ensure(cfg) -> None:
    """İlk kullanımda şirket imza şablonunu 'Kurumsal' imzaya taşır."""
    s = cfg.signatures
    if s.migrated:
        _upgrade_untouched(s)
        return
    s.migrated = True
    if not s.items:
        sig = new_signature("Kurumsal", cfg.company.signature, html_from_text(cfg.company.signature))
        s.items.append(sig)
        if cfg.company.auto_signature:
            s.default_new = s.default_reply = sig["id"]
    try:
        cfg.save()                     # imza kimlikleri oturumlar arasında sabit kalsın
    except OSError:
        pass


def _upgrade_untouched(s) -> None:
    """Varsayılan metin + hazır şablondan oluşturulup hiç değiştirilmemiş imzalar sıralanabilir tasarıma geçer
    (bellekte; kullanıcı kaydettiğinde kalıcı olur). Elle düzenlenmiş imzalara dokunulmaz."""
    from .config import _OLD_DEFAULT_SIGNATURE, DEFAULT_SIGNATURE
    texts = ("", _OLD_DEFAULT_SIGNATURE, DEFAULT_SIGNATURE)
    plain = ("", html_from_text(_OLD_DEFAULT_SIGNATURE), html_from_text(DEFAULT_SIGNATURE))
    for it in s.items:
        if it.get("style") or (it.get("text") or "").strip() not in texts:
            continue
        h = it.get("html") or ""
        name = next((n for n, src in _LEGACY_TEMPLATES.items() if src == h), None)
        if name is None and h in plain and (it.get("text") or "").strip():
            name = "Kurumsal (renk çubuğu)"
        if name:
            it["style"] = name
            it["text"], it["html"] = sources(it, getattr(s, "field_order", None))


def get(cfg, sig_id: str | None) -> dict | None:
    for s in cfg.signatures.items:
        if s.get("id") == sig_id:
            return s
    return None


def default(cfg, kind: str) -> dict | None:
    ensure(cfg)
    s = cfg.signatures
    return get(cfg, s.default_reply if kind == "reply" else s.default_new)


def rendered(cfg, sig: dict, raw: dict | None = None, order=None, hidden=None) -> tuple[str, str]:
    """(metin, html) — html boşsa metinden üretilir. raw/order/hidden: kaydedilmemiş form değerleri."""
    o, h = layout_of(cfg)
    order = o if order is None else norm_order(order)
    vals = hide(values(cfg, raw), h if hidden is None else hidden)
    text_src, html_src = sources(sig, order)
    text = render_text(text_src, vals)
    src = html_src or (html_from_text(text_src) if text_src else "")
    html_out = render_html(src, vals, sig.get("images"))
    if not text.strip() and html_out:          # yalnızca HTML yazılmışsa düz metin sürümü ondan türetilir
        from .utils import html_to_text
        text = re.sub(r"\n{3,}", "\n\n", html_to_text(html_out)).strip()
    return text, html_out


def image_bytes(sig: dict, cid: str) -> tuple[bytes, str] | None:
    info = (sig.get("images") or {}).get(cid)
    if not info:
        return None
    try:
        return base64.b64decode(info["data"]), info.get("type", "image/png")
    except (ValueError, KeyError):
        return None


def used_images(sig: dict, html_out: str) -> list[tuple[str, bytes, str]]:
    out = []
    for cid in dict.fromkeys(_CID_IMG_RE.findall(html_out)):
        got = image_bytes(sig, cid)
        if got:
            out.append((cid, got[0], got[1]))
    return out


def preview_document(html_out: str, sig: dict) -> str:
    """Tarayıcı önizlemesi için: cid: resimleri data: adresine çevrilir."""
    def repl(m):
        got = image_bytes(sig, m.group(1))
        if not got:
            return m.group(0)
        return m.group(0).replace(f"cid:{m.group(1)}", f"data:{got[1]};base64,{base64.b64encode(got[0]).decode()}")
    body = _CID_IMG_RE.sub(repl, html_out)
    return (f'<html><head><meta charset="utf-8"></head><body style="{FONT};font-size:11pt;margin:24px">'
            '<div style="color:#888;margin-bottom:18px">İleti metni burada yer alır…</div>'
            f"{body}</body></html>")


# ---------------------------------------------------------------- gönderim
def find_signature(cfg, body: str, prefer: dict | None = None):
    """Gövdedeki (son) imza metnini bulur: (imza, metin, html, konum) ya da None."""
    cands = ([prefer] if prefer else []) + [s for s in cfg.signatures.items if s is not prefer]
    quote = body.find(QUOTE_MARK)
    mine = body if quote < 0 else body[:quote]      # alıntılanan eski iletideki imzalara dokunulmaz
    for sig in cands:
        text, html_out = rendered(cfg, sig)
        if not text.strip():
            continue
        pos = mine.rfind(text)
        if pos >= 0:
            return sig, text, html_out, pos
    return None


def compose_html(cfg, body: str, prefer: dict | None = None):
    """Düz metin gövdeden HTML gövde üretir; metindeki imzanın yerine HTML imza konur.
    (html, satır_içi_resimler) döndürür."""
    found = find_signature(cfg, body, prefer)
    if not found or not found[2]:
        return None, []
    sig, text, html_out, pos = found
    before, after = body[:pos], body[pos + len(text):]
    doc = ('<html><head><meta charset="utf-8"></head>'
           f'<body style="{FONT};font-size:11pt">'
           f"{text_to_html_fragment(before)}"
           f'<div class="signature">{html_out}</div>'
           f"{text_to_html_fragment(after)}</body></html>")
    return doc, used_images(sig, html_out)
