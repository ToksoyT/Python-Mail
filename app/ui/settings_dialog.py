"""Profil, şirket politikası, imza ve görünüm ayarları.

Güvenlik: sunucu / bağlantı bilgileri (sunucu adresleri, kimlik doğrulama, sertifika, Microsoft 365 uygulama
kimlikleri, IMAP klasör eşlemesi) burada GÖSTERİLMEZ ve DEĞİŞTİRİLEMEZ; yalnızca giriş ekranında belirlenir."""
from __future__ import annotations

import re
import tkinter as tk
from tkinter import colorchooser, messagebox, ttk

from ..signatures import DEFAULT_ORDER as SIG_DEFAULT_ORDER
from ..config import ACCOUNT_TYPES, AppConfig, delete_password, keyring_available
from .theme import F, P, IconButton, hline, icon, style_toplevel
from .widgets import center_window

class SettingsDialog(tk.Toplevel):
    def __init__(self, app, cfg: AppConfig, demo: bool = False):
        super().__init__(app)
        style_toplevel(self)
        self.app = app
        self.cfg = cfg
        self.demo = demo
        self.saved = False
        self.title("Ayarlar")
        self.transient(app)
        center_window(self, app, 940, 760)
        self.v: dict[str, tk.Variable] = {}

        head = tk.Frame(self, bg=P.surface)
        head.pack(fill="x", padx=22, pady=(18, 8))
        tk.Label(head, text=icon("settings"), bg=P.surface, fg=P.brand, font=(F.icon or F.ui, 18)).pack(side="left")
        tk.Label(head, text="Ayarlar", bg=P.surface, fg=P.text, font=(F.semibold, 16)).pack(side="left", padx=10)

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=14)
        nb.add(self._account_tab(nb), text="Profil")
        nb.add(self._company_tab(nb), text="Şirket Politikaları")
        nb.add(self._signature_tab(nb), text="İmza ve Yasal Uyarı")
        nb.add(self._appearance_tab(nb), text="Görünüm")
        nb.add(self._notify_tab(nb), text="Bildirimler")
        self._wire_sig_preview()

        hline(self, pady=(8, 0))
        btns = tk.Frame(self, bg=P.surface)
        btns.pack(fill="x", padx=16, pady=10)
        IconButton(btns, "Kaydet", None, self.save, variant="primary").pack(side="right")
        IconButton(btns, "İptal", None, self.destroy).pack(side="right", padx=8)
        self.grab_set()

    # ---------------------------------------------------------------- yardımcılar
    def _var(self, key, value):
        var = tk.BooleanVar(value=value) if isinstance(value, bool) else \
            tk.StringVar(value="" if value is None else str(value))
        self.v[key] = var
        return var

    def _row(self, parent, row, label, key, value, width=40, col=1, **kw):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 12))
        e = ttk.Entry(parent, textvariable=self._var(key, value), width=width, **kw)
        e.grid(row=row, column=col, sticky="w", pady=4)
        return e

    def _section(self, parent, row, text):
        ttk.Label(parent, text=text, style="Section.TLabel").grid(row=row, column=0, columnspan=4, sticky="w",
                                                                   pady=(14, 4))

    # ---------------------------------------------------------------- sekmeler
    def _account_tab(self, nb):
        a = self.cfg.account
        f = ttk.Frame(nb, padding=18)
        r = 0
        self._section(f, r, "Hesap")
        r += 1
        for label, value in (("E-posta adresi", a.email or "(demo)"),
                             ("Hesap türü", ACCOUNT_TYPES.get(a.account_type, a.account_type) if a.email else "Demo")):
            ttk.Label(f, text=label).grid(row=r, column=0, sticky="w", pady=4, padx=(0, 12))
            ttk.Label(f, text=value, font=(F.semibold, 10)).grid(row=r, column=1, sticky="w")
            r += 1
        self._section(f, r, "Kimlik")
        r += 1
        for label, key, val in [("Görünen ad", "display_name", a.display_name), ("Ünvan", "title", a.title),
                                ("Telefon", "phone", a.phone)]:
            self._row(f, r, label, key, val)
            r += 1
        cb2 = ttk.Checkbutton(f, text="Oturumumu hatırla (Windows Kimlik Bilgisi Yöneticisi)",
                              variable=self._var("remember_password", a.remember_password))
        cb2.grid(row=r, column=0, columnspan=3, sticky="w", pady=(10, 0))
        if not keyring_available():
            cb2.state(["disabled"])
        r += 1
        ttk.Label(f, text="Sunucu ve bağlantı ayarları güvenlik nedeniyle burada gösterilmez ve değiştirilemez. "
                          "Bir değişiklik gerekiyorsa Bilgi Teknolojileri birimine başvurun.",
                  style="Muted.TLabel", wraplength=640, justify="left").grid(
            row=r, column=0, columnspan=4, sticky="w", pady=(18, 0))
        return f

    def _company_tab(self, nb):
        c = self.cfg.company
        f = ttk.Frame(nb, padding=18)
        r = 0
        self._row(f, r, "Şirket adı", "company_name", c.company_name)
        r += 1
        self._row(f, r, "Şirket içi alan adları", "internal_domains", ", ".join(c.internal_domains), width=50)
        r += 1
        ttk.Label(f, text="Virgülle ayırın, ör: sirketim.com.tr, sirketim.com", style="Muted.TLabel").grid(
            row=r, column=1, sticky="w")
        r += 1
        self._section(f, r, "Güvenlik ve uyumluluk")
        r += 1
        for key, label, val in [
            ("warn_external", "Dış alıcılara gönderirken onay iste", c.warn_external),
            ("show_external_banner", "Dış göndericiden gelen iletilerde uyarı bandı göster", c.show_external_banner),
            ("block_confidential_external", "'Gizli' / 'Çok Gizli' iletilerin şirket dışına gönderimini engelle",
             c.block_confidential_external),
            ("forgotten_attachment_check", "Unutulan ek kontrolü", c.forgotten_attachment_check),
            ("add_disclaimer_external", "Dış alıcılı iletilere yasal uyarı metni ekle", c.add_disclaimer_external),
            ("search_attachment_content", "Ek içeriklerinde ara (Word, Excel, PowerPoint, PDF, metin dosyaları)",
             c.search_attachment_content),
        ]:
            ttk.Checkbutton(f, text=label, variable=self._var(key, val)).grid(row=r, column=0, columnspan=3,
                                                                             sticky="w", pady=3)
            r += 1
        self._section(f, r, "Sınırlar ve eşitleme")
        r += 1
        self._row(f, r, "Maks. ek boyutu (MB)", "max_attachment_mb", c.max_attachment_mb, width=8)
        r += 1
        self._row(f, r, "Otomatik eşitleme (dk, 0=kapalı)", "auto_sync_minutes", c.auto_sync_minutes, width=8)
        r += 1
        self._row(f, r, "Klasör başına indirilecek ileti", "initial_sync_limit", c.initial_sync_limit, width=8)
        r += 1
        self._row(f, r, "Engellenen ek uzantıları", "blocked_extensions", " ".join(c.blocked_extensions), width=60)
        return f

    def _shared_var(self, key, value):
        """Profil / Şirket sekmesiyle aynı alan: tek değişken, iki yerde birden güncel kalır."""
        return self.v[key] if key in self.v else self._var(key, value)

    def _signature_tab(self, nb):
        from .. import signatures as S
        from .htmlview import HtmlView
        S.ensure(self.cfg)
        c = self.cfg.company
        raw = S.raw_from_cfg(self.cfg)
        f = ttk.Frame(nb, padding=(18, 14))
        top = ttk.Frame(f)
        top.pack(fill="both", expand=True)
        top.columnconfigure(1, weight=1)
        top.rowconfigure(0, weight=1)

        # ---- sol: imza bilgileri (elle yazılan değerler imzada anında kullanılır; sıra sürükleyerek değişir)
        from .sig_fields import FieldList
        left = ttk.Frame(top)
        left.grid(row=0, column=0, sticky="nsw", padx=(0, 18))
        ttk.Label(left, text="İmza bilgileriniz ve alan sırası", style="Section.TLabel").pack(anchor="w")
        ttk.Label(left, text="Yazdıklarınız tüm imzalarınızda kullanılır. Satırı ≡ tutamacından sürükleyerek\n"
                             "imzadaki sırasını değiştirin (sağ tık: taşı / gizle). Boş alan imzada görünmez.",
                  style="Muted.TLabel", justify="left").pack(anchor="w", pady=(0, 8))
        self.sig_keys = [k for k, _l, _w in S.PROFILE_FIELDS]
        fvars = {key: self._shared_var(key, raw.get(key, "")) for key in self.sig_keys}
        order, hidden = S.layout_of(self.cfg)
        self.sig_saved_lbl = ttk.Label(left, text="İmza bilgileri ve sıra otomatik kaydedilir.",
                                       style="Muted.TLabel")
        self.sig_saved_lbl.pack(side="bottom", anchor="w", pady=(2, 0))
        self.sig_name_hint = ttk.Label(left, text="", style="Muted.TLabel")
        self.sig_name_hint.pack(side="bottom", anchor="w", pady=(4, 0))
        self.flist = FieldList(left, fvars, raw.get("email", ""), order, hidden,
                               on_change=self._sig_changed, bg=P.surface)
        self.flist.pack(fill="both", expand=True)

        # ---- sağ: canlı önizleme
        right = ttk.Frame(top)
        right.grid(row=0, column=1, sticky="nsew")
        hdr = ttk.Frame(right)
        hdr.pack(fill="x")
        ttk.Label(hdr, text="Önizleme", style="Section.TLabel").pack(side="left")
        self.prev_sig = tk.StringVar()
        self.cb_prev = ttk.Combobox(hdr, textvariable=self.prev_sig, state="readonly", width=18)
        self.cb_prev.pack(side="right")
        ttk.Label(hdr, text="İmza:", style="Muted.TLabel").pack(side="right", padx=(0, 6))
        self.cb_prev.bind("<<ComboboxSelected>>", lambda e: self._render_sig_preview())
        card = tk.Frame(right, bg="#FFFFFF", highlightthickness=1, highlightbackground=P.border)
        card.pack(fill="both", expand=True, pady=(6, 0))
        self.sig_prev = HtmlView(card, height=14, width=30)
        self.sig_prev.pack(fill="both", expand=True)

        # ---- varsayılan imzalar + düzenleyici
        ttk.Label(f, text="Varsayılan imzalar", style="Section.TLabel").pack(anchor="w", pady=(14, 2))
        row = ttk.Frame(f)
        row.pack(fill="x")
        self.def_new, self.def_reply = tk.StringVar(), tk.StringVar()
        ttk.Label(row, text="Yeni iletiler:").pack(side="left")
        self.cb_def_new = ttk.Combobox(row, textvariable=self.def_new, state="readonly", width=18)
        self.cb_def_new.pack(side="left", padx=(6, 16))
        ttk.Label(row, text="Yanıtlar / iletmeler:").pack(side="left")
        self.cb_def_reply = ttk.Combobox(row, textvariable=self.def_reply, state="readonly", width=18)
        self.cb_def_reply.pack(side="left", padx=6)
        IconButton(row, "İmzaları ve tasarımı düzenle...", "signature", self._edit_signatures,
                   variant="primary").pack(side="right")
        self.sig_summary = ttk.Label(f, text="", style="Muted.TLabel")
        self.sig_summary.pack(anchor="w", pady=(4, 0))
        self._fill_sig_combos()

        # ---- yasal uyarı
        ttk.Label(f, text="Dış alıcılar için yasal uyarı", style="Section.TLabel").pack(anchor="w", pady=(14, 0))
        ttk.Label(f, text="Şirket dışına giden iletilerin sonuna eklenir. {company} şirket adıyla değiştirilir.",
                  style="Muted.TLabel").pack(anchor="w")
        self.disc_text = tk.Text(f, height=4, font=("Calibri", 10), relief="solid", bd=1, highlightthickness=0,
                                 padx=8, pady=6, wrap="word")
        self.disc_text.pack(fill="x", pady=4)
        self.disc_text.insert("1.0", c.external_disclaimer)
        return f

    NONE_SIG = "(İmza yok)"

    def _fill_sig_combos(self):
        sg = self.cfg.signatures
        names = [it["name"] for it in sg.items]
        by_id = {it["id"]: it["name"] for it in sg.items}
        for cb, var, sid in ((self.cb_def_new, self.def_new, sg.default_new),
                             (self.cb_def_reply, self.def_reply, sg.default_reply)):
            cb.configure(values=[self.NONE_SIG] + names)
            var.set(by_id.get(sid, self.NONE_SIG))
        self.cb_prev.configure(values=names)
        if self.prev_sig.get() not in names:
            self.prev_sig.set(by_id.get(sg.default_new) or (names[0] if names else ""))
        self.sig_summary.configure(text=f"{len(names)} imza kayıtlı. Şablon, logo, düz metin / HTML sürümü ve "
                                        "yeni imza için 'İmzaları ve tasarımı düzenle...'.")

    def _sig_id(self, name):
        return next((it["id"] for it in self.cfg.signatures.items if it["name"] == name), "")

    def _sig_raw(self) -> dict:
        from .. import signatures as S
        raw = S.raw_from_cfg(self.cfg)
        raw.update({k: self.v[k].get() for k in self.sig_keys if k in self.v})
        if "brand_color" in self.v and re.fullmatch(r"#[0-9A-Fa-f]{6}", self.v["brand_color"].get().strip()):
            raw["brand_color"] = self.v["brand_color"].get().strip()
        return raw

    def _wire_sig_preview(self):
        self._sig_job = None
        self._sig_save_job = None
        for k in self.sig_keys:
            if k in self.v:
                self.v[k].trace_add("write", lambda *_: self._sig_changed())
        if "brand_color" in self.v:
            self.v["brand_color"].trace_add("write", lambda *_: self._schedule_sig_preview())
        for cb in (self.cb_def_new, self.cb_def_reply):
            cb.bind("<<ComboboxSelected>>", lambda e: self._sig_changed())
        self._render_sig_preview()

    def _sig_changed(self):
        """İmza bilgisi / sırası / varsayılan imza değişti: önizleme anında, kayıt kısa bir beklemeyle."""
        self._schedule_sig_preview()
        if getattr(self, "_sig_save_job", None):
            self.after_cancel(self._sig_save_job)
        self._sig_save_job = self.after(600, self._autosave_sig)

    def _autosave_sig(self):
        """İmza bilgileri Ayarlar'ın Kaydet'ini beklemeden yazılır (pencere İptal / X ile kapansa da kalır)."""
        from .. import signatures as S
        import time
        self._sig_save_job = None
        if not self.winfo_exists():
            return
        S.apply_raw(self.cfg, {k: self.v[k].get() for k in self.sig_keys if k in self.v})
        sg = self.cfg.signatures
        sg.field_order = [] if self.flist.order == SIG_DEFAULT_ORDER else list(self.flist.order)
        sg.hidden_fields = list(self.flist.hidden)
        sg.default_new, sg.default_reply = self._sig_id(self.def_new.get()), self._sig_id(self.def_reply.get())
        try:
            self.cfg.save()
        except OSError as e:
            self.sig_saved_lbl.configure(text=f"Kaydedilemedi: {e}")
            return
        self.sig_saved_lbl.configure(text=f"✓ Otomatik kaydedildi  {time.strftime('%H:%M:%S')}")

    def _schedule_sig_preview(self):
        if self._sig_job:
            self.after_cancel(self._sig_job)
        self._sig_job = self.after(200, self._render_sig_preview)

    def _render_sig_preview(self):
        from .. import signatures as S
        self._sig_job = None
        if not self.winfo_exists():
            return
        raw = self._sig_raw()
        vals = S.build_values(raw)
        hint = "" if (raw.get("display_name") or "").strip() else \
            (f"Ad boşsa imzada '{vals['name']}' yazılır." if vals["name"] else "")
        self.sig_name_hint.configure(text=hint)
        sig = S.get(self.cfg, self._sig_id(self.prev_sig.get()))
        if not sig:
            self.sig_prev.set_html("<i style='color:#8A8886'>Henüz imza yok — 'İmzaları ve tasarımı düzenle...' "
                                   "ile oluşturun.</i>")
            return
        out = S.rendered(self.cfg, sig, raw, self.flist.order, self.flist.hidden)[1]
        imgs = {}
        for cid in (sig.get("images") or {}):
            got = S.image_bytes(sig, cid)
            if got:
                imgs[cid] = got[0]
        self.sig_prev.set_html(out or "<i>(boş imza)</i>", imgs, prefix="İleti metni burada yer alır…")

    def _set_sig_fields(self, raw: dict, order=None, hidden=None):
        for k in self.sig_keys:
            if k in raw and k in self.v:
                self.v[k].set(raw[k])
        if order is not None:
            self.flist.set_order(order, hidden)
        self._sig_changed()

    def _edit_signatures(self):
        from .signature_editor import SignatureEditor
        sg = self.cfg.signatures                 # buradaki varsayılan seçimleri düzenleyici de görsün
        sg.default_new, sg.default_reply = self._sig_id(self.def_new.get()), self._sig_id(self.def_reply.get())

        def saved():
            if self.winfo_exists():
                self._fill_sig_combos()
                self._render_sig_preview()
        SignatureEditor(self.app, parent=self, cfg=self.cfg, select_id=self._sig_id(self.prev_sig.get()) or None,
                        fields=self._sig_raw(), order=list(self.flist.order), hidden=list(self.flist.hidden),
                        on_fields=self._set_sig_fields, on_saved=saved)

    def _appearance_tab(self, nb):
        c = self.cfg.company
        f = ttk.Frame(nb, padding=18)
        ttk.Label(f, text="Kurumsal renk").grid(row=0, column=0, sticky="w", pady=4, padx=(0, 12))
        self._var("brand_color", c.brand_color)
        self.swatch = tk.Label(f, width=4, bg=c.brand_color, relief="flat")
        self.swatch.grid(row=0, column=1, sticky="w")
        ttk.Entry(f, textvariable=self.v["brand_color"], width=10).grid(row=0, column=2, sticky="w", padx=8)
        ttk.Button(f, text="Renk seç...", command=self._pick_color).grid(row=0, column=3, sticky="w")
        presets = tk.Frame(f, bg=P.surface)
        presets.grid(row=1, column=1, columnspan=3, sticky="w", pady=8)
        for col in ("#0F6CBD", "#1F3864", "#00695C", "#8E1B3B", "#5C2D91", "#C55A11", "#2B2B2B"):
            s = tk.Label(presets, bg=col, width=3, cursor="hand2")
            s.pack(side="left", padx=3)
            s.bind("<Button-1>", lambda e, c_=col: self._set_color(c_))
        self._row(f, 2, "BT destek bilgisi", "it_support", c.it_support, width=50)
        u = self.cfg.ui
        self._section(f, 3, "Tema ve okuma")
        ttk.Label(f, text="Tema").grid(row=4, column=0, sticky="w", pady=4, padx=(0, 12))
        self.theme_var = tk.StringVar(value="Koyu" if u.theme == "dark" else "Açık")
        ttk.Combobox(f, textvariable=self.theme_var, values=["Açık", "Koyu"], state="readonly", width=12).grid(
            row=4, column=1, columnspan=2, sticky="w")
        opts = [("show_preview", "İleti listesinde önizleme satırını göster (kapalıysa sıkışık görünüm)", u.show_preview),
                ("security_warnings", "Kimlik avı uyarıları (taklit alan adı, yanıltıcı bağlantı, ilk kez yazan)",
                 u.security_warnings)]
        for i, (key, text, val) in enumerate(opts):
            ttk.Checkbutton(f, text=text, variable=self._var(key, bool(val))).grid(
                row=5 + i, column=0, columnspan=4, sticky="w", pady=2)
        self._section(f, 9, "Gönderim")
        ttk.Label(f, text="Gönderimi geri alma süresi").grid(row=10, column=0, sticky="w", pady=4, padx=(0, 12))
        self.undo_var = tk.StringVar(value={0: "Kapalı"}.get(u.undo_send_seconds, f"{u.undo_send_seconds} sn"))
        ttk.Combobox(f, textvariable=self.undo_var, values=["Kapalı", "5 sn", "10 sn", "20 sn", "30 sn"],
                     state="readonly", width=12).grid(row=10, column=1, columnspan=2, sticky="w")
        ttk.Label(f, text="Tema, renk ve liste görünümü değişiklikleri kaydedince hemen uygulanır.",
                  style="Muted.TLabel").grid(row=11, column=0, columnspan=4, sticky="w", pady=(14, 0))
        return f

    def _notify_tab(self, nb):
        from .notify import SOUND_LABELS, SOUNDS
        u = self.cfg.ui
        f = ttk.Frame(nb, padding=18)
        f.columnconfigure(3, weight=1)
        self._section(f, 0, "Yeni e-posta geldiğinde")
        r = 1

        def check(key, text, val, row, col=0, span=1):
            cb = ttk.Checkbutton(f, text=text, variable=self._var(key, bool(val)))
            cb.grid(row=row, column=col, columnspan=span, sticky="w", pady=5)
            return cb

        # ekran ortası uyarısı
        check("notify_center", "Ekranın ortasında yanıp sönen e-posta simgesi göster", u.notify_center, r, span=4)
        r += 1
        box = tk.Frame(f, bg=P.surface)
        box.grid(row=r, column=0, columnspan=4, sticky="w", padx=(24, 0), pady=(0, 2))
        ttk.Label(box, text="Süre").pack(side="left")
        self.center_secs = tk.StringVar(value=f"{min(5, max(3, int(u.notify_center_seconds or 4)))} sn")
        ttk.Combobox(box, textvariable=self.center_secs, values=["3 sn", "4 sn", "5 sn"], state="readonly",
                     width=6).pack(side="left", padx=(6, 10))
        ttk.Button(box, text="Önizle", command=self._preview_center).pack(side="left")
        r += 1
        ttk.Label(f, text="Odağı almaz: yazdığınız yere klavye gitmeye devam eder. Tıklayınca iletiyi açar; "
                          "fare üzerindeyken kapanmaz.", style="Muted.TLabel").grid(
            row=r, column=0, columnspan=4, sticky="w", padx=(24, 0))
        r += 1

        # ses
        check("notify_sound", "Sesli bildirim", u.notify_sound, r, span=4)
        r += 1
        box = tk.Frame(f, bg=P.surface)
        box.grid(row=r, column=0, columnspan=4, sticky="w", padx=(24, 0), pady=(0, 2))
        ttk.Label(box, text="Ses").pack(side="left")
        self.sound_var = tk.StringVar(value=SOUND_LABELS.get(u.notify_sound_name, SOUND_LABELS["chime"]))
        self._sound_keys = {label: key for key, label, _ in SOUNDS}
        cb = ttk.Combobox(box, textvariable=self.sound_var, values=[label for _, label, _ in SOUNDS],
                          state="readonly", width=26)
        cb.pack(side="left", padx=(6, 10))
        cb.bind("<<ComboboxSelected>>", lambda e: self._sound_changed())
        ttk.Button(box, text="\u25B6  Dinle", command=self._test_sound).pack(side="left")
        r += 1
        self._var("notify_sound_file", u.notify_sound_file)
        self.sound_file_row = tk.Frame(f, bg=P.surface)
        self.sound_file_row.grid(row=r, column=0, columnspan=4, sticky="w", padx=(24, 0), pady=(4, 6))
        ttk.Entry(self.sound_file_row, textvariable=self.v["notify_sound_file"], width=58).pack(side="left")
        ttk.Button(self.sound_file_row, text="Gözat...", command=self._pick_sound).pack(side="left", padx=8)
        r += 1
        self._sound_changed()

        # diğerleri
        check("desktop_notifications", "Masaüstü bildirim kartı göster (sağ altta gönderen, konu ve hızlı "
                                        "işlemler)", u.desktop_notifications, r, span=4)
        r += 1
        check("notify_taskbar", "Uygulama arka plandayken görev çubuğu simgesini yanıp söndür",
              u.notify_taskbar, r, span=4)
        r += 1
        check("notify_other_accounts", "Diğer hesaplarıma gelen iletilerde de uyar (ses ve ekran ortası)",
              u.notify_other_accounts, r, span=4)
        r += 1
        ttk.Label(f, text="Uyarılar Gelen Kutusu'na düşen okunmamış iletiler için verilir; kurallarla başka "
                          "klasöre taşınanlar ve ilk eşitlemede inen eski iletiler için uyarı verilmez.",
                  style="Muted.TLabel", wraplength=820, justify="left").grid(
            row=r, column=0, columnspan=4, sticky="w", pady=(18, 0))
        return f

    def _center_seconds(self) -> int:
        v = self.center_secs.get().split()[0]
        return int(v) if v.isdigit() else 4

    def _sound_key(self) -> str:
        return self._sound_keys.get(self.sound_var.get(), "chime")

    def _sound_changed(self):
        if self._sound_key() == "custom":
            self.sound_file_row.grid()
        else:
            self.sound_file_row.grid_remove()

    def _pick_sound(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(parent=self, title="Bildirim sesi seçin",
                                          filetypes=[("Ses dosyası (WAV)", "*.wav")])
        if path:
            self.v["notify_sound_file"].set(path)
            self._test_sound()

    def _test_sound(self):
        from .notify import play_sound
        play_sound(self._sound_key(), self.v["notify_sound_file"].get().strip(), force=True)

    def _preview_center(self):
        from .notify import CenterMailAlert
        a = CenterMailAlert(self.app, self._center_seconds())
        a.show(1, "Ayşe Yılmaz", "Örnek bildirim: toplantı notları")

    def _pick_color(self):
        color = colorchooser.askcolor(self.v["brand_color"].get(), parent=self)[1]
        if color:
            self._set_color(color)

    def _set_color(self, color):
        self.v["brand_color"].set(color.upper())
        self.swatch.configure(bg=color)

    # ---------------------------------------------------------------- eylemler
    def _apply_to(self, cfg: AppConfig) -> str | None:
        g = lambda k: self.v[k].get()  # noqa: E731
        try:
            max_mb, sync_min, limit = int(g("max_attachment_mb")), int(g("auto_sync_minutes")), \
                int(g("initial_sync_limit"))
        except ValueError:
            return "Sayısal alanlar tam sayı olmalıdır."
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", g("brand_color").strip()):
            return "Kurumsal renk #RRGGBB biçiminde olmalıdır."
        a = cfg.account
        for k in ("display_name", "title", "phone", "department", "mobile", "website", "address"):
            setattr(a, k, g(k).strip())
        a.remember_password = bool(g("remember_password"))
        # Sunucu / bağlantı alanlarına (tür, sunucu, kullanıcı adı, kimlik doğrulama, SSL, klasör eşleme) dokunulmaz.
        c = cfg.company
        c.company_name = g("company_name").strip()
        c.internal_domains = [d.strip().lower().lstrip("@") for d in g("internal_domains").replace(";", ",").split(",")
                              if d.strip()]
        for k in ("warn_external", "show_external_banner", "block_confidential_external",
                  "forgotten_attachment_check", "add_disclaimer_external", "search_attachment_content"):
            setattr(c, k, bool(g(k)))
        c.max_attachment_mb, c.auto_sync_minutes, c.initial_sync_limit = max(1, max_mb), max(0, sync_min), \
            max(10, limit)
        c.blocked_extensions = [("." + e.strip().lstrip(".")).lower()
                                for e in g("blocked_extensions").replace(",", " ").split() if e.strip()]
        c.external_disclaimer = self.disc_text.get("1.0", "end-1c").strip()
        sg = cfg.signatures
        sg.default_new, sg.default_reply = self._sig_id(self.def_new.get()), self._sig_id(self.def_reply.get())
        sg.field_order = [] if self.flist.order == SIG_DEFAULT_ORDER else list(self.flist.order)
        sg.hidden_fields = list(self.flist.hidden)
        c.brand_color = g("brand_color").strip().upper()
        c.it_support = g("it_support").strip()
        u = cfg.ui
        u.theme = "dark" if self.theme_var.get() == "Koyu" else "light"
        for k in ("show_preview", "security_warnings", "desktop_notifications", "notify_center", "notify_sound",
                  "notify_taskbar", "notify_other_accounts"):
            setattr(u, k, bool(g(k)))
        u.notify_center_seconds = self._center_seconds()
        u.notify_sound_name = self._sound_key()
        u.notify_sound_file = self.v["notify_sound_file"].get().strip()
        undo = self.undo_var.get().split()[0]
        u.undo_send_seconds = int(undo) if undo.isdigit() else 0
        return None

    def save(self):
        old_user = self.cfg.login_user
        err = self._apply_to(self.cfg)
        if err:
            messagebox.showerror("Ayarlar", err, parent=self)
            return
        if not self.cfg.account.remember_password:
            delete_password(old_user)
        self.cfg.save()
        self.saved = True
        self.destroy()
