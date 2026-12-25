"""Zengin metin editörü (ileti yazma): kalın / italik / altı çizili / üstü çizili, yazı boyutu, yazı ve vurgu
rengi, madde ve numaralı liste, hizalama, bağlantı, yapıştırılan / eklenen resim ve biçimli imza.

İçerik tk.Text etiketleriyle tutulur:
  mantıksal etiketler : b, i, sz_small / sz_large / sz_huge  (görünümü 'f..' yazı tipi etiketi verir)
  görsel etiketler    : u, s, fg:#RRGGBB, bg:#RRGGBB, link + href:L<n>
  satır etiketleri    : li_ul / li_ol (liste), li_mark (madde işareti metni), al_center / al_right, sig
Gönderimde get_html() ile e-posta uyumlu HTML'e, get_text() ile düz metne çevrilir. set_html() ile HTML
(taslak, imza) yaklaşık biçimiyle editöre alınır.
"""
from __future__ import annotations

import html as htmllib
import io
import re
import tkinter as tk
import uuid
from html.parser import HTMLParser
from tkinter import colorchooser, filedialog, messagebox, simpledialog

from .theme import F, P, Tooltip, icon

FAMILY = "Calibri"
SIZES = {"small": 9, "normal": 11, "large": 14, "huge": 18}
SIZE_LABELS = {"small": "Küçük", "normal": "Normal", "large": "Büyük", "huge": "Çok büyük"}
LOGICAL = {"b", "i", "sz_small", "sz_large", "sz_huge"}
TEXT_COLORS = ["#000000", "#595959", "#C00000", "#E36C09", "#B8860B", "#00B050", "#0070C0", "#002060",
               "#7030A0", "#FFFFFF"]
HIGHLIGHTS = ["#FFFF00", "#00FF00", "#00FFFF", "#FF00FF", "#FFC000", "#D9D9D9"]
MAX_IMAGE_SIDE = 1600              # gönderilecek resmin en uzun kenarı
MAX_IMAGE_BYTES = 3 * 1024 * 1024
DISPLAY_MAX_W = 640                # editörde gösterim genişliği (gönderimde de width olarak yazılır)
MARK_UL = "•  "
BODY_STYLE = "font-family:Calibri,'Segoe UI',Arial,sans-serif;font-size:11pt;color:#000000"


def _norm_color(c: str | None) -> str | None:
    if not c:
        return None
    c = c.strip()
    if re.fullmatch(r"#[0-9a-fA-F]{6}", c):
        return c.upper()
    if re.fullmatch(r"#[0-9a-fA-F]{3}", c):
        return ("#" + "".join(x * 2 for x in c[1:])).upper()
    m = re.fullmatch(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+).*\)", c)
    if m:
        return "#" + "".join(f"{min(255, int(x)):02X}" for x in m.groups())
    return None


def _size_bucket(pt: float) -> str:
    if pt < 10:
        return "small"
    if pt < 13:
        return "normal"
    if pt < 16:
        return "large"
    return "huge"


class _ToolToggle(tk.Label):
    """Basılı / basılı değil durumu gösteren küçük araç çubuğu düğmesi."""

    def __init__(self, master, text, command, tooltip=None, font=None, width=3):
        super().__init__(master, text=text, bg=P.surface, fg=P.text, cursor="hand2", width=width,
                         font=font or (F.icon or F.ui, 11), padx=2, pady=3)
        self.command = command
        self.on = False
        self.bind("<Button-1>", lambda e: self.command())
        self.bind("<Enter>", lambda e: self.configure(bg=P.select if self.on else P.hover))
        self.bind("<Leave>", lambda e: self._paint())
        if tooltip:
            Tooltip(self, tooltip)

    def set(self, on: bool):
        if on != self.on:
            self.on = on
            self._paint()

    def _paint(self):
        self.configure(bg=P.select if self.on else P.surface)


