"""Kurumsal oturum açma ekranı (ilk açılışta ve kayıtlı kimlik bilgisi yoksa gösterilir)."""
from __future__ import annotations

import copy
import queue
import re
import threading
import tkinter as tk
from dataclasses import dataclass
from tkinter import messagebox, ttk

from ..backend_base import create_backend
from ..config import (ACCOUNT_TYPES, APP_NAME, PUBLIC_DOMAINS, AccountSettings, AppConfig, account_key,
                      clean_display_name, delete_password,
                      keyring_available, load_password, provider_for, save_password)
from ..utils import is_valid_email
from .theme import F, P, IconButton, LinkLabel, Tooltip, apply_theme, asset_path, icon


@dataclass
class LoginResult:
    password: str | None = None
    demo: bool = False


_URL_RE = re.compile(r"(https?://\S+|[\w.+-]+@[\w-]+(?:\.[\w-]+)+|(?:[\w-]+\.)+[a-z]{2,}(?:/\S*)?)", re.I)


def support_link(text: str) -> tuple[str, str, str | None]:
    """'BT Destek: destek.sirket.com' -> ('BT Destek:', 'destek.sirket.com', 'https://...')."""
    text = (text or "").strip()
    m = _URL_RE.search(text)
    if not m:
        return text, "", None
    target = m.group(1).rstrip(".,;)")
    shown = target.split("://", 1)[-1].rstrip("/")
    if "@" in target and "://" not in target:
        url = "mailto:" + target
    elif "://" in target:
        url = target
    else:
        url = "https://" + target
    return text[:m.start()].strip(), shown, url


def try_auto_login(cfg: AppConfig) -> LoginResult | None:
    """Kayıtlı kimlik bilgisi varsa giriş ekranını atla."""
    if not cfg.is_configured:
        return None
    a = cfg.account
    if a.account_type == "m365":
        try:
            backend = create_backend(cfg, None, lambda: None)
            return LoginResult() if backend.has_session() else None
        except Exception:
            return None
    if a.remember_password:
        pw = load_password(cfg.login_user)
        if pw:
            return LoginResult(password=pw)
    return None


