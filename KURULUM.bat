@echo off
chcp 65001 >nul
title ChronoCut — Tek Tik Kurulum
cd /d "%~dp0"
echo ================================================================
echo   CHRONOCUT — CS2 600-900 FPS Clip Studio Kurulumu
echo ================================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
  echo [1/4] Python bulunamadi, winget ile kuruluyor...
  winget install --id Python.Python.3.12 -e --silent --accept-package-agreements --accept-source-agreements
  echo [!] Python yeni kurulduysa bu pencereyi kapatip KURULUM.bat dosyasini tekrar calistirin.
  pause
  exit /b 0
)

where ffmpeg >nul 2>nul
if errorlevel 1 (
  echo [2/4] FFmpeg bulunamadi, winget ile kuruluyor...
  winget install --id Gyan.FFmpeg -e --silent --accept-package-agreements --accept-source-agreements
) else (
  echo [2/4] FFmpeg hazir!
)

if not exist ".venv\Scripts\python.exe" (
  echo [3/4] Sanal ortam olusturuluyor (.venv)...
  python -m venv .venv
)
echo [3/4] Gerekli kutuphaneler yukleniyor (1-2 dk surebilir)...
".venv\Scripts\python.exe" -m pip install --upgrade pip -q
".venv\Scripts\python.exe" -m pip install -r requirements.txt

echo [4/4] Masaustune ChronoCut kisayolu ekleniyor...
powershell -NoProfile -Command "$d=[Environment]::GetFolderPath('Desktop'); $w=New-Object -ComObject WScript.Shell; $s=$w.CreateShortcut((Join-Path $d 'ChronoCut.lnk')); $s.TargetPath='%~dp0ChronoCut.exe'; $s.WorkingDirectory='%~dp0'; $s.IconLocation='%~dp0ChronoCut.exe,0'; $s.Save()"

echo.
echo [OK] Kurulum tamamlandi! ChronoCut baslatiliyor...
echo [IPUCU] Uygulama acildiginda "6. Araclar & Kurulum" sekmesinden HLAE, Blender,
echo         Source2Viewer ve SourceIO araclarini tek tikla kurabilirsin.
start "" "%~dp0ChronoCut.exe"
pause