class RichEditor(tk.Frame):
    def __init__(self, master, on_change=None, on_files=None):
        super().__init__(master, bg=P.surface)
        self.on_change = on_change          # içerik değişti (taslak / otomatik kayıt için)
        self.on_files = on_files            # resim olmayan yapıştırılan dosyalar (ek olarak eklenir)
        self.version = 0
        self.images: dict[str, dict] = {}   # Tk resim adı -> {cid, data, type, w, h, photo}
        self.links: dict[str, str] = {}     # href:L<n> -> adres
        self.tables: dict[str, object] = {}  # gömülü tablo nesnesi yolu -> TableObject
        self.sig: dict | None = None        # {"id", "html", "plain", "text"} editördeki imza
        self.typing = {"b": False, "i": False, "u": False, "s": False, "size": "normal", "fg": None, "bg": None}
        self._font_tags: set[str] = set()
        self._dyn_tags: set[str] = set()
        self._state_job = None
        # @bahsetme: mention_source(terim) -> [(etiket, "Ad <adres>")], on_mention(ad, adres)
        self.mention_source = None
        self.on_mention = None
        self._mention_pop = None
        self._mention_items: list = []
        self._mention_job = None

        self.toolbar = tk.Frame(self, bg=P.surface)
        self._build_toolbar(self.toolbar)
        # önce araç çubuğu: pencere küçülünce gövde küçülür, araç çubuğu kaybolmaz
        self.toolbar.pack(side="top", fill="x", padx=14, pady=(4, 4))
        tk.Frame(self, bg=P.border, height=1).pack(side="top", fill="x")
        body = tk.Frame(self, bg=P.surface)
        body.pack(side="top", fill="both", expand=True)
        # Gövde her temada beyaz: gönderilen e-postanın görünümü (alıcı tarafı) ile aynı
        self.text = tk.Text(body, wrap="word", undo=True, autoseparators=True, maxundo=200, relief="flat",
                            borderwidth=0, font=(FAMILY, SIZES["normal"]), background="#FFFFFF",
                            foreground="#000000", insertbackground="#000000", selectbackground="#CFE4FA",
                            selectforeground="#000000", inactiveselectbackground="#E1E1E1", padx=20, pady=12,
                            spacing1=1, spacing3=1)
        from tkinter import ttk
        sb = ttk.Scrollbar(body, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)

        t = self.text
        t.tag_configure("u", underline=True)
        t.tag_configure("s", overstrike=True)
        t.tag_configure("link", foreground="#0563C1", underline=True)
        t.tag_configure("li_ul", lmargin1=10, lmargin2=28)
        t.tag_configure("li_ol", lmargin1=10, lmargin2=30)
        t.tag_configure("li_mark")
        t.tag_configure("al_center", justify="center")
        t.tag_configure("al_right", justify="right")
        t.tag_configure("sig")
        for tag in LOGICAL:
            t.tag_configure(tag)
        t.tag_bind("link", "<Control-Button-1>", self._open_link)

        t.bind("<Key>", self._key)
        t.bind("<Return>", self._return)
        for seq, fn in (("<Up>", lambda: self._mention_move(-1)), ("<Down>", lambda: self._mention_move(1)),
                        ("<Tab>", self._mention_accept), ("<Escape>", self._mention_close_key)):
            t.bind(seq, lambda e, f=fn: f())
        t.bind("<FocusOut>", lambda e: self.after(150, self._mention_close_if_unfocused), add="+")
        t.bind("<ButtonRelease-1>", lambda e: self._mention_close(), add="+")
        t.bind("<BackSpace>", self._backspace)
        t.bind("<<Paste>>", self._paste)
        t.bind("<Control-v>", self._paste)
        t.bind("<Control-V>", self._paste)
        t.bind("<Shift-Insert>", self._paste)
        for seq, fn in (("<Control-b>", lambda: self.toggle("b")), ("<Control-i>", lambda: self.toggle("i")),
                        ("<Control-u>", lambda: self.toggle("u")), ("<Control-k>", self.insert_link),
                        ("<Control-B>", lambda: self.toggle("b")), ("<Control-I>", lambda: self.toggle("i")),
                        ("<Control-U>", lambda: self.toggle("u")), ("<Control-K>", self.insert_link),
                        ("<Control-space>", self.clear_format)):
            t.bind(seq, lambda e, f=fn: (f(), "break")[1])
        t.bind("<ButtonRelease-1>", lambda e: self._schedule_state())
        t.bind("<KeyRelease>", lambda e: self._schedule_state() if e.keysym in (
            "Left", "Right", "Up", "Down", "Home", "End", "Prior", "Next") else None)
        t.bind("<<Modified>>", self._modified)

    # ================================================================== araç çubuğu
    def _build_toolbar(self, bar):
        from tkinter import ttk
        self.size_var = tk.StringVar(value=SIZE_LABELS["normal"])
        cb = ttk.Combobox(bar, textvariable=self.size_var, values=list(SIZE_LABELS.values()), width=9,
                          state="readonly")
        cb.pack(side="left", padx=(0, 6))
        cb.bind("<<ComboboxSelected>>", lambda e: self.set_size(
            next(k for k, v in SIZE_LABELS.items() if v == self.size_var.get())))
        self.btn = {}
        for key, ic, fb, tip in (("b", "bold", "B", "Kalın (Ctrl+B)"), ("i", "italic", "I", "İtalik (Ctrl+I)"),
                                 ("u", "underline", "U", "Altı çizili (Ctrl+U)"), ("s", None, "S", "Üstü çizili")):
            txt = icon(ic) if (ic and F.icon) else fb
            b = _ToolToggle(bar, txt, lambda k=key: self.toggle(k), tip,
                            font=(F.icon, 11) if (ic and F.icon) else (F.semibold, 11, "overstrike" if key == "s" else ""))
            b.pack(side="left")
            self.btn[key] = b
        self._sep(bar)
        self.fg_btn = self._menu_button(bar, chr(0xE8D3) if F.icon else "A", "Yazı rengi", self._fg_menu)
        self.bg_btn = self._menu_button(bar, chr(0xE7E6) if F.icon else "▌", "Vurgu rengi", self._bg_menu)
        b = _ToolToggle(bar, "Tx", self.clear_format, "Biçimi temizle (Ctrl+Boşluk)", font=(F.ui, 10, "italic"))
        b.pack(side="left")
        self._sep(bar)
        self.btn["ul"] = _ToolToggle(bar, chr(0xE8FD) if F.icon else "•≡", lambda: self.toggle_list("ul"),
                                     "Madde işaretli liste", font=(F.icon, 11) if F.icon else None)
        self.btn["ul"].pack(side="left")
        self.btn["ol"] = _ToolToggle(bar, "1.≡", lambda: self.toggle_list("ol"), "Numaralı liste",
                                     font=(F.semibold, 9))
        self.btn["ol"].pack(side="left")
        self._sep(bar)
        for al, code, fb, tip in (("left", 0xE8E4, "⯇", "Sola hizala"), ("center", 0xE8E3, "≡", "Ortala"),
                                  ("right", 0xE8E2, "⯈", "Sağa hizala")):
            b = _ToolToggle(bar, chr(code) if F.icon else fb, lambda a=al: self.set_align(a), tip,
                            font=(F.icon, 11) if F.icon else None)
            b.pack(side="left")
            self.btn["al_" + al] = b
        self._sep(bar)
        b = _ToolToggle(bar, icon("link"), self.insert_link, "Bağlantı ekle (Ctrl+K)",
                        font=(F.icon or F.ui, 11))
        b.pack(side="left")
        b = _ToolToggle(bar, icon("photo"), self.insert_image_file, "Resim ekle (yapıştırma da desteklenir)",
                        font=(F.icon or F.ui, 11))
        b.pack(side="left")

    def _sep(self, bar):
        tk.Frame(bar, bg=P.border, width=1, height=20).pack(side="left", padx=6, pady=4)

    def _menu_button(self, bar, text, tip, builder):
        b = _ToolToggle(bar, text, lambda: None, tip, font=(F.icon, 11) if F.icon else (F.semibold, 11))
        b.command = lambda: builder(b)
        b.pack(side="left")
        return b

    def _color_menu(self, anchor, colors, apply, none_label, other):
        m = tk.Menu(self, tearoff=False)
        m.add_command(label=none_label, command=lambda: apply(None))
        m.add_separator()
        for c in colors:
            m.add_command(label="      ", background=c, activebackground=c, command=lambda c_=c: apply(c_))
        m.add_separator()
        m.add_command(label="Diğer renkler...", command=other)
        m.tk_popup(anchor.winfo_rootx(), anchor.winfo_rooty() + anchor.winfo_height())

    def _fg_menu(self, anchor):
        def other():
            c = colorchooser.askcolor(parent=self, title="Yazı rengi")[1]
            if c:
                self.set_color("fg", c)
        self._color_menu(anchor, TEXT_COLORS, lambda c: self.set_color("fg", c), "Otomatik (siyah)", other)

    def _bg_menu(self, anchor):
        def other():
            c = colorchooser.askcolor(parent=self, title="Vurgu rengi")[1]
            if c:
                self.set_color("bg", c)
        self._color_menu(anchor, HIGHLIGHTS, lambda c: self.set_color("bg", c), "Vurgu yok", other)

    # ================================================================== yardımcılar
    def _sel(self):
        try:
            return self.text.index("sel.first"), self.text.index("sel.last")
        except tk.TclError:
            return None

    def _font_tag(self, b, i, size) -> str | None:
        if not b and not i and size == "normal":
            return None
        name = f"f{int(b)}{int(i)}_{size}"
        if name not in self._font_tags:
            style = " ".join(x for x, on in (("bold", b), ("italic", i)) if on)
            self.text.tag_configure(name, font=(FAMILY, SIZES[size], style))
            self.text.tag_lower(name)
            self._font_tags.add(name)
        return name

    def _color_tag(self, kind, color) -> str:
        name = f"{kind}:{color}"
        if name not in self._dyn_tags:
            self.text.tag_configure(name, **({"foreground": color} if kind == "fg" else {"background": color}))
            self._dyn_tags.add(name)
        return name

    def _refont(self, start, end):
        """Mantıksal etiketlere göre yazı tipi etiketlerini yeniden hesaplar (b+i+boyut birleşimi)."""
        t = self.text
        start, end = t.index(start), t.index(end)
        if t.compare(start, ">=", end):
            return
        for ft in self._font_tags:
            t.tag_remove(ft, start, end)
        active = {n for n in t.tag_names(start) if n in LOGICAL}
        seg = start

        def apply(a, b_):
            if t.compare(a, "<", b_):
                size = next((x[3:] for x in active if x.startswith("sz_")), "normal")
                ft = self._font_tag("b" in active, "i" in active, size)
                if ft:
                    t.tag_add(ft, a, b_)
        for kind, val, idx in t.dump(start, end, tag=True):
            if val not in LOGICAL:
                continue
            if t.compare(idx, ">", seg):
                apply(seg, idx)
                seg = idx
            if kind == "tagon":
                active.add(val)
            else:
                active.discard(val)
        apply(seg, end)

    def _typing_tags(self) -> tuple:
        ty = self.typing
        tags = [k for k in ("b", "i", "u", "s") if ty[k]]
        if ty["size"] != "normal":
            tags.append("sz_" + ty["size"])
        ft = self._font_tag(ty["b"], ty["i"], ty["size"])
        if ft:
            tags.append(ft)
        if ty["fg"]:
            tags.append(self._color_tag("fg", ty["fg"]))
        if ty["bg"]:
            tags.append(self._color_tag("bg", ty["bg"]))
        line = self.text.tag_names("insert linestart")
        tags += [x for x in line if x in ("li_ul", "li_ol", "al_center", "al_right")]
        return tuple(tags)

    def _changed(self):
        self.version += 1
        if self.on_change:
            self.on_change()

    def _modified(self, _e=None):
        if self.text.edit_modified():
            self.text.edit_modified(False)
            self._changed()

    # ================================================================== yazma
    def _key(self, e):
        if e.state & 0x4 or e.state & 0x20000:          # Ctrl / Alt kısayolları
            return None
        ch = e.char
        if not ch or len(ch) != 1 or ord(ch) < 32 or ch == "\x7f":
            return None
        t = self.text
        sel = self._sel()
        if sel:
            t.delete(*sel)
        if ch == "@" and self.mention_source is not None:
            prev = t.get("insert -1c") if t.compare("insert", ">", "1.0") else ""
            if not prev or prev.isspace() or prev in "([{\"'":
                t.mark_set("mention_start", "insert")
                t.mark_gravity("mention_start", "left")
        t.insert("insert", ch, self._typing_tags())
        t.see("insert")
        self._mention_schedule()
        return "break"

    def _line_kind(self, index="insert"):
        tags = self.text.tag_names(f"{index} linestart")
        return "ul" if "li_ul" in tags else "ol" if "li_ol" in tags else None

    def _mark_end(self, line_start):
        r = self.text.tag_nextrange("li_mark", line_start, f"{line_start} lineend")
        return r[1] if r and self.text.compare(r[0], "==", line_start) else None

    def _return(self, _e):
        if self._mention_pop is not None and self._mention_accept() == "break":
            return "break"
        t = self.text
        kind = self._line_kind()
        if not kind:
            sel = self._sel()
            if sel:
                t.delete(*sel)
            align = [x for x in t.tag_names("insert linestart") if x in ("al_center", "al_right")]
            t.insert("insert", "\n", tuple(align))
            if align:
                t.tag_add(align[0], "insert linestart", "insert lineend +1c")
            t.see("insert")
            return "break"
        ls = t.index("insert linestart")
        me = self._mark_end(ls) or ls
        content = t.get(me, f"{ls} lineend")
        if not content.strip():
            self._unlist_line(ls)              # boş maddede Enter: listeden çık
            return "break"
        t.insert("insert", "\n")
        nl = t.index("insert linestart")
        self._make_list_line(nl, kind)
        t.mark_set("insert", self._mark_end(nl) or nl)
        if kind == "ol":
            self._renumber()
        t.see("insert")
        return "break"

    def _backspace(self, _e):
        t = self.text
        self._mention_schedule()
        if self._sel():
            return None
        ls = t.index("insert linestart")
        me = self._mark_end(ls)
        if me and t.compare("insert", "==", me):
            self._unlist_line(ls)
            self._renumber()
            return "break"
        return None

    # ================================================================== @bahsetme
    def _mention_term(self) -> str | None:
        """'@' ile imleç arasındaki metin; bahsetme sürmüyorsa None."""
        t = self.text
        if "mention_start" not in t.mark_names():
            return None
        start = t.index("mention_start")
        if t.get(start) != "@" or t.compare("insert", "<=", start):
            return None
        term = t.get(f"{start} +1c", "insert")
        if "\n" in term or len(term) > 40 or term.count(" ") > 2 or term.startswith(" "):
            return None
        return term

    def _mention_schedule(self):
        if self.mention_source is None or "mention_start" not in self.text.mark_names():
            return
        if self._mention_job:
            self.after_cancel(self._mention_job)
        self._mention_job = self.after(90, self._mention_update)

    def _mention_update(self):
        self._mention_job = None
        term = self._mention_term()
        if term is None:
            self._mention_close(forget=True)
            return
        items = []
        if term:
            from ..utils import parse_recipients
            try:
                raw = self.mention_source(term)
            except Exception:  # noqa: BLE001
                raw = []
            seen = set()
            for label, value in raw:
                pr = parse_recipients(value)
                if len(pr) != 1:              # dağıtım grupları bahsedilemez
                    continue
                name, addr = pr[0]
                if addr.lower() in seen:
                    continue
                seen.add(addr.lower())
                items.append((label, name or addr.split("@")[0], addr))
                if len(items) >= 8:
                    break
        if not items:
            self._mention_close()
            return
        self._mention_items = items
        self._mention_show()

    def _mention_show(self):
        t = self.text
        if self._mention_pop is None:
            pop = tk.Toplevel(self)
            pop.overrideredirect(True)
            pop.attributes("-topmost", True)
            frame = tk.Frame(pop, bg=P.border, padx=1, pady=1)
            frame.pack(fill="both", expand=True)
            lb = tk.Listbox(frame, activestyle="none", relief="flat", borderwidth=0, highlightthickness=0,
                            font=(F.ui, 10), bg=P.surface, fg=P.text, selectbackground=P.select,
                            selectforeground=P.text, width=46, exportselection=False)
            lb.pack(fill="both", expand=True)
            lb.bind("<ButtonRelease-1>", lambda e: (self._mention_accept(), t.focus_set()))
            self._mention_pop, self._mention_lb = pop, lb
        lb = self._mention_lb
        lb.delete(0, "end")
        for label, _, _ in self._mention_items:
            lb.insert("end", "  " + label)
        lb.configure(height=len(self._mention_items))
        lb.selection_clear(0, "end")
        lb.selection_set(0)
        bbox = t.bbox("insert") or (0, 0, 0, 16)
        x = t.winfo_rootx() + bbox[0]
        y = t.winfo_rooty() + bbox[1] + bbox[3] + 4
        self._mention_pop.geometry(f"+{x}+{y}")
        self._mention_pop.deiconify()

    def _mention_move(self, step):
        if self._mention_pop is None:
            return None
        lb = self._mention_lb
        cur = (lb.curselection() or (0,))[0]
        new = max(0, min(lb.size() - 1, cur + step))
        lb.selection_clear(0, "end")
        lb.selection_set(new)
        lb.see(new)
        return "break"

    def _mention_accept(self):
        if self._mention_pop is None or not self._mention_items:
            return None
        t = self.text
        idx = (self._mention_lb.curselection() or (0,))[0]
        _, name, addr = self._mention_items[idx]
        start = t.index("mention_start")
        self._mention_close(forget=True)
        t.delete(start, "insert")
        lid = f"href:L{len(self.links)}"
        self.links[lid] = f"mailto:{addr}"
        base = tuple(x for x in self._typing_tags() if not x.startswith("fg:"))
        t.insert(start, "@" + name, ("link", "mention", lid) + base)
        t.insert("insert", " ", self._typing_tags())
        t.see("insert")
        self._changed()
        if self.on_mention:
            self.on_mention(name, addr)
        return "break"

    def _mention_close_key(self):
        if self._mention_pop is None:
            return None
        self._mention_close(forget=True)
        return "break"

    def _mention_close_if_unfocused(self):
        try:
            if self.focus_get() not in (self.text, getattr(self, "_mention_lb", None)):
                self._mention_close()
        except (KeyError, tk.TclError):
            self._mention_close()

    def _mention_close(self, forget=False):
        if self._mention_pop is not None:
            try:
                self._mention_pop.destroy()
            except tk.TclError:
                pass
            self._mention_pop = None
        if forget:
            try:
                self.text.mark_unset("mention_start")
            except tk.TclError:
                pass

    # ================================================================== biçim komutları
    def toggle(self, key):
        sel = self._sel()
        if not sel:
            self.typing[key] = not self.typing[key]
            self._show_state()
            return
        t = self.text
        a, b = sel
        # seçimin tamamı zaten biçimliyse kaldır, değilse uygula
        full = all(key in t.tag_names(f"{a}+{n}c") for n in range(min(400, len(t.get(a, b))))
                   if t.get(f"{a}+{n}c") not in "\n")
        if full:
            t.tag_remove(key, a, b)
        else:
            t.tag_add(key, a, b)
        if key in LOGICAL:
            self._refont(a, b)
        self.typing[key] = not full
        self._changed()
        self._show_state()

    def set_size(self, size):
        sel = self._sel()
        self.typing["size"] = size
        if sel:
            a, b = sel
            for s in ("sz_small", "sz_large", "sz_huge"):
                self.text.tag_remove(s, a, b)
            if size != "normal":
                self.text.tag_add("sz_" + size, a, b)
            self._refont(a, b)
            self._changed()
        self._show_state()
        self.text.focus_set()

    def set_color(self, kind, color):
        color = _norm_color(color) if color else None
        sel = self._sel()
        self.typing[kind] = color
        if sel:
            a, b = sel
            for tg in [x for x in self._dyn_tags if x.startswith(kind + ":")]:
                self.text.tag_remove(tg, a, b)
            if color:
                self.text.tag_add(self._color_tag(kind, color), a, b)
            self._changed()
        self.text.focus_set()

    def clear_format(self):
        sel = self._sel()
        self.typing.update(b=False, i=False, u=False, s=False, size="normal", fg=None, bg=None)
        if sel:
            a, b = sel
            for tg in list(LOGICAL) + ["u", "s"] + list(self._font_tags) + list(self._dyn_tags):
                self.text.tag_remove(tg, a, b)
            self._changed()
        self._show_state()

    def set_align(self, align):
        t = self.text
        sel = self._sel() or (t.index("insert"), t.index("insert"))
        first, last = int(sel[0].split(".")[0]), int(sel[1].split(".")[0])
        for ln in range(first, last + 1):
            t.tag_remove("al_center", f"{ln}.0", f"{ln}.end+1c")
            t.tag_remove("al_right", f"{ln}.0", f"{ln}.end+1c")
            if align != "left":
                t.tag_add("al_" + align, f"{ln}.0", f"{ln}.end+1c")
        self._changed()
        self._show_state()

    def _make_list_line(self, ls, kind):
        t = self.text
        t.insert(ls, MARK_UL if kind == "ul" else "1.  ", ("li_mark", f"li_{kind}"))
        t.tag_add(f"li_{kind}", ls, f"{ls} lineend+1c")

    def _unlist_line(self, ls):
        t = self.text
        me = self._mark_end(ls)
        if me:
            t.delete(ls, me)
        t.tag_remove("li_ul", ls, f"{ls} lineend+1c")
        t.tag_remove("li_ol", ls, f"{ls} lineend+1c")

    def toggle_list(self, kind):
        t = self.text
        sel = self._sel() or (t.index("insert"), t.index("insert"))
        first, last = int(sel[0].split(".")[0]), int(sel[1].split(".")[0])
        lines = [f"{ln}.0" for ln in range(first, last + 1)]
        all_kind = all(self._line_kind(ls) == kind for ls in lines)
        for ls in lines:
            self._unlist_line(ls)
            if not all_kind:
                self._make_list_line(ls, kind)
        self._renumber()
        if not all_kind and len(lines) == 1:
            me = self._mark_end(lines[0])
            if me and t.compare("insert", "<", me):
                t.mark_set("insert", me)
        self._changed()
        self._show_state()
        t.focus_set()

    def _renumber(self):
        """Ardışık numaralı liste satırlarını 1'den başlayarak yeniden numaralar."""
        t = self.text
        n, prev = 0, -2
        ranges = t.tag_ranges("li_mark")
        for i in range(0, len(ranges), 2):
            a = str(ranges[i])
            ln = int(a.split(".")[0])
            if "li_ol" not in t.tag_names(a):
                prev = -2
                continue
            n = n + 1 if ln == prev + 1 else 1
            prev = ln
            want = f"{n}.  "
            b = str(ranges[i + 1])
            if t.get(a, b) != want:
                t.delete(a, b)
                t.insert(a, want, ("li_mark", "li_ol"))

    def insert_link(self):
        t = self.text
        sel = self._sel()
        shown = t.get(*sel) if sel else ""
        url = simpledialog.askstring("Bağlantı ekle", "Adres (https://…, mailto:…):", parent=self,
                                     initialvalue="https://" if not re.match(r"https?://|mailto:", shown) else shown)
        if not url or url.strip() in ("https://", "http://"):
            return
        url = url.strip()
        if not re.match(r"(?i)(https?|mailto|tel):", url):
            url = ("mailto:" if "@" in url and "/" not in url else "https://") + url
        lid = f"href:L{len(self.links)}"
        self.links[lid] = url
        if sel:
            t.tag_add("link", *sel)
            t.tag_add(lid, *sel)
        else:
            text = simpledialog.askstring("Bağlantı ekle", "Görünecek metin:", parent=self,
                                          initialvalue=re.sub(r"^(https?://|mailto:)", "", url)) or url
            t.insert("insert", text, ("link", lid) + tuple(x for x in self._typing_tags()
                                                          if not x.startswith("fg:")))
        self._changed()
        t.focus_set()

    def _open_link(self, e):
        for tag in self.text.tag_names(f"@{e.x},{e.y}"):
            if tag in self.links and self.links[tag].lower().startswith(("http://", "https://")):
                import webbrowser
                webbrowser.open(self.links[tag])
                return "break"
        return None

    # ================================================================== resimler
    def insert_image_file(self):
        paths = filedialog.askopenfilenames(parent=self, title="Resim ekle",
                                            filetypes=[("Resimler", "*.png *.jpg *.jpeg *.gif *.bmp"),
                                                       ("Tüm dosyalar", "*.*")])
        for p in paths:
            try:
                with open(p, "rb") as fh:
                    self.insert_image_bytes(fh.read())
            except Exception as e:  # noqa: BLE001
                messagebox.showerror("Resim", f"Resim eklenemedi:\n{e}", parent=self)

    def insert_image_bytes(self, raw: bytes, cid: str | None = None, width: int = 0, height: int = 0,
                           index="insert", tags=()):
        """Resmi doğrular, gerekirse küçültür ve editöre koyar."""
        from PIL import Image, ImageTk
        Image.MAX_IMAGE_PIXELS = 60_000_000
        img = Image.open(io.BytesIO(raw))
        img.load()
        fmt = (img.format or "").upper()
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA" if "A" in img.mode or "transparency" in img.info else "RGB")
        data, ctype = raw, Image.MIME.get(fmt, "image/png")
        if max(img.size) > MAX_IMAGE_SIDE or len(raw) > MAX_IMAGE_BYTES or fmt not in ("PNG", "JPEG", "GIF"):
            scale = min(1.0, MAX_IMAGE_SIDE / max(img.size))
            if scale < 1:
                img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))),
                                 Image.LANCZOS)
            buf = io.BytesIO()
            if img.mode == "RGBA":
                img.save(buf, "PNG", optimize=True)
                ctype = "image/png"
            else:
                img.save(buf, "JPEG", quality=88)
                ctype = "image/jpeg"
            data = buf.getvalue()
        if not width:
            width = min(img.width, DISPLAY_MAX_W)
        if not height:
            height = max(1, round(img.height * width / img.width))
        shown = img.resize((width, height), Image.LANCZOS) if (width, height) != img.size else img
        photo = ImageTk.PhotoImage(shown, master=self.text)
        name = f"im{uuid.uuid4().hex[:8]}"
        self.images[name] = {"cid": cid or f"img{uuid.uuid4().hex[:12]}@kurumsalposta", "data": data,
                             "type": ctype, "w": width, "h": height, "photo": photo}
        self.text.image_create(index, image=photo, name=name, padx=1, pady=1)
        for tg in tags:
            self.text.tag_add(tg, name)
        self._changed()
        return name

    def _paste(self, _e=None):
        t = self.text
        try:
            from PIL import ImageGrab
            clip = ImageGrab.grabclipboard()
        except Exception:  # noqa: BLE001
            clip = None
        from . import paste_table as PT
        html = PT.clipboard_html() if not isinstance(clip, list) else None
        rows = PT.parse_table(html) if html else None
        if rows:                                  # Excel / Word / web tablosu: nasıl eklensin?
            choice = PT.PasteChoice.ask(self, rows, has_image=clip is not None)
            if choice is None:
                return "break"
            sel = self._sel()
            if choice == "table":
                if sel:
                    t.delete(*sel)
                self.insert_table(rows)
                return "break"
            if choice == "text":
                if sel:
                    t.delete(*sel)
                self.insert_plain(PT.table_tsv(rows) + "\n")
                return "break"
        if clip is not None:
            if isinstance(clip, list):            # Gezgin'den kopyalanan dosyalar
                images, others = [], []
                for p in clip:
                    (images if re.search(r"(?i)\.(png|jpe?g|gif|bmp)$", str(p)) else others).append(p)
                for p in images:
                    try:
                        with open(p, "rb") as fh:
                            self.insert_image_bytes(fh.read())
                    except Exception:  # noqa: BLE001
                        others.append(p)
                if others and self.on_files:
                    self.on_files(others)
                return "break"
            buf = io.BytesIO()
            try:
                clip.save(buf, "PNG")
                sel = self._sel()
                if sel:
                    t.delete(*sel)
                self.insert_image_bytes(buf.getvalue())
            except Exception as e:  # noqa: BLE001
                messagebox.showerror("Yapıştır", f"Resim yapıştırılamadı:\n{e}", parent=self)
            return "break"
        try:
            text = t.clipboard_get()
        except tk.TclError:
            return "break"
        sel = self._sel()
        if sel:
            t.delete(*sel)
        self.insert_plain(text.replace("\r\n", "\n"))
        return "break"

    # ================================================================== durum (araç çubuğu)
    def _schedule_state(self):
        if self._state_job:
            self.after_cancel(self._state_job)
        self._state_job = self.after(60, self._sync_typing_from_cursor)

    def _sync_typing_from_cursor(self):
        self._state_job = None
        t = self.text
        idx = "insert-1c" if t.compare("insert", ">", "insert linestart") else "insert"
        tags = set(t.tag_names(idx))
        if "li_mark" in tags:
            tags = set(t.tag_names("insert"))
        self.typing.update(b="b" in tags, i="i" in tags, u="u" in tags, s="s" in tags,
                           size=next((x[3:] for x in tags if x.startswith("sz_")), "normal"),
                           fg=next((x[3:] for x in tags if x.startswith("fg:")), None),
                           bg=next((x[3:] for x in tags if x.startswith("bg:")), None))
        self._show_state()

    def _show_state(self):
        ty = self.typing
        for k in ("b", "i", "u", "s"):
            self.btn[k].set(ty[k])
        self.size_var.set(SIZE_LABELS[ty["size"]])
        kind = self._line_kind()
        self.btn["ul"].set(kind == "ul")
        self.btn["ol"].set(kind == "ol")
        tags = self.text.tag_names("insert linestart")
        al = "center" if "al_center" in tags else "right" if "al_right" in tags else "left"
        for a in ("left", "center", "right"):
            self.btn["al_" + a].set(a == al)

    # ================================================================== içerik API'si
    def is_empty(self) -> bool:
        return (not self.text.get("1.0", "end-1c").strip()
                and not self.text.dump("1.0", "end", image=True, window=True))

    def insert_table(self, rows, index="insert"):
        """Tabloyu kendi satırında gömülü nesne olarak ekler."""
        from .paste_table import TableObject
        t = self.text
        t.mark_set("kptbl", index)
        t.mark_gravity("kptbl", "right")
        if t.compare("kptbl", "!=", "kptbl linestart"):
            t.insert("kptbl", "\n")
        obj = TableObject(self, rows, family=FAMILY, size=SIZES["normal"])
        self.tables[str(obj)] = obj
        t.window_create("kptbl", window=obj, padx=0, pady=4, align="top")
        if t.get("kptbl") != chr(10) or t.compare("kptbl", "==", "end-1c"):
            t.insert("kptbl", chr(10))       # tablonun ardından yazmaya devam edilecek satır
            t.mark_set("insert", "kptbl")
        else:
            t.mark_set("insert", "kptbl+1c")
        t.mark_unset("kptbl")
        t.see("insert")
        self._changed()
        return obj

    def _forget_table(self, obj):
        self.tables.pop(str(obj), None)
        try:
            obj.destroy()
        except tk.TclError:
            pass
        self._changed()

    def _live_tables(self):
        """Metinde hâlâ duran tablolar (silinenler sözlükten temizlenir)."""
        t = self.text
        alive = {str(v) for _k, v, _i in t.dump("1.0", "end", window=True) if v}
        for k in [k for k in self.tables if k not in alive]:
            obj = self.tables.pop(k)
            try:
                obj.destroy()
            except tk.TclError:
                pass
        return self.tables

    def insert_plain(self, text: str, index="insert"):
        t = self.text
        t.insert(index, text, self._typing_tags())
        t.see("insert")

    def clear(self):
        self.text.delete("1.0", "end")
        for obj in list(self.tables.values()):
            try:
                obj.destroy()
            except tk.TclError:
                pass
        self.tables.clear()
        self.images.clear()
        self.links.clear()
        self.sig = None

    def get_text(self) -> str:
        """Düz metin sürümü (metin alternatifi, unutulan ek kontrolü vb.)."""
        t = self.text
        get = self._plain if self.tables else t.get
        if self._sig_valid():
            a, b = self.signature_range()
            return get("1.0", a) + (self.sig.get("text") or self.sig["plain"]) + get(b, "end-1c")
        return get("1.0", "end-1c")

    def _plain(self, a, b) -> str:
        """Metin + gömülü tabloların sekmeyle ayrılmış hâli."""
        from .paste_table import table_tsv
        out = []
        for kind, val, _idx in self.text.dump(a, b, text=True, window=True):
            if kind == "text":
                out.append(val)
            elif kind == "window" and val in self.tables:
                out.append(table_tsv(self.tables[val].rows))
        return "".join(out)

    # ---- imza
    def _sig_valid(self) -> bool:
        if not self.sig:
            return False
        r = self.text.tag_ranges("sig")
        if len(r) != 2:
            return False
        return self.text.get(r[0], r[1]) == self.sig["plain"]

    def signature_range(self):
        r = self.text.tag_ranges("sig")
        return (str(r[0]), str(r[-1])) if r else None

    def set_signature(self, sig_id, sig_html: str, sig_text: str, images: dict, index=None):
        """İmzayı biçimli olarak koyar; varsa eskisinin yerine. sig_html boşsa düz metin kullanılır."""
        t = self.text
        rng = self.signature_range()
        if rng:
            index = rng[0]
            t.delete(*rng)
        elif index is None:
            index = "end-1c"
        self.sig = None
        if not sig_id:
            return
        t.mark_set("sigstart", index)
        t.mark_gravity("sigstart", "left")
        t.mark_set("sigend", index)
        t.mark_gravity("sigend", "right")
        if sig_html:
            self.set_html(sig_html, images or {}, index="sigend", tags=("sig",), as_block=True)
        else:
            t.insert("sigend", sig_text, ("sig",))
        a, b = t.index("sigstart"), t.index("sigend")
        # sondaki fazla satır sonları imzaya dahil olmasın
        while t.compare(b, ">", a) and t.get(f"{b}-1c") == "\n":
            b = t.index(f"{b}-1c")
        t.tag_remove("sig", "1.0", "end")
        t.tag_add("sig", a, b)
        self.sig = {"id": sig_id, "html": sig_html, "text": sig_text, "plain": t.get(a, b)}
        self._changed()

    def remove_signature(self):
        rng = self.signature_range()
        t = self.text
        if rng:
            a = rng[0]
            t.delete(*rng)
            if t.get(f"{a}-2c", a) == "\n\n":
                t.delete(f"{a}-2c", a)
        self.sig = None
        self._changed()

    # ---- HTML'e çevirme
    def get_html(self) -> tuple[str, list]:
        """(gövde HTML parçası, [(cid, bayt, tür)]) — e-posta istemcileriyle uyumlu, satır içi stillerle."""
        t = self.text
        lines: list[list] = [[]]           # her satır: [(tür, değer, etiketler)]
        active = set(t.tag_names("1.0"))
        for kind, val, _idx in t.dump("1.0", "end-1c", text=True, tag=True, image=True, window=True):
            if kind == "window":
                if val in self.tables:
                    lines[-1].append(("tbl", val, frozenset(active)))
                continue
            if kind == "tagon":
                active.add(val)
            elif kind == "tagoff":
                active.discard(val)
            elif kind == "image":
                lines[-1].append(("img", val, frozenset(active)))
            elif kind == "text":
                parts = val.split("\n")
                for n, part in enumerate(parts):
                    if part:
                        lines[-1].append(("txt", part, frozenset(active)))
                    if n < len(parts) - 1:
                        lines.append([])

        def ltags(n):
            return set(lines[n][0][2]) if lines[n] else set()
        sig_lines = range(0)
        if self._sig_valid():
            a, b = self.signature_range()
            sig_lines = range(int(a.split(".")[0]) - 1, int(b.split(".")[0]))
        used_images = []
        out, i = [], 0
        while i < len(lines):
            if i in sig_lines:
                body = self.sig["html"] or htmllib.escape(self.sig["text"]).replace("\n", "<br>")
                out.append(f'<!--KP:SIG {self.sig["id"]}--><div class="signature">{body}</div><!--KP:/SIG-->')
                i = sig_lines.stop
                continue
            lt = ltags(i)
            kind = "ul" if "li_ul" in lt else "ol" if "li_ol" in lt else None
            if kind:
                items = []
                while i < len(lines) and i not in sig_lines:
                    if f"li_{kind}" not in ltags(i):
                        break
                    items.append(f"<li>{self._runs_html(lines[i], used_images) or '&nbsp;'}</li>")
                    i += 1
                out.append(f'<{kind} style="margin-top:0;margin-bottom:0">' + "".join(items) + f"</{kind}>")
                continue
            align = "center" if "al_center" in lt else "right" if "al_right" in lt else ""
            style = f' style="text-align:{align}"' if align else ""
            content = self._runs_html(lines[i], used_images)
            out.append(f"<div{style}>{content or '<br>'}</div>")
            i += 1
        images = []
        for name in used_images:
            im = self.images.get(name)
            if im:
                images.append((im["cid"], im["data"], im["type"]))
        return "\n".join(out), images

    def _runs_html(self, runs, used_images) -> str:
        parts = []
        for kind, val, tags in runs:
            if "li_mark" in tags:
                continue
            if kind == "tbl":
                from .paste_table import table_html
                parts.append(table_html(self.tables[val].rows))
                continue
            if kind == "img":
                im = self.images.get(val)
                if im:
                    used_images.append(val)
                    parts.append(f'<img src="cid:{im["cid"]}" width="{im["w"]}" height="{im["h"]}" '
                                 f'style="width:{im["w"]}px;height:{im["h"]}px">')
                continue
            text = htmllib.escape(val).replace("  ", " &nbsp;")
            css = []
            if "b" in tags:
                css.append("font-weight:bold")
            if "i" in tags:
                css.append("font-style:italic")
            deco = [d for d, k in (("underline", "u"), ("line-through", "s")) if k in tags and "link" not in tags]
            if deco:
                css.append("text-decoration:" + " ".join(deco))
            size = next((x[3:] for x in tags if x.startswith("sz_")), None)
            if size:
                css.append(f"font-size:{SIZES[size]}pt")
            fg = next((x[3:] for x in tags if x.startswith("fg:")), None)
            if fg:
                css.append(f"color:{fg}")
            bg = next((x[3:] for x in tags if x.startswith("bg:")), None)
            if bg:
                css.append(f"background:{bg}")
            if css:
                text = f'<span style="{";".join(css)}">{text}</span>'
            href = next((self.links.get(x) for x in tags if x.startswith("href:")), None)
            if href:
                text = f'<a href="{htmllib.escape(href, quote=True)}">{text}</a>'
            parts.append(text)
        return "".join(parts)

    # ---- HTML'den alma
    def set_html(self, source: str, images: dict | None = None, index="end-1c", tags=(), as_block=False):
        """HTML'yi (yaklaşık biçimiyle) editöre ekler. images: {cid: bayt}."""
        imp = _Importer(self, images or {}, index, tuple(tags))
        from .paste_table import KP_TABLE_RE, parse_table
        try:
            pos = 0
            for m in KP_TABLE_RE.finditer(source or ""):     # bu uygulamanın eklediği tablolar geri kurulur
                imp.feed(source[pos:m.start()])
                rows = parse_table(m.group(0))
                if rows:
                    imp._newline()
                    self.insert_table(rows, index="kpimp")
                    imp.wrote, imp.line_start = True, True
                else:
                    imp.feed(m.group(0))
                pos = m.end()
            imp.feed((source or "")[pos:])
            imp.close()
        except Exception:  # noqa: BLE001
            from ..utils import html_to_text
            self.text.insert(index, html_to_text(source), tags)
        self._renumber()