class _LoginForm:
    """Giriş formu; bağımsız pencere (LoginWindow) ya da ana pencerenin üstünde modal (AddAccountDialog).
    mode: "login" (ilk giriş / oturum kapandı), "add" (yeni hesap ekle), "switch" (parolası kayıtlı olmayan
    hesaba geçiş). add / switch kiplerinde "Vazgeç" ile önceki hesaba dönülür."""
    modal = False

    def _init_form(self, cfg: AppConfig, message: str, mode: str):
        self.cfg = cfg
        self.mode = mode
        self._provider = None
        self.result: LoginResult | None = None
        self._q: queue.Queue = queue.Queue()
        self._busy = False
        self._poll_job = None
        self.title(f"{APP_NAME} — " + {"add": "Hesap Ekle", "switch": "Hesaba Geç"}.get(mode, "Oturum Aç"))
        self.resizable(False, False)
        self.configure(bg=P.surface)
        if not self.modal:
            self._build_brand_panel()
        self._build_form()
        self._load_values()
        if message:
            self._error(message)
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Return>", lambda e: self.submit())
        if mode != "login":
            self.bind("<Escape>", lambda e: self.destroy())
        self._poll_job = self.after(100, self._poll)

    def destroy(self):
        if self._poll_job:
            try:
                self.after_cancel(self._poll_job)
            except tk.TclError:
                pass
            self._poll_job = None
        super().destroy()

    # ------------------------------------------------------------------ sol panel
    def _build_brand_panel(self):
        c = self.cfg.company
        left = tk.Frame(self, bg=P.brand, width=400)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        inner = tk.Frame(left, bg=P.brand)
        inner.pack(fill="both", expand=True, padx=40, pady=44)

        self._logo_img = None
        logo_file = asset_path("company_logo.png")
        if logo_file is not None:
            try:
                self._logo_img = tk.PhotoImage(master=self, file=str(logo_file))
            except tk.TclError:
                self._logo_img = None
        if self._logo_img is not None:
            tk.Label(inner, image=self._logo_img, bg=P.brand, bd=0).pack(anchor="w", pady=(4, 0))
            tk.Frame(inner, bg=P.header_sub, height=1, width=48).pack(anchor="w", pady=(22, 0))
        elif c.company_name.strip():
            tk.Label(inner, text=c.company_name, bg=P.brand, fg="white", font=(F.semibold, 15)).pack(anchor="w")
        tk.Label(inner, text=APP_NAME, bg=P.brand, fg="white", font=(F.light, 28)).pack(anchor="w", pady=(14, 0))
        tk.Label(inner, text="Kurumsal e-posta, adres defteri ve\nşirket politikaları tek uygulamada.",
                 bg=P.brand, fg=P.header_sub, font=(F.ui, 10), justify="left").pack(anchor="w", pady=(10, 30))
        for ic, text in [("shield", "Şifreli bağlantı (TLS) ve Windows\nkimlik kasasında güvenli saklama"),
                         ("org", "Şirket dizini (GAL), adres defteri\nve dağıtım grupları"),
                         ("lock", "Gizlilik sınıflandırması, dış alıcı\nuyarısı ve denetim kaydı")]:
            row = tk.Frame(inner, bg=P.brand)
            row.pack(anchor="w", pady=7)
            tk.Label(row, text=icon(ic), bg=P.brand, fg="white",
                     font=(F.icon, 15) if F.icon else (F.ui, 13)).pack(side="left", anchor="n", padx=(0, 14))
            tk.Label(row, text=text, bg=P.brand, fg="white", font=(F.ui, 10), justify="left").pack(side="left")
        self._build_support(inner, c.it_support)

    def _build_support(self, parent, text: str):
        """Alt bilgi: 'BT Destek: adres' — adres tıklanabilir (web adresi tarayıcıda, e-posta posta uygulamasında)."""
        if not (text or "").strip():
            return
        box = tk.Frame(parent, bg=P.brand)
        box.pack(side="bottom", anchor="w", fill="x")
        tk.Frame(box, bg=P.header_sub, height=1).pack(fill="x", pady=(0, 12))
        prefix, shown, url = support_link(text)
        row = tk.Frame(box, bg=P.brand)
        row.pack(anchor="w")
        tk.Label(row, text=icon("help"), bg=P.brand, fg="white",
                 font=(F.icon, 11) if F.icon else (F.ui, 10)).pack(side="left", padx=(0, 8))
        if prefix:
            tk.Label(row, text=prefix, bg=P.brand, fg=P.header_sub, font=(F.ui, 9)).pack(side="left")
        if url:
            import webbrowser
            link = LinkLabel(row, shown, lambda: webbrowser.open(url), bg=P.brand, fg="white", font=(F.semibold, 9))
            link.pack(side="left", padx=(4, 0))
            Tooltip(link, url)

    # ------------------------------------------------------------------ form
    def _build_form(self):
        right = tk.Frame(self, bg=P.surface)
        right.pack(side="left", fill="both", expand=True)
        form = tk.Frame(right, bg=P.surface)
        form.place(relx=0.5, rely=0.47, anchor="center", width=430)
        self.form = form

        title, sub = {
            "add": ("Hesap ekleyin", "Kurumsal (Exchange / Microsoft 365) ya da Gmail, Yandex gibi bir hesap"),
            "switch": ("Hesaba geçin", "Bu hesabın parolası kayıtlı değil"),
        }.get(self.mode, ("Oturum açın", "Şirket e-posta hesabınızla devam edin"))
        tk.Label(form, text=title, bg=P.surface, fg=P.text, font=(F.semibold, 22)).pack(anchor="w")
        tk.Label(form, text=sub, bg=P.surface, fg=P.muted, font=(F.ui, 10)).pack(anchor="w", pady=(2, 18))

        # Hesap türü: segmentli seçim
        self.type_var = tk.StringVar(value="exchange")
        seg = tk.Frame(form, bg=P.border, padx=1, pady=1)
        seg.pack(fill="x", pady=(0, 16))
        self.seg_buttons = {}
        for key, label in ACCOUNT_TYPES.items():
            b = tk.Label(seg, text=label, font=(F.ui, 9), pady=7, cursor="hand2")
            b.pack(side="left", fill="x", expand=True, padx=(0 if key == "exchange" else 1, 0))
            b.bind("<Button-1>", lambda e, k=key: self._set_type(k))
            self.seg_buttons[key] = b

        self.email_var = tk.StringVar()
        self.pw_var = tk.StringVar()
        self.email_entry = self._field(form, "E-posta adresi", self.email_var)
        self.provider_lbl = tk.Label(form, text="", bg=P.info_bg, fg=P.brand_darker, font=(F.ui, 9),
                                     justify="left", anchor="w", wraplength=400, padx=12, pady=7)
        self.email_var.trace_add("write", lambda *_: self._detect_provider())
        self.pw_frame = tk.Frame(form, bg=P.surface)
        self.pw_frame.pack(fill="x")
        tk.Label(self.pw_frame, text="Parola", bg=P.surface, fg=P.text, font=(F.semibold, 9)).pack(anchor="w")
        row = tk.Frame(self.pw_frame, bg=P.surface)
        row.pack(fill="x", pady=(3, 12))
        self.pw_entry = ttk.Entry(row, textvariable=self.pw_var, show="•", font=(F.ui, 11))
        self.pw_entry.pack(side="left", fill="x", expand=True)
        self.eye = tk.Label(row, text=icon("view"), bg=P.surface, fg=P.muted, cursor="hand2",
                            font=(F.icon, 12) if F.icon else (F.ui, 10))
        self.eye.pack(side="left", padx=(8, 0))
        self.eye.bind("<Button-1>", self._toggle_pw)

        self.m365_info = tk.Label(form, text="Microsoft oturum açma sayfası tarayıcıda açılacaktır.\n"
                                             "Parolanızı ve çok faktörlü doğrulamayı orada girersiniz.",
                                  bg=P.info_bg, fg=P.brand_darker, font=(F.ui, 9), justify="left", anchor="w",
                                  padx=12, pady=8)

        self.remember_var = tk.BooleanVar(value=True)
        self.remember_cb = ttk.Checkbutton(form, text="Oturumumu hatırla (Windows Kimlik Bilgisi Yöneticisi)",
                                           variable=self.remember_var)
        self.remember_cb.pack(anchor="w", pady=(0, 8))
        if not keyring_available():
            self.remember_var.set(False)
            self.remember_cb.state(["disabled"])

        self.adv_link = LinkLabel(form, "Gelişmiş ayarlar  ▾", self._toggle_advanced, bg=P.surface)
        self.adv_link.pack(anchor="w", pady=(0, 6))
        self.adv = tk.Frame(form, bg=P.surface)
        self._adv_visible = False
        self._build_advanced()

        self.error_lbl = tk.Label(form, text="", bg=P.danger_bg, fg=P.danger_fg, font=(F.ui, 9), justify="left",
                                  anchor="w", wraplength=400, padx=10, pady=8)
        self._submit_text = "Hesabı ekle" if self.mode == "add" else "Oturum aç"
        self.submit_btn = IconButton(form, text=self._submit_text, variant="primary", command=self.submit,
                                     font=(F.semibold, 11), pady=9)
        self.submit_btn.pack(fill="x", pady=(12, 0))
        for p in self.submit_btn.parts:
            p.pack_configure(expand=True)
        self.progress = ttk.Progressbar(form, mode="indeterminate")
        self.status_lbl = tk.Label(form, text="", bg=P.surface, fg=P.muted, font=(F.ui, 9))
        self.status_lbl.pack(anchor="w", pady=(8, 0))

        bottom = self._bottom = tk.Frame(right, bg=P.surface)
        bottom.pack(side="bottom", fill="x", padx=30, pady=18)
        if self.mode != "login":
            LinkLabel(bottom, "Vazgeç" if self.modal else "←  Vazgeç ve önceki hesaba dön", self.destroy,
                      bg=P.surface, fg=P.muted).pack(side="left")
        tk.Label(bottom, text="Bağlantınız TLS ile şifrelenir", bg=P.surface, fg=P.subtle,
                 font=(F.ui, 8)).pack(side="right")

    def _field(self, parent, label, var, show=None):
        tk.Label(parent, text=label, bg=P.surface, fg=P.text, font=(F.semibold, 9)).pack(anchor="w")
        e = ttk.Entry(parent, textvariable=var, font=(F.ui, 11), show=show or "")
        e.pack(fill="x", pady=(3, 12))
        return e

    def _small_field(self, parent, row, label, var, width=28, show=None):
        tk.Label(parent, text=label, bg=P.surface, fg=P.muted, font=(F.ui, 9)).grid(row=row, column=0, sticky="w",
                                                                                    pady=3, padx=(0, 10))
        e = ttk.Entry(parent, textvariable=var, width=width, show=show or "")
        e.grid(row=row, column=1, columnspan=3, sticky="ew", pady=3)
        return e

    def _build_advanced(self):
        a = self.cfg.account
        self.v = {k: tk.StringVar(value=str(getattr(a, k))) for k in
                  ("ews_server", "username", "ews_auth", "m365_client_id", "m365_tenant", "imap_host", "imap_port",
                   "smtp_host", "smtp_port", "smtp_security")}
        self.ignore_ssl = tk.BooleanVar(value=a.ignore_ssl)
        self.imap_ssl = tk.BooleanVar(value=a.imap_ssl)

        self.adv_ex = tk.Frame(self.adv, bg=P.surface)
        self.adv_ex.columnconfigure(1, weight=1)
        self._small_field(self.adv_ex, 0, "Sunucu", self.v["ews_server"])
        tk.Label(self.adv_ex, text="Boş bırakılırsa otomatik bulunur (Autodiscover)", bg=P.surface, fg=P.subtle,
                 font=(F.ui, 8)).grid(row=1, column=1, sticky="w")
        self._small_field(self.adv_ex, 2, "Kullanıcı adı", self.v["username"])
        tk.Label(self.adv_ex, text="Boşsa e-posta kullanılır. Ör: SIRKET\\ad.soyad", bg=P.surface, fg=P.subtle,
                 font=(F.ui, 8)).grid(row=3, column=1, sticky="w")
        tk.Label(self.adv_ex, text="Kimlik doğrulama", bg=P.surface, fg=P.muted, font=(F.ui, 9)).grid(
            row=4, column=0, sticky="w", pady=3)
        ttk.Combobox(self.adv_ex, textvariable=self.v["ews_auth"], values=["Otomatik", "NTLM", "Basic"],
                     state="readonly", width=12).grid(row=4, column=1, sticky="w", pady=3)
        ttk.Checkbutton(self.adv_ex, text="Sertifika doğrulamasını atla (yalnızca iç CA)",
                        variable=self.ignore_ssl).grid(row=5, column=0, columnspan=3, sticky="w", pady=(4, 0))

        self.adv_m365 = tk.Frame(self.adv, bg=P.surface)
        self.adv_m365.columnconfigure(1, weight=1)
        self._small_field(self.adv_m365, 0, "Uygulama (Client) ID", self.v["m365_client_id"])
        self._small_field(self.adv_m365, 1, "Kiracı (Tenant) ID", self.v["m365_tenant"])
        tk.Label(self.adv_m365, text="Bu değerleri BT biriminiz Entra ID uygulama kaydından sağlar.",
                 bg=P.surface, fg=P.subtle, font=(F.ui, 8)).grid(row=2, column=1, sticky="w")

        self.adv_imap = tk.Frame(self.adv, bg=P.surface)
        self.adv_imap.columnconfigure(1, weight=1)
        self._small_field(self.adv_imap, 0, "IMAP sunucusu", self.v["imap_host"], width=22)
        ttk.Entry(self.adv_imap, textvariable=self.v["imap_port"], width=6).grid(row=0, column=4, padx=(6, 0))
        ttk.Checkbutton(self.adv_imap, text="SSL", variable=self.imap_ssl).grid(row=0, column=5, padx=(6, 0))
        self._small_field(self.adv_imap, 1, "SMTP sunucusu", self.v["smtp_host"], width=22)
        ttk.Entry(self.adv_imap, textvariable=self.v["smtp_port"], width=6).grid(row=1, column=4, padx=(6, 0))
        ttk.Combobox(self.adv_imap, textvariable=self.v["smtp_security"], values=["STARTTLS", "SSL", "NONE"],
                     width=9, state="readonly").grid(row=1, column=5, padx=(6, 0))
        self._small_field(self.adv_imap, 2, "Kullanıcı adı", self.v["username"], width=22)

    def _load_values(self):
        a = self.cfg.account
        self.email_var.set(a.email)
        self.remember_var.set(a.remember_password if a.email else keyring_available())
        self._set_type(a.account_type if a.account_type in ACCOUNT_TYPES else "exchange")
        if a.account_type == "m365" and not a.m365_client_id:
            self._toggle_advanced(True)
        if a.account_type == "imap" and not a.imap_host:
            self._toggle_advanced(True)
        (self.pw_entry if a.email else self.email_entry).focus_set()

    # ------------------------------------------------------------------ etkileşim
    def _detect_provider(self):
        """Gmail, Yandex, Outlook.com… adresinde IMAP/SMTP ayarlarını kendiliğinden doldurur."""
        prov = provider_for(self.email_var.get().strip())
        if prov is self._provider:
            return
        self._provider = prov
        a = self.cfg.account
        if a.email and self.email_var.get().strip().lower() == a.email.lower() and a.imap_host:
            return                                   # kayıtlı hesabın kendi ayarları korunur
        if prov is None:
            self.provider_lbl.pack_forget()
            return
        (ih, ip, ssl_), (sh, sp, sec) = prov["imap"], prov["smtp"]
        self.v["imap_host"].set(ih)
        self.v["imap_port"].set(str(ip))
        self.imap_ssl.set(ssl_)
        self.v["smtp_host"].set(sh)
        self.v["smtp_port"].set(str(sp))
        self.v["smtp_security"].set(sec)
        self.v["username"].set("")
        if self.type_var.get() != "imap":
            self._set_type("imap")
        self._toggle_advanced(False)
        self.provider_lbl.configure(text=f"{prov['label']} ayarları otomatik dolduruldu.\n{prov['hint']}")
        self.provider_lbl.pack(fill="x", pady=(0, 12), after=self.email_entry)

    def _set_type(self, key):
        self.type_var.set(key)
        for k, b in self.seg_buttons.items():
            sel = k == key
            b.configure(bg=P.brand if sel else P.surface, fg="white" if sel else P.text,
                        font=(F.semibold if sel else F.ui, 9))
        if key == "m365":
            self.pw_frame.pack_forget()
            self.m365_info.pack(fill="x", pady=(0, 12), before=self.remember_cb)
            self.submit_btn.set_text("Microsoft ile oturum aç") if hasattr(self, "submit_btn") else None
        else:
            self.m365_info.pack_forget()
            self.pw_frame.pack(fill="x", before=self.remember_cb)
            self.submit_btn.set_text(self._submit_text) if hasattr(self, "submit_btn") else None
        for k, frame in (("exchange", self.adv_ex), ("m365", self.adv_m365), ("imap", self.adv_imap)):
            frame.pack_forget()
            if k == key:
                frame.pack(fill="x")
        if key in ("m365", "imap") and not self._adv_visible:
            needs = (key == "m365" and not self.v["m365_client_id"].get()) or \
                    (key == "imap" and not self.v["imap_host"].get())
            if needs:
                self._toggle_advanced(True)

    def _toggle_advanced(self, show=None):
        self._adv_visible = (not self._adv_visible) if show is None else show
        if self._adv_visible:
            self.adv.pack(fill="x", pady=(0, 4), after=self.adv_link)
            self.adv_link.configure(text="Gelişmiş ayarlar  ▴")
        else:
            self.adv.pack_forget()
            self.adv_link.configure(text="Gelişmiş ayarlar  ▾")

    def _toggle_pw(self, _):
        hidden = self.pw_entry.cget("show") == "•"
        self.pw_entry.configure(show="" if hidden else "•")
        self.eye.configure(text=icon("hide" if hidden else "view"))

    def _error(self, text):
        if text:
            self.error_lbl.configure(text=f"{text}")
            self.error_lbl.pack(fill="x", pady=(8, 0), before=self.submit_btn)
        else:
            self.error_lbl.pack_forget()

    def _set_busy(self, busy, text=""):
        self._busy = busy
        self.submit_btn.set_enabled(not busy)
        self.status_lbl.configure(text=text)
        if busy:
            self.progress.pack(fill="x", pady=(10, 0), before=self.status_lbl)
            self.progress.start(10)
        else:
            self.progress.stop()
            self.progress.pack_forget()

    # ------------------------------------------------------------------ giriş
    def _apply_form(self) -> str | None:
        a = self.cfg.account
        email = self.email_var.get().strip()
        kind = self.type_var.get()
        if not is_valid_email(email):
            return "Geçerli bir e-posta adresi girin."
        if kind != "m365" and not self.pw_var.get():
            return "Parolanızı girin."
        if kind == "m365" and not self.v["m365_client_id"].get().strip():
            return "Microsoft 365 için Uygulama (Client) ID gerekli (Gelişmiş ayarlar)."
        if kind == "imap" and not (self.v["imap_host"].get().strip() and self.v["smtp_host"].get().strip()):
            return "IMAP ve SMTP sunucu adreslerini girin (Gelişmiş ayarlar)."
        if self.mode == "add":
            for other in self.cfg.other_accounts:
                if account_key(other) == f"{kind}:{email.lower()}":
                    return "Bu hesap zaten ekli. Geçmek için soldaki hesap listesinden seçin."
        if email.lower() != (a.email or "").lower() or kind != a.account_type:
            a.display_name = ""
        a.email, a.account_type = email, kind
        a.username = self.v["username"].get().strip()
        a.ews_server = self.v["ews_server"].get().strip()
        a.ews_auth = self.v["ews_auth"].get() or "Otomatik"
        a.ignore_ssl = bool(self.ignore_ssl.get())
        a.m365_client_id = self.v["m365_client_id"].get().strip()
        a.m365_tenant = self.v["m365_tenant"].get().strip() or "organizations"
        a.imap_host, a.smtp_host = self.v["imap_host"].get().strip(), self.v["smtp_host"].get().strip()
        a.imap_ssl, a.smtp_security = bool(self.imap_ssl.get()), self.v["smtp_security"].get() or "STARTTLS"
        try:
            a.imap_port, a.smtp_port = int(self.v["imap_port"].get()), int(self.v["smtp_port"].get())
        except ValueError:
            return "Port numaraları sayı olmalıdır."
        a.remember_password = bool(self.remember_var.get())
        prov = provider_for(email)
        if kind == "imap" and prov and a.imap_host == prov["imap"][0]:
            a.folder_map.update(prov["folders"])
        if kind == "m365":
            a.append_sent_to_server = False
        return None

    def submit(self):
        if self._busy:
            return
        err = self._apply_form()
        if err:
            self._error(err)
            return
        self._error("")
        kind = self.cfg.account.account_type
        if kind == "imap" and self.cfg.account.smtp_security == "NONE" and not messagebox.askyesno(
                "Şifresiz gönderim", "SMTP güvenliği 'NONE' seçili: parolanız ve gönderdiğiniz iletiler ağda "
                "şifresiz iletilir ve başkalarınca okunabilir.\n\nYine de bağlanılsın mı?",
                icon="warning", default="no", parent=self):
            return
        password = self.pw_var.get()
        backend = create_backend(self.cfg, None, lambda: password)
        self._set_busy(True, {"exchange": "Exchange sunucusu aranıyor ve kimlik doğrulanıyor...",
                              "m365": "Tarayıcıda Microsoft oturum açma sayfası açılıyor...",
                              "imap": "Sunucuya bağlanılıyor..."}[kind])

        def work():
            try:
                if kind == "m365":
                    backend.sign_in_interactive()
                    self._q.put(("status", "Hesap bilgileri alınıyor..."))
                info = backend.verify()
                self._q.put(("ok", (info, password)))
            except Exception as e:  # noqa: BLE001
                self._q.put(("error", str(e)))
        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        try:
            while True:
                kind, payload = self._q.get_nowait()
                if kind == "status":
                    self.status_lbl.configure(text=payload)
                elif kind == "error":
                    self._set_busy(False)
                    self._error(payload)
                elif kind == "ok":
                    self._poll_job = None
                    self._success(*payload)
                    return
        except queue.Empty:
            pass
        self._poll_job = None
        try:
            if self.winfo_exists():
                self._poll_job = self.after(120, self._poll)
        except tk.TclError:
            pass

    def _success(self, info: dict, password: str):
        a = self.cfg.account
        if clean_display_name(info.get("display_name")) and not a.display_name:
            a.display_name = clean_display_name(info["display_name"])
        for key in ("title", "phone", "department", "mobile"):
            if info.get(key) and not getattr(a, key):
                setattr(a, key, info[key])
        if a.account_type == "exchange" and not a.ews_server and info.get("endpoint"):
            a.ews_server = info["endpoint"]  # sonraki girişlerde Autodiscover'ı atla
        dom = a.email.rsplit("@", 1)[-1].lower()
        doms = self.cfg.company.internal_domains
        if dom not in doms and dom not in PUBLIC_DOMAINS:      # gmail.com vb. "şirket içi" sayılmaz
            if doms in (["sirketim.com.tr"], []):
                self.cfg.company.internal_domains = [dom]
            else:
                doms.append(dom)
        if a.account_type != "m365":
            if a.remember_password:
                save_password(self.cfg.login_user, password)
            else:
                delete_password(self.cfg.login_user)
        self.cfg.save()
        self.result = LoginResult(password=password if a.account_type != "m365" else None)
        self.destroy()
        self._finished(a)

    def _finished(self, account):
        pass

    def demo(self):
        self.result = LoginResult(demo=True)
        self.destroy()


