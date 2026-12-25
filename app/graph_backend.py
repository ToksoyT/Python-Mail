"""Microsoft 365 / Exchange Online bağlantısı - Microsoft Graph + MSAL (modern kimlik doğrulama).

Exchange Online'da EWS ve temel kimlik doğrulama kapatıldığı için Microsoft 365 hesapları Graph API
ile bağlanır. Oturum açma Microsoft'un kendi giriş sayfasında yapılır (MFA desteklenir).

BT birimi gereksinimi (bir kez): Entra ID'de uygulama kaydı
  - Platform: "Mobil ve masaüstü uygulamaları", Yeniden yönlendirme URI: http://localhost
  - Temsilci izinleri: Mail.ReadWrite, Mail.Send, User.Read, User.ReadBasic.All
  - Uygulama (istemci) kimliği ve kiracı kimliği config.json'a / giriş ekranına girilir.
"""
from __future__ import annotations

import base64
import logging
import threading
import time
from datetime import datetime, timezone
from email import policy
from urllib.parse import quote

from .backend_base import AuthError, BaseBackend, MailError, guard_directory_write
from .config import MSAL_CACHE_FILE, protect_bytes, unprotect_bytes
from .database import join_categories
from .utils import DB_DATE_FMT

log = logging.getLogger(__name__)

GRAPH = "https://graph.microsoft.com/v1.0"
SCOPES = ["Mail.ReadWrite", "Mail.Send", "User.Read", "User.ReadBasic.All", "MailboxSettings.ReadWrite"]
WELL_KNOWN = {"INBOX": "inbox", "SENT": "sentitems", "DRAFTS": "drafts", "TRASH": "deleteditems",
              "JUNK": "junkemail", "ARCHIVE": "archive"}
MAX_MIME_SEND = 3_900_000  # Graph sendMail (MIME) istek sınırı ~4 MB


def _iso_to_db(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).strftime(DB_DATE_FMT)
    except ValueError:
        return None


_AUTHS: dict = {}
_AUTHS_LOCK = threading.Lock()


class M365Auth:
    """MSAL belirteç yönetimi; önbellek Windows DPAPI ile şifrelenerek saklanır."""

    def __init__(self, client_id: str, tenant: str):
        try:
            import msal
        except ImportError as e:
            raise MailError("Microsoft 365 desteği için 'msal' paketi gerekli:\n  pip install msal requests") from e
        if not client_id:
            raise MailError("Microsoft 365 için Uygulama (Client) ID gerekli. BT biriminizden alın.")
        self.cache = msal.SerializableTokenCache()
        if MSAL_CACHE_FILE.exists():
            try:
                self.cache.deserialize(unprotect_bytes(MSAL_CACHE_FILE.read_bytes()).decode("utf-8"))
            except Exception:
                log.warning("Belirteç önbelleği okunamadı, yeniden oturum açılacak")
        self.app = msal.PublicClientApplication(
            client_id, authority=f"https://login.microsoftonline.com/{tenant or 'organizations'}",
            token_cache=self.cache)
        self._lock = threading.Lock()

    @classmethod
    def shared(cls, client_id: str, tenant: str) -> "M365Auth":
        """Aynı uygulama kaydı için süreç içinde tek örnek: birden fazla M365 hesabı (etkin hesap ve arka
        plan denetimi) aynı belirteç önbelleğini paylaşır, dosyaya birbirinin eski kopyasını yazmaz."""
        key = (client_id, tenant or "organizations")
        with _AUTHS_LOCK:
            auth = _AUTHS.get(key)
            if auth is None:
                auth = _AUTHS[key] = cls(client_id, tenant)
            return auth

    def _save(self):
        if self.cache.has_state_changed:
            MSAL_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            MSAL_CACHE_FILE.write_bytes(protect_bytes(self.cache.serialize().encode("utf-8")))

    def silent_token(self, email: str) -> str | None:
        with self._lock:
            accounts = self.app.get_accounts(username=email) if email else []
            if not accounts:
                every = self.app.get_accounts()
                # UPN e-postadan farklı olabilir; ancak birden fazla hesap varsa başkasının belirteci kullanılmaz
                accounts = every if len(every) == 1 else []
            if not accounts:
                return None
            result = self.app.acquire_token_silent(SCOPES, account=accounts[0])
            self._save()
            return result.get("access_token") if result else None

    def interactive(self, email: str) -> dict:
        """Tarayıcıda Microsoft oturum açma sayfasını açar (bloklar; arka planda çağırın)."""
        with self._lock:
            result = self.app.acquire_token_interactive(SCOPES, login_hint=email or None, prompt="select_account")
            self._save()
        if "access_token" not in result:
            raise AuthError(result.get("error_description") or result.get("error") or "Oturum açılamadı")
        return result

    def sign_out(self, email: str = ""):
        """Yalnızca verilen hesabın belirteçlerini siler (diğer M365 hesapları oturumda kalır)."""
        with self._lock:
            every = self.app.get_accounts()
            accs = self.app.get_accounts(username=email) if email else []
            if not accs and (not email or len(every) == 1):
                accs = every
            for acc in accs:
                self.app.remove_account(acc)
            self._save()


