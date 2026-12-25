"""Kurumsal Posta - başlatıcı.

Çalıştırma:  python main.py
Geliştirici: python main.py --demo   (sunucusuz, örnek verilerle; veriler ayrı 'data_demo' klasöründe)

Akış: Giriş ekranı (ilk açılışta veya kayıtlı oturum yoksa) -> Ana pencere.
Oturum kapatıldığında giriş ekranına dönülür.
"""
from __future__ import annotations

import logging
import multiprocessing
import os
import sys
from pathlib import Path

DEMO = "--demo" in sys.argv[1:]
if DEMO:     # gerçek ayar/önbellek dosyalarına dokunmamak için ayrı veri klasörü (app.config içe aktarılmadan önce)
    _base = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    os.environ.setdefault("KURUMSAL_POSTA_DATA", str(_base / "data_demo"))

from app.config import DATA_DIR, DB_FILE, LOG_FILE, AppConfig, account_key, account_login, db_file_for
from app.database import Database
from app.demo import seed_demo
from app.temp_files import cleanup_session, purge_old


def _setup_logging():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8")],
    )
    for noisy in ("exchangelib", "urllib3", "msal", "requests_ntlm"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _enable_dpi_awareness():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Kurumsal.Posta")
        except Exception:
            pass


_APP_MUTEX = None


def _announce_running():
    """Kurulum/kaldırma sihirbazı (Inno Setup AppMutex) uygulamanın açık olduğunu bu adlı mutex'ten anlar.
    Tek örnek zorlaması yapmaz; yalnızca varlığını bildirir. Tutamaç süreç kapanınca Windows'ça bırakılır."""
    global _APP_MUTEX
    if sys.platform == "win32":
        try:
            import ctypes
            _APP_MUTEX = ctypes.windll.kernel32.CreateMutexW(None, False, "KurumsalPostaAppMutex")
        except Exception:
            pass


def _login_for(cfg, session_pw: dict, message: str = "", mode: str = "login"):
    """Etkin hesap için: oturum içinde girilmiş parola, kayıtlı kimlik bilgisi ya da giriş ekranı."""
    from app.ui.login import LoginResult, run_login, try_auto_login
    a = cfg.account
    if a.email and a.account_type != "m365" and account_key(a) in session_pw:
        return LoginResult(password=session_pw[account_key(a)])
    return try_auto_login(cfg) or run_login(cfg, message, mode)


def _remove_account(cfg, key: str, session_pw: dict):
    """Hesabı kaldırır: kayıtlı parola / M365 belirteci ve yerel önbellek silinir (sunucuya dokunulmaz)."""
    import copy
    import os
    import time
    from app.backend_base import create_backend
    from app.config import delete_password
    a = cfg.find_account(key)
    if a is None:
        return
    try:
        if a.account_type == "m365":
            view = copy.copy(cfg)
            view.account = a
            create_backend(view, None, lambda: None).sign_out()
        else:
            delete_password(account_login(a))
    except Exception:  # noqa: BLE001
        logging.exception("Hesap kimlik bilgisi silinemedi")
    session_pw.pop(key, None)
    path = db_file_for(a)
    for suffix in ("-wal", "-shm", ""):
        f = f"{path}{suffix}"
        for _ in range(15):                 # arka plan denetimi dosyayı kısa süre açık tutuyor olabilir
            try:
                if os.path.exists(f):
                    os.remove(f)
                break
            except OSError:
                time.sleep(0.2)
        else:
            logging.warning("Önbellek dosyası silinemedi: %s", f)
    cfg.remove_account(key)
    cfg.save()
    logging.info("Hesap kaldırıldı: %s", key)


def main():
    _setup_logging()
    _enable_dpi_awareness()
    _announce_running()
    purge_old()
    from app.ui.login import run_login, try_auto_login
    from app.ui.main_window import MainWindow

    message = ""
    keep = None          # tema / görünüm değişiminde oturum yeniden sorulmadan arayüz yeniden kurulur
    action = None        # ("switch", anahtar) | ("add", None) | ("remove", anahtar): ana pencereden gelen istek
    session_pw: dict = {}    # bu çalıştırmada girilen parolalar (kaydedilmemiş hesaplar arasında geçiş için)
    while True:
        cfg = AppConfig.load()
        if keep is not None:
            result, keep = keep, None
        elif action is not None:
            act, key = action
            action = None
            prev_key = account_key(cfg.account) if cfg.account.email else None
            result = None
            if act == "add":
                cfg.begin_new_account()
                result = run_login(cfg, "", "add")
            elif act == "switch" and cfg.switch_to(key):
                cfg.save()
                result = _login_for(cfg, session_pw, f"{cfg.account.email} hesabının parolasını girin.", "switch")
            elif act == "remove":
                _remove_account(cfg, key, session_pw)
                cfg = AppConfig.load()
                result = _login_for(cfg, session_pw) if cfg.is_configured else run_login(cfg)
                if result is None:
                    break
            if result is None:              # ekleme / geçiş iptal edildi: önceki hesaba dön
                cfg = AppConfig.load()
                if prev_key and account_key(cfg.account) != prev_key:
                    cfg.switch_to(prev_key)
                    cfg.save()
                result = _login_for(cfg, session_pw)
                if result is None:
                    break
            cfg = AppConfig.load()
        elif DEMO:
            from app.ui.login import LoginResult
            result = LoginResult(demo=True)
        else:
            result = None if message else try_auto_login(cfg)
            if result is None:
                result = run_login(cfg, message)
                if result is None:
                    break
                cfg = AppConfig.load()
        message = ""

        if result.demo:
            db = Database(DB_FILE)
            seed_demo(db)
        else:
            db = Database(cfg.db_file)
            if result.password:
                session_pw[account_key(cfg.account)] = result.password
        db.log("APP_START", "demo" if result.demo else cfg.account.email)

        app = MainWindow(cfg, db, password=result.password, demo=result.demo, session_passwords=session_pw)
        app.mainloop()
        if app.next_account is not None:
            action = app.next_account
            continue
        if app.reload and not app.relogin:
            result.password = app._session_password
            keep = result
            continue
        if not app.relogin or DEMO:
            break
        session_pw.pop(account_key(cfg.account), None)
    cleanup_session()
    from app.parsing import shutdown
    shutdown()


if __name__ == "__main__":
    multiprocessing.freeze_support()   # paketlenmiş (exe) sürümde ayrıştırma süreci için gerekli
    main()