class LoginWindow(_LoginForm, tk.Tk):
    def __init__(self, cfg: AppConfig, message: str = "", mode: str = "login"):
        tk.Tk.__init__(self)
        apply_theme(self, cfg.company.brand_color)
        w, h = 980, 640
        self.geometry(f"{w}x{h}+{(self.winfo_screenwidth() - w) // 2}+{(self.winfo_screenheight() - h) // 3}")
        self._init_form(cfg, message, mode)


class AddAccountDialog(_LoginForm, tk.Toplevel):
    """Ana pencere açık kalırken üstünde modal "Hesap ekle". Yapılandırma dosyasına yazmaz: başarılı girişte
    on_done(hesap, parola) çağrılır, kaydı ana pencere yapar (etkin hesap değişmez)."""
    modal = True

    def __init__(self, master, cfg: AppConfig, on_done):
        tk.Toplevel.__init__(self, master)
        self.withdraw()
        self.on_done = on_done
        view = copy.copy(cfg)                       # company paylaşılır (iç alan adları güncellenir)
        view.account = AccountSettings()
        view.other_accounts = list(cfg.all_accounts())   # yinelenen hesap denetimi için
        view.save = lambda: None
        self.transient(master)
        self._init_form(view, "", "add")
        self._dlg_w = 520
        master.update_idletasks()
        h = self._fit_height()
        x = master.winfo_rootx() + max(0, (master.winfo_width() - self._dlg_w) // 2)
        y = master.winfo_rooty() + max(0, (master.winfo_height() - h) // 3)
        self.geometry(f"{self._dlg_w}x{h}+{max(0, x)}+{max(0, y)}")
        self.form.bind("<Configure>", lambda e: self._refit())    # gelişmiş ayarlar / hata satırı açılınca
        self.deiconify()
        self.lift()
        try:
            self.grab_set()
        except tk.TclError:
            pass
        self.email_entry.focus_set()

    def _fit_height(self) -> int:
        """Form yerleşimle (place) konumlandığı için pencere yüksekliği içeriğe göre elle ayarlanır."""
        self.update_idletasks()
        need = self.form.winfo_reqheight() + self._bottom.winfo_reqheight() + 120
        return max(560, min(need, self.winfo_screenheight() - 80))

    def _refit(self):
        h = self._fit_height()
        if abs(h - self.winfo_height()) > 4:
            top = self.winfo_y()
            if top + h > self.winfo_screenheight() - 50:          # ekrandan taşmasın
                top = max(0, self.winfo_screenheight() - 50 - h)
            self.geometry(f"{self._dlg_w}x{h}+{self.winfo_x()}+{top}")

    def _finished(self, account):
        self.on_done(account, self.result.password if self.result else None)


def run_login(cfg: AppConfig, message: str = "", mode: str = "login") -> LoginResult | None:
    win = LoginWindow(cfg, message, mode)
    win.mainloop()
    return win.result
