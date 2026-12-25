"""Hızlı Adımlar arayüzü: şeritteki galeri, çalıştırma, Ctrl+Shift+1…9 ve 'Hızlı Adımları Yönet' penceresi.

Eylemler mevcut ileti işlemlerini kullanır (okundu, bayrak, kategori, yanıtla / ilet, taşı, sil); sunucuda da
aynı tek tek işlemler gibi uygulanır. Adres / klasör gerektiren adımlar ilk kullanımda kurulum penceresi açar.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from .. import quick_steps as QS
from ..config import APP_NAME
from .features import _Dialog
from .ribbon import ribbon_bg
from .theme import F, P, IconButton, _mix, icon

GALLERY_SLOTS = 5          # şeritte doğrudan görünen adım sayısı (6. yuva: Yönet / Diğer)


class QuickStepsMixin:
    # ================================================================ veri
    def quick_steps(self) -> list[dict]:
        return QS.normalize(getattr(self.cfg.ui, "quick_steps", None))

    def save_quick_steps(self, steps):
        self.cfg.ui.quick_steps = QS.clone(steps)
        self.cfg.save()
        self._fill_quick_steps()

    # ================================================================ şerit galerisi
    def _quick_steps_group(self, f):
        g = self._group(f, "Hızlı Adımlar")
        box = tk.Frame(g.content, bg=ribbon_bg(), highlightthickness=1,
                       highlightbackground=_mix(P.border, ribbon_bg(), 0.2))
        box.pack(side="left", fill="y", padx=2, pady=(3, 1))
        self._qs_box = box
        self._qs_group = g
        self._fill_quick_steps()
        self.bind("<Control-Shift-Key>", self._quick_step_key, add="+")

    def _fill_quick_steps(self):
        box = getattr(self, "_qs_box", None)
        if box is None or not box.winfo_exists():
            return
        old = set(box.winfo_children())
        for w in list(old):
            w.destroy()
        tab = "Giriş"
        self._small[tab] = [b for b in self._small[tab] if b.winfo_exists()]
        self.sel_buttons = [b for b in self.sel_buttons if b.winfo_exists()]
        steps = self.quick_steps()
        prev_build = getattr(self, "_cur_build", tab)
        self._cur_build = tab
        cols = [tk.Frame(box, bg=ribbon_bg()) for _ in range(2)]
        for c in cols:
            c.pack(side="left", fill="y", padx=1)
        slots = steps[:GALLERY_SLOTS]
        for i, st in enumerate(slots):
            key = f"   Ctrl+Shift+{i + 1}" if i < QS.MAX_SHORTCUT else ""
            self._small_btn(cols[i // 3], st["name"], st["icon"], lambda sid=st["id"]: self.run_quick_step(sid),
                            tip=f"{st['name']}{key}\n{QS.describe(st, self.folder_label)}",
                            selection=QS.needs_selection(st))
        more = tk.Menu(self, tearoff=False)
        more.configure(postcommand=lambda: self._fill_quick_steps_menu(more))
        if len(steps) > GALLERY_SLOTS:
            self._small_btn(cols[1], "Diğer", "more", tip="Tüm hızlı adımlar ve yönetim", menu=more)
        else:
            self._small_btn(cols[len(slots) // 3 if len(slots) < 6 else 1], "Yönet…", "settings",
                            self.manage_quick_steps, "Hızlı adım oluştur, düzenle, sırala")
        self._qs_menu = more
        self._cur_build = prev_build
        ids = self.selected_ids() if hasattr(self, "msg_list") else []
        self._update_actions(ids)
        self._fit_avail = None
        self.after_idle(self._fit_ribbon)

    def _fill_quick_steps_menu(self, m: tk.Menu):
        m.delete(0, "end")
        for i, st in enumerate(self.quick_steps()):
            m.add_command(label=st["name"], icon=st["icon"],
                          accelerator=f"Ctrl+Shift+{i + 1}" if i < QS.MAX_SHORTCUT else "",
                          command=lambda sid=st["id"]: self.run_quick_step(sid))
        m.add_separator()
        m.add_command(label="Yeni hızlı adım…", icon="add", command=lambda: self.manage_quick_steps(new=True))
        m.add_command(label="Hızlı adımları yönet…", icon="settings", command=self.manage_quick_steps)

    def _quick_step_key(self, e):
        if not (49 <= e.keycode <= 57):                    # Windows sanal tuş kodu '1'…'9' (düzen bağımsız)
            return None
        steps = self.quick_steps()
        i = e.keycode - 49
        if i < len(steps):
            self.run_quick_step(steps[i]["id"])
            return "break"
        return None

    # ================================================================ çalıştırma
    def run_quick_step(self, step_id):
        step = next((s for s in self.quick_steps() if s["id"] == step_id), None)
        if step is None:
            return
        ids = self.action_ids() if QS.needs_selection(step) else []
        if QS.needs_selection(step) and not ids:
            self.set_status(f"'{step['name']}': önce bir veya daha fazla ileti seçin.")
            return
        if QS.missing_args(step):                           # ilk kullanım: eksik adres / klasör sorulur
            self.manage_quick_steps(select_id=step_id, first_use=True)
            return
        row = None
        if any(a["type"] in QS.COMPOSE - {"new_mail"} for a in step["actions"]):
            row = self.db.get_message(ids[0])
            if row is None:
                return
        done = []
        for a in QS.ordered(step):
            t, arg = a["type"], a.get("arg") or ""
            if t in ("read", "unread"):
                self._set_read(ids, t == "read")
            elif t in ("flag", "unflag"):
                self._flag_ids(ids, t == "flag")
            elif t == "pin":
                self.db.set_pinned(ids, True)
                self.load_messages()
            elif t == "category":
                self.categorize(ids, arg, True)
            elif t in ("reply", "reply_all"):
                self.reply(row=row, reply_all=t == "reply_all")
            elif t == "forward":
                self.forward(row=row, to=arg)
            elif t == "new_mail":
                self.new_mail(to=arg)
            elif t == "move":
                self.move_selected(arg, ids=ids)
            elif t == "delete":
                self.delete_selected(ids=ids)
            done.append(t)
        self.db.log("QUICK_STEP", f"{step['name']}: {', '.join(done)} | {len(ids)} ileti")
        n = f"{len(ids)} iletiye " if ids else ""
        self.set_status(f"Hızlı adım '{step['name']}' {n}uygulandı.")

    def manage_quick_steps(self, select_id=None, first_use=False, new=False):
        dlg = getattr(self, "_qs_dialog", None)
        if dlg is not None and dlg.winfo_exists():
            dlg.lift()
            dlg.focus_force()
            return
        self._qs_dialog = QuickStepsDialog(self, select_id=select_id, first_use=first_use, new=new)


# ==================================================================== yönetim penceresi
class QuickStepsDialog(_Dialog):
    W, H = 860, 560

    def __init__(self, app, select_id=None, first_use=False, new=False):
        sub = ("Bu hızlı adımı ilk kez kullanıyorsunuz: eksik bilgileri (alıcı, klasör…) tamamlayıp kaydedin; "
               "adım hemen uygulanır." if first_use else
               "Sık yaptığınız işlemleri tek tıkla uygulayın. İlk 9 adım Ctrl+Shift+1…9 ile de çalışır; "
               "taşıma ve silme her zaman en son yapılır.")
        super().__init__(app, "Hızlı Adımları Yönet", "settings", self.W, self.H, subtitle=sub)
        self.app = app
        self.first_use = first_use
        self.run_after = select_id if first_use else None
        self.steps = QS.clone(app.quick_steps())
        self.cur = None
        self._folders = [(k, ("    " * d) + n) for k, n, d in app._folder_tree() if k not in ("OUTBOX", "DRAFTS")]
        self.footer([("Kaydet", self._save, "primary"), ("İptal", self.destroy, "ghost")])

        body = tk.Frame(self, bg=P.surface)
        body.pack(fill="both", expand=True, padx=22, pady=(4, 12))
        left = tk.Frame(body, bg=P.surface, width=230)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        self.listbox = tk.Listbox(left, activestyle="none", font=(F.ui, 10), bd=0, highlightthickness=1,
                                  highlightbackground=P.border, highlightcolor=P.brand, selectbackground=P.select,
                                  selectforeground=P.text, bg=P.surface, fg=P.text, exportselection=False)
        self.listbox.pack(fill="both", expand=True)
        self.listbox.bind("<<ListboxSelect>>", lambda e: self._on_select())
        tools = tk.Frame(left, bg=P.surface)
        tools.pack(fill="x", pady=(6, 0))
        IconButton(tools, "Yeni", "add", self._add, tooltip="Yeni hızlı adım").pack(side="left")
        IconButton(tools, "", "copy", self._duplicate, tooltip="Çoğalt").pack(side="left")
        IconButton(tools, "", "delete", self._delete, tooltip="Sil").pack(side="left")
        IconButton(tools, "", "chevron_up", lambda: self._move(-1), tooltip="Yukarı taşı").pack(side="left")
        IconButton(tools, "", "chevron", lambda: self._move(1), tooltip="Aşağı taşı").pack(side="left")
        reset = tk.Label(left, text="Varsayılanlara dön", bg=P.surface, fg=P.brand_text, font=(F.ui, 9),
                         cursor="hand2")
        reset.pack(anchor="w", pady=(6, 0))
        reset.bind("<Button-1>", lambda e: self._reset())

        self.form = tk.Frame(body, bg=P.surface)
        self.form.pack(side="left", fill="both", expand=True, padx=(22, 0))
        self._refresh_list()
        idx = 0
        if new:
            self._add()
            return
        if select_id:
            idx = next((i for i, s in enumerate(self.steps) if s["id"] == select_id), 0)
        if self.steps:
            self._select(idx)
        else:
            self._render_form()

    # ---------------------------------------------------------------- liste
    def _refresh_list(self):
        self.listbox.delete(0, "end")
        for i, s in enumerate(self.steps):
            key = f"   (Ctrl+Shift+{i + 1})" if i < QS.MAX_SHORTCUT else ""
            self.listbox.insert("end", f"  {s['name']}{key}")

    def _select(self, i):
        self.listbox.selection_clear(0, "end")
        if 0 <= i < len(self.steps):
            self.listbox.selection_set(i)
            self.listbox.see(i)
        self.cur = i if 0 <= i < len(self.steps) else None
        self._render_form()

    def _on_select(self):
        sel = self.listbox.curselection()
        if not sel or sel[0] == self.cur:
            return
        self._commit()
        self._select(sel[0])

    def _add(self):
        self._commit()
        self.steps.append(QS.new_step())
        self._refresh_list()
        self._select(len(self.steps) - 1)
        self.name_entry.focus_set()
        self.name_entry.select_range(0, "end")

    def _duplicate(self):
        if self.cur is None:
            return
        self._commit()
        s = QS.clone([self.steps[self.cur]])[0]
        s["id"] = QS.new_step()["id"]
        s["name"] = (s["name"] + " (kopya)")[:40]
        self.steps.insert(self.cur + 1, s)
        self._refresh_list()
        self._select(self.cur + 1)

    def _delete(self):
        if self.cur is None:
            return
        del self.steps[self.cur]
        i = min(self.cur, len(self.steps) - 1)
        self.cur = None
        self._refresh_list()
        self._select(i)

    def _move(self, d):
        if self.cur is None:
            return
        self._commit()
        j = self.cur + d
        if 0 <= j < len(self.steps):
            self.steps[self.cur], self.steps[j] = self.steps[j], self.steps[self.cur]
            self._refresh_list()
            self._select(j)

    def _reset(self):
        if messagebox.askyesno(APP_NAME, "Tüm hızlı adımlar varsayılanlara döndürülsün mü?", parent=self):
            self.steps = QS.defaults()
            self.cur = None
            self._refresh_list()
            self._select(0)

    # ---------------------------------------------------------------- form
    def _render_form(self):
        for w in self.form.winfo_children():
            w.destroy()
        self.rows = []
        if self.cur is None:
            tk.Label(self.form, text="Soldan bir hızlı adım seçin ya da yenisini oluşturun.", bg=P.surface,
                     fg=P.muted, font=(F.ui, 10)).pack(anchor="w", pady=20)
            return
        st = self.steps[self.cur]
        tk.Label(self.form, text="Ad", bg=P.surface, fg=P.muted, font=(F.semibold, 9)).pack(anchor="w")
        self.name_var = tk.StringVar(value=st["name"])
        self.name_entry = ttk.Entry(self.form, textvariable=self.name_var, font=(F.ui, 10))
        self.name_entry.pack(fill="x", pady=(2, 10))
        self.name_var.trace_add("write", lambda *a: self._rename())

        tk.Label(self.form, text="Simge", bg=P.surface, fg=P.muted, font=(F.semibold, 9)).pack(anchor="w")
        icons = tk.Frame(self.form, bg=P.surface)
        icons.pack(anchor="w", pady=(2, 10))
        self.icon_var = st["icon"]
        self._icon_lbls = {}
        for name in QS.ICONS:
            lb = tk.Label(icons, text=icon(name), bg=P.surface, fg=P.text, font=(F.icon or F.ui, 12), width=2,
                          cursor="hand2", highlightthickness=1, highlightbackground=P.surface)
            lb.pack(side="left", padx=1)
            lb.bind("<Button-1>", lambda e, n=name: self._pick_icon(n))
            self._icon_lbls[name] = lb
        self._pick_icon(st["icon"])

        head = tk.Frame(self.form, bg=P.surface)
        head.pack(fill="x")
        tk.Label(head, text="Eylemler", bg=P.surface, fg=P.muted, font=(F.semibold, 9)).pack(side="left")
        self.actions_box = tk.Frame(self.form, bg=P.surface)
        self.actions_box.pack(fill="x", pady=(4, 0))
        for a in st["actions"]:
            self._action_row(a)
        IconButton(self.form, "Eylem ekle", "add", lambda: self._action_row({"type": "read", "arg": ""})).pack(
            anchor="w", pady=(8, 0))
        self.err = tk.Label(self.form, text="", bg=P.surface, fg=P.danger, font=(F.ui, 9), anchor="w",
                            justify="left", wraplength=520)
        self.err.pack(fill="x", pady=(10, 0))

    def _rename(self):
        if self.cur is None:
            return
        self.steps[self.cur]["name"] = self.name_var.get()[:40]
        key = f"   (Ctrl+Shift+{self.cur + 1})" if self.cur < QS.MAX_SHORTCUT else ""
        self.listbox.delete(self.cur)
        self.listbox.insert(self.cur, f"  {self.name_var.get().strip() or '(adsız)'}{key}")
        self.listbox.selection_set(self.cur)

    def _pick_icon(self, name):
        self.icon_var = name
        for n, lb in self._icon_lbls.items():
            on = n == name
            lb.configure(bg=P.select if on else P.surface, fg=P.brand_text if on else P.text,
                         highlightbackground=P.brand_text if on else P.surface)

    def _action_row(self, a):
        row = tk.Frame(self.actions_box, bg=P.surface)
        row.pack(fill="x", pady=3)
        labels = [v[0] for v in QS.ACTIONS.values()]
        keys = list(QS.ACTIONS)
        kind_var = tk.StringVar(value=QS.ACTIONS[a["type"]][0])
        cb = ttk.Combobox(row, textvariable=kind_var, values=labels, state="readonly", width=26)
        cb.pack(side="left")
        argf = tk.Frame(row, bg=P.surface)
        argf.pack(side="left", fill="x", expand=True, padx=(8, 0))
        rm = tk.Label(row, text=icon("close"), bg=P.surface, fg=P.subtle, font=(F.icon or F.ui, 9), cursor="hand2",
                      padx=6)
        rm.pack(side="right")
        entry = {"row": row, "kind": kind_var, "argf": argf, "arg": tk.StringVar(value=a.get("arg") or ""),
                 "type": a["type"]}
        self.rows.append(entry)

        def remove(_e=None):
            row.destroy()
            self.rows.remove(entry)
        rm.bind("<Button-1>", remove)

        def changed(_e=None):
            t = keys[labels.index(kind_var.get())]
            if t != entry["type"]:
                entry["type"] = t
                entry["arg"].set("")
            self._arg_widget(entry)
        cb.bind("<<ComboboxSelected>>", changed)
        self._arg_widget(entry)

    def _arg_widget(self, entry):
        for w in entry["argf"].winfo_children():
            w.destroy()
        kind = QS.ACTIONS[entry["type"]][1]
        var = entry["arg"]
        if kind == "folder":
            names = [n for _, n in self._folders]
            shown = tk.StringVar(value=next((n for k, n in self._folders if k == var.get()), ""))
            cb = ttk.Combobox(entry["argf"], textvariable=shown, values=names, state="readonly")
            cb.pack(fill="x")
            cb.bind("<<ComboboxSelected>>",
                    lambda e: var.set(next((k for k, n in self._folders if n == shown.get()), "")))
            entry["widget"] = cb
        elif kind == "category":
            try:
                names = self.app.categories.names()
            except Exception:  # noqa: BLE001
                names = []
            cb = ttk.Combobox(entry["argf"], textvariable=var, values=names)
            cb.pack(fill="x")
            entry["widget"] = cb
        elif kind == "address":
            e = ttk.Entry(entry["argf"], textvariable=var)
            e.pack(fill="x")
            hint = "Alıcı (ör. yonetici@sirketim.com.tr; birden çok adres virgülle)"
            tk.Label(entry["argf"], text=hint, bg=P.surface, fg=P.subtle, font=(F.ui, 8), anchor="w").pack(fill="x")
            entry["widget"] = e
        else:
            entry["widget"] = None

    def _commit(self):
        if self.cur is None or self.cur >= len(self.steps) or not hasattr(self, "name_var"):
            return
        st = self.steps[self.cur]
        st["name"] = self.name_var.get().strip()[:40]
        st["icon"] = self.icon_var
        st["actions"] = [{"type": r["type"], "arg": r["arg"].get().strip()} for r in self.rows
                         if r["row"].winfo_exists()]

    # ---------------------------------------------------------------- kaydet
    def _save(self):
        self._commit()
        for i, st in enumerate(self.steps):
            err = QS.validate(st)
            if err:
                self._select(i)
                self.err.configure(text=f"{st['name'] or '(adsız)'}: {err}")
                return
        if self.run_after:
            st = next((s for s in self.steps if s["id"] == self.run_after), None)
            if st is not None and QS.missing_args(st):
                self._select(self.steps.index(st))
                self.err.configure(text="Adımı kullanmak için eksik alanları (alıcı, klasör, kategori) doldurun.")
                return
        app, run = self.app, self.run_after
        app.save_quick_steps(self.steps)
        self.destroy()
        app.set_status("Hızlı adımlar kaydedildi.")
        if run:
            app.after(50, lambda: app.run_quick_step(run))
