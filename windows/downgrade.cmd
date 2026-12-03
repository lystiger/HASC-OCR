@echo off
rem Double-click to install another HASC version, an older one too. Windows asks to allow it to make changes: choose Yes.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0update.ps1" -Choose %*
