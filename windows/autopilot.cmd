@echo off
rem Double-click once to let Lystiger reach this PC's PowerShell over Tailscale (SSH, key only). Windows asks to allow it to make changes: choose Yes.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0autopilot.ps1" %*
