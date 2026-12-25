"""Ana pencere: üst başlık, komut çubuğu, klasör gezintisi, ileti listesi ve okuma bölmesi."""
from __future__ import annotations

import logging
import queue
import tkinter as tk
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .. import __version__
from ..backend_base import FOLDER_NAMES, LOCAL_FOLDERS, AuthError, create_backend
from ..config import ACCOUNT_TYPES, APP_NAME, AppConfig, account_label, delete_password, save_password
from ..database import split_categories
from ..mail_service import extract_attachments, parse_message
from ..utils import (FORWARD_PREFIXES, REPLY_PREFIXES, date_group, display_name, display_names, email_of,
                     format_date_short, parse_recipients, parse_search,
                     prefixed_subject, safe_filename)
from .accounts import AccountsMixin
from .pst_nav import PstNavMixin
from .server_search import ServerSearchMixin
from .address_book import AddressBookWindow
from .compose import ComposeWindow
from .dialogs import AuditLogWindow, ask_password, ask_text
from .followup_ui import FollowupMixin
from .main_features import FeaturesMixin
from .main_organize import OrganizeMixin
from .message_list import MessageList
from .reading_pane import ReadingPane
from .main_ribbon import RibbonMixin
from .quick_steps_ui import QuickStepsMixin
from .settings_dialog import SettingsDialog
from .att_search import AttSearchMixin
from .theme import F, P, Avatar, Banner, IconButton, SearchBox, Tooltip, apply_theme, hline, icon

log = logging.getLogger(__name__)

FOLDERS = {
    "INBOX": ("Gelen Kutusu", "inbox"),
    "SENT": ("Gönderilmiş Öğeler", "send"),
    "DRAFTS": ("Taslaklar", "drafts"),
    "OUTBOX": ("Giden Kutusu", "outbox"),
    "ARCHIVE": ("Arşiv", "archive"),
    "JUNK": ("Önemsiz E-posta", "junk"),
    "TRASH": ("Silinmiş Öğeler", "delete"),
    "UNREAD": ("Okunmamış", "read"),
    "FLAGGED": ("Bayraklı", "flag"),
    "SNOOZED": ("Ertelenenler", "clock"),
}
VIRTUAL = ("UNREAD", "FLAGGED", "SNOOZED")        # arama klasörleri (sunucuda karşılığı yok)
NO_DROP = (*VIRTUAL, "OUTBOX")
LIVE_POLL_MS = 30_000          # yeni iletiler için Gelen Kutusu yoklama aralığı
SORTS = [("date", "Tarih"), ("from", "Kimden"), ("subject", "Konu"), ("flag", "Bayrak"), ("att", "Ekler"),
         ("imp", "Önem")]


class NavItem(tk.Frame):
    def __init__(self, master, key, text, icon_name, command, depth=0, on_toggle=None, expanded=False,
                 on_context=None):
        super().__init__(master, bg=P.nav, cursor="hand2")
        self.key, self.command, self.selected, self.bold, self.drop = key, command, False, False, False
        self.bar = tk.Frame(self, bg=P.nav, width=3)
        self.bar.pack(side="left", fill="y")
        self.chev = tk.Label(self, text=icon("chevron" if expanded else "chevron_right") if on_toggle else "",
                             bg=P.nav, fg=P.muted, font=(F.icon or F.ui, 7), width=2)
        self.chev.pack(side="left", padx=(4 + depth * 14, 0))
        self.ic = tk.Label(self, text=icon(icon_name), bg=P.nav, fg=P.muted, font=(F.icon or F.ui, 11))
        self.ic.pack(side="left", padx=(2, 10), pady=7)
        self.lbl = tk.Label(self, text=text, bg=P.nav, fg=P.text, font=(F.ui, 10), anchor="w")
        self.lbl.pack(side="left", fill="x", expand=True)
        self.count = tk.Label(self, text="", bg=P.nav, fg=P.brand, font=(F.semibold, 9))
        self.count.pack(side="right", padx=14)
        self._parts = (self, self.chev, self.ic, self.lbl, self.count)
        for w in self._parts:
            w.bind("<Enter>", lambda e: self._paint(hover=True))
            w.bind("<Leave>", lambda e: self._paint())
            if on_context:
                w.bind("<Button-3>", lambda e: on_context(self.key, e))
            if w is self.chev and on_toggle:
                w.bind("<Button-1>", lambda e: on_toggle(self.key))
            else:
                w.bind("<Button-1>", lambda e: self.command(self.key))
                if on_toggle:
                    w.bind("<Double-Button-1>", lambda e: on_toggle(self.key))

    def _paint(self, hover=False):
        bg = P.select if self.selected else (P.drop if self.drop else (P.nav_hover if hover else P.nav))
        for w in self._parts:
            w.configure(bg=bg)
        self.bar.configure(bg=P.brand if (self.selected or self.drop) else bg)
        self.ic.configure(fg=P.brand if (self.selected or self.drop) else P.muted)
        self.lbl.configure(font=(F.semibold if (self.selected or self.bold) else F.ui, 10))

    def set_selected(self, sel: bool):
        self.selected = sel
        self._paint()

    def set_drop(self, on: bool):
        if on != self.drop:
            self.drop = on
            self._paint()

    def set_count(self, n: int, bold: bool, muted=False):
        state = (n, bold, muted)
        if getattr(self, "_count_state", None) == state:
            return              # değişiklik yok: yeniden boyama yapma (sık canlı yenilemede önemli)
        self._count_state = state
        self.bold = bold
        self.count.configure(text=str(n) if n else "", fg=P.muted if muted else P.brand)
        self._paint()


