@echo off
rem ---------------------------------------------------------------------------
rem Nightly unattended regression (register in Windows Task Scheduler)
rem   - uses today's date (YYYYMMDD) as base seed -> new random stimulus every day
rem   - 50 seeds per test + mutation testing
rem   - usage  : nightly.bat <project.yaml>
rem   - report : out\<project>\<timestamp>\report.html
rem   - console: out\nightly_<date>.log
rem ---------------------------------------------------------------------------
cd /d "%~dp0"
set PROJECT=%~1
if "%PROJECT%"=="" (echo usage: nightly.bat ^<project.yaml^> & exit /b 2)
for /f %%d in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd"') do set TODAY=%%d
if not exist out mkdir out
python run_regression.py "%PROJECT%" --seeds 50 --base-seed %TODAY% --mutants > out\nightly_%TODAY%.log 2>&1
exit /b %ERRORLEVEL%
