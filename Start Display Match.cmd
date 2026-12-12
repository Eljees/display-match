@echo off
cd /d "%~dp0"
py -3 display_match.py
if errorlevel 1 pause