class _Importer(HTMLParser):
    BLOCK = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol", "blockquote",
             "center", "pre", "section", "header", "footer"}
    SKIP = {"style", "script", "head", "title", "xml", "svg", "noscript"}

    def __init__(self, ed: RichEditor, images, index, extra_tags):
        super().__init__(convert_charrefs=True)
        self.ed, self.t, self.images = ed, ed.text, images
        self.t.mark_set("kpimp", index)
        self.t.mark_gravity("kpimp", "right")
        self.extra = extra_tags
        self.stack = [("", {"b": False, "i": False, "u": False, "s": False, "size": "normal", "fg": None,
                            "bg": None, "href": None, "list": None, "align": None, "hidden": False})]
        self.skip = 0
        self.line_start = True
        self.lists: list[list] = []
        self.cells: list[int] = []
        self.wrote = False

    def _cur(self):
        return self.stack[-1][1]

    def _tags(self, st):
        ed = self.ed
        tags = [k for k in ("b", "i", "u", "s") if st[k]]
        if st["size"] != "normal":
            tags.append("sz_" + st["size"])
        ft = ed._font_tag(st["b"], st["i"], st["size"])
        if ft:
            tags.append(ft)
        if st["fg"] and st["fg"] not in ("#000000",):
            tags.append(ed._color_tag("fg", st["fg"]))
        if st["bg"]:
            tags.append(ed._color_tag("bg", st["bg"]))
        if st["href"]:
            lid = f"href:L{len(ed.links)}"
            ed.links[lid] = st["href"]
            tags += ["link", lid]
        if st["list"]:
            tags.append("li_" + st["list"])
        if st["align"]:
            tags.append("al_" + st["align"])
        return tuple(tags) + self.extra

    def _insert(self, text, st=None):
        st = st or self._cur()
        if st["hidden"] or not text:
            return
        self.t.insert("kpimp", text, self._tags(st))
        self.line_start = text.endswith("\n")
        self.wrote = True

    def _newline(self):
        if self.wrote and not self.line_start:
            self._insert("\n", dict(self._cur(), href=None))

    def _style(self, st, css):
        for decl in (css or "").split(";"):
            k, _, v = decl.partition(":")
            k, v = k.strip().lower(), v.strip().lower()
            if k == "font-weight":
                st["b"] = v.startswith("bold") or (v[:3].isdigit() and int(v[:3]) >= 600)
            elif k == "font-style":
                st["i"] = v.startswith("italic")
            elif k in ("text-decoration", "text-decoration-line"):
                st["u"] = "underline" in v
                st["s"] = "line-through" in v
            elif k == "font-size":
                m = re.match(r"([\d.]+)\s*(pt|px)?", v)
                if m:
                    pt = float(m.group(1)) * (0.75 if (m.group(2) or "px") == "px" else 1)
                    st["size"] = _size_bucket(pt)
            elif k == "color":
                st["fg"] = _norm_color(v) or st["fg"]
            elif k in ("background", "background-color"):
                c = next((_norm_color(x) for x in v.split() if _norm_color(x)), None)
                if c and c != "#FFFFFF":
                    st["bg"] = c
            elif k == "text-align" and v.startswith(("center", "right")):
                st["align"] = "center" if v.startswith("center") else "right"
            elif k == "display" and v.startswith("none"):
                st["hidden"] = True

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
            return
        if self.skip:
            return
        a = {k.lower(): (v or "") for k, v in attrs}
        st = dict(self._cur())
        if tag in ("b", "strong", "th") or tag in ("h1", "h2", "h3"):
            st["b"] = True
            if tag in ("h1", "h2"):
                st["size"] = "large"
        elif tag in ("i", "em"):
            st["i"] = True
        elif tag == "u":
            st["u"] = True
        elif tag in ("s", "strike", "del"):
            st["s"] = True
        elif tag == "a" and a.get("href"):
            st["href"] = a["href"]
        elif tag == "font":
            if a.get("color"):
                st["fg"] = _norm_color(a["color"]) or st["fg"]
        elif tag == "center":
            st["align"] = "center"
        if a.get("align", "").lower() in ("center", "right") and tag not in ("img", "table"):
            st["align"] = a["align"].lower()
        self._style(st, a.get("style", ""))
        if tag in ("ul", "ol"):
            self.lists.append([tag, 0])
        if tag in self.BLOCK:
            self._newline()
        if tag == "li":
            kind = self.lists[-1][0] if self.lists else "ul"
            st["list"] = kind
            if self.lists:
                self.lists[-1][1] += 1
            mark = MARK_UL if kind == "ul" else f"{self.lists[-1][1] if self.lists else 1}.  "
            self.t.insert("kpimp", mark, ("li_mark", f"li_{kind}") + self.extra)
            self.wrote, self.line_start = True, False
        if tag in ("td", "th"):
            if self.cells and self.cells[-1] > 0 and not self.line_start:
                self._insert("   ", st)
            if self.cells:
                self.cells[-1] += 1
        if tag == "tr":
            self.cells.append(0)
        if tag == "br":
            self._insert("\n", dict(st, href=None))
            return
        if tag == "img":
            self._image(a, st)
            return
        if tag in ("hr", "meta", "link", "input", "col", "wbr"):
            return
        self.stack.append((tag, st))

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break
        else:
            return
        if tag in ("ul", "ol") and self.lists:
            self.lists.pop()
        if tag == "tr" and self.cells:
            self.cells.pop()
        if tag in self.BLOCK:
            self._newline()

    def handle_data(self, data):
        if self.skip or self._cur()["hidden"]:
            return
        text = re.sub(r"[ \t\r\n\f]+", " ", data)
        if self.line_start:
            text = text.lstrip(" ")
        self._insert(text)

    def _image(self, a, st):
        src = a.get("src", "")
        if not src.lower().startswith("cid:") or st["hidden"]:
            return
        raw = self.images.get(src[4:]) or self.images.get(src[4:].split("@")[0])
        if not raw:
            return

        def num(key):
            m = re.match(r"\s*(\d+)", a.get(key, ""))
            return int(m.group(1)) if m else 0
        try:
            self.ed.insert_image_bytes(raw, cid=src[4:], width=num("width"), height=num("height"),
                                       index="kpimp", tags=self.extra)
            self.wrote, self.line_start = True, False
        except Exception:  # noqa: BLE001
            pass