class MainWindow(RibbonMixin, QuickStepsMixin, AttSearchMixin, PstNavMixin, ServerSearchMixin, AccountsMixin, OrganizeMixin, FollowupMixin, FeaturesMixin,
                 tk.Tk):
    def __init__(self, cfg: AppConfig, db, password: str | None = None, demo: bool = False,
                 session_passwords: dict | None = None):
        super().__init__()
        self.cfg = cfg
        self.db = db
        self.demo = demo
        self._init_accounts(session_passwords)
        self._init_server_search()
        self._init_pst()
        self.relogin = False
        self.reload = False             # True: arayüz yeniden kurulur (tema değişimi), oturum korunur
        self._session_password = password
        self.backend = None if demo else create_backend(cfg, db, lambda: self._session_password)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mail")
        # Eşitleme ayrı iş parçacığında: uzun ilk indirme sırasında okundu/taşı/gönder işlemleri beklemez
        self.sync_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sync")
        self.dir_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dir")
        # Canlı yoklama ve tek klasör eşitlemesi: uzun tam eşitlemenin arkasında beklemez
        self.poll_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="poll")
        self._polling = False
        # Yerel ağır işler (ek çözme, büyük HTML'i metne çevirme): sunucu işlerini beklemez
        self.local_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="local")
        self._init_att_index()          # ek içinde arama: arka planda, ayrı süreçte indeksleme
        from .draft_sync import DraftSync
        self.drafts = DraftSync(self)
        self._init_categories()
        self.dir_loading = False
        self._dir_listeners: list = []
        if self.backend is not None:
            self.backend.on_progress = lambda local, done, total: self.run_on_ui(self._on_sync_progress,
                                                                                 local, done, total)
            self.backend.on_batch = lambda local: self.run_on_ui(self._on_sync_batch, local)
            self.backend.on_folders = lambda: self.run_on_ui(self._rebuild_folder_nav)
        self.user_folders: list[dict] = []
        self._expanded = {"INBOX"}
        self._poll_job = None
        self.ui_queue: queue.Queue = queue.Queue()
        self.current_folder = "INBOX"
        self.sort_col, self.sort_desc = "date", True
        self.unread_only = False
        self._read_timer = None
        self._sync_job = None
        self._syncing = False
        self._last_sync = ""
        self._search_job = None
        self._address_book: AddressBookWindow | None = None

        apply_theme(self, cfg.company.brand_color, mode=cfg.ui.theme)
        self.title(self._base_title())
        w, h = min(1640, self.winfo_screenwidth() - 80), min(920, self.winfo_screenheight() - 100)
        self.geometry(f"{w}x{h}+30+20")
        self.minsize(1100, 640)
        self._build_header()
        self._build_ribbon()
        self._build_statusbar()
        self._build_body()
        self._bind_keys()
        self._init_features()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(30, self._process_queue)
        self.select_folder("INBOX")
        self.after(300, self._startup)
        self.after(250, self._enable_drop)

    # ================================================================ arayüz
    def _build_header(self):
        hdr = tk.Frame(self, bg=P.brand, height=50)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        left = tk.Frame(hdr, bg=P.brand)
        left.pack(side="left", fill="y")
        tk.Label(left, text=icon("mail"), bg=P.brand, fg="white", font=(F.icon or F.ui, 15)).pack(
            side="left", padx=(18, 10))
        tk.Label(left, text=APP_NAME, bg=P.brand, fg="white", font=(F.semibold, 12)).pack(side="left")
        if self.cfg.company.company_name.strip():
            tk.Frame(left, bg=P.header_sub, width=1, height=20).pack(side="left", padx=12)
            tk.Label(left, text=self.cfg.company.company_name, bg=P.brand, fg=P.header_sub,
                     font=(F.ui, 10)).pack(side="left")

        right = tk.Frame(hdr, bg=P.brand)
        right.pack(side="right", fill="y", padx=(0, 12))
        self.sync_btn = IconButton(right, icon_name="sync", variant="header", command=self.sync, icon_size=13,
                                   tooltip="Gönder / Al (F9)", pady=13)
        self.sync_btn.pack(side="left")
        IconButton(right, icon_name="command", variant="header", command=self.open_palette, icon_size=13,
                   tooltip="Komut paleti (Ctrl+K)", pady=13).pack(side="left")
        IconButton(right, icon_name="sun" if self.cfg.ui.theme == "dark" else "moon", variant="header",
                   command=self.toggle_theme, icon_size=13,
                   tooltip="Açık temaya geç" if self.cfg.ui.theme == "dark" else "Koyu temaya geç",
                   pady=13).pack(side="left")
        IconButton(right, icon_name="people", variant="header", command=self.open_address_book, icon_size=13,
                   tooltip="Adres Defteri (Ctrl+Shift+B)", pady=13).pack(side="left")
        IconButton(right, icon_name="settings", variant="header", command=self.open_settings, icon_size=13,
                   tooltip="Ayarlar", pady=13).pack(side="left")
        name = "Demo Kullanıcı" if self.demo else account_label(self.cfg.account)
        self.header_avatar = Avatar(right, size=32, text=name, key=self.cfg.account.email or name, bg=P.brand)
        self.header_avatar.pack(side="left", padx=(10, 0))
        self.header_avatar.configure(cursor="hand2")
        self.header_avatar.bind("<Button-1>", self._account_menu)
        Tooltip(self.header_avatar, f"{name}\n{self.cfg.account.email or 'Demo modu'}")

        center = tk.Frame(hdr, bg=P.brand)
        center.pack(side="left", fill="both", expand=True)
        self.search = SearchBox(center, "Posta ara (Ctrl+E)", width=48, on_change=lambda _: self._debounced_search())
        self.search.place(relx=0.5, rely=0.5, anchor="center", width=560, height=32)
        # dar pencerede arama kutusu yanındaki başlığın üstüne binmesin
        center.bind("<Configure>", lambda e: self.search.place_configure(width=max(200, min(560, e.width - 32))))

    def _account_menu(self, event):
        a = self.cfg.account
        m = tk.Menu(self, tearoff=False)
        m.add_command(label="Demo Kullanıcı" if self.demo else account_label(a), state="disabled")
        if self.demo:
            m.add_command(label="Çevrimdışı demo", state="disabled")
        m.add_separator()
        self._fill_accounts_menu(m)
        m.add_command(label="Hesap ve şirket ayarları", command=self.open_settings)
        m.add_command(label="Oturumu kapat" if not self.demo else "Gerçek hesapla oturum aç", command=self.sign_out)
        m.tk_popup(event.x_root - 180, event.y_root + 20)

    def _build_statusbar(self):
        bar = self.status_frame = tk.Frame(self, bg=P.nav)
        bar.pack(side="bottom", fill="x")
        tk.Frame(bar, bg=P.border, height=1).pack(side="top", fill="x")
        self.status_var = tk.StringVar(value="Hazır")
        tk.Label(bar, textvariable=self.status_var, bg=P.nav, fg=P.muted, font=(F.ui, 9)).pack(
            side="left", padx=12, pady=3)
        self.conn_label = tk.Label(bar, bg=P.nav, fg=P.muted, font=(F.ui, 9))
        self.conn_label.pack(side="right", padx=(4, 12))
        self.conn_dot = tk.Canvas(bar, width=10, height=10, bg=P.nav, highlightthickness=0)
        self.conn_dot.pack(side="right")
        self.progress = ttk.Progressbar(bar, mode="indeterminate", length=140)

    def _build_body(self):
        paned = tk.PanedWindow(self, orient="horizontal", bg=P.border, sashwidth=1, bd=0, opaqueresize=True)
        paned.pack(fill="both", expand=True)

        # ---- gezinti bölmesi
        nav = tk.Frame(paned, bg=P.nav, width=250)
        self._build_account_switcher(nav)
        # alt bağlantılar önce yerleştirilir ki kaydırılabilir alan kalan yeri doldursun
        bottom = tk.Frame(nav, bg=P.nav)
        bottom.pack(side="bottom", fill="x", pady=10)
        for text, ic, cmd in [("Adres Defteri", "people", self.open_address_book),
                              ("Denetim Kaydı", "history", lambda: AuditLogWindow(self)),
                              ("Ayarlar", "settings", self.open_settings)]:
            IconButton(bottom, text, ic, cmd, variant="subtle", bg=P.nav, padx=16).pack(fill="x")
        tk.Frame(nav, bg=P.border, height=1).pack(side="bottom", fill="x")

        # kaydırılabilir klasör alanı (çok sayıda alt klasör için)
        area = tk.Frame(nav, bg=P.nav)
        area.pack(fill="both", expand=True)
        self.nav_canvas = tk.Canvas(area, bg=P.nav, highlightthickness=0, bd=0)
        self.nav_sb = ttk.Scrollbar(area, orient="vertical", command=self.nav_canvas.yview)
        self.nav_canvas.configure(yscrollcommand=self.nav_sb.set)
        self.nav_canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(self.nav_canvas, bg=P.nav)
        win_id = self.nav_canvas.create_window(0, 0, window=inner, anchor="nw")

        def on_inner(_=None):
            self.nav_canvas.configure(scrollregion=(0, 0, inner.winfo_reqwidth(), inner.winfo_reqheight()))
            if inner.winfo_reqheight() > self.nav_canvas.winfo_height() > 1:
                if not self.nav_sb.winfo_ismapped():
                    self.nav_sb.pack(side="right", fill="y", before=self.nav_canvas)
            elif self.nav_sb.winfo_ismapped():
                self.nav_sb.pack_forget()
                self.nav_canvas.yview_moveto(0)
        inner.bind("<Configure>", on_inner)
        self.nav_canvas.bind("<Configure>", lambda e: (self.nav_canvas.itemconfigure(win_id, width=e.width),
                                                       on_inner()))

        def wheel(e):
            if self.nav_sb.winfo_ismapped():
                self.nav_canvas.yview_scroll(int(-e.delta / 120) * 3, "units")
        area.bind_all("<MouseWheel>", lambda e: wheel(e) if self._in_nav(e) else None, add="+")
        self._nav_area = area

        self.nav_items: dict[str, NavItem] = {}
        self.folder_box = tk.Frame(inner, bg=P.nav)
        self.folder_box.pack(fill="x")
        self._rebuild_folder_nav()
        tk.Label(inner, text="ARAMA KLASÖRLERİ", bg=P.nav, fg=P.subtle, font=(F.semibold, 8), anchor="w").pack(
            fill="x", padx=18, pady=(18, 4))
        for key in VIRTUAL:
            item = NavItem(inner, key, FOLDERS[key][0], FOLDERS[key][1], self.select_folder,
                           on_context=self._folder_context if key not in self.READ_ALL_SKIP else None)
            item.pack(fill="x")
            self.nav_items[key] = item
        self._build_pst_section(inner)
        paned.add(nav, minsize=200, width=250)

        # ---- ileti listesi
        mid = tk.Frame(paned, bg=P.surface)
        self.list_frame = mid
        head = tk.Frame(mid, bg=P.surface)
        head.pack(fill="x", padx=18, pady=(14, 6))
        self.list_head = head
        self.folder_title = tk.Label(head, bg=P.surface, fg=P.text, font=(F.semibold, 15))
        self.folder_title.pack(side="left")
        sort_menu = tk.Menu(self, tearoff=False)
        self.sort_var = tk.StringVar(value="date")
        for key, label in SORTS:
            sort_menu.add_radiobutton(label=label, value=key, variable=self.sort_var,
                                      command=lambda k=key: self.sort_by(k))
        sort_menu.add_separator()
        sort_menu.add_command(label="Sıralama yönünü değiştir", command=lambda: self.sort_by(self.sort_col))
        self.sort_btn = IconButton(head, "Tarih ↓", "sort", None, menu=sort_menu, variant="subtle", padx=6)
        self.sort_btn.pack(side="right")
        self.filter_btns = {}
        filt = tk.Frame(head, bg=P.surface)
        filt.pack(side="right", padx=8)
        for key, label in (("all", "Tümü"), ("unread", "Okunmamış")):
            lb = tk.Label(filt, text=label, bg=P.surface, font=(F.ui, 9), cursor="hand2", padx=8, pady=3)
            lb.pack(side="left")
            lb.bind("<Button-1>", lambda e, k=key: self.set_filter(k == "unread"))
            self.filter_btns[key] = lb
        self.search_info = tk.Frame(mid, bg=P.info_bg)
        self.search_info_lbl = tk.Label(self.search_info, bg=P.info_bg, fg=P.brand_darker, font=(F.ui, 9))
        self.search_info_lbl.pack(side="left", padx=14, pady=5)
        self._build_server_search_ui(self.search_info)
        Tooltip(self.search_info_lbl, "İpucu: kimden:  kime:  konu:  kategori:  ek:var  okunmamış  bayraklı  "
                                      "sonra:GG.AA.YYYY  önce:GG.AA.YYYY")
        self.search_all_var = tk.BooleanVar(value=True)
        tk.Checkbutton(self.search_info, text="Tüm klasörlerde", variable=self.search_all_var, bg=P.info_bg,
                       activebackground=P.info_bg, font=(F.ui, 9), command=self.load_messages, bd=0).pack(
            side="right", padx=10)
        if self.demo:
            Banner(mid, "Demo modundasınız: veriler örnektir, sunucuya bağlanılmaz. Gerçek hesabınız için sağ "
                        "üstteki profil simgesinden oturum açın.", "info").pack(fill="x")
        self.msg_list = MessageList(mid, on_select=self._on_select, on_open=self._open_message,
                                    on_context=self._on_context, on_drag=self._on_drag, on_drop=self._on_drop,
                                    on_quick=self._quick_action, compact=not self.cfg.ui.show_preview)
        self.msg_list.category_chip = self.categories.chip
        self.msg_list.pack(fill="both", expand=True)
        paned.add(mid, minsize=360, width=470)

        # ---- okuma bölmesi
        self.reading = ReadingPane(paned, self)
        paned.add(self.reading, minsize=420)
        self._build_context_menu()
        self._update_filter_buttons()
        self._update_conn_label()
        self._update_actions([])

    def _build_context_menu(self):
        m = tk.Menu(self, tearoff=False)
        m.add_command(label="Aç", command=lambda: self._open_message(None))
        m.add_command(label="Yanıtla", command=lambda: self.reply())
        m.add_command(label="Tümünü Yanıtla", command=lambda: self.reply(reply_all=True))
        m.add_command(label="İlet", command=lambda: self.forward())
        m.add_separator()
        m.add_command(label="Okundu olarak işaretle", command=lambda: self.mark_read(True))
        m.add_command(label="Okunmadı olarak işaretle", command=lambda: self.mark_read(False))
        m.add_command(label="Bayrak ekle / kaldır", command=self.toggle_flag)
        mf = tk.Menu(m, tearoff=False)
        mf.configure(postcommand=lambda: self.fill_flag_menu(mf))
        m.add_cascade(label="Takip", menu=mf)
        ma = tk.Menu(m, tearoff=False)
        ma.configure(postcommand=lambda: self.fill_await_menu(ma))
        m.add_cascade(label="Yanıt bekle", menu=ma)
        m.add_command(label="Sabitle / sabitlemeyi kaldır", accelerator="Ctrl+P", command=self.toggle_pin)
        m.add_command(label="Ertele...", accelerator="Ctrl+H", command=self.snooze_selected)
        mc = tk.Menu(m, tearoff=False)
        mc.configure(postcommand=lambda: self._fill_category_menu(mc))
        m.add_cascade(label="Kategorize et", menu=mc)
        m.add_separator()
        mv = tk.Menu(m, tearoff=False)
        mv.configure(postcommand=lambda: self._fill_move_menu(mv))
        self._fill_move_menu(mv)
        m.add_cascade(label="Taşı", menu=mv)
        m.add_command(label="Arşivle", command=lambda: self.move_selected("ARCHIVE"))
        m.add_command(label="Önemsiz olarak işaretle", command=lambda: self.move_selected("JUNK"))
        m.add_command(label="Sil", command=self.delete_selected)
        m.add_separator()
        m.add_command(label="Kişi kartı", command=self.show_sender_card)
        m.add_command(label="Bu göndericiden gelen iletileri bul", command=self.find_from_sender)
        m.add_command(label="Bu göndericiden kural oluştur...", command=self.create_rule_from_selected)
        m.add_command(label=".eml olarak kaydet...", command=self.export_eml)
        m.add_command(label="Ekleri kaydet...", command=self.save_selected_attachments)
        self.ctx_menu = m

    def _bind_keys(self):
        self.bind("<Control-n>", lambda e: self.new_mail())
        self.bind("<Control-r>", lambda e: self.reply())
        self.bind("<Control-R>", lambda e: self.reply(reply_all=True))
        self.bind("<Control-f>", lambda e: self.forward())
        self.bind("<Control-q>", lambda e: self.mark_read(True))
        self.bind("<Control-u>", lambda e: self.mark_read(False))
        self.bind("<Control-e>", lambda e: (self.search.focus_set(), "break")[1])
        self.bind("<Control-B>", lambda e: self.open_address_book())
        self.bind("<F9>", lambda e: self.sync())
        self.bind("<F5>", lambda e: self.load_messages())
        c = self.msg_list.canvas
        c.bind("<Delete>", lambda e: self.delete_selected())
        c.bind("<BackSpace>", lambda e: self.move_selected("ARCHIVE"))
        c.bind("<Insert>", lambda e: self.toggle_flag())

    # ================================================================ arka plan
    def run_on_ui(self, fn, *args):
        self.ui_queue.put((fn, args))

    def _process_queue(self):
        try:
            while True:
                fn, args = self.ui_queue.get_nowait()
                try:
                    fn(*args)
                except Exception:
                    log.exception("UI geri çağrısı hata verdi")
        except queue.Empty:
            pass
        self._queue_job = self.after(30, self._process_queue)

    def run_bg(self, task, on_done=None, on_error=None, executor=None):
        def wrapper():
            try:
                result = task()
            except Exception as e:  # noqa: BLE001
                log.exception("Arka plan görevi başarısız")
                if on_error:
                    self.run_on_ui(on_error, e)
                return
            if on_done:
                self.run_on_ui(on_done, result)
        return (executor or self.executor).submit(wrapper)

    @property
    def online(self) -> bool:
        if self.demo or self.backend is None:
            return False
        return (not self.backend.needs_password) or self._session_password is not None

    def ensure_password(self) -> bool:
        if self.demo:
            return False
        if self.online:
            return True
        pw = ask_password(self, self.cfg.account.email)
        if pw is None:
            return False
        self._session_password = pw
        self.backend.reset()
        if self.cfg.account.remember_password:
            save_password(self.cfg.login_user, pw)
        self._update_conn_label()
        return True

    def _handle_auth_error(self, e, silent):
        if self.backend.needs_password:
            self._session_password = None
        self.backend.reset()
        self._update_conn_label()
        if silent:
            return
        if self.backend.needs_password:
            if messagebox.askyesno("Oturum", f"{e}\n\nParolanızı yeniden girmek ister misiniz?", parent=self):
                if self.ensure_password():
                    self.sync()
        elif messagebox.askyesno("Microsoft 365", f"{e}\n\nYeniden oturum açılsın mı?", parent=self):
            self.run_bg(self.backend.sign_in_interactive, lambda _: self.sync(),
                        lambda err: messagebox.showerror("Oturum açılamadı", str(err), parent=self))

    # ================================================================ eşitleme
    def _startup(self):
        if self.demo:
            self.set_status("Demo modu")
            return
        self.sync()
        self._schedule_auto_sync()
        self._schedule_live_poll()
        self._start_account_checks()

    def _schedule_auto_sync(self):
        if self._sync_job:
            self.after_cancel(self._sync_job)
            self._sync_job = None
        minutes = int(self.cfg.company.auto_sync_minutes or 0)
        if minutes > 0 and not self.demo:
            self._sync_job = self.after(minutes * 60_000, self._auto_sync)

    def _auto_sync(self):
        self._sync_job = None
        if self.online:
            self.sync(silent=True)
        self._schedule_auto_sync()

    def sync(self, silent=False):
        if self.demo:
            if not silent:
                messagebox.showinfo(APP_NAME, "Demo modunda sunucu bağlantısı yoktur.", parent=self)
            return
        if self._syncing or not self.ensure_password():
            return
        self._syncing = True
        self._busy(True, "Sunucuyla eşitleniyor...")

        def done(result):
            new, errors = result
            self._syncing = False
            self._busy(False)
            self._last_sync = datetime.now().strftime("%H:%M")
            self._update_conn_label()
            self.refresh_folders()
            self.load_messages()
            self.refresh_directory()
            msg = f"Eşitleme tamamlandı — {new} yeni ileti." if new else "Eşitleme tamamlandı."
            if errors:
                msg += f" ({len(errors)} klasör eşitlenemedi)"
                log.warning("Eşitleme hataları: %s", errors)
            self.set_status(msg)
            if new:
                self._notify_new(new)
            self.drafts.flush()            # çevrimdışı kaydedilen taslakları sunucuya yükle
            self.refresh_category_master()  # Outlook kategori renkleri (en fazla 6 saatte bir)

        def error(e):
            self._syncing = False
            self._busy(False)
            self.set_status(f"Eşitleme başarısız: {e}")
            self._update_conn_label(error=True)
            if isinstance(e, AuthError):
                self._handle_auth_error(e, silent)
            elif not silent:
                messagebox.showerror("Eşitleme hatası", str(e), parent=self)

        self.run_bg(lambda: self.backend.sync_all(lambda m: self.run_on_ui(self.set_status, m)), done, error,
                    executor=self.sync_executor)

    # ---- şirket dizini önbelleği
    def directory_stale(self) -> bool:
        ts = self.db.directory_updated()
        if not ts:
            return True
        try:
            age = datetime.now(timezone.utc).replace(tzinfo=None) - datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return True
        return age.total_seconds() > 24 * 3600

    def refresh_directory(self, force=False, listener=None):
        """Şirket dizinini (GAL) arka planda indirip yerel önbelleğe yazar. listener(durum, sayı) çağrılır:
        durum = 'progress' | 'done' | 'error'."""
        if listener and listener not in self._dir_listeners:
            self._dir_listeners.append(listener)
        if self.dir_loading or not self.online or not self.backend.supports_directory:
            return
        if not force and not self.directory_stale():
            return
        self.dir_loading = True

        def notify(state, value):
            for fn in list(self._dir_listeners):
                try:
                    fn(state, value)
                except Exception:  # noqa: BLE001  (kapanmış pencere)
                    self._dir_listeners.remove(fn)

        def task():
            rows = self.backend.fetch_full_directory(lambda n: self.run_on_ui(notify, "progress", n))
            if rows:
                self.db.replace_directory(rows)
            return len(rows)

        def done(n):
            self.dir_loading = False
            notify("done", n)
            log.info("Şirket dizini güncellendi: %s kişi", n)

        def error(e):
            self.dir_loading = False
            notify("error", e)
        self.run_bg(task, done, error, executor=self.dir_executor)

    def _on_sync_progress(self, local, done, total):
        if total:
            self.set_status(f"Eşitleniyor: {FOLDER_NAMES.get(local, local)} — {done}/{total} ileti indirildi...")

    def _on_sync_batch(self, local):
        """Her parti indirildiğinde listeyi tazeler; kullanıcı iletileri beklemeden görür.
        Art arda gelen istekler birleştirilir (en fazla ~4 yenileme/sn)."""
        self._batch_folders = getattr(self, "_batch_folders", set()) | {local}
        if getattr(self, "_batch_job", None):
            return

        def flush():
            self._batch_job = None
            folders, self._batch_folders = self._batch_folders, set()
            self.refresh_folders()
            if self.current_folder in folders or self.current_folder in ("UNREAD", "FLAGGED"):
                self.load_messages()
        self._batch_job = self.after(250, flush)

    def sync_folder_bg(self, local: str):
        if not self.online:
            return

        def done(_):
            self.refresh_folders()
            if self.current_folder in (local, "UNREAD", "FLAGGED"):
                self.load_messages()
        self.run_bg(lambda: self.backend.sync_folder_locked(local), done,
                    lambda e: log.warning("Eşitleme: %s", e), executor=self.poll_executor)

    def _notify_new(self, n):
        u = self.cfg.ui
        if u.notify_sound:              # 2 sn içinde ikinci kez çalmaz (yeni posta uyarısıyla çakışmaz)
            from .notify import play_sound
            play_sound(u.notify_sound_name, u.notify_sound_file)
        if self.focus_displayof() is None:
            self.title(f"({n} yeni) {self._base_title()}")
            self.bind("<FocusIn>", lambda e: (self.title(self._base_title()), self.unbind("<FocusIn>")))

    def _base_title(self):
        return f"{APP_NAME} — {self.cfg.account.email}" if (self.cfg.account.email and not self.demo) else APP_NAME

    def reset_sync(self):
        if self.demo:
            return
        if not messagebox.askyesno(APP_NAME, "Sunucudan indirilen tüm iletiler yerel önbellekten silinip yeniden "
                                             "indirilecek. Devam edilsin mi?", parent=self):
            return
        self.db.reset_sync_state()
        self.db.log("SYNC_RESET")
        self.refresh_folders()
        self.load_messages()
        self.sync()

    # ================================================================ durum
    def set_status(self, text: str):
        self.status_var.set(text)

    def _busy(self, on: bool, text: str = ""):
        if on:
            self.progress.pack(side="right", padx=8, before=self.conn_dot)
            self.progress.start(12)
            if text:
                self.set_status(text)
        else:
            self.progress.stop()
            self.progress.pack_forget()

    def _update_conn_label(self, error=False):
        if self.demo:
            color, text = P.subtle, "Demo modu — çevrimdışı"
        elif error:
            color, text = P.danger, "Bağlantı sorunu"
        elif not self.online:
            color, text = P.warn_fg, "Oturum açılmadı"
        else:
            color, text = P.success, f"Bağlı — {ACCOUNT_TYPES.get(self.cfg.account.account_type, '')}"
        if self._last_sync:
            text += f"   •   Son eşitleme {self._last_sync}"
        self.conn_dot.delete("all")
        self.conn_dot.create_oval(1, 1, 9, 9, fill=color, outline=color)
        self.conn_label.configure(text=text)

    def _update_actions(self, ids):
        for b in self.sel_buttons:
            b.set_enabled(bool(ids))

    # ================================================================ klasör / liste
    def select_folder(self, key):
        self.current_folder = key
        for k, item in self.nav_items.items():
            item.set_selected(k == key)
        self.folder_title.configure(text=self.folder_label(key))
        self.reading.clear()
        self.refresh_folders()
        self.load_messages(keep_selection=False)
        if key not in NO_DROP and self.online:
            self._quick_sync([key])

    # ---- klasör ağacı
    def folder_label(self, key: str) -> str:
        if key in FOLDERS:
            return FOLDERS[key][0]
        for f in self.user_folders:
            if f["key"] == key:
                return f["name"]
        return key

    def _folder_tree(self) -> list[tuple[str, str, int]]:
        """(key, ad, derinlik) — Gelen Kutusu alt klasörleri hemen altında."""
        kids: dict[str, list] = {}
        for f in self.user_folders:
            kids.setdefault(f["parent"], []).append(f)
        out = []

        def add(key, name, depth):
            out.append((key, name, depth))
            for f in kids.get(key, []):
                add(f["key"], f["name"], depth + 1)
        for key in LOCAL_FOLDERS:
            add(key, FOLDERS[key][0], 0)
        return out

    def _rebuild_folder_nav(self):
        for k in [k for k in self.nav_items if k not in VIRTUAL]:
            self.nav_items.pop(k).destroy()
        self.user_folders = [dict(r) for r in self.db.list_user_folders()]
        has_kids = {f["parent"] for f in self.user_folders}
        shown = {"INBOX", *[k for k in LOCAL_FOLDERS]}
        for key, name, depth in self._folder_tree():
            if key.startswith("U:"):
                parent = next(f["parent"] for f in self.user_folders if f["key"] == key)
                if parent not in shown or parent not in self._expanded:
                    continue
                shown.add(key)
            ic = FOLDERS[key][1] if key in FOLDERS else "folder"
            item = NavItem(self.folder_box, key, name, ic, self.select_folder, depth=depth,
                           on_toggle=self._toggle_folder if key in has_kids else None,
                           expanded=key in self._expanded, on_context=self._folder_context)
            item.pack(fill="x")
            self.nav_items[key] = item
            if key == "DRAFTS":          # Giden Kutusu (yerel: geri alınabilir / zamanlanmış gönderimler)
                ob = NavItem(self.folder_box, "OUTBOX", FOLDERS["OUTBOX"][0], FOLDERS["OUTBOX"][1],
                             self.select_folder)
                ob.pack(fill="x")
                self.nav_items["OUTBOX"] = ob
        if self.current_folder.startswith("U:") and \
                not any(f["key"] == self.current_folder for f in self.user_folders):
            self.after_idle(lambda: self.select_folder("INBOX"))     # açık klasör silindi
        for k, item in self.nav_items.items():
            item.set_selected(k == self.current_folder)
        self.refresh_folders()
        if hasattr(self, "folder_title"):
            self.folder_title.configure(text=self.folder_label(self.current_folder))

    def _in_nav(self, e) -> bool:
        w = self.winfo_containing(e.x_root, e.y_root)
        while w is not None:
            if w is self._nav_area:
                return True
            w = getattr(w, "master", None)
        return False

    def _toggle_folder(self, key):
        self._expanded.symmetric_difference_update({key})
        self._rebuild_folder_nav()

    def _fill_move_menu(self, menu):
        menu.delete(0, "end")
        for key, name, depth in self._folder_tree():
            menu.add_command(label=("    " * depth) + name, command=lambda k=key: self.move_selected(k),
                             icon="trash" if key == "TRASH" else FOLDERS.get(key, ("", "folder"))[1])

    def _folder_context(self, key, event):
        m = tk.Menu(self, tearoff=False)
        if self._add_read_all_items(m, key):
            m.add_separator()
        if key not in NO_DROP:
            m.add_command(label="Bu klasörü eşitle", command=lambda: self._quick_sync([key], full=True),
                          state="normal" if self.online else "disabled")
        if key == "INBOX" or key.startswith("U:"):
            m.add_separator()
            m.add_command(label="Yeni alt klasör...", command=lambda: self.create_folder(key))
        if key.startswith("U:"):
            m.add_command(label="Yeniden adlandır...", command=lambda: self.rename_folder(key))
            m.add_command(label="Klasörü sil", command=lambda: self.delete_folder(key))
        if key == "TRASH":
            m.add_separator()
            m.add_command(label="Silinmiş öğeleri boşalt", command=self.empty_trash)
        while m.index("end") is not None and m.type("end") == "separator":
            m.delete("end")
        if m.index("end") is None:
            return
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()

    # ---- klasörün tümünü okundu / okunmadı
    READ_ALL_SKIP = ("OUTBOX", "DRAFTS", "SNOOZED")

    def _add_read_all_items(self, menu, key) -> bool:
        """Menüye 'Tümünü okundu / okunmadı olarak işaretle' ekler (sayılarla; değişecek ileti yoksa pasif)."""
        if key in self.READ_ALL_SKIP:
            return False
        for value, text in ((True, "Tümünü okundu olarak işaretle"), (False, "Tümünü okunmadı olarak işaretle")):
            if key == "UNREAD" and not value:      # 'Okunmamış' görünümünde tersi anlamsız
                continue
            n = self.db.read_change_count(key, value)
            menu.add_command(label=f"{text} ({n})" if n else text, state="normal" if n else "disabled",
                             command=lambda v=value: self.mark_folder_read(key, v))
        return True

    def _fill_read_all_menu(self, menu):
        menu.delete(0, "end")
        if not self._add_read_all_items(menu, self.current_folder):
            menu.add_command(label="Bu klasörde kullanılamaz", state="disabled")

    def mark_folder_read(self, key, value: bool):
        """Klasördeki tüm iletileri tek seferde okundu/okunmadı yapar: yerelde anında, sunucuda arka planda."""
        rows = self.db.read_change_rows(key, value)
        name = self.folder_label(key)
        if not rows:
            self.set_status(f"'{name}' klasöründe değiştirilecek ileti yok.")
            return
        if self._read_timer:
            self.after_cancel(self._read_timer)
            self._read_timer = None
        ids = [r["id"] for r in rows]
        self.db.set_read(ids, value)
        self.refresh_folders()
        self.load_messages()
        state = "okundu" if value else "okunmadı"
        self.db.log("READ_ALL", f"{name}: {len(ids)} ileti {state}")
        items = self._server_items(rows)
        if not (items and self.backend):
            self.set_status(f"'{name}': {len(ids)} ileti {state} olarak işaretlendi.")
            return
        if not self.online:
            self.set_status(f"'{name}': {len(ids)} ileti {state} olarak işaretlendi (çevrimdışı: yalnızca bu "
                            "bilgisayarda).")
            return
        self.set_status(f"'{name}': {len(ids)} ileti {state} olarak işaretlendi, sunucuya yazılıyor...")
        self.run_bg(lambda: self.backend.set_flag(items, "\\Seen", value),
                    lambda _: self.set_status(f"'{name}': {len(items)} ileti sunucuda {state} olarak işaretlendi."),
                    lambda e: self.set_status(f"Sunucu işlemi başarısız: {e}"))

    def _folder_op_ready(self) -> bool:
        if self.demo or not self.backend or not self.backend.supports_user_folders:
            messagebox.showinfo(APP_NAME, "Klasör yönetimi Exchange ve Microsoft 365 hesaplarında kullanılabilir.",
                                parent=self)
            return False
        return self.ensure_password()

    def _run_folder_op(self, op, status):
        self.set_status(status)

        def task():
            op()
            self.backend.refresh_user_folders()

        def done(_):
            self._rebuild_folder_nav()
            self.set_status("Klasörler güncellendi.")
        self.run_bg(task, done, lambda e: messagebox.showerror("Klasör işlemi", str(e), parent=self))

    def create_folder(self, parent):
        if not self._folder_op_ready():
            return
        name = ask_text(self, "Yeni klasör", f"'{self.folder_label(parent)}' altında oluşturulacak klasörün adı:")
        if name:
            self._expanded.add(parent)
            self._run_folder_op(lambda: self.backend.create_folder(name, parent), f"'{name}' oluşturuluyor...")
            self.db.log("FOLDER_CREATE", f"{self.folder_label(parent)} / {name}")

    def rename_folder(self, key):
        if not self._folder_op_ready():
            return
        old = self.folder_label(key)
        name = ask_text(self, "Yeniden adlandır", "Klasörün yeni adı:", old)
        if name and name != old:
            self._run_folder_op(lambda: self.backend.rename_folder(key, name), "Klasör yeniden adlandırılıyor...")
            self.db.log("FOLDER_RENAME", f"{old} -> {name}")

    def delete_folder(self, key):
        if not self._folder_op_ready():
            return
        name = self.folder_label(key)
        if not messagebox.askyesno("Klasörü sil", f"'{name}' klasörü, alt klasörleri ve içindeki tüm iletiler "
                                                  "Silinmiş Öğeler'e taşınacak. Devam edilsin mi?", parent=self):
            return
        self._run_folder_op(lambda: self.backend.delete_folder(key), f"'{name}' siliniyor...")
        self.db.log("FOLDER_DELETE", name)
        self.after(1500, lambda: self.sync_folder_bg("TRASH"))

    # ---- sürükle-bırak
    def _nav_item_at(self, x, y):
        w = self.winfo_containing(x, y)
        while w is not None and not isinstance(w, NavItem):
            w = getattr(w, "master", None)
        if w is None or w.key in NO_DROP or w.key == self.current_folder:
            return None
        return w

    def _on_drag(self, x, y):
        target = self._nav_item_at(x, y)
        for item in self.nav_items.values():
            item.set_drop(item is target)
        return self.folder_label(target.key) if target else None

    def _on_drop(self, x, y):
        target = self._nav_item_at(x, y)
        for item in self.nav_items.values():
            item.set_drop(False)
        if target:
            self.move_selected(target.key)

    # ---- canlı yoklama
    def _schedule_live_poll(self):
        if self._poll_job:
            self.after_cancel(self._poll_job)
        self._poll_job = self.after(LIVE_POLL_MS, self._live_poll)

    def _live_poll(self):
        self._poll_job = None
        # Tam eşitleme sürerken de yoklanır: açılıştaki uzun eşitleme yeni postaları geciktirmesin
        if self.online and not self._polling:
            keys = ["INBOX"]
            if self.current_folder not in ("INBOX", "UNREAD", "FLAGGED"):
                keys.append(self.current_folder)
            self._quick_sync(keys, notify=True)
        self._schedule_live_poll()

    def _quick_sync(self, keys, full=False, notify=False):
        """Seçili klasörleri arka planda hızlıca yoklar; yeni iletiler listeye anında düşer."""
        if not self.online:
            return

        def task():
            n = 0
            for k in keys:
                n += self.backend.sync_folder_locked(k) if full else self.backend.sync_recent(k)
            return n

        def failed(e):
            self._polling = False
            log.info("Yoklama: %s", e)

        def done(n):
            self._polling = False
            self.refresh_folders()
            if self.current_folder in (*keys, "UNREAD", "FLAGGED"):
                self.load_messages()
            if n and notify:
                self.set_status(f"{n} yeni ileti geldi.")
                self._notify_new(n)
        self._polling = True
        self.run_bg(task, done, failed, executor=self.poll_executor)

    def refresh_folders(self):
        counts = self.db.folder_counts()
        self._set_active_unread(counts.get("INBOX", (0, 0))[1])
        for key, item in self.nav_items.items():
            total, unread = counts.get(key, (0, 0))
            if key in ("DRAFTS", "FLAGGED", "SNOOZED"):
                item.set_count(total, False, muted=True)
            elif key == "OUTBOX":
                item.set_count(total, bool(total))
            elif key in ("SENT", "TRASH"):
                item.set_count(0, False)
            else:
                item.set_count(unread, bool(unread))

    def set_filter(self, unread_only: bool):
        self.unread_only = unread_only
        self._update_filter_buttons()
        self.load_messages(keep_selection=False)

    def _update_filter_buttons(self):
        for key, lb in self.filter_btns.items():
            active = (key == "unread") == self.unread_only
            lb.configure(fg=P.brand if active else P.muted, font=(F.semibold if active else F.ui, 9))
        self._update_view_toggles()

    def _debounced_search(self):
        if self._search_job:
            self.after_cancel(self._search_job)
        self._search_job = self.after(300, lambda: self.load_messages(keep_selection=False))

    def sort_by(self, key):
        if self.sort_col == key:
            self.sort_desc = not self.sort_desc
        else:
            self.sort_col, self.sort_desc = key, key in ("date", "flag", "att", "imp")
        self.sort_var.set(key)
        self.sort_btn.set_text(f"{dict(SORTS)[key]} {'↓' if self.sort_desc else '↑'}")
        self.load_messages()

    def load_messages(self, keep_selection=True, select_index: int | None = None):
        query = self.search.get()
        search, filters = parse_search(query) if query else ("", {})
        scope = "*" if query and self.search_all_var.get() else self.current_folder
        sent_view = self.current_folder in ("SENT", "DRAFTS", "OUTBOX") and scope != "*"
        sort = "to" if (self.sort_col == "from" and sent_view) else self.sort_col
        rows = self.db.list_messages(scope, search, sort, self.sort_desc, unread_only=self.unread_only,
                                     filters=filters)
        grouped = self.sort_col == "date"
        show_folder = scope == "*" or self.current_folder in VIRTUAL
        outbox = {}
        if self.current_folder == "OUTBOX" or scope == "*":
            outbox = {r["msg_id"]: r for r in self.db._all("SELECT msg_id, send_at, state FROM outbox")}
        fmap = self._follow_map = self.db.followup_map()      # takip son tarihleri (küçük tablo)
        items = []
        conv = grouped and not query
        pairs = self._group_conversations(rows) if conv else [(r, None) for r in rows]
        cat_split = split_categories
        for r, thread in pairs:
            to_view = sent_view or (scope == "*" and r["folder"] in ("SENT", "DRAFTS", "OUTBOX"))
            who = display_names(r["to_addrs"]) if to_view else display_name(r["sender"])
            if r["folder"] == "DRAFTS":
                who = f"[Taslak] {who}" if who else "[Taslak]"
            preview = r["preview"] or ""
            ob = outbox.get(r["id"])
            if ob is not None:
                if ob["state"] == "failed":
                    who = f"[Gönderilemedi] {who}"
                else:
                    from .main_features import _db_to_local
                    from .features import human_time
                    when = _db_to_local(ob["send_at"])
                    preview = (f"Gönderim: {human_time(when)} — " if when else "") + preview
            snoozed = r["snooze_until"] is not None and self.current_folder == "SNOOZED"
            if snoozed:
                from .main_features import _db_to_local
                from .features import human_time
                when = _db_to_local(r["snooze_until"])
                if when:
                    preview = f"Geri dönüş: {human_time(when)} — " + preview
            group = None
            if grouped:
                group = "Sabitlenmiş" if (r["pinned"] and self.current_folder != "SNOOZED") else date_group(r["date"])
            items.append({
                "id": r["id"], "who": who or "(alıcı yok)",
                "key": email_of(r["to_addrs"] if to_view else r["sender"]),
                "subject": r["subject"], "preview": preview,
                "date_str": format_date_short(r["date"]), "group": group,
                "unread": not r["is_read"] and r["folder"] not in ("SENT", "DRAFTS", "OUTBOX"),
                "flagged": bool(r["is_flagged"]), "att": bool(r["has_attachments"]), "importance": r["importance"],
                "pinned": bool(r["pinned"]), "snoozed": snoozed,
                **(self.follow_fields(r["id"]) if r["is_flagged"] and r["id"] in fmap else {}),
                "cls": r["classification"] if r["classification"] not in ("", "Genel") else "",
                "folder_label": self.folder_label(r["folder"]) if show_folder else "",
                "cats": cat_split(r["categories"]) if r["categories"] else (),
            })
            if thread is not None and len(thread["ids"]) > 1:
                it = items[-1]
                it.update(members=thread["ids"], count=len(thread["ids"]),
                          unread=bool(thread["unread"]) and r["folder"] not in ("SENT", "DRAFTS", "OUTBOX"),
                          att=it["att"] or thread["att"], flagged=it["flagged"] or thread["flag"])
        if query:
            desc = []
            labels = {"from": "kimden", "to": "kime", "subject": "konu", "after": "sonra", "before": "önce"}
            for k, v in filters.items():
                if k in ("att", "kind", "period") or (k in ("after", "before") and "period" in filters):
                    continue            # aşağıda okunur biçimde eklenir
                if k in labels:
                    desc.append(f"{labels[k]}: {v[:10] if k in ('after', 'before') else v}")
                elif v:
                    desc.append({"has_att": "ekli", "unread": "okunmamış", "flagged": "bayraklı"}.get(k, k))
            desc += self._att_criteria(filters)
            crit = (f"'{search}'" if search else "") + (("  •  " if search and desc else "") + ", ".join(desc))
            self.search_info_lbl.configure(text=f"{crit} için {len(rows)} sonuç" + self._att_status(search, filters))
            self._att_decorate(items, search, filters)
            self.search_info.pack(fill="x", before=self.msg_list)
        else:
            self.search_info.pack_forget()
        self._search_after_local(search, filters, scope)
        if query:
            empty = "Sonuç bulunamadı"
        elif self.unread_only:
            empty = "Okunmamış ileti yok"
        elif self.current_folder == "SNOOZED":
            empty = "Ertelenmiş ileti yok"
        elif self.current_folder == "OUTBOX":
            empty = "Gönderilmeyi bekleyen ileti yok"
        else:
            empty = "Bu klasör boş"
        self.msg_list.set_empty_text(empty)
        self.msg_list.set_rows(items, grouped, keep=keep_selection, select_index=select_index)
        if not items:
            self.reading.clear(empty)
            self._update_actions([])
        self.set_status(f"{len(rows)} öğe")

    def selected_ids(self) -> list[int]:
        return self.msg_list.selection()

    def _on_select(self, ids):
        self._update_actions(ids)
        if not ids:
            self.reading.clear()
            return
        if len(ids) > 1:
            self.reading.clear(f"{len(ids)} öğe seçildi")
            return
        mid = ids[0]
        if self.reading.msg_id == mid:
            return
        row = self.db.get_message_view(mid)
        if not row:
            return
        self.reading.show(row)
        if self._read_timer:
            self.after_cancel(self._read_timer)
            self._read_timer = None
        if not row["is_read"]:
            self._read_timer = self.after(800, lambda: self._auto_mark_read(mid))

    def _auto_mark_read(self, mid):
        self._read_timer = None
        if self.selected_ids() == [mid]:
            self._set_read([mid], True)

    def _open_message(self, mid=None):
        ids = [mid] if mid else self.selected_ids()
        if not ids:
            return
        row = self.db.get_message_view(ids[0])
        if not row:
            return
        if row["folder"] == "DRAFTS":
            self.open_draft(self.db.get_message(ids[0]))
        else:
            MessageWindow(self, row)
            if not row["is_read"]:
                self._set_read([row["id"]], True)

    def _on_context(self, event):
        self.ctx_menu.tk_popup(event.x_root, event.y_root)

    # ================================================================ ileti işlemleri
    def _remote(self, fn, *args):
        if not self.online or fn is None:
            return
        self.run_bg(lambda: fn(*args), None, lambda e: self.set_status(f"Sunucu işlemi başarısız: {e}"))

    def _server_items(self, rows):
        return [(r["folder"], r["uid"]) for r in rows if r["uid"] is not None]

    def _set_read(self, ids, value: bool):
        rows = self.db.get_meta(ids)
        self.db.set_read(ids, value)
        for i in ids:
            self.msg_list.update_row(i, unread=not value)
        self.refresh_folders()
        items = self._server_items(rows)
        if items and self.backend:
            self._remote(self.backend.set_flag, items, "\\Seen", value)

    def mark_read(self, value: bool):
        ids = self.action_ids()
        if ids:
            if self._read_timer:
                self.after_cancel(self._read_timer)
                self._read_timer = None
            self._set_read(ids, value)

    def toggle_read(self):
        ids = self.action_ids()
        if ids:
            rows = self.db.get_meta(ids)
            self.mark_read(not all(r["is_read"] for r in rows))

    def toggle_flag(self):
        ids = self.selected_ids()
        if not ids:
            return
        rows = self.db.get_meta(ids)
        value = not all(r["is_flagged"] for r in rows)
        self._flag_ids(ids, value)

    def move_selected(self, target: str, ids=None):
        ids = list(ids) if ids else self.action_ids()
        if not ids:
            return
        rows = [r for r in self.db.get_meta(ids) if r["folder"] != target]
        if not rows:
            return
        remote_rows = [r for r in rows if r["uid"] is not None]
        if remote_rows and not self.ensure_password():
            messagebox.showwarning(APP_NAME, "Sunucudaki iletileri taşımak için oturum açmalısınız.", parent=self)
            return
        idx = self.msg_list.first_selected_index()
        for r in rows:
            if r["folder"] == "OUTBOX":
                self.db.outbox_remove(r["id"])
                self._close_undo_toast(r["id"])
        local_ids = [r["id"] for r in rows if r["uid"] is None]
        if remote_rows:
            self.db.delete_messages([r["id"] for r in remote_rows])
            items = self._server_items(remote_rows)

            self.run_bg(lambda: self.backend.move(items, target), lambda _: self.sync_folder_bg(target),
                        lambda e: self.set_status(
                f"Taşıma başarısız, iletiler bir sonraki eşitlemede geri gelecek: {e}"))
        if local_ids:
            self.db.move_local(local_ids, target)
        self.db.log("MOVE", f"{len(rows)} ileti -> {self.folder_label(target)}: "
                            + "; ".join((r["subject"] or "")[:60] for r in rows[:5]))
        self.reading.clear()
        self.load_messages(keep_selection=False, select_index=idx)
        self.refresh_folders()
        self.set_status(f"{len(rows)} öğe '{self.folder_label(target)}' klasörüne taşındı.")

    def delete_selected(self, ids=None):
        ids = list(ids) if ids else self.action_ids()
        if not ids:
            return
        rows = self.db.get_meta(ids)
        trash_rows = [r for r in rows if r["folder"] == "TRASH"]
        if trash_rows:
            if not messagebox.askyesno("Kalıcı olarak sil",
                                       f"{len(trash_rows)} öğe kalıcı olarak silinecek. Emin misiniz?", parent=self):
                return
            remote = self._server_items(trash_rows)
            if remote and not self.ensure_password():
                return
            idx = self.msg_list.first_selected_index()
            self.db.delete_messages([r["id"] for r in trash_rows])
            if remote:
                self._remote(self.backend.delete_permanent, remote)
            self.db.log("DELETE_PERMANENT", f"{len(trash_rows)} ileti")
            self.reading.clear()
            self.load_messages(keep_selection=False, select_index=idx)
            self.refresh_folders()
        if len(trash_rows) < len(rows):
            self.move_selected("TRASH", ids=[r["id"] for r in rows if r["folder"] != "TRASH"])

    def empty_trash(self):
        rows = self.db.list_messages("TRASH")
        if not rows:
            messagebox.showinfo(APP_NAME, "Silinmiş Öğeler klasörü zaten boş.", parent=self)
            return
        if not messagebox.askyesno(APP_NAME, f"Silinmiş Öğeler klasöründeki {len(rows)} öğe kalıcı olarak silinecek. "
                                             "Devam edilsin mi?", parent=self):
            return
        remote = self._server_items(rows)
        if remote and not self.ensure_password():
            return
        self.db.delete_folder_contents("TRASH")
        if remote:
            self._remote(self.backend.delete_permanent, remote)
        self.db.log("EMPTY_TRASH", f"{len(rows)} ileti")
        self.load_messages(keep_selection=False)
        self.refresh_folders()

    # ================================================================ yazma
    def _default_sig(self, kind: str = "new") -> dict | None:
        """Varsayılan imza (yeni ileti / yanıt-iletme), metni boşsa None."""
        from .. import signatures as S
        sig = S.default(self.cfg, kind)
        if not sig:
            return None
        text, html_out = S.rendered(self.cfg, sig)
        return sig if (text.strip() or html_out.strip()) else None

    def new_mail(self, to: str = "", cc: str = "", bcc: str = ""):
        ComposeWindow(self, to=to, cc=cc, bcc=bcc, signature=self._default_sig("new"))

    def _target_row(self, msg_id=None):
        if msg_id is None:
            ids = self.selected_ids()
            if not ids:
                return None
            msg_id = ids[0]
        return self.db.get_message(msg_id)

    def reply(self, msg_id=None, reply_all=False, row=None):
        row = row if row is not None else self._target_row(msg_id)
        if not row:
            return
        me = self.cfg.my_address.lower()
        to_list = parse_recipients(row["to_addrs"] if row["folder"] == "SENT" else row["sender"])
        cc_list = []
        if reply_all:
            if row["folder"] != "SENT":
                to_list += parse_recipients(row["to_addrs"])
            cc_list = parse_recipients(row["cc_addrs"])
        seen, to_final, cc_final = set(), [], []
        for lst, out in ((to_list, to_final), (cc_list, cc_final)):
            for name, addr in lst:
                if addr.lower() == me or addr.lower() in seen:
                    continue
                seen.add(addr.lower())
                out.append(f"{name} <{addr}>" if name else addr)
        ComposeWindow(self, to=", ".join(to_final), cc=", ".join(cc_final),
                      subject=prefixed_subject(row["subject"], "YNT:", REPLY_PREFIXES),
                      signature=self._default_sig("reply"), quote_row=row,
                      in_reply_to=row["message_id"],
                      references=row["references_hdr"], classification=row["classification"] or "Genel")

    def forward(self, msg_id=None, row=None, to: str = ""):
        row = row if row is not None else self._target_row(msg_id)
        if not row:
            return
        atts = [{"filename": a["filename"], "data": a["data"], "content_type": a["content_type"], "size": a["size"]}
                for a in extract_attachments(row["raw"])]
        ComposeWindow(self, to=to, subject=prefixed_subject(row["subject"], "İLT:", FORWARD_PREFIXES),
                      signature=self._default_sig("reply"), quote_row=row, attachments=atts,
                      classification=row["classification"] or "Genel")

    def open_draft(self, row):
        atts = [{"filename": a["filename"], "data": a["data"], "content_type": a["content_type"], "size": a["size"]}
                for a in extract_attachments(row["raw"])]
        ComposeWindow(self, to=row["to_addrs"], cc=row["cc_addrs"], bcc=row["bcc_addrs"], subject=row["subject"],
                      body=row["body_text"], attachments=atts, in_reply_to=row["in_reply_to"],
                      references=row["references_hdr"], importance=row["importance"],
                      classification=row["classification"] or "Genel", draft_id=row["id"], draft_uid=row["uid"],
                      source_html=row["body_html"] or None, source_raw=row["raw"])

    # ================================================================ diğer
    def open_address_book(self, picker=None, parent=None):
        if self._address_book and self._address_book.winfo_exists() and picker is None:
            self._address_book.deiconify()
            self._address_book.lift()
            return self._address_book
        win = AddressBookWindow(self, picker=picker, parent=parent)
        if picker is None:
            self._address_book = win
        return win

    def show_sender_card(self):
        row = self._target_row()
        if not row:
            return
        from .contact_card import ContactCard
        field = row["to_addrs"] if row["folder"] in ("SENT", "DRAFTS", "OUTBOX") else row["sender"]
        items = parse_recipients(field)
        if items:
            name, addr = items[0]
            ContactCard.show(self, name or addr, addr)

    def find_from_sender(self):
        row = self._target_row()
        if row:
            self.search_all_var.set(True)
            self.search.set(email_of(row["sender"]))
            self.search.entry.focus_set()

    def export_eml(self):
        row = self._target_row()
        if not row or not row["raw"]:
            return
        name = safe_filename((row["subject"] or "ileti")[:80]) + ".eml"
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".eml", initialfile=name,
                                            filetypes=[("E-posta iletisi", "*.eml")])
        if path:
            Path(path).write_bytes(row["raw"])
            self.db.log("EXPORT_EML", f"{row['subject']} -> {path}")
            self.set_status(f"Kaydedildi: {path}")

    def import_eml(self):
        path = filedialog.askopenfilename(parent=self, filetypes=[("E-posta iletisi", "*.eml"), ("Tümü", "*.*")])
        if path:
            self._import_eml_path(path)

    def _import_eml_path(self, path):
        try:
            info = parse_message(Path(path).read_bytes())
        except Exception as e:
            messagebox.showerror(APP_NAME, f"Dosya okunamadı: {e}", parent=self)
            return
        info.update(folder="INBOX", is_read=1)
        new_id = self.db.insert_message(info)
        self.refresh_folders()
        if new_id:
            MessageWindow(self, self.db.get_message(new_id))
        self.load_messages()

    def open_signatures(self):
        from .signature_editor import SignatureEditor
        SignatureEditor(self)

    def open_settings(self):
        a = self.cfg.account
        old = (a.account_type, self.cfg.login_user, a.ews_server, a.imap_host, a.m365_client_id)
        u = self.cfg.ui
        old_look = (self.cfg.company.brand_color, u.theme, u.show_preview)
        dlg = SettingsDialog(self, self.cfg, self.demo)
        self.wait_window(dlg)
        if not dlg.saved:
            return
        self.db.log("SETTINGS_CHANGED")
        new = (a.account_type, self.cfg.login_user, a.ews_server, a.imap_host, a.m365_client_id)
        if new != old and not self.demo:
            messagebox.showinfo(APP_NAME, "Hesap bağlantı bilgileri değişti. Yeni ayarlarla oturum açmak için giriş "
                                          "ekranına dönülecek.", parent=self)
            self.relogin = True
            self.on_close()
            return
        if a.remember_password and self._session_password and a.account_type != "m365":
            save_password(self.cfg.login_user, self._session_password)
        if (self.cfg.company.brand_color, u.theme, u.show_preview) != old_look:
            self.reload_ui()
            return
        if self.backend:
            self.backend.reset()
        self._update_conn_label()
        self.refresh_folders()
        self.load_messages()
        self._schedule_auto_sync()

    def sign_out(self):
        if not self.demo:
            if not messagebox.askyesno("Oturumu kapat", "Oturumunuz kapatılacak ve kayıtlı kimlik bilgileriniz bu "
                                                        "bilgisayardan silinecek. Devam edilsin mi?", parent=self):
                return
            try:
                if self.cfg.account.account_type == "m365":
                    self.backend.sign_out()
                else:
                    delete_password(self.cfg.login_user)
            except Exception:
                log.exception("Oturum kapatma")
            self.db.log("SIGN_OUT", self.cfg.account.email)
        self.relogin = True
        self.on_close()

    def send_feedback(self):
        from .feedback import open_feedback
        open_feedback(self)

    def show_about(self):
        c = self.cfg.company
        head = "\n".join(x for x in (f"{APP_NAME} {__version__}", c.company_name.strip()) if x)
        tail = f"\n\n{c.it_support.strip()}" if c.it_support.strip() else ""
        messagebox.showinfo("Hakkında", f"{head}\n\nExchange Server (EWS), Microsoft 365 (Graph) ve IMAP/SMTP "
                                        f"destekli kurumsal e-posta istemcisi.{tail}", parent=self)

    def report_callback_exception(self, exc, val, tb):
        log.error("Beklenmeyen hata:\n%s", "".join(traceback.format_exception(exc, val, tb)))
        messagebox.showerror("Beklenmeyen hata", f"{exc.__name__}: {val}\n\nAyrıntılar app.log dosyasında.",
                             parent=self)

    def _set_ui(self, key, value, reload=True):
        setattr(self.cfg.ui, key, value)
        self.cfg.save()
        if reload:
            self.reload_ui()
        else:
            self.load_messages(keep_selection=False)

    def on_close(self):
        if getattr(self, "_closing", False):
            return
        if not getattr(self, "_close_confirmed", False) and self._pending_sends_block_close():
            return
        self._closing = True
        if self._poll_job:
            self.after_cancel(self._poll_job)
        for job in (getattr(self, "_tick_job", None), getattr(self, "_queue_job", None),
                    getattr(self, "_outbox_job", None), self._sync_job,
                    self._search_job, self._read_timer, getattr(self, "_batch_job", None)):
            if job:
                try:
                    self.after_cancel(job)
                except tk.TclError:
                    pass
        try:
            self.toasts.close_all()
            self.send_bars.close_all()
        except Exception:  # noqa: BLE001
            pass
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.sync_executor.shutdown(wait=False, cancel_futures=True)
        self.dir_executor.shutdown(wait=False, cancel_futures=True)
        self.poll_executor.shutdown(wait=False, cancel_futures=True)
        if self.backend is not None:
            # yarıda kalan arka plan eşitlemesi kapanan veritabanına yazmaya çalışmasın
            self.backend.cancelled = True
            self.backend.on_progress = self.backend.on_batch = self.backend.on_folders = None
            self.backend.on_new = None
        self.local_executor.shutdown(wait=False, cancel_futures=True)
        self._shutdown_accounts()
        self._shutdown_server_search()
        self._shutdown_att_index()
        self._shutdown_pst()
        from .compose_tools import cleanup_temp_files
        cleanup_temp_files()          # önizleme / yazdırma için açılan geçici sayfalar
        self.drafts.shutdown()
        self._stop_animations()
        try:
            self.db.close()
        finally:
            self.destroy()

    def _stop_animations(self):
        """Dönen ilerleme çubukları ve uyarı animasyonları pencere yok edilmeden durdurulur; aksi hâlde
        bekleyen zamanlayıcıları 'application has been destroyed' hatası verir (ör. tema değişimi, çıkış)."""
        a = getattr(self, "_center_alert", None)
        if a is not None:
            try:
                a.close()
            except Exception:  # noqa: BLE001
                pass
        stack = [self]
        while stack:
            w = stack.pop()
            try:
                if isinstance(w, ttk.Progressbar):
                    w.stop()
                stack.extend(w.winfo_children())
            except tk.TclError:
                pass
        # Bu pencereye ait bekleyen tüm zamanlayıcılar (giden kutusu, kuyruk boşaltma vb.) iptal edilir:
        # yok edildikten sonra tetiklenip konsola hata yazmasınlar.
        try:
            for job in self.tk.splitlist(self.tk.call("after", "info")):
                # ham Tcl iptali: after_cancel() Python komutunu da siler; zamanlayıcıyı alt pencere kurduysa
                # o pencere yok edilirken aynı komut ikinci kez silinmeye çalışılır (TclError)
                try:
                    self.tk.call("after", "cancel", job)
                except tk.TclError:
                    pass
        except tk.TclError:
            pass


class MessageWindow(tk.Toplevel):
    """İletiyi ayrı pencerede gösterir."""

    def __init__(self, app: MainWindow, row):
        super().__init__(app)
        self.configure(bg=P.surface)
        self.title(row["subject"] or "(Konu yok)")
        self.geometry("960x760")
        bar = tk.Frame(self, bg=P.surface)
        bar.pack(fill="x", padx=12, pady=8)
        mid = row["id"]
        IconButton(bar, "Yanıtla", "reply", lambda: app.reply(mid)).pack(side="left")
        IconButton(bar, "Tümünü Yanıtla", "reply_all", lambda: app.reply(mid, True)).pack(side="left")
        IconButton(bar, "İlet", "forward", lambda: app.forward(mid)).pack(side="left")
        IconButton(bar, "Kapat", "cancel", self.destroy).pack(side="right")
        hline(self)
        pane = ReadingPane(self, app, show_actions=False)
        pane.pack(fill="both", expand=True)
        pane.show(row)
        self.bind("<Escape>", lambda e: self.destroy())
