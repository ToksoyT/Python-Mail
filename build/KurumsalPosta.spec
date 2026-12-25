# -*- mode: python ; coding: utf-8 -*-
# PyInstaller tarifi. Doğrudan çalıştırmayın; proje kökündeki build.bat kullanın.
#   ONEFILE=1  -> tek dosya (KurumsalPosta.exe). Varsayılan: klasör (daha hızlı açılır).
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
ONEFILE = os.environ.get("ONEFILE") == "1"
ICON = ROOT / "assets" / "app.ico"

datas, binaries, hidden = [], [], []
datas += [(str(f), "assets") for f in (ROOT / "assets").iterdir() if f.is_file()]   # simge + şirket logosu

# exchangelib: saat dilimi eşlemeleri ve dinamik içe aktarmalar; tzdata: Windows'ta zoneinfo veritabanı
for pkg in ("exchangelib", "tzdata", "msal"):
    try:
        d, b, h = collect_all(pkg)
        datas += d; binaries += b; hidden += h
    except Exception:
        pass
# keyring arka uçlarını giriş noktalarından (entry points) bulur -> paket meta verisi gerekli
for pkg in ("keyring", "exchangelib", "msal", "requests"):
    try:
        datas += copy_metadata(pkg)
    except Exception:
        pass
hidden += collect_submodules("keyring.backends")
hidden += collect_submodules("app")           # arayüz modülleri işlev içinde (tembel) içe aktarılıyor
hidden += ["requests_ntlm", "spnego", "win32ctypes.core", "PIL.ImageTk"]
hidden += ["pypdfium2"] if __import__("importlib").util.find_spec("pypdfium2") else []

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["matplotlib", "numpy", "pandas", "scipy", "IPython", "pytest", "PyQt5", "PySide6"],
    noarchive=False,
)
pyz = PYZ(a.pure)

common = dict(name="KurumsalPosta", icon=str(ICON), console=False, upx=False,
              version=str(ROOT / "build" / "version_info.txt"))

if ONEFILE:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], runtime_tmpdir=None, **common)
else:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, **common)
    coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="KurumsalPosta")
