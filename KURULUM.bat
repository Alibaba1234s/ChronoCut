@echo off
title ChronoCut Kurulum
cd /d "%~dp0"
echo ================================================================
echo   CHRONOCUT - CS2 600-900 FPS Clip Studio Kurulumu
echo ================================================================
echo.

rem Really start Python: a clean Windows has a Store shortcut named python.exe that does nothing.
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul
if not errorlevel 1 goto python_ok
echo [1/4] Python 3.10 veya ustu bulunamadi, winget ile Python 3.12 kuruluyor...
winget install --id Python.Python.3.12 -e --silent --accept-package-agreements --accept-source-agreements
echo.
echo [!] Python yeni kurulduysa bu pencereyi kapatip KURULUM.bat dosyasini tekrar calistir.
pause
exit /b 0
:python_ok
echo [1/4] Python hazir.

where ffmpeg >nul 2>nul
if not errorlevel 1 goto ffmpeg_ok
echo [2/4] FFmpeg bulunamadi, winget ile kuruluyor...
winget install --id Gyan.FFmpeg -e --silent --accept-package-agreements --accept-source-agreements
:ffmpeg_ok
echo [2/4] FFmpeg adimi tamam.

if exist ".venv\Scripts\python.exe" goto venv_ok
echo [3/4] Sanal ortam olusturuluyor...
python -m venv .venv
if errorlevel 1 goto hata
:venv_ok
echo [3/4] Gerekli kutuphaneler yukleniyor, birkac dakika surebilir...
".venv\Scripts\python.exe" -m pip install --upgrade pip -q
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto hata

echo [4/4] Masaustune ChronoCut kisayolu ekleniyor...
set "CC_DIR=%~dp0"
powershell -NoProfile -Command "$d=[Environment]::GetFolderPath('Desktop'); $w=New-Object -ComObject WScript.Shell; $s=$w.CreateShortcut((Join-Path $d 'ChronoCut.lnk')); $s.TargetPath=$env:CC_DIR+'ChronoCut.exe'; $s.WorkingDirectory=$env:CC_DIR; $s.IconLocation=$env:CC_DIR+'ChronoCut.exe,0'; $s.Save()"

echo.
echo [OK] Kurulum tamamlandi. ChronoCut baslatiliyor...
echo [IPUCU] Diger araclari uygulamadaki "6. Araclar & Kurulum" sekmesinden kurabilirsin.
start "" "%~dp0ChronoCut.exe"
pause
exit /b 0

:hata
echo.
echo [HATA] Kurulum tamamlanamadi. Yukaridaki hata yazisina bak.
echo        Internet baglantini kontrol edip KURULUM.bat dosyasini tekrar calistir.
pause
exit /b 1
