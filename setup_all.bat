@echo off
title ChronoCut Arac Kurulumu
cd /d "%~dp0"
echo ================================================================
echo   CHRONOCUT - Ek araclar: HLAE, Blender, Source2Viewer, SourceIO, FFmpeg, S2FM
echo ================================================================
if exist ".venv\Scripts\python.exe" goto hazir
echo [!] Once KURULUM.bat dosyasini calistir.
pause
exit /b 1
:hazir
".venv\Scripts\python.exe" setup_all.py
pause
