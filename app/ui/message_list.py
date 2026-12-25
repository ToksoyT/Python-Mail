"""Outlook tarzı sanal (virtualized) ileti listesi: 3 satırlı satırlar, avatar, tarih grupları."""
from __future__ import annotations

import bisect
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from .theme import F, P, avatar_color, chip_colors, icon, initials

ROW_H = 80
HDR_H = 32
ROW_H_COMPACT = 60
QUICK_ACTIONS = [("delete", "delete", "Sil"), ("read", "read", "Okundu / Okunmadı"), ("flag", "flag", "Bayrak"),
                 ("pin", "pin", "Sabitle")]


class MessageList(ttk.Frame):
    def __init__(self, master, on_select=None, on_open=None, on_context=None, on_drag=None, on_drop=None,
                 on_quick=None, compact=False):
        super().__init__(master)
        self.row_h = ROW_H_COMPACT if compact else ROW_H
        self.compact = compact
        self.on_quick = on_quick          # on_quick(eylem, ileti_id): fareyle üzerine gelince çıkan düğmeler
        self._quick_rects: list = []
        self.on_select, self.on_open, self.on_context = on_select, on_open, on_context
        # Sürükle-bırak: on_drag(x_root, y_root) -> hedef etiketi | None, on_drop(x_root, y_root)
        self.on_drag, self.on_drop = on_drag, on_drop
        self._press = None
        self._pending_single = None
        self._drag_win = None
        self.canvas = tk.Canvas(self, bg=P.surface, highlightthickness=0, bd=0, takefocus=1)
        self.sb = ttk.Scrollbar(self, orient="vertical", command=self._yview)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.sb.pack(side="right", fill="y")

        self.items: list[tuple[str, dict]] = []  # ("hdr"|"msg", data)
        self.tops: list[int] = []
        self.total = 0
        self.offset = 0
        self.order: list[int] = []               # görüntüleme sırasındaki ileti id'leri
        self.rows: dict[int, dict] = {}
        self.sel: set[int] = set()
        self.cursor: int | None = None           # self.order içindeki konum
        self.anchor: int | None = None
        self.hover: int | None = None
        self.empty_text = ""
        self._fit_cache: dict = {}
        self.category_chip = None                # ad -> (arka plan, yazı rengi); ana pencere atar

        self.f_from = tkfont.Font(family=F.ui, size=10)
        self.f_from_b = tkfont.Font(family=F.semibold, size=10)
        self.f_subj = tkfont.Font(family=F.ui, size=10)
        self.f_subj_b = tkfont.Font(family=F.semibold, size=10)
        self.f_prev = tkfont.Font(family=F.ui, size=9)
        self.f_date = tkfont.Font(family=F.ui, size=9)
        self.f_hdr = tkfont.Font(family=F.semibold, size=9)
        self.f_av = tkfont.Font(family=F.semibold, size=11)
        self.f_icon = tkfont.Font(family=F.icon or F.ui, size=10)
        self.f_chip = tkfont.Font(family=F.semibold, size=8)

        c = self.canvas
        c.bind("<Configure>", lambda e: self._redraw())
        c.bind("<MouseWheel>", self._wheel)
        c.bind("<Button-1>", self._click)
        c.bind("<Control-Button-1>", lambda e: self._click(e, ctrl=True))
        c.bind("<Shift-Button-1>", lambda e: self._click(e, shift=True))
        c.bind("<Double-Button-1>", self._double)
        c.bind("<Button-3>", self._right)
        c.bind("<B1-Motion>", self._drag_motion)
        c.bind("<ButtonRelease-1>", self._release)
        c.bind("<Motion>", self._motion)
        c.bind("<Leave>", lambda e: self._set_hover(None))
        for key, delta in (("Up", -1), ("Down", 1), ("Prior", -8), ("Next", 8)):
            c.bind(f"<{key}>", lambda e, d=delta: self._move(d))
            c.bind(f"<Shift-{key}>", lambda e, d=delta: self._move(d, extend=True))
        c.bind("<Home>", lambda e: self._goto(0))
        c.bind("<End>", lambda e: self._goto(len(self.order) - 1))
        c.bind("<Control-a>", lambda e: self.select_all())
        c.bind("<Return>", lambda e: self.on_open and self.cursor is not None and self.on_open(self.order[self.cursor]))

    # ------------------------------------------------------------------ veri
    def set_rows(self, rows: list[dict], grouped: bool, keep: bool = True, select_index: int | None = None):
        prev = set(self.sel) if keep else set()
        self.items, self.tops, self.order, self.rows = [], [], [], {}
        y, last_group = 0, None
        for r in rows:
            if grouped and r.get("group") != last_group:
                last_group = r.get("group")
                self.items.append(("hdr", {"text": last_group}))
                self.tops.append(y)
                y += HDR_H
            self.items.append(("msg", r))
            self.tops.append(y)
            y += self.row_h
            self.order.append(r["id"])
            self.rows[r["id"]] = r
        self.total = y
        self.sel = {i for i in prev if i in self.rows}
        self.cursor = self.anchor = None
        if self.sel:
            self.cursor = self.anchor = self.order.index(next(i for i in self.order if i in self.sel))
        elif select_index is not None and self.order:
            self.cursor = self.anchor = min(select_index, len(self.order) - 1)
            self.sel = {self.order[self.cursor]}
        self._clamp()
        self._redraw()
        if self.sel or select_index is not None:
            self._see(self.cursor)
            self._notify()

    def update_row(self, msg_id: int, **changes):
        r = self.rows.get(msg_id)
        if r:
            r.update(changes)
            self._redraw()

    def selection(self) -> list[int]:
        return [i for i in self.order if i in self.sel]

    def first_selected_index(self) -> int:
        return min((self.order.index(i) for i in self.sel), default=0)

    def select_ids(self, ids, notify=True):
        self.sel = {i for i in ids if i in self.rows}
        if self.sel:
            self.cursor = self.anchor = self.order.index(self.selection()[0])
            self._see(self.cursor)
        self._redraw()
        if notify:
            self._notify()

    def select_all(self):
        self.sel = set(self.order)
        self._redraw()
        self._notify()
        return "break"

    def set_empty_text(self, text: str):
        self.empty_text = text
        self._redraw()

    def focus_set(self):
        self.canvas.focus_set()

    # ------------------------------------------------------------------ kaydırma
    def _view_h(self):
        return max(1, self.canvas.winfo_height())

    def _clamp(self):
        self.offset = max(0, min(self.offset, max(0, self.total - self._view_h())))

    def _update_sb(self):
        if self.total <= 0:
            self.sb.set(0, 1)
        else:
            self.sb.set(self.offset / self.total, min(1.0, (self.offset + self._view_h()) / self.total))

    def _yview(self, *args):
        if args[0] == "moveto":
            self.offset = int(float(args[1]) * self.total)
        elif args[0] == "scroll":
            step = self.row_h if args[2] == "units" else self._view_h() - self.row_h
            self.offset += int(args[1]) * step
        self._clamp()
        self._redraw()

    def _wheel(self, event):
        self.offset -= int(event.delta / 120 * self.row_h * 1.2)
        self._clamp()
        self._redraw()

    def _see(self, pos):
        if pos is None or pos >= len(self.order):
            return
        idx = self._item_index(self.order[pos])
        top, h = self.tops[idx], self.row_h
        if idx > 0 and self.items[idx - 1][0] == "hdr":
            top -= HDR_H
        if top < self.offset:
            self.offset = top
        elif self.tops[idx] + h > self.offset + self._view_h():
            self.offset = self.tops[idx] + h - self._view_h()
        self._clamp()

    def _item_index(self, msg_id):
        for i, (kind, data) in enumerate(self.items):
            if kind == "msg" and data["id"] == msg_id:
                return i
        return 0

    # ------------------------------------------------------------------ çizim
    def _fit(self, text: str, font: tkfont.Font, width: int) -> str:
        key = (text, str(font), width)
        if key in self._fit_cache:
            return self._fit_cache[key]
        if width <= 10:
            res = ""
        elif font.measure(text) <= width:
            res = text
        else:
            lo, hi = 0, len(text)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if font.measure(text[:mid] + "…") <= width:
                    lo = mid
                else:
                    hi = mid - 1
            res = text[:lo].rstrip() + "…"
        if len(self._fit_cache) > 4000:
            self._fit_cache.clear()
        self._fit_cache[key] = res
        return res

    def _redraw(self):
        c = self.canvas
        c.delete("all")
        W, H = c.winfo_width(), self._view_h()
        self._update_sb()
        if not self.items:
            if self.empty_text:
                c.create_text(W / 2, 70, text=icon("mail"), font=(F.icon or F.ui, 30), fill=P.border_strong)
                c.create_text(W / 2, 118, text=self.empty_text, font=(F.ui, 11), fill=P.muted)
            return
        start = max(0, bisect.bisect_right(self.tops, self.offset) - 1)
        for i in range(start, len(self.items)):
            top = self.tops[i] - self.offset
            if top > H:
                break
            kind, data = self.items[i]
            if kind == "hdr":
                c.create_rectangle(0, top, W, top + HDR_H, fill=P.surface, outline="")
                c.create_text(18, top + HDR_H / 2 + 2, text=data["text"], anchor="w", font=self.f_hdr, fill=P.muted)
            else:
                self._draw_row(data, top, W)

    def _draw_row(self, r: dict, y: int, W: int):
        c = self.canvas
        mid = r["id"]
        selected = mid in self.sel
        if selected:
            bg = P.select
        elif mid == self.hover:
            bg = P.hover
        elif r.get("flagged"):
            bg = P.flag_bg
        elif r.get("pinned"):
            bg = P.pin_bg
        else:
            bg = P.surface
        c.create_rectangle(0, y, W, y + self.row_h, fill=bg, outline="")
        if r.get("unread"):
            c.create_rectangle(0, y, 3, y + self.row_h, fill=P.brand, outline="")
        if selected:
            c.create_rectangle(0, y, 3, y + self.row_h, fill=P.brand_dark, outline="")

        # avatar
        color = avatar_color(r.get("key") or r.get("who") or "?")
        cx, cy, rad = 34, y + (self.row_h // 2 if self.compact else 30), 15 if self.compact else 17
        c.create_oval(cx - rad, cy - rad, cx + rad, cy + rad, fill=color, outline="")
        c.create_text(cx, cy, text=initials(r.get("who") or "?"), fill="white", font=self.f_av)

        x, right = 64, W - 16
        unread = r.get("unread")
        self_hover = mid == self.hover and self.on_quick is not None and self._drag_win is None
        # satır 1: gönderen + tarih (fareyle üzerine gelince yerine hızlı eylem düğmeleri)
        date_font = self.f_date
        if self_hover:
            self._quick_rects = []
            bx = right
            for action, ic, _tip in QUICK_ACTIONS:
                name = ic
                if action == "pin" and r.get("pinned"):
                    name = "pinned"
                active = (action == "flag" and r.get("flagged")) or (action == "pin" and r.get("pinned"))
                x0 = bx - 24
                c.create_rectangle(x0, y + 6, bx, y + 30, fill=P.surface if not selected else P.select,
                                   outline=P.border)
                c.create_text((x0 + bx) / 2, y + 18, text=icon(name), font=self.f_icon,
                              fill=P.danger if active else P.muted)
                self._quick_rects.append((x0, y + 6, bx, y + 30, action, mid))
                bx = x0 - 4
            date_w = right - bx + 8
        else:
            c.create_text(right, y + 14, text=r.get("date_str", ""), anchor="ne", font=date_font,
                          fill=P.brand_text if unread else P.muted)
            date_w = date_font.measure(r.get("date_str", "")) + 12
        f_from = self.f_from_b if unread else self.f_from
        c.create_text(x, y + 13, text=self._fit(r.get("who") or "", f_from, right - x - date_w), anchor="nw",
                      font=f_from, fill=P.text)
        # satır 2: konu + simgeler
        icons = []
        if r.get("pinned"):
            icons.append(("pinned", P.brand_text))
        if r.get("snoozed"):
            icons.append(("clock", P.brand_text))
        if r.get("importance") == "high":
            icons.append(("important", P.danger))
        if r.get("att"):
            icons.append(("attach", P.muted))
        if r.get("flagged"):
            icons.append(("flag", P.danger))
        ix = right
        sy = y + 34
        for name, col in icons:
            c.create_text(ix, sy + 1, text=icon(name), anchor="ne", font=self.f_icon, fill=col)
            ix -= 20
        due = r.get("due") if r.get("flagged") else ""
        if due:                                 # takip son tarihi: "Yarın", "Cuma", "Gecikti"…
            col = P.danger if r.get("overdue") else P.muted
            c.create_text(ix - 1, sy + 2, text=due, anchor="ne", font=self.f_chip, fill=col)
            ix -= self.f_chip.measure(due) + 6
        cats = r.get("cats") or ()
        chip = self.category_chip
        if cats and chip and self.compact:      # sıkı görünüm: kategoriler renkli kare olarak
            for name in list(cats)[:4]:
                cbg, _cfg = chip(name)
                c.create_rectangle(ix - 12, sy + 3, ix, sy + 15, fill=cbg, outline=P.border)
                ix -= 16
        f_subj = self.f_subj_b if unread else self.f_subj
        sx = x
        count = r.get("count")
        if count:                               # konuşma: ileti sayısı
            label = str(count)
            tw = self.f_chip.measure(label) + 10
            c.create_rectangle(sx, sy + 1, sx + tw, sy + 16, fill=P.hover if not selected else P.surface,
                               outline=P.border)
            c.create_text(sx + tw / 2, sy + 9, text=label, font=self.f_chip, fill=P.brand_text)
            sx += tw + 6
        subject = r.get("subject") or "(Konu yok)"
        c.create_text(sx, sy, text=self._fit(subject, f_subj, ix - sx - 4), anchor="nw", font=f_subj,
                      fill=P.brand_text if (unread and P.dark) else (P.brand_dark if unread else P.text))
        if self.compact:
            c.create_line(x, y + self.row_h - 1, W, y + self.row_h - 1, fill=P.line)
            return
        # satır 3: sınıflandırma + klasör + önizleme
        px = x
        if cats and chip:
            for name in list(cats)[:3]:
                cbg, cfg_ = chip(name)
                label = name if len(name) <= 18 else name[:17] + "…"
                tw = self.f_chip.measure(label)
                if px + tw + 12 > right - 40:
                    break
                c.create_rectangle(px, y + 55, px + tw + 12, y + 71, fill=cbg, outline="")
                c.create_text(px + 6, y + 63, text=label, anchor="w", font=self.f_chip, fill=cfg_)
                px += tw + 18
        for chip in (r.get("cls"), r.get("folder_label")):
            if not chip:
                continue
            cbg, cfg = chip_colors(chip)
            tw = self.f_chip.measure(chip)
            c.create_rectangle(px, y + 55, px + tw + 12, y + 71, fill=cbg, outline="")
            c.create_text(px + 6, y + 63, text=chip, anchor="w", font=self.f_chip, fill=cfg)
            px += tw + 18
        c.create_text(px, y + 55, text=self._fit(r.get("preview") or "", self.f_prev, right - px), anchor="nw",
                      font=self.f_prev, fill=P.muted)
        c.create_line(x, y + self.row_h - 1, W, y + self.row_h - 1, fill=P.line)

    # ------------------------------------------------------------------ fare / klavye
    def _hit(self, y) -> int | None:
        if not self.items:
            return None
        abs_y = y + self.offset
        i = bisect.bisect_right(self.tops, abs_y) - 1
        if i < 0 or i >= len(self.items) or abs_y >= self.total:
            return None
        kind, data = self.items[i]
        return data["id"] if kind == "msg" else None

    def _quick_hit(self, x, y):
        for x0, y0, x1, y1, action, mid in self._quick_rects:
            if x0 <= x <= x1 and y0 <= y <= y1 and mid == self.hover:
                return action, mid
        return None

    def _click(self, event, ctrl=False, shift=False):
        self.canvas.focus_set()
        q = self._quick_hit(event.x, event.y) if not (ctrl or shift) else None
        if q and self.on_quick:
            self._press = None
            self.on_quick(*q)
            return
        mid = self._hit(event.y)
        if mid is None:
            return
        pos = self.order.index(mid)
        self._press = (event.x_root, event.y_root)
        self._pending_single = None
        if not ctrl and not shift and mid in self.sel and len(self.sel) > 1:
            # Çoklu seçim sürüklenebilsin: tek seçime dönüşü bırakmaya ertele
            self._pending_single = mid
            self.cursor = pos
            return
        if ctrl:
            self.sel.symmetric_difference_update({mid})
            self.anchor = pos
        elif shift and self.anchor is not None:
            a, b = sorted((self.anchor, pos))
            self.sel = set(self.order[a:b + 1])
        else:
            self.sel = {mid}
            self.anchor = pos
        self.cursor = pos
        self._redraw()
        self._notify()

    def _drag_motion(self, event):
        if not self._press or not self.sel or not self.on_drag:
            return
        if self._drag_win is None:
            if abs(event.x_root - self._press[0]) + abs(event.y_root - self._press[1]) < 8:
                return
            self._pending_single = None
            w = self._drag_win = tk.Toplevel(self)
            w.overrideredirect(True)
            w.attributes("-topmost", True)
            try:
                w.attributes("-alpha", 0.92)
            except tk.TclError:
                pass
            n = len(self.sel)
            self._drag_lbl = tk.Label(w, bg=P.brand, fg="white", font=(F.semibold, 9), padx=10, pady=5,
                                      text=f"{n} ileti" if n > 1 else "1 ileti")
            self._drag_lbl.pack()
            self._drag_base = self._drag_lbl.cget("text")
        target = self.on_drag(event.x_root, event.y_root)
        self._drag_lbl.configure(text=f"{self._drag_base}  →  {target}" if target else self._drag_base,
                                 bg=P.brand if target else P.subtle)
        self._drag_win.geometry(f"+{event.x_root + 14}+{event.y_root + 12}")

    def _release(self, event):
        if self._drag_win is not None:
            self._drag_win.destroy()
            self._drag_win = None
            self._press = None
            if self.on_drop:
                self.on_drop(event.x_root, event.y_root)
            return
        self._press = None
        if self._pending_single is not None:
            mid, self._pending_single = self._pending_single, None
            if mid in self.rows:
                self.sel = {mid}
                self.anchor = self.cursor = self.order.index(mid)
                self._redraw()
                self._notify()

    def _double(self, event):
        mid = self._hit(event.y)
        if mid is not None and self.on_open:
            self.on_open(mid)

    def _right(self, event):
        self.canvas.focus_set()
        mid = self._hit(event.y)
        if mid is None:
            return
        if mid not in self.sel:
            self.sel = {mid}
            self.cursor = self.anchor = self.order.index(mid)
            self._redraw()
            self._notify()
        if self.on_context:
            self.on_context(event)

    def _motion(self, event):
        self._set_hover(self._hit(event.y))

    def _set_hover(self, mid):
        if mid != self.hover:
            self.hover = mid
            self._redraw()

    def _move(self, delta, extend=False):
        if not self.order:
            return "break"
        pos = 0 if self.cursor is None else max(0, min(len(self.order) - 1, self.cursor + delta))
        self._goto(pos, extend)
        return "break"

    def _goto(self, pos, extend=False):
        if not self.order:
            return "break"
        self.cursor = pos
        if extend and self.anchor is not None:
            a, b = sorted((self.anchor, pos))
            self.sel = set(self.order[a:b + 1])
        else:
            self.anchor = pos
            self.sel = {self.order[pos]}
        self._see(pos)
        self._redraw()
        self._notify()
        return "break"

    def _notify(self):
        if self.on_select:
            self.on_select(self.selection())
