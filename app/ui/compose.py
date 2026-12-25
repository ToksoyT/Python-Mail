"""Yeni ileti / yanıt / iletme penceresi ve kurumsal gönderim politikaları."""
from __future__ import annotations

import mimetypes
import os
import re
import tkinter as tk
from email import policy
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .. import compose_html as CH
from ..attachments_save import is_blocked
from ..mail_service import build_message, parse_message
from ..utils import format_address, html_to_text, human_size, is_internal, is_valid_email, parse_recipients
from .rich_editor import RichEditor
from ..config import clean_display_name
from .ribbon import LargeButton, RibbonGroup, SendButton, SmallButton, ribbon_bg, ribbon_separator, separator_color
from .theme import F, P, chip_colors, icon
from .widgets import AutocompleteEntry

AUTOSAVE_MS = 120_000               # değişiklik varsa iki dakikada bir taslak olarak kaydedilir
QUOTE_PANE_H = 260

IMPORTANCE = {"Normal": "normal", "Yüksek": "high", "Düşük": "low"}
CLASSIFICATIONS = ["Genel", "Şirket İçi", "Gizli", "Çok Gizli"]
CLASS_PREFIX = {"Genel": "", "Şirket İçi": "[ŞİRKET İÇİ]", "Gizli": "[GİZLİ]", "Çok Gizli": "[ÇOK GİZLİ]"}
CONFIDENTIAL = ("Gizli", "Çok Gizli")
ATTACH_HINT_RE = re.compile(r"\b(ekte|ekteki|ekli|eklidir|ekinde|ekindeki|ek olarak|attached|attachment)\b",
                            re.IGNORECASE)


