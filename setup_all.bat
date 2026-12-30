@echo off
chcp 65001 >nul
title ChronoCut — Hepsi Bir Arada CS2 Sinematik Kurulum
cd /d "%~dp0"
echo ================================================================
echo   CHRONOCUT — Otomatik CS2 Edit ^& Sinematik Kurulum Sihirbazi
echo   (HLAE + Blender + Source2Viewer + SourceIO + FFmpeg + S2FM)
echo ================================================================
".venv\Scripts\python.exe" setup_all.py
pause
