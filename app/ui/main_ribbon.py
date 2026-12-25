"""Ana pencerenin Outlook tarzı şeridi: Dosya | Giriş | Gönder / Al | Görünüm | Araçlar | Yardım.

Klasik Windows menü çubuğunun yerini alır. Her sekme başlıklı gruplardan oluşur (Yeni, Sil, Yanıtla, Taşı,
Etiketler, Bul…); büyük düğme = üstte simge altta metin, küçük düğmeler sütunlarda alt alta. Bileşenler yazma
penceresiyle ortaktır (ribbon.py). Tüm sekmeler açılışta bir kez kurulur; geçiş yalnızca göster/gizle yapar.
Sekmeye çift tıklamak şeridi daraltır / açar (Ctrl+F1). Pencere daralınca büyük düğmeler yalnızca simgeye iner.
"""
from __future__ import annotations

import tkinter as tk

from .dialogs import AuditLogWindow
from .features import TemplatesDialog
from .ribbon import LargeButton, RibbonGroup, SmallButton, ribbon_bg, ribbon_separator
from .theme import F, P, hline

TABS = ("Giriş", "Gönder / Al", "Görünüm", "Araçlar", "Yardım")
_state = {"tab": "Giriş", "collapsed": False}     # arayüz yeniden kurulunca (tema) aynı sekmede kalınır


