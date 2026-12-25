"""Gezgin'den dosya sürükle-bırak (Windows, ek paket gerektirmez).

Pencerenin çerçeve tutamacı (HWND) WS_EX_ACCEPTFILES ile işaretlenir ve pencere yordamı alt sınıflanır; bırakılan
dosyalar WM_DROPFILES ile gelir.

ÖNEMLİ: pencere yordamı Tk'nın kendi olay işleme döngüsünün içinden çağrılır; burada Tkinter'a dokunmak
(after_idle dahil) Python'un iş parçacığı durumunu bozar ve süreci çökertir (Python 3.14 / Tk 8.6+). Bu yüzden
yordam yalnızca yolları bir listeye ekler; Tk tarafı listeyi kısa aralıklı bir zamanlayıcıyla boşaltır.
"""
from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes

log = logging.getLogger(__name__)

WM_DROPFILES = 0x0233
GWLP_WNDPROC = -4
DRAIN_MS = 150

if sys.platform == "win32":
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    _user32 = ctypes.windll.user32
    _shell32 = ctypes.windll.shell32
    _set_wndproc = getattr(_user32, "SetWindowLongPtrW", None) or _user32.SetWindowLongW
    _set_wndproc.restype = ctypes.c_void_p
    _set_wndproc.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
    _user32.CallWindowProcW.restype = LRESULT
    _user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                        wintypes.LPARAM]
    _shell32.DragQueryFileW.restype = wintypes.UINT
    _shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
    _shell32.DragFinish.argtypes = [ctypes.c_void_p]
    _shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
    # Yönetici olarak çalışınca Gezgin'den (düşük bütünlük) gelen iletiler UIPI ile süzülür: izin ver
    _filter = getattr(_user32, "ChangeWindowMessageFilterEx", None)


def _dropped_paths(hdrop) -> list[str]:
    count = _shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
    out = []
    for i in range(count):
        n = _shell32.DragQueryFileW(hdrop, i, None, 0)
        buf = ctypes.create_unicode_buffer(n + 1)
        _shell32.DragQueryFileW(hdrop, i, buf, n + 1)
        out.append(buf.value)
    _shell32.DragFinish(hdrop)
    return out


def enable_file_drop(toplevel, callback) -> bool:
    """toplevel'e (tk.Tk / tk.Toplevel) bırakılan dosyalar için callback(yollar) çağrılır. Başarıyı döndürür."""
    if sys.platform != "win32":
        return False
    try:
        toplevel.update_idletasks()
        hwnd = int(toplevel.wm_frame(), 16)
    except Exception:  # noqa: BLE001
        return False
    if not hwnd:
        return False
    state = {"old": None, "drops": []}

    def proc(h, msg, wparam, lparam):
        if msg == WM_DROPFILES:
            try:
                paths = _dropped_paths(ctypes.c_void_p(wparam))
                if paths:
                    state["drops"].append(paths)          # Tk'ya burada dokunulmaz (bkz. modül notu)
            except Exception:  # noqa: BLE001
                pass
            return 0
        return _user32.CallWindowProcW(state["old"], h, msg, wparam, lparam)

    def drain():
        try:
            while state["drops"]:
                callback(state["drops"].pop(0))
        except Exception:  # noqa: BLE001
            log.exception("Bırakılan dosyalar işlenemedi")
        try:
            toplevel.after(DRAIN_MS, drain)
        except Exception:  # noqa: BLE001  (pencere kapandı)
            pass

    cb = WNDPROC(proc)
    try:
        state["old"] = _set_wndproc(hwnd, GWLP_WNDPROC, ctypes.cast(cb, ctypes.c_void_p))
        if _filter:
            for m in (WM_DROPFILES, 0x0049, 0x004A):       # WM_COPYGLOBALDATA, WM_COPYDATA
                _filter(hwnd, m, 1, None)
        _shell32.DragAcceptFiles(hwnd, True)
    except Exception:  # noqa: BLE001
        log.exception("Sürükle-bırak etkinleştirilemedi")
        return False
    toplevel._dnd_refs = (cb, state)          # geri çağırma nesnesi pencere yaşadıkça tutulmalı
    toplevel.after(DRAIN_MS, drain)
    return True
