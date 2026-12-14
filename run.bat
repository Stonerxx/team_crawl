@echo off
setlocal
cd /d "%~dp0"
if "%~1"=="" goto usage
set SHARD=%1
if "%SHARD%"=="1" goto ok
if "%SHARD%"=="2" goto ok
if "%SHARD%"=="3" goto ok
if "%SHARD%"=="4" goto ok
goto usage

:usage
echo Usage: run.bat ^<1-4^>
echo Example: run.bat 1
pause
exit /b 1

:ok
echo Starting shard p%SHARD% ...
python crawl.py --shard %SHARD% --workers 6 --delay 1.0
echo.
echo Done / stopped. Re-run the same command to resume.
pause
