"""Outlook tarzı 'Dosya' ekranı (backstage): ana pencerenin üzerini kaplar.

Solda marka renginde gezinti (geri oku, Bilgi, Aç ve Dışarı Aktar, Kaydet, Hakkında; Seçenekler, Geri bildirim,
Oturumu kapat, Çıkış), sağda büyük kutucuklarla sayfa içeriği. Esc veya geri oku kapatır.
Sayfa içerikleri yalnızca açılınca kurulur; istatistikler (ileti sayısı, önbellek boyutu) yerel veritabanından
anında okunur, sunucuya istek gönderilmez.
"""
from __future__ import annotations

import os
import time
import tkinter as tk

from .. import __version__
from ..config import ACCOUNT_TYPES, APP_NAME, account_key, account_label
from .theme import F, P, Avatar, IconButton, _mix, icon


def _fmt_size(n: int) -> str:
    for unit in ("bayt", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:,.0f} {unit}".replace(",", ".") if unit == "bayt" else f"{n:,.1f} {unit}".replace(".", ",")
        n /= 1024
    return str(n)


class Backstage(tk.Frame):
    NAV = [("info", "Bilgi", "info"), ("open", "Aç ve Dışarı Aktar", "open"), ("save", "Kaydet", "save"),
           ("about", "Hakkında", "help")]

    def __init__(self, app):
        super().__init__(app, bg=P.surface)
        self.app = app
        s = self.s = max(1.0, app.winfo_fpixels("1i") / 96.0)
        self.nav_bg = P.brand
        self.nav_sel = P.brand_dark
        self.nav_hover = _mix(P.brand, "#000000", 0.08)
        nav = tk.Frame(self, bg=self.nav_bg, width=round(250 * s))
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)

        back = tk.Label(nav, text=icon("back"), bg=self.nav_bg, fg="white", font=(F.icon or F.ui, 16), cursor="hand2",
                        padx=20, pady=18)
        back.pack(anchor="w")
        back.bind("<Button-1>", lambda e: self.close())
        back.bind("<Enter>", lambda e: back.configure(bg=self.nav_hover))
        back.bind("<Leave>", lambda e: back.configure(bg=self.nav_bg))

        self.nav_items: dict[str, tk.Frame] = {}
        for key, text, ic in self.NAV:
            self.nav_items[key] = self._nav_row(nav, text, ic, lambda k=key: self.show(k))
        tk.Frame(nav, bg=_mix(P.brand, "#FFFFFF", 0.3), height=1).pack(fill="x", padx=20, pady=12)
        self._nav_row(nav, "Seçenekler", "settings", lambda: self._run(app.open_settings))
        self._nav_row(nav, "Geri bildirim gönder", "chat", lambda: self._run(app.send_feedback))
        bottom = tk.Frame(nav, bg=self.nav_bg)
        bottom.pack(side="bottom", fill="x", pady=(0, 14))
        if not app.demo:
            self._nav_row(bottom, "Oturumu kapat", "signout", lambda: self._run(app.sign_out))
        self._nav_row(bottom, "Çıkış", "power", lambda: self._run(app.on_close))

        self.body = tk.Frame(self, bg=P.surface)
        self.body.pack(side="left", fill="both", expand=True)
        self.page = None
        self.current = None
        self._prev_focus = None
        # Klavye bu ekranda kalır: Esc kapatır; diğer tuşlar ana pencerenin kısayollarına (Ctrl+Q, Ctrl+R…)
        # ulaşıp arkadaki görünmeyen iletiler üzerinde işlem yapmasın.
        self.bind("<Escape>", self._esc)
        self.bind("<Key>", lambda e: "break")
        app.bind("<Escape>", self._esc_app, add="+")    # uygulama odağı yeni aldıysa tuş pencereye gelir

    # ---------------------------------------------------------------- gezinti
    def _nav_row(self, parent, text, ic, command):
        row = tk.Frame(parent, bg=self.nav_bg, cursor="hand2")
        row.pack(fill="x")
        i = tk.Label(row, text=icon(ic), bg=self.nav_bg, fg="white", font=(F.icon or F.ui, 12), width=3)
        i.pack(side="left", padx=(16, 4), pady=11)
        t = tk.Label(row, text=text, bg=self.nav_bg, fg="white", font=(F.ui, 11), anchor="w")
        t.pack(side="left", fill="x", expand=True)
        row.parts = (row, i, t)
        row.selected = False

        def paint(bg):
            for w in row.parts:
                w.configure(bg=bg)
        row.paint = paint
        for w in row.parts:
            w.bind("<Enter>", lambda e: (not row.selected) and paint(self.nav_hover))
            w.bind("<Leave>", lambda e: paint(self.nav_sel if row.selected else self.nav_bg))
            w.bind("<Button-1>", lambda e: command())
        return row

    def show(self, key):
        self.current = key
        for k, row in self.nav_items.items():
            row.selected = k == key
            row.paint(self.nav_sel if row.selected else self.nav_bg)
        if self.page is not None:
            self.page.destroy()
        self.page = tk.Frame(self.body, bg=P.surface)
        self.page.pack(fill="both", expand=True, padx=round(44 * self.s), pady=(round(26 * self.s), 0))
        getattr(self, f"_page_{key}")(self.page)

    def _run(self, fn, *args):
        self.close()
        self.app.after(10, lambda: fn(*args))

    def _esc_app(self, _e=None):
        try:
            if self.winfo_exists() and self.winfo_ismapped():
                return self._esc()
        except tk.TclError:
            pass

    def _esc(self, _e=None):
        self.close()
        return "break"

    def open(self, page="info"):
        self.place(x=0, y=0, relwidth=1, relheight=1)
        self.lift()
        if not self.winfo_ismapped():
            try:
                self._prev_focus = self.focus_get()
            except (KeyError, tk.TclError):
                self._prev_focus = None
        self.show(page)
        self.focus_set()

    def close(self):
        self.place_forget()
        prev, self._prev_focus = self._prev_focus, None
        try:
            if prev is not None and prev.winfo_exists():
                prev.focus_set()
        except Exception:  # noqa: BLE001
            pass
        if self.page is not None:
            self.page.destroy()
            self.page = None

    # ---------------------------------------------------------------- ortak parçalar
    def _title(self, parent, text, sub=None):
        tk.Label(parent, text=text, bg=P.surface, fg=P.text, font=(F.light, 26), anchor="w").pack(fill="x")
        if sub:
            tk.Label(parent, text=sub, bg=P.surface, fg=P.muted, font=(F.ui, 10), anchor="w").pack(fill="x",
                                                                                                  pady=(2, 0))
        tk.Frame(parent, bg=P.surface, height=round(14 * self.s)).pack()

    def _tile(self, parent, ic, title, desc, command=None, buttons=(), enabled=True, cap=None):
        """Outlook 'Bilgi' sayfasındaki gibi: solda çerçeveli büyük simge düğmesi, sağda başlık ve açıklama."""
        s = self.s
        row = tk.Frame(parent, bg=P.surface)
        row.pack(fill="x", pady=(0, round(4 * s)))
        tk.Frame(parent, bg=P.line, height=1).pack(fill="x", pady=(round(8 * s), round(12 * s)))
        box = tk.Frame(row, bg=P.surface, highlightthickness=1, highlightbackground=P.border,
                       width=round(96 * s), height=round(86 * s), cursor="hand2" if enabled else "")
        box.pack(side="left", anchor="n")
        box.pack_propagate(False)
        bi = tk.Label(box, text=icon(ic), bg=P.surface, fg=P.brand_text if enabled else P.subtle,
                      font=(F.icon or F.ui, 22))
        bi.pack(pady=(round(10 * s), 0))
        bt = tk.Label(box, text=cap or title.split("\n")[0],
                      bg=P.surface, fg=P.text if enabled else P.subtle, font=(F.ui, 8), wraplength=round(88 * s), justify="center")
        bt.pack()
        right = tk.Frame(row, bg=P.surface)
        right.pack(side="left", fill="x", expand=True, padx=(round(18 * s), 0))
        tk.Label(right, text=title.replace("\n", " "), bg=P.surface, fg=P.text, font=(F.semibold, 13),
                 anchor="w").pack(fill="x")
        d = tk.Label(right, text=desc, bg=P.surface, fg=P.muted, font=(F.ui, 10), anchor="w", justify="left",
                     wraplength=round(620 * s))
        d.pack(fill="x", pady=(3, 0))
        if buttons:
            bf = tk.Frame(right, bg=P.surface)
            bf.pack(anchor="w", pady=(8, 0))
            for text, b_ic, cmd in buttons:
                IconButton(bf, text, b_ic, cmd, variant="ghost").pack(side="left", padx=(0, 6))
        if command and enabled:
            hover = _mix(P.brand, P.surface, 0.88)
            for w in (box, bi, bt):
                w.bind("<Enter>", lambda e: [x.configure(bg=hover) for x in (box, bi, bt)])
                w.bind("<Leave>", lambda e: [x.configure(bg=P.surface) for x in (box, bi, bt)])
                w.bind("<Button-1>", lambda e: command())
        return row

    # ---------------------------------------------------------------- sayfalar
    def _page_info(self, p):
        app, s = self.app, self.s
        self._title(p, "Hesap Bilgileri")
        a = app.cfg.account
        card = tk.Frame(p, bg=P.nav, highlightthickness=1, highlightbackground=P.border)
        card.pack(fill="x", pady=(0, round(16 * s)))
        name = "Demo Kullanıcı" if app.demo else account_label(a)
        Avatar(card, size=46, text=name, key=a.email or name, bg=P.nav).pack(side="left", padx=16, pady=14)
        info = tk.Frame(card, bg=P.nav)
        info.pack(side="left", fill="x", expand=True)
        tk.Label(info, text=name, bg=P.nav, fg=P.text, font=(F.semibold, 13), anchor="w").pack(fill="x")
        kind = "Demo (çevrimdışı)" if app.demo else ACCOUNT_TYPES.get(a.account_type, a.account_type)
        state = "Bağlı" if getattr(app, "online", False) else "Çevrimdışı"
        tk.Label(info, text=f"{a.email or 'demo@sirketim.com.tr'}   ·   {kind}   ·   {state}", bg=P.nav,
                 fg=P.muted, font=(F.ui, 10), anchor="w").pack(fill="x")
        IconButton(card, "Hesap Ekle", "add", lambda: self._run(app.add_account), variant="primary").pack(
            side="right", padx=16)
        self._quota_card(p)

        others = [x for x in app.cfg.all_accounts() if account_key(x) != account_key(a)] if not app.demo else []
        if others:
            box = tk.Frame(p, bg=P.surface)
            box.pack(fill="x", pady=(0, round(14 * s)))
            tk.Label(box, text="Diğer hesaplarınız", bg=P.surface, fg=P.muted, font=(F.semibold, 9),
                     anchor="w").pack(fill="x", pady=(0, 4))
            for o in others:
                r = tk.Frame(box, bg=P.surface)
                r.pack(fill="x")
                tk.Label(r, text=f"{icon('mail')}  {account_label(o)}  —  {o.email}", bg=P.surface, fg=P.text,
                         font=(F.ui, 10), anchor="w").pack(side="left")
                IconButton(r, "Bu hesaba geç", "switch",
                           lambda k=account_key(o): self._run(app.switch_account, k)).pack(side="right")

        self._tile(p, "settings", "Hesap Ayarları",
                   "Profil bilgilerinizi, imzalarınızı, görünümü ve bildirim tercihlerinizi değiştirin.",
                   command=lambda: self._run(app.open_settings))
        oof_ok = (not app.demo) and bool(getattr(app.backend, "supports_oof", False))
        self._tile(p, "plane", "Otomatik Yanıtlar\n(Ofis Dışında)",
                   "Ofis dışında, tatilde veya iletilere yanıt veremediğinizde gönderenlere otomatik yanıt gönderin."
                   + ("" if oof_ok else "\nBu hesap türünde (veya demo modunda) kullanılamaz."),
                   command=lambda: self._run(app.open_oof), enabled=oof_ok, cap="Otomatik Yanıtlar")
        self._tile(p, "delete", "Posta Kutusu Temizleme", self._mailbox_stats(),
                   buttons=[("Silinmiş Öğeleri boşalt", "delete", lambda: self._run(app.empty_trash)),
                            ("Önbelleği sıfırla", "refresh", lambda: self._run(app.reset_sync))], cap="Temizleme")
        self._tile(p, "rules", "Kurallar ve Uyarılar",
                   "Gelen iletileri düzenlemek için kurallar oluşturun; iletiler eklendiğinde, değiştirildiğinde "
                   "veya kaldırıldığında otomatik işlem yapılsın.", command=lambda: self._run(app.open_rules), cap="Kurallar")

    # ---------------------------------------------------------------- kota
    QUOTA_TTL = 600            # sn: sunucudan okunan kota bilgisi bu süre önbellekte kalır

    def _quota_card(self, p):
        """Posta kutusu doluluğu (sunucudan yalnızca okunur; arka planda, sayfa açılışını bekletmez)."""
        s = self.s
        box = tk.Frame(p, bg=P.surface)
        box.pack(fill="x", pady=(0, round(16 * s)))
        head = tk.Frame(box, bg=P.surface)
        head.pack(fill="x")
        tk.Label(head, text=icon("database"), bg=P.surface, fg=P.brand_text, font=(F.icon or F.ui, 12)).pack(
            side="left", padx=(0, 8))
        tk.Label(head, text="Posta kutusu boyutu", bg=P.surface, fg=P.text, font=(F.semibold, 11)).pack(side="left")
        self.q_refresh = tk.Label(head, text="Yenile", bg=P.surface, fg=P.brand_text, font=(F.ui, 9), cursor="hand2")
        self.q_bar = tk.Canvas(box, height=round(8 * s), bg=P.surface, highlightthickness=0)
        self.q_text = tk.Label(box, text="", bg=P.surface, fg=P.muted, font=(F.ui, 10), anchor="w", justify="left",
                               wraplength=round(760 * s))
        self.q_bar.pack(fill="x", pady=(round(8 * s), round(4 * s)))
        self.q_text.pack(fill="x")
        self.q_bar.bind("<Configure>", lambda e: self._quota_draw())
        self.q_refresh.bind("<Button-1>", lambda e: self._quota_load(force=True))
        self._q_data = None
        self._q_note = ""
        self._quota_load()

    def _quota_load(self, force=False):
        app = self.app
        if app.demo:
            self._quota_show({"used": 1_473_000_000, "limit": 2 * 1024 ** 3}, "Demo modunda örnek değer.")
            return
        b = app.backend
        server_ok = b is not None and getattr(b, "supports_quota", False)
        self._q_can_refresh = server_ok
        if not server_ok:
            self._quota_show(None, "Bu hesap türü kota bilgisi sağlamıyor.")
            return
        cache = getattr(app, "_quota_cache", None)
        if cache and not force and time.monotonic() - cache[0] < self.QUOTA_TTL:
            self._quota_show(cache[1], cache[2])
            return
        online = getattr(app, "online", False)
        if not online:
            self._quota_show(None, "Çevrimdışı: kota bilgisi sunucudan alınamadı.")
            return
        self._quota_show(None, "Okunuyor…", loading=True)
        txt = self.q_text

        def task():
            """Arka planda, sunucudan (salt okunur)."""
            return b.get_quota()

        def done(data):
            note = "" if data else "Posta kutusu boyutu okunamadı."
            app._quota_cache = (time.monotonic(), data, note)
            if txt.winfo_exists():
                self._quota_show(data, note)

        def fail(e):
            if txt.winfo_exists():
                self._quota_show(None, f"Kota bilgisi alınamadı: {str(e)[:120]}")
        app.run_bg(task, done, fail, executor=getattr(app, "dir_executor", None))

    def _quota_show(self, data, note="", loading=False):
        self._q_data, self._q_note = data, note
        if not self.q_text.winfo_exists():
            return
        if not loading and not self.app.demo and getattr(self, "_q_can_refresh", False):
            if not self.q_refresh.winfo_manager():
                self.q_refresh.pack(side="right")
        self._quota_draw()

    def _quota_draw(self):
        c, data = self.q_bar, self._q_data
        if not c.winfo_exists():
            return
        c.delete("all")
        w, h = max(10, c.winfo_width()), int(c.cget("height"))
        used = (data or {}).get("used")
        limit = (data or {}).get("limit")
        from_company = False
        if used is not None and not limit:
            mb = int(getattr(self.app.cfg.company, "mailbox_quota_mb", 0) or 0)
            if mb > 0:                                  # sunucu vermedi: BT'nin tanımladığı şirket sınırı
                limit, from_company = mb * 1024 * 1024, True
        warn = (data or {}).get("warning") if not from_company else None
        color, text = P.muted, self._q_note
        if used is not None and limit:
            pct = min(1.0, used / limit)
            near = used >= warn if warn else pct >= 0.9       # sunucunun uyarı eşiği varsa o esas alınır
            color = P.danger if pct >= 0.95 else (P.fav_fg if near or pct >= 0.8 else P.success)
            text = (f"{_fmt_size(used)} / {_fmt_size(limit)} kullanılıyor  (%{pct * 100:.0f})  ·  "
                    f"{_fmt_size(max(0, limit - used))} boş")
            if from_company:
                text += "  ·  sınır: şirket tanımı"
            if near:
                text += ("  —  Posta kutunuz dolmak üzere: Silinmiş Öğeler'i boşaltın veya büyük ekli "
                         "iletileri arşivleyin.")
            if self._q_note:
                text += f"\n{self._q_note}"
        elif used is not None:
            text = (f"{_fmt_size(used)} kullanılıyor\nKota sınırı bu sunucuda istemcilere açık değil; sınırınızı "
                    "BT biriminden öğrenebilirsiniz.")
            pct = None
        else:
            pct = None
        r = h / 2
        c.create_rectangle(r, 0, w - r, h, fill=P.line, outline="")
        c.create_oval(0, 0, h, h, fill=P.line, outline="")
        c.create_oval(w - h, 0, w, h, fill=P.line, outline="")
        if pct:
            x = max(h, w * pct)
            c.create_rectangle(r, 0, x - r, h, fill=color, outline="")
            c.create_oval(0, 0, h, h, fill=color, outline="")
            c.create_oval(x - h, 0, x, h, fill=color, outline="")
        self.q_text.configure(text=text, fg=P.danger if pct and pct >= 0.95 else P.muted)

    def _mailbox_stats(self) -> str:
        app = self.app
        try:
            counts = app.db.folder_counts()
            real = {k: v for k, v in counts.items() if k not in ("UNREAD", "FLAGGED", "SNOOZED")}
            total = sum(t for t, _ in real.values())
            trash = counts.get("TRASH", (0, 0))[0]
            unread = counts.get("UNREAD", (0, 0))[0]
        except Exception:  # noqa: BLE001
            total = trash = unread = 0
        size = 0
        path = getattr(app.db, "path", None) or getattr(app.cfg, "db_file", None)
        try:
            for suffix in ("", "-wal"):
                f = f"{path}{suffix}"
                if path and os.path.exists(f):
                    size += os.path.getsize(f)
        except (OSError, TypeError):
            pass
        n = lambda v: f"{v:,}".replace(",", ".")  # noqa: E731
        return (f"Bu bilgisayardaki önbellek: {_fmt_size(size) if size else '—'}   ·   {n(total)} ileti   ·   "
                f"{n(unread)} okunmamış   ·   Silinmiş Öğeler: {n(trash)}\n"
                "Silinmiş Öğeler klasörünü boşaltarak veya önbelleği yeniden indirerek yer açın.")

    def _page_open(self, p):
        app = self.app
        self._title(p, "Aç ve Dışarı Aktar")
        self._tile(p, "mail", "E-posta dosyası aç (.eml)",
                   "Bilgisayarınızdaki bir .eml iletisini açın ve önbelleğe alın.",
                   command=lambda: self._run(app.import_eml), cap="E-posta Aç")
        self._tile(p, "folder", "Outlook veri dosyası aç (.pst)",
                   "Eski Outlook arşivlerinizi (.pst) salt okunur olarak açın; dosyaya hiçbir şey yazılmaz.",
                   command=lambda: self._run(app.add_pst_file), cap="PST Aç")
        self._tile(p, "export", "İletiyi dışa aktar (.eml)",
                   "Seçili iletiyi diğer e-posta programlarında açılabilen .eml dosyası olarak kaydedin.",
                   command=lambda: self._run(app.export_eml), cap="Dışa Aktar")
        self._tile(p, "people", "Kişileri içe / dışa aktar (CSV)",
                   "Adres defterindeki kişileri Excel uyumlu CSV dosyasıyla içe veya dışa aktarın.",
                   command=lambda: self._run(app.open_address_book), cap="Kişiler")

    def _page_save(self, p):
        app = self.app
        n = len(app.selected_ids()) if hasattr(app, "selected_ids") else 0
        self._title(p, "Kaydet", f"{n} ileti seçili." if n else "Önce listeden bir veya daha fazla ileti seçin.")
        self._tile(p, "save", "Farklı Kaydet",
                   "Seçili iletiyi .eml dosyası olarak kaydedin (ekleri ve biçimiyle birlikte).",
                   command=lambda: self._run(app.export_eml), enabled=bool(n), cap="Farklı Kaydet")
        self._tile(p, "attach", "Ekleri Kaydet",
                   "Seçili iletilerin tüm eklerini tek seferde bir klasöre kaydedin; aynı adlı dosyalar numaralanır.",
                   command=lambda: self._run(app.save_selected_attachments), enabled=bool(n), cap="Ekleri Kaydet")

    def _page_about(self, p):
        app, s = self.app, self.s
        self._title(p, "Hakkında")
        head = tk.Frame(p, bg=P.surface)
        head.pack(fill="x", pady=(0, round(16 * s)))
        tk.Label(head, text=icon("mail"), bg=P.brand, fg="white", font=(F.icon or F.ui, 26), width=3,
                 pady=round(8 * s)).pack(side="left")
        t = tk.Frame(head, bg=P.surface)
        t.pack(side="left", padx=round(16 * s))
        tk.Label(t, text=APP_NAME, bg=P.surface, fg=P.text, font=(F.semibold, 18), anchor="w").pack(fill="x")
        org = app.cfg.company.company_name.strip()
        tk.Label(t, text=f"Sürüm {__version__}" + (f"   ·   {org}" if org else ""), bg=P.surface, fg=P.muted,
                 font=(F.ui, 10), anchor="w").pack(fill="x")
        tk.Label(p, text="Exchange Server (EWS), Microsoft 365 (Graph) ve IMAP/SMTP destekli kurumsal e-posta "
                         "istemcisi. Parolalar Windows Kimlik Bilgisi Yöneticisi'nde saklanır; kişi ve şirket "
                         "dizininde sunucuda değişiklik yapılmaz.", bg=P.surface, fg=P.text, font=(F.ui, 10),
                 justify="left", anchor="w", wraplength=round(680 * s)).pack(fill="x", pady=(0, round(16 * s)))
        from .login import support_link
        _, shown, url = support_link(app.cfg.company.it_support)
        btns = tk.Frame(p, bg=P.surface)
        btns.pack(anchor="w")
        if url:
            IconButton(btns, f"BT Destek ({shown})", "help",
                       lambda: __import__("webbrowser").open(url)).pack(side="left", padx=(0, 8))
        IconButton(btns, "Klavye kısayolları", "keyboard", lambda: self._run(app.show_shortcuts)).pack(
            side="left", padx=(0, 8))
        IconButton(btns, "Geri bildirim gönder", "chat", lambda: self._run(app.send_feedback)).pack(side="left")
