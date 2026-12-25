@echo off
rem Kurumsal Posta - tek tikla derleme.
rem   build.bat        -> dist\KurumsalPosta\KurumsalPosta.exe  (klasor; en hizli acilis)
rem   build.bat tek    -> dist\KurumsalPosta.exe                (tek dosya; tasimasi kolay, acilisi birkac sn yavas)
rem   build.bat setup  -> dist\KurumsalPosta_Kurulum_SURUM.exe   (Ileri-Ileri kurulum sihirbazi; Inno Setup 6 gerekir)
rem Ortam degiskeni NOPAUSE=1 ise sonda beklemez (otomatik derleme icin).
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set PY=python
%PY% --version >nul 2>&1 || (echo Python bulunamadi. & goto :fail)

set ONEFILE=
set SETUP=
if /i "%~1"=="tek" set ONEFILE=1
if /i "%~1"=="setup" set SETUP=1

if defined SETUP (
    call :find_iscc
    if not defined ISCC (
        echo Inno Setup 6 bulunamadi. Kurmak icin:  winget install JRSoftware.InnoSetup
        goto :fail
    )
)

echo [1/4] Bagimliliklar kontrol ediliyor...
%PY% -m pip install --upgrade pyinstaller -r requirements.txt || (echo pip basarisiz. & goto :fail)

echo [2/4] Simge uretiliyor...
%PY% build\make_icon.py || (echo Simge uretilemedi. & goto :fail)

echo [3/4] Derleniyor (birkac dakika surebilir)...
%PY% -m PyInstaller --noconfirm --clean --distpath dist --workpath build\work build\KurumsalPosta.spec || (echo Derleme basarisiz. & goto :fail)

if defined SETUP goto :setup

echo [4/4] Tamam.
if defined ONEFILE (echo Cikti: %CD%\dist\KurumsalPosta.exe) else (echo Cikti: %CD%\dist\KurumsalPosta\KurumsalPosta.exe)
echo Veriler: exe yaninda "data" klasoru varsa orada, yoksa %%LOCALAPPDATA%%\Kurumsal Posta

goto :done

:setup
echo [4/4] Kurulum paketi hazirlaniyor...
%PY% build\make_installer_art.py || (echo Sihirbaz gorselleri uretilemedi. & goto :fail)
for /f %%v in ('%PY% -c "import app;print(app.__version__)"') do set APPVER=%%v
"%ISCC%" /Q /DAppVersion=%APPVER% build\KurumsalPosta.iss || (echo Kurulum paketi olusturulamadi. & goto :fail)
echo Tamam. Kurulum: %CD%\dist\KurumsalPosta_Kurulum_%APPVER%.exe

:done
if not defined NOPAUSE pause
exit /b 0

:fail
if not defined NOPAUSE pause
exit /b 1

:find_iscc
set ISCC=
for %%p in ("%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe") do (
    if not defined ISCC if exist %%p set ISCC=%%~p
)
if not defined ISCC for /f "delims=" %%p in ('where iscc 2^>nul') do if not defined ISCC set ISCC=%%p
exit /b 0
