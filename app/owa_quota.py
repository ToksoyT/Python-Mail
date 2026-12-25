"""Exchange posta kutusu kotasını sunucunun OWA servisinden okur (yalnızca okuma).

EWS kota sınırını istemcilere vermez. Outlook bunu MAPI deposundan, Outlook Web App ise kendi servisinden alır:
OWA'da oturum açılır, `GetOwaUserConfiguration` yanıtının `SessionSettings` bölümündeki QuotaUsed / QuotaSend
(gönderme engeli) / QuotaWarning (uyarı) değerleri okunur. Bunlar bayt cinsindendir ve sunucunun kendi
hesapladığı değerlerdir; Outlook'ta görünenle aynıdır. Okumadan sonra oturum kapatılır; hiçbir şey değiştirilmez.

Form tabanlı oturum açmayı (auth.owa) ve Windows kimlik doğrulamasını (NTLM) destekler. Çok aşamalı doğrulama
(MFA) gibi nedenlerle oturum açılamazsa None döner; çağıran taraf EWS ile yalnızca boyutu gösterir.
"""
from __future__ import annotations

import logging
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

TIMEOUT_S = 20
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) KurumsalPosta"


def base_url(endpoint: str) -> str:
    """EWS adresinden (https://posta.sirket.com/EWS/Exchange.asmx) sunucu kökünü çıkarır."""
    e = (endpoint or "").strip()
    if not e:
        return ""
    if "://" not in e:
        e = "https://" + e
    u = urlsplit(e)
    return f"{u.scheme or 'https'}://{u.netloc}" if u.netloc else ""


def _positive(v) -> int | None:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def parse_settings(conf: dict) -> dict | None:
    """GetOwaUserConfiguration yanıtı -> {'used', 'limit', 'warning'} (bayt) ya da None."""
    ss = (conf or {}).get("SessionSettings") or {}
    used = _positive(ss.get("QuotaUsed"))
    if used is None:
        return None
    limit = _positive(ss.get("QuotaSend")) or _positive(ss.get("QuotaSendReceive"))
    warn = _positive(ss.get("QuotaWarning"))
    return {"used": used, "limit": limit, "warning": warn, "source": "owa"}


def read_quota(endpoint: str, username: str, password: str, verify: bool = True, session=None) -> dict | None:
    """Sunucudan kota bilgisini okur. Oturum açılamazsa ya da servis yoksa None döner (hata fırlatmaz)."""
    base = base_url(endpoint)
    if not base or not username or not password:
        return None
    import requests
    s = session or requests.Session()
    s.verify = verify
    s.headers["User-Agent"] = UA
    logged_in = False
    try:
        r = s.get(base + "/owa/", timeout=TIMEOUT_S, allow_redirects=False)
        if r.status_code == 401:                           # Windows kimlik doğrulaması (form yok)
            try:
                from requests_ntlm import HttpNtlmAuth
            except ImportError:
                return None
            s.auth = HttpNtlmAuth(username, password)
            r = s.get(base + "/owa/", timeout=TIMEOUT_S)
        elif r.status_code in (301, 302, 303) and "logon.aspx" in (r.headers.get("Location") or "").lower():
            r = s.post(base + "/owa/auth.owa", timeout=TIMEOUT_S, allow_redirects=True,
                       data={"destination": base + "/owa/", "flags": "4", "forcedownlevel": "0",
                             "username": username, "password": password, "passwordText": "", "isUtf8": "1"})
        canary = s.cookies.get("X-OWA-CANARY")
        if not canary:
            log.warning("OWA oturumu açılamadı (HTTP %s); kota sınırı okunamadı", r.status_code)
            return None
        logged_in = True
        r = s.post(base + "/owa/service.svc?action=GetOwaUserConfiguration", timeout=TIMEOUT_S, data="{}",
                   headers={"Action": "GetOwaUserConfiguration", "X-OWA-CANARY": canary,
                            "Content-Type": "application/json; charset=utf-8"})
        if r.status_code != 200:
            log.warning("OWA yapılandırması okunamadı (HTTP %s)", r.status_code)
            return None
        return parse_settings(r.json())
    except Exception as e:  # noqa: BLE001
        log.warning("OWA'dan kota okunamadı: %s", e)
        return None
    finally:
        if logged_in:
            try:
                s.get(base + "/owa/logoff.owa", timeout=5, allow_redirects=False)
            except Exception:  # noqa: BLE001
                pass
        if session is None:
            s.close()