class RibbonMixin:
    # ================================================================ kurulum
    def _build_ribbon(self):
        self.ribbon = tk.Frame(self, bg=P.surface)
        self.ribbon.pack(fill="x")
        strip = tk.Frame(self.ribbon, bg=P.surface)
        strip.pack(fill="x", padx=8, pady=(4, 0))
        self.file_menu = self._file_menu()
        self.file_tab = self._file_button(strip)
        self.tab_labels: dict[str, tuple[tk.Label, tk.Frame]] = {}
        for name in TABS:
            self.tab_labels[name] = self._tab_widget(strip, name)

        self.ribbon_body = tk.Frame(self.ribbon, bg=ribbon_bg())
        self.ribbon_body.pack(fill="x")
        self.sel_buttons = []
        self._large: dict[str, list[LargeButton]] = {}
        self._small: dict[str, list[SmallButton]] = {}
        self.tab_frames = {}
        for name, builder in (("Giriş", self._home_tab), ("Gönder / Al", self._sync_tab),
                              ("Görünüm", self._view_tab), ("Araçlar", self._tools_tab), ("Yardım", self._help_tab)):
            self._cur_build = name
            self._large[name] = []
            self._small[name] = []
            self.tab_frames[name] = builder(tk.Frame(self.ribbon_body, bg=ribbon_bg()))
        self._compact = False
        self._fit_avail = None
        self._ribbon_hidden = False
        self.ribbon_body.bind("<Configure>", lambda e: self._fit_ribbon())
        hline(self)
        self.show_tab(_state["tab"] if _state["tab"] in TABS else "Giriş")
        if _state["collapsed"]:
            self.toggle_ribbon()
        self.bind("<Alt-d>", lambda e: self._popup_file())
        self.bind("<Control-F1>", lambda e: self.toggle_ribbon())

    def _file_button(self, parent):
        """Outlook'taki renkli 'Dosya' sekmesi: dosya menüsünü açar."""
        lbl = tk.Label(parent, text="Dosya", bg=P.brand, fg="white", font=(F.semibold, 10), padx=16, pady=4,
                       cursor="hand2")
        lbl.pack(side="left", padx=(0, 6), pady=(0, 3))
        lbl.bind("<Enter>", lambda e: lbl.configure(bg=P.brand_dark))
        lbl.bind("<Leave>", lambda e: lbl.configure(bg=P.brand))
        lbl.bind("<Button-1>", lambda e: self._popup_file())
        return lbl

    def _popup_file(self, page="info"):
        """Outlook'taki gibi tam pencere 'Dosya' ekranını (backstage) açar; ilk kullanımda bir kez kurulur."""
        from .backstage import Backstage
        bs = getattr(self, "_backstage", None)
        if bs is None or not bs.winfo_exists():
            bs = self._backstage = Backstage(self)
        bs.open(page)

    def _tab_widget(self, parent, text):
        box = tk.Frame(parent, bg=P.surface)
        box.pack(side="left", padx=(0, 2))
        lbl = tk.Label(box, text=text, bg=P.surface, fg=P.text, font=(F.ui, 10), padx=12, pady=4, cursor="hand2")
        lbl.pack()
        bar = tk.Frame(box, bg=P.surface, height=3)
        bar.pack(fill="x", padx=12)
        lbl.bind("<Enter>", lambda e: lbl.configure(bg=P.hover))
        lbl.bind("<Leave>", lambda e: lbl.configure(bg=P.surface))
        lbl.bind("<Button-1>", lambda e: self.show_tab(text))
        lbl.bind("<Double-Button-1>", lambda e: self.toggle_ribbon())
        return lbl, bar

    def show_tab(self, name):
        _state["tab"] = name
        self.current_tab = name
        for key, (lbl, bar) in self.tab_labels.items():
            on = key == name
            lbl.configure(font=(F.semibold if on else F.ui, 10), fg=P.brand_text if on else P.text)
            bar.configure(bg=P.brand if on else P.surface)
        for key, frame in self.tab_frames.items():
            if key == name:
                frame.pack(fill="x", padx=6, pady=(4, 2))
            else:
                frame.pack_forget()
        self._fit_avail = None
        self.after_idle(self._fit_ribbon)

    def toggle_ribbon(self):
        """Şeridi daralt / aç (sekme satırı kalır)."""
        self._ribbon_hidden = not self._ribbon_hidden
        _state["collapsed"] = self._ribbon_hidden
        if self._ribbon_hidden:
            self.ribbon_body.pack_forget()
            self.set_status("Şerit daraltıldı. Geri açmak için bir sekmeye çift tıklayın (Ctrl+F1).")
        else:
            self.ribbon_body.pack(fill="x")
            self._fit_avail = None
            self.after_idle(self._fit_ribbon)

    # ================================================================ ortak parçalar
    def _group(self, parent, caption, last=False):
        g = RibbonGroup(parent, caption)
        g.pack(side="left", fill="y")
        if not last:
            ribbon_separator(parent).pack_configure(padx=4)
        return g

    def _large_btn(self, g, text, ic, cmd=None, tip=None, menu=None, selection=False, color=None):
        b = LargeButton(g.content, text, ic, cmd, tip or text.replace("\n", " "), menu=menu, color=color)
        b.pack(side="left", fill="y", padx=1, pady=(3, 0))
        self._large[self._cur_build].append(b)
        if selection:
            self.sel_buttons.append(b)
        return b

    def _small_btn(self, col, text, ic, cmd=None, tip=None, menu=None, selection=False, color=None):
        b = SmallButton(col, text, ic, cmd, tip or text, menu=menu, color=color)
        b.pack(side="top", fill="x")
        self._small[self._cur_build].append(b)
        if selection:
            self.sel_buttons.append(b)
        return b

    def _menu(self, fill=None):
        m = tk.Menu(self, tearoff=False)
        if fill is not None:
            m.configure(postcommand=lambda: fill(m))
        return m

    # ================================================================ Dosya
    def _file_menu(self):
        m = tk.Menu(self, tearoff=False)
        m.add_command(label="Yeni E-posta", accelerator="Ctrl+N", command=self.new_mail)
        m.add_command(label="Gönder / Al", accelerator="F9", command=self.sync)
        m.add_separator()
        m.add_command(label=".eml dosyası aç...", command=self.import_eml)
        m.add_command(label="Outlook veri dosyası (.pst) aç...", command=self.add_pst_file)
        m.add_separator()
        m.add_command(label="İletiyi .eml olarak kaydet...", command=self.export_eml)
        m.add_command(label="Seçili iletilerin eklerini kaydet...", command=self.save_selected_attachments)
        m.add_separator()
        m.add_command(label="Hesap ekle...", command=self.add_account)
        m.add_command(label="Ayarlar...", command=self.open_settings)
        m.add_separator()
        m.add_command(label="Oturumu kapat", command=self.sign_out)
        m.add_command(label="Çıkış", command=self.on_close)
        return m

    # ================================================================ Giriş
    def _home_tab(self, f):
        g = self._group(f, "Yeni")
        self._large_btn(g, "Yeni\nE-posta", "add", self.new_mail, "Yeni e-posta (Ctrl+N)")

        g = self._group(f, "Sil")
        col = g.column()
        self._small_btn(col, "Önemsiz", "junk", lambda: self.move_selected("JUNK"), "Önemsiz olarak işaretle",
                        selection=True)
        self._small_btn(col, "Arşivle", "archive", lambda: self.move_selected("ARCHIVE"), "Arşivle (Backspace)",
                        selection=True)
        self._small_btn(col, "Temizle", "delete", self.empty_trash, "Silinmiş Öğeler klasörünü boşalt",
                        color=P.muted)
        self._large_btn(g, "Sil", "delete", self.delete_selected, "Sil (Del)", selection=True, color=P.danger)

        g = self._group(f, "Yanıtla")
        self._large_btn(g, "Yanıtla", "reply", lambda: self.reply(), "Yanıtla (Ctrl+R)", selection=True)
        self._large_btn(g, "Tümünü\nYanıtla", "reply_all", lambda: self.reply(reply_all=True),
                        "Tümünü yanıtla (Ctrl+Shift+R)", selection=True)
        self._large_btn(g, "İlet", "forward", lambda: self.forward(), "İlet (Ctrl+F)", selection=True)
        col = g.column()
        self._small_btn(col, "Yanıt bekle", "stopwatch", tip="Yanıt gelmezse hatırlat",
                        menu=self._menu(self.fill_await_menu), selection=True)
        self._small_btn(col, "Diğer", "more", tip="Diğer ileti işlemleri", menu=self._more_menu())

        self._quick_steps_group(f)

        g = self._group(f, "Taşı")
        move_menu = self._menu(self._fill_move_menu)
        self._fill_move_menu(move_menu)
        self._large_btn(g, "Taşı", "move", tip="Klasöre taşı", menu=move_menu, selection=True)
        col = g.column()
        self._small_btn(col, "Kurallar", "rules", self.open_rules, "Gelen iletileri otomatik düzenle")
        self._small_btn(col, "Kural oluştur", "add", self.create_rule_from_selected,
                        "Seçili iletinin göndericisinden kural oluştur", selection=True)

        g = self._group(f, "Etiketler")
        self._large_btn(g, "Okunmamış/\nOkunmuş", "read", self.toggle_read,
                        "Okundu / okunmadı (Ctrl+Q / Ctrl+U)\n▾: okundu, okunmadı, klasörün tümü",
                        menu=self._read_menu(), selection=True)
        self._large_btn(g, "Kategori", "tag", tip="Renkli kategori ekle / kaldır",
                        menu=self._menu(self._fill_category_menu), selection=True)
        self.flag_menu = self._menu(self.fill_flag_menu)
        self.fill_flag_menu(self.flag_menu)
        self.flag_btn = self._large_btn(g, "İzle", "flag", self.toggle_flag,
                                        "Bayrak ekle / kaldır (Insert)\n▾: Bugün, Yarın, Bu hafta, hatırlatıcı…",
                                        menu=self.flag_menu, selection=True)
        col = g.column()
        self._small_btn(col, "Sabitle", "pin", self.toggle_pin, "Listenin en üstünde tut (Ctrl+P)", selection=True)
        self._small_btn(col, "Ertele", "clock", self.snooze_selected, "Sonra hatırlat (Ctrl+H)", selection=True)
        self._small_btn(col, "Klasörün tümü", "read", tip="Klasördeki tüm iletileri okundu / okunmadı işaretle",
                        menu=self._menu(self._fill_read_all_menu))

        g = self._group(f, "Bul", last=True)
        col = g.column()
        self._small_btn(col, "Adres Defteri", "people", self.open_address_book, "Adres defteri (Ctrl+Shift+B)")
        self._small_btn(col, "Kişi kartı", "contact", self.show_sender_card, "Göndericinin kişi kartı",
                        selection=True)
        self._small_btn(col, "Göndericiden bul", "search", self.find_from_sender,
                        "Bu göndericiden gelen tüm iletiler", selection=True)
        return f

    def _read_menu(self):
        m = tk.Menu(self, tearoff=False)
        m.add_command(label="Okundu olarak işaretle", accelerator="Ctrl+Q", command=lambda: self.mark_read(True))
        m.add_command(label="Okunmadı olarak işaretle", accelerator="Ctrl+U", command=lambda: self.mark_read(False))
        m.add_separator()
        m.add_cascade(label="Bu klasördekilerin tümü", menu=self._menu(self._fill_read_all_menu), icon="read")
        return m

    def _more_menu(self):
        m = tk.Menu(self, tearoff=False)
        m.add_cascade(label="Takip (tarih / hatırlatıcı)", menu=self._menu(self.fill_flag_menu))
        m.add_cascade(label="Bu klasördekilerin tümü", menu=self._menu(self._fill_read_all_menu), icon="read")
        m.add_separator()
        m.add_command(label="İletiyi .eml olarak kaydet...", command=self.export_eml)
        m.add_command(label="Ekleri kaydet...", command=self.save_selected_attachments)
        return m

    # ================================================================ Gönder / Al
    def _sync_tab(self, f):
        g = self._group(f, "Gönder ve Al")
        self._large_btn(g, "Tüm klasörleri\nGönder / Al", "sync", self.sync, "Tüm klasörleri eşitle (F9)")
        self._large_btn(g, "Bu klasörü\neşitle", "refresh",
                        lambda: self._quick_sync([self.current_folder], full=True),
                        "Açık klasörü sunucuyla eşitle")
        g = self._group(f, "Giden", last=True)
        self._large_btn(g, "Giden\nKutusu", "outbox", lambda: self.select_folder("OUTBOX"),
                        "Gönderilmeyi bekleyen iletiler")
        self._large_btn(g, "Taslaklar", "drafts", lambda: self.select_folder("DRAFTS"), "Kaydedilmiş taslaklar")
        return f

    # ================================================================ Görünüm
    def _view_tab(self, f):
        g = self._group(f, "Düzen")
        self.preview_toggle = self._large_btn(
            g, "İleti\nönizlemesi", "preview", lambda: self._set_ui("show_preview", not self.cfg.ui.show_preview),
            "Listede ileti metninin ilk satırlarını göster")
        self.preview_toggle.set(self.cfg.ui.show_preview)
        self._view_conv = tk.BooleanVar(value=self.conversation_on)
        self.conv_toggle = self._large_btn(g, "Konuşmalar", "conversation",
                                           lambda: self.toggle_conversation_view(not self._view_conv.get()),
                                           "Aynı konudaki iletileri tek satırda topla")
        self._view_conv.trace_add("write", lambda *_: self.conv_toggle.set(self._view_conv.get()))
        self.conv_toggle.set(self.conversation_on)

        g = self._group(f, "Filtre")
        self.unread_toggle = self._large_btn(g, "Yalnızca\nokunmamış", "filter",
                                             lambda: self.set_filter(not self.unread_only),
                                             "Listede yalnızca okunmamış iletileri göster")
        g = self._group(f, "Tema")
        dark = self.cfg.ui.theme == "dark"
        self._large_btn(g, "Açık tema" if dark else "Koyu tema", "sun" if dark else "moon", self.toggle_theme,
                        "Açık temaya geç" if dark else "Koyu temaya geç")
        g = self._group(f, "Pencere", last=True)
        self._large_btn(g, "Yenile", "refresh", lambda: self.load_messages(), "Listeyi yenile (F5)")
        self._large_btn(g, "Komut\npaleti", "command", self.open_palette, "Tüm komutlar tek kutuda (Ctrl+K)")
        self._large_btn(g, "Şeridi\ndaralt", "chevron_up", self.toggle_ribbon,
                        "Şeridi gizle; sekmeye çift tıklayınca geri gelir (Ctrl+F1)")
        return f

    # ================================================================ Araçlar
    def _tools_tab(self, f):
        g = self._group(f, "Kişiler")
        self._large_btn(g, "Adres\nDefteri", "people", self.open_address_book, "Adres defteri (Ctrl+Shift+B)")
        g = self._group(f, "Otomasyon")
        self._large_btn(g, "Kurallar", "rules", self.open_rules, "Gelen iletileri otomatik düzenle")
        self._large_btn(g, "Otomatik\nyanıtlar", "plane", self.open_oof, "Ofis dışında yanıtı")
        self._large_btn(g, "Hızlı\nmetinler", "flash", lambda: TemplatesDialog(self), "Sık kullanılan yanıtlar")
        g = self._group(f, "İmza")
        self._large_btn(g, "İmzalar", "signature", self.open_signatures, "İmzaları ve tasarımı düzenle")
        g = self._group(f, "Bakım")
        self._large_btn(g, "Denetim\nKaydı", "history", lambda: AuditLogWindow(self), "Yapılan işlemlerin kaydı")
        self._large_btn(g, "Önbelleği\nsıfırla", "refresh", self.reset_sync,
                        "Yerel önbelleği silip iletileri sunucudan yeniden indir")
        g = self._group(f, "Seçenekler", last=True)
        self._large_btn(g, "Ayarlar", "settings", self.open_settings, "Hesap, görünüm ve şirket ayarları")
        return f

    # ================================================================ Yardım
    def _help_tab(self, f):
        g = self._group(f, "Destek")
        self._large_btn(g, "Geri bildirim\ngönder", "chat", self.send_feedback, "Öneri, sorun veya soru gönderin")
        from .login import support_link
        _, shown, url = support_link(self.cfg.company.it_support)
        if url:
            self._large_btn(g, "BT Destek", "help", lambda: __import__("webbrowser").open(url), shown)
        g = self._group(f, "Bilgi", last=True)
        self._large_btn(g, "Klavye\nkısayolları", "keyboard", self.show_shortcuts, "Klavye kısayolları (F1)")
        self._large_btn(g, "Hakkında", "info", self.show_about, "Sürüm ve lisans bilgisi")
        return f

    # ================================================================ daralınca simgeye küçültme
    def _fit_ribbon(self):
        """Sekme sığmayınca Outlook'taki gibi kademeli daraltma (simge + ipucu her zaman kalır):
        1) küçük düğme metinleri sağdan sola, grup grup gizlenir; 2) büyük düğmeler yalnızca simgeye iner;
        3) en son Hızlı Adımlar galerisinin adları gizlenir (adım adları simgeden anlaşılmaz)."""
        if self._ribbon_hidden:
            return
        avail = self.ribbon_body.winfo_width()
        name = getattr(self, "current_tab", "")
        if avail <= 1 or (avail, name) == self._fit_avail:
            return
        self._fit_avail = (avail, name)
        frame = self.tab_frames[name]
        groups = [w for w in frame.winfo_children() if isinstance(w, RibbonGroup)]
        by_group: dict = {}
        for b in self._small[name]:
            if not b.winfo_exists():
                continue
            g = b.master
            while g is not None and not isinstance(g, RibbonGroup):
                g = g.master
            by_group.setdefault(g, []).append(b)
        gallery = getattr(self, "_qs_group", None)
        order = [g for g in reversed(groups) if g in by_group and g is not gallery]
        # adımlar: (büyükler simge mi, metni gizlenen küçük gruplar)
        steps = [(False, set(order[:k])) for k in range(len(order) + 1)]
        steps += [(True, set(order)), (True, set(order) | ({gallery} if gallery in by_group else set()))]

        def apply(large_compact, hidden):
            for b in self._large[name]:
                b.set_compact(large_compact)
            for g, bs in by_group.items():
                for b in bs:
                    if g in hidden and b.text_lbl.winfo_manager():
                        b.text_lbl.pack_forget()
                    elif g not in hidden and not b.text_lbl.winfo_manager():
                        b.text_lbl.pack(side="left", padx=(2, 10), pady=3)

        for i, (large_compact, hidden) in enumerate(steps):
            apply(large_compact, hidden)
            self._compact = large_compact
            self._level = i
            frame.update_idletasks()
            if frame.winfo_reqwidth() + 12 <= avail:
                break

    def _update_view_toggles(self):
        if hasattr(self, "unread_toggle"):
            self.unread_toggle.set(self.unread_only)