class GraphBackend(BaseBackend):
    kind = "m365"
    label = "Microsoft 365"
    saves_sent_copy = True
    supports_directory = True
    supports_user_folders = True
    needs_password = False

    def __init__(self, cfg, db, password_getter):
        super().__init__(cfg, db, password_getter)
        self._auth: M365Auth | None = None

    @property
    def auth(self) -> M365Auth:
        if self._auth is None:
            a = self.cfg.account
            self._auth = M365Auth.shared(a.m365_client_id, a.m365_tenant)
        return self._auth

    def has_session(self) -> bool:
        try:
            return bool(self.auth.silent_token(self.cfg.account.email))
        except Exception:
            return False

    def sign_in_interactive(self) -> dict:
        result = self.auth.interactive(self.cfg.account.email)
        claims = result.get("id_token_claims") or {}
        if claims.get("preferred_username"):
            self.cfg.account.email = claims["preferred_username"]
        return result

    def sign_out(self):
        self.auth.sign_out(self.cfg.account.email)

    # ------------------------------------------------------------------ HTTP
    def _req(self, method: str, path: str, **kw):
        import requests
        guard_directory_write(method, path)
        token =self.auth.silent_token(self.cfg.account.email)
        if not token:
            raise AuthError("Microsoft 365 oturumunuzun süresi doldu. Lütfen yeniden oturum açın.")
        url = path if path.startswith("http") else GRAPH + path
        headers = {"Authorization": f"Bearer {token}", "Prefer": 'IdType="ImmutableId"'}
        headers.update(kw.pop("headers", {}))
        resp = None
        for _ in range(4):
            try:
                resp = requests.request(method, url, headers=headers, timeout=60, **kw)
            except requests.RequestException as e:
                raise MailError(f"Microsoft 365'e ulaşılamadı: {e}") from e
            if resp.status_code in (429, 503, 504):
                time.sleep(min(int(resp.headers.get("Retry-After", "3") or 3), 30))
                continue
            break
        if resp.status_code == 401:
            raise AuthError("Microsoft 365 yetkilendirmesi reddedildi. Yeniden oturum açın.")
        if resp.status_code >= 400:
            try:
                detail = resp.json()["error"]["message"]
            except Exception:
                detail = resp.text[:300]
            raise MailError(f"Graph hatası {resp.status_code}: {detail}")
        return resp

    # ------------------------------------------------------------------ arayüz
    def verify(self) -> dict:
        me = self._req("GET", "/me", params={"$select": "displayName,mail,userPrincipalName,jobTitle,"
                                                        "businessPhones,mobilePhone,department"}).json()
        phones = me.get("businessPhones") or []
        return {"display_name": me.get("displayName") or "", "email": me.get("mail") or me.get("userPrincipalName"),
                "title": me.get("jobTitle") or "", "phone": phones[0] if phones else (me.get("mobilePhone") or ""),
                "department": me.get("department") or "",
                "mobile": (me.get("mobilePhone") or "") if phones else "",
                "server": "graph.microsoft.com"}

    def sync_folder(self, local: str) -> int:
        wk = quote(self._server_id(local), safe="") if local.startswith("U:") else WELL_KNOWN[local]
        limit = self._limit()
        url, params, window = f"/me/mailFolders/{wk}/messages", {
            "$select": "id,isRead,flag,receivedDateTime,categories", "$orderby": "receivedDateTime desc",
            "$top": str(min(limit, 500))}, []
        while url and len(window) < limit:
            data = self._req("GET", url, params=params).json()
            params = None
            for m in data.get("value", []):
                window.append({"uid": m["id"], "is_read": bool(m.get("isRead", True)),
                               "flagged": (m.get("flag") or {}).get("flagStatus") == "flagged",
                               "categories": join_categories(m.get("categories") or []),
                               "received": _iso_to_db(m.get("receivedDateTime"))})
            url = data.get("@odata.nextLink")
        window = window[:limit]

        def fetch(batch):
            for w in batch:
                try:
                    yield w["uid"], self._req("GET", f"/me/messages/{quote(w['uid'], safe='')}/$value").content
                except MailError as e:
                    log.warning("İleti indirilemedi: %s", e)
        return self._apply_window(local, window, fetch)

    # ------------------------------------------------------------------ sunucuda arama
    supports_server_search = True

    def _search_hits(self, text, filters, folders, limit):
        """$search (KQL) klasör başına; sonuçlar alaka sırasıyla gelir. Tarih ifadesi reddedilirse tarihsiz
        yeniden denenir (yerel arama tarihi zaten süzer)."""
        from .backend_base import build_kql
        hits = {}
        per = max(10, limit // max(1, len(folders)))
        for local in folders:
            if self.cancelled:
                break
            try:
                wk = quote(self._server_id(local), safe="") if local.startswith("U:") else WELL_KNOWN[local]
            except KeyError:
                continue
            params = {"$select": "id,isRead,flag,receivedDateTime,categories", "$top": str(min(per, 100))}
            data = None
            for dates in (True, False):
                q = build_kql(text, filters, dates=dates).replace('"', "'")
                if not q:
                    break
                try:
                    data = self._req("GET", f"/me/mailFolders/{wk}/messages",
                                     params=dict(params, **{"$search": f'"{q}"'}),
                                     headers={"ConsistencyLevel": "eventual"}).json()
                    break
                except AuthError:
                    raise
                except MailError as e:
                    log.info("Graph araması (%s): %s", local, e)
                    if "404" in str(e):
                        break
            if not data:
                continue
            window = [{"uid": m["id"], "is_read": bool(m.get("isRead", True)),
                       "flagged": (m.get("flag") or {}).get("flagStatus") == "flagged",
                       "categories": join_categories(m.get("categories") or []),
                       "received": _iso_to_db(m.get("receivedDateTime"))} for m in data.get("value", [])]
            if window:
                hits[local] = (window, self._fetch_raw)
        return hits

    def _fetch_raw(self, batch):
        for w in batch:
            try:
                yield w["uid"], self._req("GET", f"/me/messages/{quote(w['uid'], safe='')}/$value").content
            except MailError as e:
                log.warning("İleti indirilemedi: %s", e)

    def set_flag(self, items, flag: str, value: bool):
        body = {"isRead": value} if flag == "\\Seen" else \
            {"flag": {"flagStatus": "flagged" if value else "notFlagged"}}
        uids = [uid for _, uid in items if uid is not None]

        def patch(uid):
            self._req("PATCH", f"/me/messages/{quote(uid, safe='')}", json=body)
        if len(uids) <= 2:
            for uid in uids:
                patch(uid)
            return
        # Toplu işaretlemede (ör. klasörün tümü) 4 paralel istek: yüzlerce ileti saniyeler içinde biter
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=4) as ex:
            for f in [ex.submit(patch, u) for u in uids]:
                f.result()

    def move(self, items, target: str):
        for _, uid in items:
            if uid is not None:
                self._req("POST", f"/me/messages/{quote(uid, safe='')}/move",
                          json={"destinationId": self._server_id(target) if target.startswith("U:")
                                else WELL_KNOWN[target]})

    def delete_permanent(self, items):
        for _, uid in items:
            if uid is None:
                continue
            try:
                self._req("POST", f"/me/messages/{quote(uid, safe='')}/permanentDelete")
            except MailError:
                self._req("DELETE", f"/me/messages/{quote(uid, safe='')}")

    def send(self, msg, recipients) -> list[str]:
        raw = msg.as_bytes(policy=policy.SMTP)
        payload = base64.b64encode(raw)
        if len(payload) > MAX_MIME_SEND:
            raise MailError("Microsoft 365 üzerinden tek seferde en fazla ~3 MB ekli ileti gönderilebilir. "
                            "Büyük dosyalar için OneDrive/SharePoint bağlantısı paylaşın.")
        self._req("POST", "/me/sendMail", data=payload, headers={"Content-Type": "text/plain"})
        return []

    # ------------------------------------------------------------------ kategoriler
    supports_categories = True

    def category_master(self) -> list[dict]:
        data = self._req("GET", "/me/outlook/masterCategories").json()
        out = []
        for c in data.get("value", []):
            col = str(c.get("color") or "none")
            out.append({"name": c.get("displayName") or "",
                        "color": int(col[6:]) if col.startswith("preset") and col[6:].isdigit() else -1})
        return [c for c in out if c["name"]]

    def set_categories(self, items, categories: list[str]) -> None:
        for _, uid in items:
            if uid is not None:
                self._req("PATCH", f"/me/messages/{quote(uid, safe='')}", json={"categories": list(categories)})

    # ------------------------------------------------------------------ taslaklar
    supports_server_drafts = True

    def save_draft(self, raw: bytes) -> str:
        payload = base64.b64encode(raw)
        if len(payload) > MAX_MIME_SEND:
            raise MailError("Taslak sunucu için çok büyük (~3 MB üzeri ekler).")
        resp = self._req("POST", "/me/messages", data=payload, headers={"Content-Type": "text/plain"})
        uid = (resp.json() or {}).get("id")
        if not uid:
            raise MailError("Taslak sunucuya kaydedilemedi")
        return uid

    # ------------------------------------------------------------------ kullanıcı klasörleri
    # ------------------------------------------------------------------ sunucu kuralları
    supports_server_rules = True
    _RULE_COND = {"from": "senderContains", "subject": "subjectContains", "to": "recipientContains",
                  "body": "bodyContains", "any": "bodyOrSubjectContains", "from_addr": "fromAddresses",
                  "to_addr": "sentToAddresses"}
    _COND_LABELS = {
        "fromAddresses": "Gönderen şu kişiyse", "sentToAddresses": "Şu kişiye gönderilmişse",
        "senderContains": "Gönderen şunu içeriyorsa", "subjectContains": "Konu şunu içeriyorsa",
        "recipientContains": "Alıcılar şunu içeriyorsa", "bodyContains": "İleti metni şunu içeriyorsa",
        "bodyOrSubjectContains": "Konu veya metin şunu içeriyorsa", "headerContains": "Üst bilgi şunu içeriyorsa",
        "sentToMe": "Bana gönderilmişse", "sentOnlyToMe": "Yalnızca bana gönderilmişse",
        "sentCcMe": "Bilgi (CC) satırında bensem", "sentToOrCcMe": "Kime veya Bilgi satırında bensem",
        "notSentToMe": "Bana gönderilmemişse", "hasAttachments": "Ek içeriyorsa", "importance": "Önem derecesi",
        "sensitivity": "Gizlilik düzeyi", "categories": "Kategorisi", "isAutomaticReply": "Otomatik yanıtsa",
        "isAutomaticForward": "Otomatik iletilmişse", "isMeetingRequest": "Toplantı isteğiyse",
        "isMeetingResponse": "Toplantı yanıtıysa", "isEncrypted": "Şifreliyse", "isSigned": "İmzalıysa",
        "isNonDeliveryReport": "Teslim edilemedi raporuysa", "isReadReceipt": "Okundu bilgisiyse",
        "isApprovalRequest": "Onay isteğiyse", "isVoicemail": "Sesli postaysa",
        "isPermissionControlled": "İzin denetimliyse", "messageActionFlag": "Şu işlem için bayraklıysa",
        "withinSizeRange": "Boyut aralığında"}
    _ACT_LABELS = {
        "moveToFolder": "Klasöre taşı", "copyToFolder": "Klasöre kopyala", "delete": "Sil (Silinmiş Öğeler)",
        "permanentDelete": "Kalıcı olarak sil", "markAsRead": "Okundu olarak işaretle",
        "markImportance": "Önem derecesini ayarla", "assignCategories": "Kategori ata", "forwardTo": "İlet",
        "forwardAsAttachmentTo": "Ek olarak ilet", "redirectTo": "Yönlendir",
        "stopProcessingRules": "Diğer kuralları işleme"}
    _RULES = "/me/mailFolders/inbox/messageRules"

    def _folder_keys(self) -> dict:
        out = {}
        for key, wk in WELL_KNOWN.items():
            try:
                out[self._req("GET", f"/me/mailFolders/{wk}", params={"$select": "id"}).json()["id"]] = key
            except Exception:  # noqa: BLE001
                continue
        for f in self.db.list_user_folders() if self.db is not None else []:
            if f["server_id"]:
                out.setdefault(f["server_id"], f["key"])
        return out

    @staticmethod
    def _used(d) -> list[str]:
        return [k for k, v in (d or {}).items()
                if not k.startswith("@") and v not in (None, False, [], {}, "")]

    def _render(self, key, value, fmap, folder_label) -> str:
        if value is True:
            return ""
        if key in ("moveToFolder", "copyToFolder"):
            k = fmap.get(value)
            return folder_label(k) if k else "(klasör bulunamadı)"
        if isinstance(value, list):
            parts = []
            for v in value:
                if isinstance(v, dict) and "emailAddress" in v:
                    e = v["emailAddress"]
                    parts.append(f"{e.get('name')} <{e.get('address')}>" if e.get("name") else e.get("address", ""))
                else:
                    parts.append(f"'{v}'")
            return ", ".join(parts)
        return str(value)[:200]

    def _describe_rule(self, r, fmap, folder_label) -> dict:
        cond, act, exc = r.get("conditions") or {}, r.get("actions") or {}, r.get("exceptions") or {}
        uc, ua, ue = self._used(cond), self._used(act), self._used(exc)

        def lines(d, keys, labels):
            out = []
            for k in keys:
                text = self._render(k, d[k], fmap, folder_label)
                out.append(f"{labels.get(k, k)}: {text}" if text else labels.get(k, k))
            return out
        info = {"id": r["id"], "name": r.get("displayName") or "(adsız)", "enabled": bool(r.get("isEnabled")),
                "priority": r.get("sequence") or 0, "error": bool(r.get("hasError")),
                "unsupported": bool(r.get("isReadOnly")),
                "conditions": lines(cond, uc, self._COND_LABELS) or ["Tüm iletiler"],
                "actions": lines(act, ua, self._ACT_LABELS), "exceptions": lines(exc, ue, self._COND_LABELS),
                "simple": None}
        field = next((k for k, v in self._RULE_COND.items() if uc == [v]), None)
        main = [a for a in ua if a != "stopProcessingRules"]
        if info["unsupported"] or ue or field is None or len(main) != 1:
            return info
        cval = cond[self._RULE_COND[field]]
        if field in ("from_addr", "to_addr"):
            value = "; ".join(f"{e['emailAddress'].get('name')} <{e['emailAddress'].get('address')}>"
                              if e["emailAddress"].get("name") else e["emailAddress"].get("address", "")
                              for e in cval)
        else:
            value = "; ".join(cval)
        simple = {"name": info["name"], "field": field, "value": value, "enabled": int(info["enabled"]),
                  "stop": int("stopProcessingRules" in ua), "target": "", "server": 1, "server_id": r["id"]}
        if main[0] == "markAsRead":
            simple["action"] = "read"
        elif main[0] == "delete":
            simple["action"] = "delete"
        elif main[0] == "moveToFolder":
            key = fmap.get(act["moveToFolder"])
            if not key:
                return info
            simple.update(action="junk") if key == "JUNK" else simple.update(action="move", target=key)
        else:
            return info
        info["simple"] = simple
        return info

    def _raw_rules(self) -> list[dict]:
        return self._req("GET", self._RULES).json().get("value", [])

    def list_server_rules(self, folder_label=None) -> list[dict]:
        rules = self._raw_rules()
        need = any((r.get("actions") or {}).get("moveToFolder") or (r.get("actions") or {}).get("copyToFolder")
                   for r in rules)
        fmap = self._folder_keys() if need else {}
        label = folder_label or self.folder_name
        return [self._describe_rule(r, fmap, label) for r in sorted(rules, key=lambda r: r.get("sequence") or 0)]

    def save_server_rule(self, rule: dict, force: bool = False) -> str:
        from .rules import ADDRESS_FIELDS, address_entries
        action = rule["action"]
        if action not in self.SERVER_RULE_ACTIONS:
            raise MailError("Bu eylem sunucu kuralı olarak desteklenmiyor (yalnızca bu bilgisayarda çalışır).")
        if rule["field"] in ADDRESS_FIELDS:
            values = [{"emailAddress": {"address": a, **({"name": n} if n else {})}}
                      for n, a in address_entries(rule["value"]) if "@" in a]
        else:
            values = self.rule_values(rule)
        if not values:
            raise MailError("Kural koşulu boş olamaz.")
        actions = {}
        if action == "read":
            actions["markAsRead"] = True
        elif action == "delete":
            actions["delete"] = True
        else:
            target = "JUNK" if action == "junk" else rule["target"]
            actions["moveToFolder"] = self._server_id(target) if target.startswith("U:") else \
                self._req("GET", f"/me/mailFolders/{WELL_KNOWN[target]}", params={"$select": "id"}).json()["id"]
        if rule.get("stop"):
            actions["stopProcessingRules"] = True
        body = {"displayName": (rule["name"] or "Kural").strip(), "isEnabled": bool(rule.get("enabled", 1)),
                "conditions": {self._RULE_COND.get(rule["field"], "senderContains"): values}, "actions": actions}
        sid = rule.get("server_id") or ""
        existing = {r["id"]: r for r in self._raw_rules()}
        if sid and sid in existing:
            self._req("PATCH", f"{self._RULES}/{quote(sid, safe='')}", json=body)
            return sid
        body["sequence"] = max([r.get("sequence") or 0 for r in existing.values()] + [0]) + 1
        return self._req("POST", self._RULES, json=body).json()["id"]

    def set_server_rule_enabled(self, server_id: str, enabled: bool, force: bool = False) -> None:
        self._req("PATCH", f"{self._RULES}/{quote(server_id, safe='')}", json={"isEnabled": bool(enabled)})

    def delete_server_rule(self, server_id: str, force: bool = False) -> None:
        if server_id and server_id in {r["id"] for r in self._raw_rules()}:
            self._req("DELETE", f"{self._RULES}/{quote(server_id, safe='')}")

    def list_user_folders(self) -> list[dict]:
        out = []

        def add(parent_key, path):
            url, params = path, {"$top": "100", "$select": "id,displayName,childFolderCount"}
            items = []
            while url:
                data = self._req("GET", url, params=params).json()
                params = None
                items += data.get("value", [])
                url = data.get("@odata.nextLink")
            for f in sorted(items, key=lambda x: (x.get("displayName") or "").casefold()):
                key = f"U:{f['id']}"
                out.append({"key": key, "name": f.get("displayName") or "(adsız)", "parent": parent_key,
                            "server_id": f["id"]})
                if f.get("childFolderCount"):
                    add(key, f"/me/mailFolders/{quote(f['id'], safe='')}/childFolders")
        add("INBOX", "/me/mailFolders/inbox/childFolders")
        return out

    def _folder_path(self, key: str) -> str:
        return "/me/mailFolders/inbox" if key == "INBOX" else             f"/me/mailFolders/{quote(self._server_id(key), safe='')}"

    def create_folder(self, name: str, parent: str) -> None:
        self._req("POST", self._folder_path(parent) + "/childFolders", json={"displayName": name})

    def rename_folder(self, key: str, name: str) -> None:
        self._req("PATCH", self._folder_path(key), json={"displayName": name})

    def delete_folder(self, key: str) -> None:
        self._req("DELETE", self._folder_path(key))

    def list_server_folders(self) -> list[str]:
        data = self._req("GET", "/me/mailFolders", params={"$top": "100", "$select": "displayName"}).json()
        return sorted(f["displayName"] for f in data.get("value", []))

    # ------------------------------------------------------------------ otomatik yanıtlar
    supports_oof = True

    def get_oof(self) -> dict:
        from .utils import html_to_text
        s = self._req("GET", "/me/mailboxSettings/automaticRepliesSetting").json()

        def dt(v):
            if not v or not v.get("dateTime"):
                return None
            from zoneinfo import ZoneInfo
            try:
                tz = ZoneInfo(v.get("timeZone") or "UTC")
            except Exception:  # noqa: BLE001
                tz = timezone.utc
            return datetime.fromisoformat(v["dateTime"][:19]).replace(tzinfo=tz)
        return {"state": {"alwaysEnabled": "on", "scheduled": "scheduled"}.get(s.get("status"), "off"),
                "audience": {"none": "None", "contactsOnly": "Known"}.get(s.get("externalAudience"), "All"),
                "internal": html_to_text(s.get("internalReplyMessage") or "").strip(),
                "external": html_to_text(s.get("externalReplyMessage") or "").strip(),
                "start": dt(s.get("scheduledStartDateTime")), "end": dt(s.get("scheduledEndDateTime"))}

    def set_oof(self, d: dict):
        import html as _html
        body = {"status": {"on": "alwaysEnabled", "scheduled": "scheduled"}.get(d["state"], "disabled"),
                "externalAudience": {"None": "none", "Known": "contactsOnly"}.get(d["audience"], "all"),
                "internalReplyMessage": _html.escape(d["internal"]).replace("\n", "<br>"),
                "externalReplyMessage": _html.escape(d["external"] or d["internal"]).replace("\n", "<br>")}
        if d["state"] == "scheduled":
            for key, v in (("scheduledStartDateTime", d["start"]), ("scheduledEndDateTime", d["end"])):
                body[key] = {"dateTime": v.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"}
        self._req("PATCH", "/me/mailboxSettings", json={"automaticRepliesSetting": body})

    def fetch_full_directory(self, progress=None) -> list[dict]:
        url, params, out = "/users", {"$top": "999",
                                      "$select": "displayName,mail,department,jobTitle,companyName,businessPhones,"
                                                 "mobilePhone"}, []
        headers = {"ConsistencyLevel": "eventual"}
        while url:
            data = self._req("GET", url, params=params, headers=headers).json()
            params = None
            for u in data.get("value", []):
                if u.get("mail"):
                    phones = u.get("businessPhones") or []
                    out.append({"name": u.get("displayName") or "", "email": u["mail"],
                                "department": u.get("department") or "", "title": u.get("jobTitle") or "",
                                "company": u.get("companyName") or "", "phone": phones[0] if phones else "",
                                "mobile": u.get("mobilePhone") or ""})
            if progress:
                progress(len(out))
            url = data.get("@odata.nextLink")
        return out

    def search_directory(self, term: str) -> list[dict]:
        t = term.replace('"', "")
        data = self._req("GET", "/users", headers={"ConsistencyLevel": "eventual"}, params={
            "$search": f'"displayName:{t}" OR "mail:{t}"', "$top": "40",
            "$select": "displayName,mail,department,jobTitle,companyName,businessPhones,mobilePhone"}).json()
        out = []
        for u in data.get("value", []):
            if not u.get("mail"):
                continue
            phones = u.get("businessPhones") or []
            out.append({"name": u.get("displayName") or "", "email": u["mail"],
                        "department": u.get("department") or "", "title": u.get("jobTitle") or "",
                        "company": u.get("companyName") or "", "phone": phones[0] if phones else "",
                        "mobile": u.get("mobilePhone") or ""})
        return out