class ComposeWindow(tk.Toplevel):
    def __init__(self, app, to="", cc="", bcc="", subject="", body="", attachments=None,
                 in_reply_to="", references="", importance="normal", classification="Genel",
                 draft_id=None, draft_uid=None, signature=None, quote_row=None, source_html=None,
                 source_raw=None):
        """body: düz metin başlangıç gövdesi; signature: eklenecek imza; quote_row: yanıtlanan / iletilen ileti
        (HTML alıntı olarak eklenir); source_html + source_raw: yeniden açılan taslak / geri alınan gönderim."""
        super().__init__(app)
        self.app = app
        self.cfg = app.cfg
        self.db = app.db
        self.in_reply_to = in_reply_to
        self.references = references
        self.draft_id = draft_id
        # sunucudaki taslak kimliği — taslak yükleme işleri aynı paylaşılan kutuyu sırayla günceller
        self.server = {"uid": draft_uid}
        self.attachments: list[dict] = list(attachments or [])
        self._sending = False
        self._closed = False
        self.sig = None               # editördeki imza (ayar kaydı)
        self._sig_images: dict = {}   # imza resimleri {cid: (bayt, tür)}
        self.quote_html: str | None = None
        self._quote_text: str | None = None
        self._quote_raw: bytes | None = None
        self._quote_images: dict | None = None     # None: henüz çözülmedi
        self._quote_rendered = False
        self.quote_on = False
        self._autosave_job = None

        self.configure(bg=P.surface)
        self.title(subject or "Yeni ileti")
        w = min(1280, app.winfo_screenwidth() - 80)       # tam şerit ~1240 px; dar ekranda kısa görünüme geçer
        self.geometry(f"{w}x800+{max(0, min(app.winfo_rootx() + 120, app.winfo_screenwidth() - w - 20))}+{app.winfo_rooty() + 30}")
        self.minsize(760, 540)
        self._build()

        self.to_entry.insert(0, to or "")
        self.cc_entry.insert(0, cc or "")
        self.bcc_entry.insert(0, bcc or "")
        if bcc:
            self._toggle_bcc(True)
        self.subject_var.set(subject or "")
        ed = self.editor
        if source_html:
            self._load_source(source_html, source_raw)
        else:
            if body:
                ed.insert_plain(body.strip("\n"), "1.0")
            if signature:
                ed.text.insert("end-1c", "\n\n")
                self._apply_signature(signature, "end-1c")
        if quote_row is not None:
            self._set_quote(CH.quote_html(quote_row), CH.quote_text(quote_row), quote_row["raw"],
                            f"{quote_row['sender'] or ''} — {quote_row['subject'] or '(Konu yok)'}")
        ed.text.mark_set("insert", "1.0")
        ed.text.edit_reset()
        ed.text.edit_modified(False)
        self.importance_var.set({v: k for k, v in IMPORTANCE.items()}.get(importance, "Normal"))
        self.class_var.set(classification if classification in CLASSIFICATIONS else "Genel")
        self._refresh_attachments()
        self._update_class_chip()
        self._check_external_live()
        self.update_idletasks()
        self._snapshot = self._state()
        self._sig_status()

        (ed.text if to else self.to_entry).focus_set()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.bind("<Control-Return>", lambda e: (self.send(), "break")[1])
        self.bind("<Control-s>", lambda e: (self.save_draft(), "break")[1])
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._autosave_job = self.after(AUTOSAVE_MS, self._autosave)
        from .dnd import enable_file_drop
        self.drop_enabled = enable_file_drop(self, self._on_dropped)

    def _on_destroy(self, e):
        if e.widget is self:
            self._closed = True
            if self._autosave_job:
                try:
                    self.after_cancel(self._autosave_job)
                except tk.TclError:
                    pass
                self._autosave_job = None

    def _autosave(self):
        self._autosave_job = None
        if self._closed or not self.winfo_exists():
            return
        if not self._sending and self._state() != self._snapshot:
            if self.save_draft(silent=True):
                from datetime import datetime
                self.status.configure(text=f"Taslak otomatik kaydedildi ({datetime.now():%H:%M}).")
        self._autosave_job = self.after(AUTOSAVE_MS, self._autosave)

    # ---------------------------------------------------------------- arayüz
    def _build(self):
        # ---- şerit (ribbon): başlıklı gruplar, büyük simgeli düğmeler — Outlook masaüstü düzeni
        self._compact = False
        self._ribbon_need = None          # (ek gruplarla tam genişlik, ek gruplar olmadan genişlik)
        self.importance_var = tk.StringVar(value="Normal")
        self.class_var = tk.StringVar(value="Genel")
        self.receipt_var = tk.BooleanVar(value=False)
        self.ribbon = rb = tk.Frame(self, bg=ribbon_bg())
        rb.pack(fill="x")
        self._ribbon_inner = inner = tk.Frame(rb, bg=ribbon_bg())
        inner.pack(fill="x", padx=10, pady=(4, 0))
        self._large: list[LargeButton] = []
        self._small: list[tuple] = []      # (düğme, dar moddaki kısa metin ya da None)

        # sağdaki grup önce paketlenir: pencere daralınca soldakiler sıkışır, bu grup kaybolmaz
        g = RibbonGroup(inner, "Taslak")
        g.pack(side="right", fill="y")
        col = g.column()
        b = SmallButton(col, "Kaydet", "save", self.save_draft, "Taslağı kaydet (Ctrl+S)")
        b.pack(fill="both", expand=True)
        self._small.append((b, ""))
        b = SmallButton(col, "At", "delete", self.discard, "İletiyi at", color=P.muted)
        b.pack(fill="both", expand=True)
        self._small.append((b, ""))
        ribbon_separator(inner, side="right")

        g = RibbonGroup(inner, "Gönderim")
        g.pack(side="right", fill="y")
        col = g.column()
        b = SmallButton(col, "Zamanla...", "clock", self.schedule_send, "İleti seçtiğiniz zamanda gönderilsin")
        b.pack(fill="both", expand=True)
        self._small.append((b, ""))
        b = SmallButton(col, "Hemen gönder", "send", lambda: self.send(immediate=True),
                        "Geri alma süresi beklenmeden hemen gönder")
        b.pack(fill="both", expand=True)
        self._small.append((b, ""))
        ribbon_separator(inner, side="right")

        g = RibbonGroup(inner, "Ekle")
        g.pack(side="left", fill="y")
        self._big(g, "Dosya\nekle", "attach", self.add_files,
                  "Dosya ekle — dosyaları Gezgin'den bu pencereye sürükleyip de bırakabilirsiniz")
        self.sig_menu = tk.Menu(self, tearoff=False, postcommand=self._fill_sig_menu)
        self._big(g, "İmza\n", "signature", None, "İmza ekle / değiştir", menu=self.sig_menu)
        self._big(g, "Hızlı\nmetinler", "template", self.open_templates, "Sık kullandığınız metinleri tek tıkla ekleyin")
        ribbon_separator(inner)

        # geniş pencerede görünen ek gruplar: yer daralınca önce bunlar gizlenir (Outlook şeridi gibi)
        self._extra_widgets: list[tk.Widget] = []
        g = RibbonGroup(inner, "Resim ve bağlantı")
        g.pack(side="left", fill="y")
        self._big(g, "Resim\n", "photo", lambda: self.editor.insert_image_file(),
                  "Bilgisayarınızdan resim ekleyin (panodan yapıştırma da desteklenir)")
        self._big(g, "Ekran\nalıntısı", "fit", self.screen_clip,
                  "Ekranın bir bölgesini seçip iletiye resim olarak ekleyin")
        self._big(g, "Bağlantı\n", "link", lambda: self.editor.insert_link(), "Bağlantı ekle (Ctrl+K)")
        self._extra_widgets += [g, ribbon_separator(inner)]

        g = RibbonGroup(inner, "Kişiler")
        g.pack(side="left", fill="y")
        self._big(g, "Adres\ndefteri", "people", self.open_picker, "Alıcıları adres defterinden seçin")
        col = g.column()
        self.bcc_btn = SmallButton(col, "Gizli (BCC)", "hide", lambda: self._toggle_bcc(),
                                   "Gizli alıcı satırını göster / gizle")
        self.bcc_btn.pack(fill="both", expand=True)
        self._small.append((self.bcc_btn, ""))
        b = SmallButton(col, "Adları denetle", "check", self.check_names,
                        "Kime / Bilgi / Gizli alanlarındaki adresleri hemen denetle")
        b.pack(fill="both", expand=True)
        self._small.append((b, ""))
        ribbon_separator(inner)

        g = RibbonGroup(inner, "Etiketler")
        g.pack(side="left", fill="y")
        col = g.column()
        self.high_btn = SmallButton(col, "Yüksek önem", "important", lambda: self._toggle_importance("Yüksek"),
                                    "İletiyi yüksek önemli olarak işaretle", color=P.danger_fg)
        self.high_btn.pack(fill="both", expand=True)
        self.low_btn = SmallButton(col, "Düşük önem", "download", lambda: self._toggle_importance("Düşük"),
                                   "İletiyi düşük önemli olarak işaretle")
        self.low_btn.pack(fill="both", expand=True)
        self._small += [(self.high_btn, "Yüksek"), (self.low_btn, "Düşük")]
        col = g.column()
        cls_menu = tk.Menu(self, tearoff=False)
        for v in CLASSIFICATIONS:
            cls_menu.add_radiobutton(label=v, value=v, variable=self.class_var)
        self.class_btn = SmallButton(col, "", "lock", menu=cls_menu, tooltip="Gizlilik sınıflandırması")
        self.class_btn.pack(fill="both", expand=True)
        self.receipt_btn = SmallButton(col, "Okundu bilgisi", "read",
                                       lambda: self.receipt_var.set(not self.receipt_var.get()),
                                       "Alıcı iletiyi açınca okundu bilgisi iste")
        self.receipt_btn.pack(fill="both", expand=True)
        self._small += [(self.class_btn, "class"), (self.receipt_btn, "Okundu")]
        ribbon_separator(inner)

        g = RibbonGroup(inner, "Takip")
        g.pack(side="left", fill="y")
        self.await_reply = None          # None | timedelta | datetime (özel tarih)
        self.await_menu = tk.Menu(self, tearoff=False, postcommand=self._fill_await_menu)
        self._fill_await_menu()
        self.await_btn = self._big(g, "Yanıt\nbekle", "stopwatch", None,
                                   "Belirlediğiniz sürede yanıt gelmezse size hatırlatılır", menu=self.await_menu)

        sep = ribbon_separator(inner)
        g = RibbonGroup(inner, "Araçlar")
        g.pack(side="left", fill="y")
        self._big(g, "Yazdır\n", "print", self.print_message, "İletiyi yazdır")
        col = g.column()
        b = SmallButton(col, "Önizle", "preview", self.preview_message,
                        "İletinin alıcıda nasıl görüneceğini tarayıcıda gösterir")
        b.pack(fill="both", expand=True)
        b = SmallButton(col, "Tarih ve saat", "calendar", self.insert_datetime, "Bugünün tarihini ve saatini ekle")
        b.pack(fill="both", expand=True)
        self._extra_widgets += [sep, g]
        self._ribbon_order = list(inner.pack_slaves())
        self._extra_pack = {w: {k: v for k, v in w.pack_info().items() if k != "in"} for w in self._extra_widgets}
        self._extras_shown = True

        tk.Frame(self, bg=separator_color(), height=1).pack(fill="x")      # şeridin alt sınırı

        self.importance_var.trace_add("write", lambda *_: self._paint_options())
        self.class_var.trace_add("write", lambda *_: (self._paint_options(), self._update_class_chip()))
        self.receipt_var.trace_add("write", lambda *_: self._paint_options())
        self._paint_options()
        self.bind("<Configure>", self._on_resize, add="+")

        self.class_bar = tk.Label(self, font=(F.semibold, 9), anchor="w", padx=20, pady=4)
        self.ext_bar = tk.Label(self, text="", bg=P.warn_bg, fg=P.warn_fg, anchor="w", padx=20, pady=5,
                                font=(F.ui, 9))

        # ---- başlık: solda büyük Gönder, sağda Kimden / Kime / Bilgi / Konu
        self.header = tk.Frame(self, bg=P.surface)
        self.header.pack(fill="x", padx=(16, 20), pady=(12, 0))
        send_menu = tk.Menu(self, tearoff=False)
        send_menu.add_command(label="Gönderimi zamanla...", command=self.schedule_send)
        send_menu.add_command(label="Hemen gönder (geri alma süresi olmadan)", command=lambda: self.send(immediate=True))
        self.send_btn = SendButton(self.header, self.send, menu=send_menu)
        self.send_btn.pack(side="left", anchor="n", padx=(0, 14), pady=(6, 0))
        self.form = tk.Frame(self.header, bg=P.surface)
        self.form.pack(side="left", fill="x", expand=True)
        self.form.columnconfigure(1, weight=1)
        suggest = lambda term: self.db.suggest(term)  # noqa: E731
        remote = self._directory_suggest if (self.app.backend and self.app.backend.supports_directory
                                             and not getattr(self.app, "demo", False)) else None

        acc = self.cfg.account
        sender = format_address(clean_display_name(acc.display_name), acc.email) if acc.email else f"Demo Kullanıcı <{self.cfg.my_address}>"
        self._row_label(0, "Kimden", None)
        tk.Label(self.form, text=sender, bg=P.surface, fg=P.muted, font=(F.ui, 10), anchor="w").grid(
            row=0, column=1, sticky="w", pady=6)
        self._row_line(1)
        self._row_label(2, "Kime", self.open_picker)
        self.to_entry = AutocompleteEntry(self.form, suggest, remote, style="Flat.TEntry", font=(F.ui, 10))
        self.to_entry.grid(row=2, column=1, sticky="ew")
        self.bcc_toggle = tk.Label(self.form, text="Gizli", bg=P.surface, fg=P.brand, cursor="hand2", font=(F.ui, 9))
        self.bcc_toggle.grid(row=2, column=2, padx=(8, 0))
        self.bcc_toggle.bind("<Button-1>", lambda e: self._toggle_bcc())
        self._row_line(3)
        self._row_label(4, "Bilgi", self.open_picker)
        self.cc_entry = AutocompleteEntry(self.form, suggest, remote, style="Flat.TEntry", font=(F.ui, 10))
        self.cc_entry.grid(row=4, column=1, columnspan=2, sticky="ew")
        self._row_line(5)
        self.bcc_label = self._row_label(6, "Gizli", self.open_picker)
        self.bcc_entry = AutocompleteEntry(self.form, suggest, remote, style="Flat.TEntry", font=(F.ui, 10))
        self.bcc_line = self._row_line(7)
        self._bcc_visible = True
        self._toggle_bcc(False)
        self.subject_var = tk.StringVar()
        self.subject_var.trace_add("write", lambda *_: self.title(self.subject_var.get() or "Yeni ileti"))
        subj = ttk.Entry(self.form, textvariable=self.subject_var, style="Flat.TEntry", font=(F.semibold, 11))
        self._row_label(8, "Konu", None)
        subj.grid(row=8, column=1, columnspan=2, sticky="ew", pady=(4, 0))
        self._row_line(9)
        for e in (self.to_entry, self.cc_entry, self.bcc_entry):
            e.bind("<FocusOut>", lambda ev: self._check_external_live(), add="+")

        self.att_box = tk.Frame(self, bg=P.surface)
        self.att_info = tk.Label(self, text="", bg=P.surface, fg=P.muted, font=(F.ui, 8), anchor="w")

        foot = tk.Frame(self, bg=P.nav)
        foot.pack(fill="x", side="bottom")
        self.status = tk.Label(foot, text="Ctrl+Enter: Gönder    Ctrl+S: Taslağı kaydet    Ctrl+B/I/U: Biçim    "
                                          "Ctrl+K: Bağlantı    @Ad: kişiden bahset", bg=P.nav, fg=P.muted, font=(F.ui, 8), anchor="w")
        self.status.pack(side="left", fill="x", expand=True, padx=14, pady=3)
        self.sig_label = tk.Label(foot, text="", bg=P.nav, fg=P.muted, font=(F.ui, 8))
        self.sig_label.pack(side="right", padx=14)

        # alıntılanan özgün ileti: varsayılan kapalı (çizim yalnızca açılınca — büyük iletilerde hız)
        self.quote_frame = tk.Frame(self, bg=P.surface)
        qbar = tk.Frame(self.quote_frame, bg=P.nav, highlightthickness=1, highlightbackground=P.border)
        qbar.pack(fill="x", side="top")
        self.quote_toggle = tk.Label(qbar, text="", bg=P.nav, fg=P.text, font=(F.ui, 9), anchor="w", cursor="hand2",
                                     padx=12, pady=5)
        self.quote_toggle.pack(side="left", fill="x", expand=True)
        self.quote_toggle.bind("<Button-1>", lambda e: self.toggle_quote_view())
        self.quote_remove = tk.Label(qbar, text="Alıntıyı kaldır", bg=P.nav, fg=P.brand, cursor="hand2",
                                     font=(F.ui, 9), padx=12)
        self.quote_remove.pack(side="right")
        self.quote_remove.bind("<Button-1>", lambda e: self.set_quote_included(not self.quote_on))
        self.quote_body = tk.Frame(self.quote_frame, bg="#FFFFFF", height=QUOTE_PANE_H)
        self.quote_body.pack_propagate(False)
        self.quote_view = None
        self._quote_open = False
        self._quote_title = ""

        self.editor = RichEditor(self, on_change=None, on_files=self._add_paths)
        self.editor.pack(fill="both", expand=True)
        self.editor.mention_source = self.db.suggest
        self.editor.on_mention = self._mentioned

    def _big(self, group, text, icon_name, command, tip, menu=None, color=None):
        b = LargeButton(group.content, text, icon_name, command, menu=menu, tooltip=tip, color=color)
        b.pack(side="left", fill="y", padx=1, pady=(2, 0))
        self._large.append(b)
        return b

    # ---- yanıt bekle
    def _fill_await_menu(self):
        from datetime import datetime
        from ..followup import AWAIT_OPTIONS
        m = self.await_menu
        m.delete(0, "end")
        cur = self.await_reply
        m.add_command(label=("✓ " if cur is None else "    ") + "Kapalı", command=lambda: self.set_await(None))
        for label, delta in AWAIT_OPTIONS:
            m.add_command(label=("✓ " if cur == delta else "    ") + f"{label} içinde yanıt gelmezse hatırlat",
                          command=lambda d=delta: self.set_await(d))
        custom = isinstance(cur, datetime)
        m.add_command(label=("✓ " if custom else "    ") + "Özel tarih..." +
                      (f"  ({cur:%d.%m %H:%M})" if custom else ""), command=self._await_custom)

    def _await_custom(self):
        from .features import DateTimeDialog
        dlg = DateTimeDialog(self, "Yanıt bekle", "schedule", "Bu zamana kadar yanıt gelmezse size hatırlatılır.")
        if dlg.result:
            self.set_await(dlg.result)

    def set_await(self, value):
        from datetime import datetime
        from .features import human_time
        self.await_reply = value
        self.await_btn.set(value is not None)
        if value is None:
            msg = "Yanıt takibi kapalı."
        elif isinstance(value, datetime):
            msg = f"Yanıt bekleniyor: {human_time(value)} tarihine kadar yanıt gelmezse hatırlatılacak."
        else:
            msg = f"Yanıt bekleniyor: {value.days} gün içinde yanıt gelmezse hatırlatılacak."
        self._status(msg)

    def _status(self, text):
        bar = getattr(self, "status", None) or getattr(self, "status_lbl", None)
        try:
            if bar is not None:
                bar.configure(text=text)
                return
        except Exception:  # noqa: BLE001
            pass
        self.app.set_status(text)

    def _register_await(self, message_id, recipients, sent_local):
        if self.await_reply is None or not message_id:
            return
        try:
            self.app.register_awaiting(message_id, self.subject_var.get() if hasattr(self, "subject_var") else "",
                                       recipients, sent_local, self.await_reply)
        except Exception:  # noqa: BLE001  (takip kaydı gönderimi asla engellememeli)
            import logging
            logging.getLogger(__name__).exception("Yanıt takibi kaydedilemedi")

    def _toggle_importance(self, level: str):
        self.importance_var.set("Normal" if self.importance_var.get() == level else level)

    def _paint_options(self):
        imp = self.importance_var.get()
        self.high_btn.set(imp == "Yüksek")
        self.low_btn.set(imp == "Düşük")
        cls = self.class_var.get()
        self.class_btn.set_text(f"{cls}  ▾" if self._compact else f"Sınıflandırma: {cls}  ▾")
        self.class_btn.set(cls != "Genel")
        self.receipt_btn.set(bool(self.receipt_var.get()))

    def _on_resize(self, e):
        """Dar pencerede büyük düğmelerin metni gizlenir (simge + ipucu kalır)."""
        if e.widget is not self:
            return
        if self._ribbon_need is None:
            if self._compact or not self._extras_shown:
                return
            full = self._ribbon_inner.winfo_reqwidth() + 24          # tam şeridin gerçek genişliği
            extra = 0
            for w in self._extra_widgets:
                padx = self._extra_pack[w].get("padx", 0)
                pads = sum(int(x) for x in padx) if isinstance(padx, tuple) else 2 * int(padx or 0)
                extra += w.winfo_reqwidth() + pads
            self._ribbon_need = (full, full - extra)
        full, base = self._ribbon_need
        self._set_extras(e.width >= full)
        compact = e.width < base
        if compact != self._compact:
            self._compact = compact
            for b in self._large:
                b.set_compact(compact)
            for b, short in self._small:
                if short == "class":
                    continue
                b.set_text(short if (compact and short is not None) else b.full_text)
            self._paint_options()

    def _set_extras(self, show: bool):
        """Ek grupları gizler / özgün sıralarına geri yerleştirir."""
        if show == self._extras_shown:
            return
        self._extras_shown = show
        if not show:
            for w in self._extra_widgets:
                w.pack_forget()
            return
        order = self._ribbon_order
        for w in self._extra_widgets:
            prev = order[order.index(w) - 1]
            w.pack(after=prev, **self._extra_pack[w])

    # ---------------------------------------------------------------- araçlar
    def screen_clip(self):
        from .compose_tools import start_screen_clip

        def done(data):
            if not data or not self.winfo_exists():
                return
            try:
                self.editor.insert_image_bytes(data)
                self.status.configure(text="Ekran alıntısı eklendi.")
            except Exception as e:  # noqa: BLE001
                messagebox.showerror("Ekran alıntısı", f"Resim eklenemedi:\n{e}", parent=self)
            self.editor.text.focus_set()
        start_screen_clip(self, done)

    def _page(self, auto_print: bool):
        from .compose_tools import message_page
        try:
            msg, _ = self._make_message(final=True)
        except OSError as e:
            messagebox.showerror("Ek okunamadı", str(e), parent=self)
            return None
        return message_page(msg.as_bytes(policy=policy.SMTP), auto_print=auto_print)

    def preview_message(self):
        from .compose_tools import open_in_browser
        page = self._page(False)
        if page:
            open_in_browser(page, "onizleme")
            self.status.configure(text="Önizleme tarayıcıda açıldı (alıcının göreceği biçim).")

    def print_message(self):
        from .compose_tools import open_in_browser
        page = self._page(True)
        if page:
            open_in_browser(page, "yazdir")
            self.status.configure(text="Yazdırma penceresi tarayıcıda açılıyor...")

    def insert_datetime(self):
        from datetime import datetime
        self.editor.text.insert("insert", f"{datetime.now():%d.%m.%Y %H:%M}")
        self.editor.text.focus_set()

    def _row_label(self, row, text, command):
        if command:
            lbl = tk.Label(self.form, text=text, bg=P.surface, fg=P.text, font=(F.ui, 10), cursor="hand2",
                           width=7, anchor="w", padx=0)
            lbl.bind("<Button-1>", lambda e: command())
            lbl.bind("<Enter>", lambda e: lbl.configure(fg=P.brand))
            lbl.bind("<Leave>", lambda e: lbl.configure(fg=P.text))
        else:
            lbl = tk.Label(self.form, text=text, bg=P.surface, fg=P.muted, font=(F.ui, 10), width=7, anchor="w")
        lbl.grid(row=row, column=0, sticky="w", pady=4)
        return lbl

    def _row_line(self, row):
        f = tk.Frame(self.form, bg=P.border, height=1)
        f.grid(row=row, column=0, columnspan=3, sticky="ew")
        return f

    def _toggle_bcc(self, show=None):
        show = (not self._bcc_visible) if show is None else show
        self._bcc_visible = show
        if hasattr(self, "bcc_btn"):
            self.bcc_btn.set(show)
        widgets = (self.bcc_label, self.bcc_entry, self.bcc_line)
        if show:
            self.bcc_label.grid(row=6, column=0, sticky="w", pady=4)
            self.bcc_entry.grid(row=6, column=1, columnspan=2, sticky="ew")
            self.bcc_line.grid(row=7, column=0, columnspan=3, sticky="ew")
            self.bcc_toggle.grid_remove()
        else:
            for w in widgets:
                w.grid_remove()
            self.bcc_toggle.grid()

    def _update_class_chip(self):
        cls = self.class_var.get()
        if cls and cls != "Genel":
            bg, fg = chip_colors(cls)
            hint = " — şirket dışına gönderilemez" if cls in CONFIDENTIAL and self.cfg.company.block_confidential_external \
                else ""
            self.class_bar.configure(text=f"Sınıflandırma: {cls}{hint}", bg=bg, fg=fg)
            self.class_bar.pack(fill="x", before=self.header)
        else:
            self.class_bar.pack_forget()

    def _check_external_live(self):
        ext = self._external_recipients()
        if ext and self.cfg.company.warn_external:
            names = ", ".join(ext[:4]) + (f" (+{len(ext) - 4})" if len(ext) > 4 else "")
            self.ext_bar.configure(text=f"Kuruluşunuzun dışındaki alıcılar: {names}")
            self.ext_bar.pack(fill="x", before=self.header)
        else:
            self.ext_bar.pack_forget()

    # ---------------------------------------------------------------- ekler
    def add_files(self):
        self._add_paths(filedialog.askopenfilenames(parent=self, title="Eklenecek dosyaları seçin"))

    def _add_paths(self, paths):
        for p in paths:
            p = str(p)
            if not os.path.isfile(p):
                continue
            if is_blocked(Path(p).name, self.cfg.company.blocked_extensions):
                ext = Path(p).suffix.lower()
                messagebox.showwarning("Engellenen dosya türü",
                                       f"'{Path(p).name}' dosya türü ({ext}) şirket politikası gereği eklenemez.",
                                       parent=self)
                continue
            self.attachments.append({"path": p, "filename": Path(p).name, "size": os.path.getsize(p),
                                     "content_type": mimetypes.guess_type(p)[0]})
        self._refresh_attachments()

    def _on_dropped(self, paths):
        """Gezgin'den bırakılan dosyalar ek olur (klasörler atlanır)."""
        if self._closed:
            return
        files = [p for p in paths if os.path.isfile(p)]
        before = len(self.attachments)
        self._add_paths(files)
        added = len(self.attachments) - before
        skipped = len(paths) - len(files)
        msg = f"{added} dosya eklendi." if added else "Dosya eklenmedi."
        if skipped:
            msg += f"  {skipped} klasör atlandı (klasörler eklenemez)."
        self.status.configure(text=msg)
        self.lift()

    def remove_attachment(self, index):
        del self.attachments[index]
        self._refresh_attachments()

    def _total_size(self) -> int:
        return sum(a.get("size") or 0 for a in self.attachments)

    def _refresh_attachments(self):
        for w in self.att_box.winfo_children():
            w.destroy()
        if not self.attachments:
            self.att_box.pack_forget()
            self.att_info.pack_forget()
            return
        for i, a in enumerate(self.attachments):
            card = tk.Frame(self.att_box, bg=P.surface, highlightthickness=1, highlightbackground=P.border)
            card.pack(side="left", padx=(0, 8), pady=2)
            tk.Label(card, text=icon("page"), bg=P.surface, fg=P.brand, font=(F.icon or F.ui, 13)).pack(
                side="left", padx=(8, 6), pady=6)
            name = a["filename"] if len(a["filename"]) < 30 else a["filename"][:27] + "…"
            tk.Label(card, text=f"{name}\n{human_size(a.get('size') or 0)}", bg=P.surface, fg=P.text,
                     font=(F.ui, 8), justify="left").pack(side="left")
            x = tk.Label(card, text=icon("cancel"), bg=P.surface, fg=P.muted, cursor="hand2",
                         font=(F.icon or F.ui, 8))
            x.pack(side="left", padx=8)
            x.bind("<Button-1>", lambda e, idx=i: self.remove_attachment(idx))
        limit = self.cfg.company.max_attachment_mb
        total = self._total_size()
        self.att_info.configure(text=f"{len(self.attachments)} ek — toplam {human_size(total)} / {limit} MB sınır",
                                fg=P.danger if total > limit * 1024 * 1024 else P.muted)
        self.att_box.pack(fill="x", padx=20, pady=(8, 0), before=self.editor)
        self.att_info.pack(fill="x", padx=20, before=self.editor)

    # ---------------------------------------------------------------- alıcılar
    def _add_recipients(self, field: str, values: list[str]):
        entry = {"to": self.to_entry, "cc": self.cc_entry, "bcc": self.bcc_entry}[field]
        if field == "bcc":
            self._toggle_bcc(True)
        current = entry.get().strip().rstrip(",;").strip()
        existing = {a.lower() for _, a in parse_recipients(current)}
        new = [v for v in values if (parse_recipients(v) or [("", v)])[0][1].lower() not in existing]
        if not new:
            return
        entry.delete(0, tk.END)
        entry.insert(0, (current + ", " if current else "") + ", ".join(new) + ", ")
        self._check_external_live()

    def _mentioned(self, name: str, addr: str):
        """@bahsetme: kişi Kime / Bilgi / Gizli alanlarında yoksa Kime'ye eklenir (Outlook gibi)."""
        to, cc, bcc = self._recipients()
        if addr.lower() in {a.lower() for _, a in to + cc + bcc}:
            return
        self._add_recipients("to", [format_address(name, addr)])
        self.status.configure(text=f"{name} Kime alanına eklendi.")

    def open_picker(self):
        self.app.open_address_book(picker=self._add_recipients, parent=self)

    # ---------------------------------------------------------------- imza
    def _fill_sig_menu(self):
        from .. import signatures as S
        S.ensure(self.cfg)
        m = self.sig_menu
        m.delete(0, "end")
        cur = self.sig["id"] if self.sig else None
        for it in self.cfg.signatures.items:
            m.add_command(label=("✓  " if it["id"] == cur else "     ") + it["name"],
                          command=lambda i=it: self.insert_signature(i))
        if not self.cfg.signatures.items:
            m.add_command(label="(Henüz imza yok)", state="disabled")
        m.add_command(label="     İmzayı kaldır", command=lambda: self.insert_signature(None),
                      state="normal" if self.sig else "disabled")
        m.add_separator()
        m.add_command(label="İmzaları düzenle...", command=self.edit_signatures)

    def _apply_signature(self, sig, index=None):
        """İmzayı biçimli olarak editöre koyar (varsa eskisinin yerine)."""
        from .. import signatures as S
        text, html_out = S.rendered(self.cfg, sig)
        imgs = {}
        for cid in CH.referenced_cids(html_out):
            got = S.image_bytes(sig, cid)
            if got:
                imgs[cid] = got
        self._sig_images = imgs
        self.editor.set_signature(sig["id"], html_out, text, {c: d for c, (d, _t) in imgs.items()}, index=index)
        self.sig = sig

    def insert_signature(self, sig=None):
        """İmzayı ekler; gövdede zaten bir imza varsa onun yerine koyar. sig=None: imzayı kaldırır."""
        ed = self.editor
        if sig is None:
            ed.remove_signature()
            self.sig, self._sig_images = None, {}
        else:
            index = None
            if not ed.signature_range():
                t = ed.text
                if t.get("insert linestart", "insert lineend").strip():
                    t.insert("insert lineend", "\n")
                    t.mark_set("insert", "insert lineend +1c")
                index = "insert"
            self._apply_signature(sig, index)
        self._sig_status()
        ed.text.focus_set()

    def _sig_status(self):
        if self.sig and self.editor.signature_range():
            kind = "biçimli" if self.editor.sig and self.editor.sig.get("html") else "düz metin"
            self.sig_label.configure(text=f"İmza: {self.sig.get('name', 'İmza')} ({kind})")
        else:
            self.sig_label.configure(text="")

    # ---------------------------------------------------------------- alıntı
    def _set_quote(self, html_src: str, text: str | None, raw: bytes | None, title: str, images=None):
        self.quote_html = html_src
        self._quote_text = text
        self._quote_raw = raw
        self._quote_title = title
        self._quote_images = None
        self.quote_on = True
        self.quote_frame.pack(fill="x", side="bottom", before=self.editor)
        self._quote_bar()
        cids = CH.referenced_cids(html_src)
        if images is not None or not cids or not raw:
            self._quote_images = images or {}
            return

        def done(imgs):
            if not self._closed:
                self._quote_images = imgs
        # satır içi resimler (gönderimde iletiye eklenecek) arka planda çözülür
        self.app.run_bg(lambda: CH.cid_images(raw, cids), done, lambda e: None, executor=self.app.local_executor)

    def _quote_bar(self):
        arrow = "▾" if self._quote_open else "▸"
        if self.quote_on:
            self.quote_toggle.configure(text=f"{arrow}  Özgün ileti alıntılanacak: {self._quote_title}",
                                        fg=P.text)
            self.quote_remove.configure(text="Alıntıyı kaldır")
        else:
            self.quote_toggle.configure(text=f"{arrow}  Özgün ileti alıntılanmayacak", fg=P.muted)
            self.quote_remove.configure(text="Alıntıyı geri al")

    def set_quote_included(self, on: bool):
        self.quote_on = bool(on) and self.quote_html is not None
        self._quote_bar()

    def toggle_quote_view(self):
        self._quote_open = not self._quote_open
        if self._quote_open:
            # yazma alanı ile paylaşılan yükseklik: alıntı en fazla %45 (editör hep rahat kalır)
            area = self.editor.winfo_height()
            self.quote_body.configure(height=max(120, min(QUOTE_PANE_H + 60, int(area * 0.45))))
            self.quote_body.pack(fill="x", side="top")
            if not self._quote_rendered:
                self._render_quote()
        else:
            self.quote_body.pack_forget()
        self._quote_bar()

    def _render_quote(self):
        from tkinter import ttk as _ttk
        from .htmlview import HtmlView
        self._quote_rendered = True
        view = HtmlView(self.quote_body, mail=True, on_link=lambda url: None)
        sb = _ttk.Scrollbar(self.quote_body, orient="vertical", command=view.yview)
        view.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        view.pack(side="left", fill="both", expand=True)
        self.quote_view = view
        view.set_html(self.quote_html or "")
        reqs = [{"n": r["n"], "src": r["src"], "w": r["w"], "h": r["h"]} for r in view.image_requests
                if not r.get("remote")]
        if not reqs:
            return
        raw = self._quote_raw
        max_w = max(320, self.winfo_width() - 90)

        def job():
            from ..parsing import run_isolated
            from ..preview import render_inline_images
            return run_isolated(render_inline_images, raw, reqs, max_w)

        def done(pngs):
            if self._closed or not view.winfo_exists():
                return
            for n, png in pngs.items():
                view.insert_image(n, png)
        self.app.run_bg(job, done, lambda e: None, executor=self.app.local_executor)

    def _quote_text_value(self) -> str:
        if self._quote_text is None:
            self._quote_text = CH.QUOTE_MARK + "\n" + html_to_text(self.quote_html or "").strip()
        return self._quote_text

    def _quote_image_list(self) -> list:
        if self._quote_images is None:        # arka plan çözümü henüz bitmediyse burada
            self._quote_images = CH.cid_images(self._quote_raw, CH.referenced_cids(self.quote_html or ""))
        return [(cid, data, ctype) for cid, (data, ctype) in self._quote_images.items()]

    # ---------------------------------------------------------------- taslak yükleme
    def _load_source(self, source: str, raw: bytes | None):
        """Kayıtlı taslağı (ya da geri alınan gönderimi) biçimiyle editöre geri yükler."""
        from .. import signatures as S
        parts = CH.split_document(source)
        all_imgs = CH.cid_images(raw) if raw and CH.referenced_cids(source) else {}
        data = {cid: d for cid, (d, _t) in all_imgs.items()}
        ed = self.editor
        if parts["sig"]:
            before, after = CH.split_body_at_signature(parts["body"])
            ed.set_html(before, data, index="end-1c")
            sig_id, sig_html = parts["sig"]
            cfg_sig = S.get(self.cfg, sig_id)
            text = S.rendered(self.cfg, cfg_sig)[0] if cfg_sig else ""
            text = text or html_to_text(sig_html).strip()
            self._sig_images = {c: all_imgs[c] for c in CH.referenced_cids(sig_html) if c in all_imgs}
            ed.set_signature(sig_id, sig_html, text, data, index="end-1c")
            self.sig = cfg_sig or {"id": sig_id, "name": "İmza"}
            ed.set_html(after, data, index="end-1c")
        else:
            ed.set_html(parts["body"], data, index="end-1c")
        # içe alma sonunda kalan fazladan boş satır
        t = ed.text
        while t.get("end-2c", "end-1c") == "\n" and t.compare("end-2c", ">", "1.0") \
                and not (ed.signature_range() and t.compare(ed.signature_range()[1], ">=", "end-2c")):
            t.delete("end-2c", "end-1c")
        if parts["quote"] is not None:
            self._set_quote(parts["quote"], None, raw, "kayıtlı alıntı",
                            images={c: all_imgs[c] for c in CH.referenced_cids(parts["quote"]) if c in all_imgs})

    def edit_signatures(self):
        from .signature_editor import SignatureEditor
        from .. import signatures as S

        def saved():
            if not self.winfo_exists() or not self.sig:
                return
            fresh = S.get(self.cfg, self.sig["id"])
            if fresh and self.editor.signature_range():      # gövdedeki imzayı güncel hâliyle değiştir
                self.insert_signature(fresh)
            elif fresh:
                self.sig = fresh
                self._sig_status()
        SignatureEditor(self.app, select_id=self.sig["id"] if self.sig else None, on_saved=saved, parent=self)

    def _recipients(self):
        return (parse_recipients(self.to_entry.get()), parse_recipients(self.cc_entry.get()),
                parse_recipients(self.bcc_entry.get()))

    def check_names(self):
        """Adresleri gönderimden önce denetler; sonucu durum çubuğunda ve geçersizse uyarıyla gösterir."""
        for entry in (self.to_entry, self.cc_entry, self.bcc_entry):
            entry.hide()
        to, cc, bcc = self._recipients()
        all_ = to + cc + bcc
        if not all_:
            self.status.configure(text="Henüz alıcı yok.")
            return
        invalid = [a for _, a in all_ if not is_valid_email(a)]
        ext = self._external_recipients()
        if invalid:
            self.status.configure(text=f"{len(invalid)} geçersiz adres var.")
            messagebox.showwarning("Adresleri denetle", "Şu adresler geçersiz:\n\n" + "\n".join(invalid), parent=self)
            return
        msg = f"{len(all_)} alıcının adresi geçerli."
        if ext:
            msg += f" {len(ext)} alıcı kuruluş dışında."
        self.status.configure(text=msg)
        self._check_external_live()

    def _external_recipients(self) -> list[str]:
        to, cc, bcc = self._recipients()
        return [a for _, a in to + cc + bcc if is_valid_email(a)
                and not is_internal(a, self.cfg.company.internal_domains)]

    def _state(self):
        return (self.to_entry.get(), self.cc_entry.get(), self.bcc_entry.get(), self.subject_var.get(),
                self.editor.version, len(self.attachments), self.quote_on)

    def _make_message(self, final: bool):
        to, cc, bcc = self._recipients()
        fmt = lambda lst: [format_address(n, a) for n, a in lst]  # noqa: E731
        subject = self.subject_var.get().strip()
        cls = self.class_var.get()
        ed = self.editor
        body_html, images = ed.get_html()
        body_text = ed.get_text()
        disclaimer = ""
        if final:
            prefix = CLASS_PREFIX.get(cls, "")
            if prefix and not subject.upper().startswith(prefix.upper()):
                subject = f"{prefix} {subject}".strip()
            if self._external_recipients() and self.cfg.company.add_disclaimer_external:
                disclaimer = self.cfg.render_disclaimer() or ""
                if disclaimer and disclaimer in body_text:
                    disclaimer = ""
        inline = list(images)
        if ed._sig_valid() and ed.sig.get("html"):
            for cid in CH.referenced_cids(ed.sig["html"]):
                if cid in self._sig_images:
                    inline.append((cid, *self._sig_images[cid]))
        quote = self.quote_html if self.quote_on else None
        if quote:
            inline += self._quote_image_list()
        seen, uniq = set(), []
        for item in inline:
            if item[0] not in seen:
                seen.add(item[0])
                uniq.append(item)
        acc = self.cfg.account
        msg = build_message(
            from_name=clean_display_name(acc.display_name), from_email=self.cfg.my_address,
            to=fmt(to), cc=fmt(cc), bcc=fmt(bcc), subject=subject,
            body_text=CH.build_text(body_text, self._quote_text_value() if quote else None, disclaimer),
            attachments=self.attachments, importance=IMPORTANCE.get(self.importance_var.get(), "normal"),
            classification=cls if cls != "Genel" else "", read_receipt=self.receipt_var.get(),
            in_reply_to=self.in_reply_to, references=self.references,
            organization=self.cfg.company.company_name,
            body_html=CH.build_document(body_html, quote, disclaimer), inline_images=uniq)
        return msg, [a for _, a in to + cc + bcc]

    # ---------------------------------------------------------------- doğrulama
    def _validate(self) -> bool:
        to, cc, bcc = self._recipients()
        all_ = to + cc + bcc
        if not all_:
            messagebox.showwarning("Alıcı yok", "En az bir alıcı girmelisiniz.", parent=self)
            return False
        invalid = [a for _, a in all_ if not is_valid_email(a)]
        if invalid:
            messagebox.showerror("Geçersiz adres", "Şu adresler geçersiz:\n\n" + "\n".join(invalid), parent=self)
            return False
        if not self.subject_var.get().strip():
            if not messagebox.askyesno("Konu yok", "Bu ileti konu olmadan gönderilsin mi?", parent=self):
                return False
        comp = self.cfg.company
        if self._total_size() > comp.max_attachment_mb * 1024 * 1024:
            messagebox.showerror("Ek boyutu aşıldı",
                                 f"Eklerin toplam boyutu ({human_size(self._total_size())}) şirket sınırını "
                                 f"({comp.max_attachment_mb} MB) aşıyor.\nBüyük dosyalar için kurumsal dosya "
                                 "paylaşım sistemini kullanın.", parent=self)
            return False
        if comp.forgotten_attachment_check and not self.attachments:
            own_text = self.editor.get_text().split(CH.QUOTE_MARK)[0]
            if ATTACH_HINT_RE.search(own_text + " " + self.subject_var.get()):
                if not messagebox.askyesno("Ek unutulmuş olabilir", "İletinizde bir ekten bahsediliyor ancak ek "
                                                                     "eklenmemiş.\nYine de gönderilsin mi?", parent=self):
                    return False
        ext = self._external_recipients()
        cls = self.class_var.get()
        if ext and cls in CONFIDENTIAL and comp.block_confidential_external:
            messagebox.showerror("Politika ihlali", f"'{cls}' olarak sınıflandırılmış iletiler şirket dışına "
                                                    "gönderilemez.\n\nŞirket dışı alıcılar:\n" + "\n".join(ext[:15]),
                                 parent=self)
            self.db.log("POLICY_BLOCK", f"{cls} ileti dış alıcıya engellendi: {', '.join(ext[:10])}")
            return False
        if ext and comp.warn_external:
            shown = "\n".join(f"  • {a}" for a in ext[:12]) + (f"\n  ... ve {len(ext) - 12} adres daha"
                                                              if len(ext) > 12 else "")
            if not messagebox.askyesno("Şirket dışı alıcılar",
                                       f"Bu ileti {len(ext)} şirket dışı alıcıya gönderilecek:\n\n{shown}\n\n"
                                       "Alıcıların doğru olduğundan emin misiniz?", icon="warning", parent=self):
                return False
            self.db.log("EXTERNAL_CONFIRMED", ", ".join(ext[:20]))
        return True

    # ---------------------------------------------------------------- gönder / kaydet
    def _directory_suggest(self, term, callback):
        """Yazarken şirket dizininde (GAL) arama — arka planda, sonuç gelince öneri listesine eklenir."""
        if not self.app.online:
            return

        def done(rows):
            items = []
            for r in rows:
                label = f"{r['name']} <{r['email']}>" if r.get("name") else r["email"]
                extra = " · ".join(x for x in (r.get("department"), r.get("title")) if x)
                label += f"  —  {extra}" if extra else "  —  Şirket Dizini"
                items.append((label, format_address(r.get("name", ""), r["email"])))
            callback(items)
        self.app.run_bg(lambda: self.app.backend.search_directory(term), done, lambda e: None)

    # ---------------------------------------------------------------- hızlı metin / zamanlama
    def open_templates(self):
        from .features import TemplatesDialog

        def insert(text):
            if not self.winfo_exists():
                return
            t = self.editor.text
            if t.compare("insert", "!=", "insert linestart"):      # satır ortasındaysa yeni satırda başla
                text = "\n" + text
            self.editor.insert_plain(text + "\n")
        sel = ""
        try:
            sel = self.editor.text.get("sel.first", "sel.last")
        except tk.TclError:
            pass
        TemplatesDialog(self.app, on_insert=insert, initial_body=sel, parent=self)

    def schedule_send(self):
        from .features import DateTimeDialog
        dlg = DateTimeDialog(self, "Gönderimi zamanla", "schedule",
                             "İleti Giden Kutusu'nda bekler ve seçtiğiniz zamanda gönderilir. "
                             "Gönderim için uygulamanın o sırada açık olması gerekir.")
        if dlg.result:
            self.send(send_at=dlg.result)

    def send(self, send_at=None, immediate=False):
        """send_at: yerel datetime (zamanlanmış). Aksi hâlde ayarlardaki 'gönderimi geri al' süresi kadar
        Giden Kutusu'nda bekletilir; süre 0 ise ya da immediate=True ise doğrudan gönderilir."""
        if self._sending:
            return
        for entry in (self.to_entry, self.cc_entry, self.bcc_entry):
            entry.hide()
        if not self._validate():
            return
        try:
            msg, recipients = self._make_message(final=True)
        except OSError as e:
            messagebox.showerror("Ek okunamadı", str(e), parent=self)
            return
        raw = msg.as_bytes(policy=policy.SMTP)

        ui = getattr(self.cfg, "ui", None)
        delay = 0 if immediate else int(getattr(ui, "undo_send_seconds", 0) or 0)
        if send_at is not None or delay > 0:
            if not self.app.demo and not self.app.ensure_password():
                return
            self._sync_holder_uid()
            # sunucudaki taslak hemen kaldırılır (Outlook'ta gönderilmiş ileti taslak olarak kalmasın);
            # yerel taslak ileti gerçekten gönderilince silinir
            self.app.drafts.discard(self.server)
            self.app.queue_outgoing(raw, recipients, send_at=send_at, delay=delay, draft_id=self.draft_id,
                                    draft_uid=None, attachments=len(self.attachments))
            from datetime import datetime, timedelta
            self._register_await(msg["Message-ID"], recipients, send_at or datetime.now() + timedelta(seconds=delay))
            self.draft_id = None
            self._snapshot = self._state()
            self.destroy()
            return

        if self.app.demo:
            self._after_sent(raw, recipients, [], demo=True)
            return
        if not self.app.ensure_password():
            return
        self._sending = True
        self.send_btn.set_enabled(False)
        self.status.configure(text="Gönderiliyor...")
        backend = self.app.backend

        def done(warnings):
            self._sending = False
            self._after_sent(raw, recipients, warnings, server_copy=backend.saves_sent_copy)

        def error(e):
            self._sending = False
            self.db.log("SEND_FAILED", f"{msg['Subject']}: {e}")
            if self.winfo_exists():
                self.send_btn.set_enabled(True)
                self.status.configure(text="Gönderilemedi.")
                self.save_draft(silent=True)
                messagebox.showerror("Gönderim hatası", f"İleti gönderilemedi:\n{e}\n\nİleti Taslaklar'a kaydedildi.",
                                     parent=self)

        self.app.run_bg(lambda: backend.send(msg, recipients), done, error)

    def _after_sent(self, raw: bytes, recipients, warnings, demo=False, server_copy=False):
        info = parse_message(raw)
        from datetime import datetime
        self._register_await(info.get("message_id"), recipients, datetime.now())
        if server_copy:
            self.app.sync_folder_bg("SENT")
        else:
            info.update(folder="SENT", is_read=1)
            self.db.insert_message(info)
        self._delete_old_draft()
        self.db.bump_usage(recipients)
        ext = [a for a in recipients if not is_internal(a, self.cfg.company.internal_domains)]
        self.db.log("SEND", f"Konu: {info['subject']} | Alıcı: {len(recipients)} (dış: {len(ext)}) | "
                            f"Ek: {len(self.attachments)}" + (" | DEMO" if demo else ""))
        self.app.refresh_folders()
        if self.app.current_folder == "SENT":
            self.app.load_messages()
        self.app.set_status("Demo modu: ileti Gönderilmiş Öğeler'e yerel olarak kaydedildi." if demo
                            else f"İleti gönderildi: {info['subject'] or '(Konu yok)'}")
        if warnings:
            messagebox.showwarning("Gönderildi (uyarılarla)", "\n".join(warnings), parent=self.app)
        if self.winfo_exists():
            self.destroy()

    @property
    def draft_uid(self):
        return self.server.get("uid")

    def _sync_holder_uid(self):
        """Yerel taslak satırı sunucu kimliğini (ör. eşitlemeyle birleşince) almışsa kutuya aktarılır."""
        if self.server.get("uid") is None and self.draft_id:
            row = self.db.get_meta([self.draft_id])
            if row and row[0]["uid"] is not None:
                self.server["uid"] = row[0]["uid"]

    def _delete_old_draft(self):
        """Gönderildi / atıldı: yerel ve sunucudaki taslak silinir."""
        self._sync_holder_uid()
        if self.draft_id:
            self.db.delete_messages([self.draft_id])
            self.draft_id = None
        self.app.drafts.discard(self.server)

    def save_draft(self, silent=False):
        try:
            msg, _ = self._make_message(final=False)
        except OSError as e:
            messagebox.showerror("Ek okunamadı", str(e), parent=self)
            return False
        raw = msg.as_bytes(policy=policy.SMTP)
        info = parse_message(raw)
        info.update(folder="DRAFTS", is_read=1)
        self._sync_holder_uid()
        # yerel satır yerinde güncellenir (kimliği ve sunucu kimliği korunur); sunucudaki eski kopya
        # yükleme işinde, yenisi yazıldıktan sonra silinir
        if not (self.draft_id and self.db.replace_message(self.draft_id, info)):
            self.draft_id = self.db.insert_message(info)
        self._snapshot = self._state()
        self.app.refresh_folders()
        if self.app.current_folder == "DRAFTS":
            self.app.load_messages()
        if self.app.drafts.enabled:
            local_id = self.draft_id

            def saved(rid):
                if self.draft_id == local_id:
                    self.draft_id = rid
                if not self._closed and self.winfo_exists() and not silent:
                    self.status.configure(text="Taslak kaydedildi ve sunucuyla eşitlendi "
                                               "(Outlook ve telefonda da görünür).")
            self.app.drafts.upload(self.server, local_id, raw, on_saved=saved)
        if not silent:
            self.status.configure(text="Taslak kaydedildi." + (" Sunucuya yükleniyor..."
                                                              if self.app.drafts.enabled else ""))
        return True

    def discard(self):
        if self._state() != self._snapshot or self.draft_id:
            if not messagebox.askyesno("İletiyi at", "Bu ileti silinsin mi?", parent=self):
                return
        self._delete_old_draft()
        self.app.refresh_folders()
        if self.app.current_folder == "DRAFTS":
            self.app.load_messages()
        self.destroy()

    def on_close(self):
        if self._sending:
            return
        if self._state() != self._snapshot:
            ans = messagebox.askyesnocancel("Taslak", "Değişiklikler taslak olarak kaydedilsin mi?", parent=self)
            if ans is None:
                return
            if ans and not self.save_draft(silent=True):
                return
        self.destroy()
