@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
title Parus - BE_task01
cd /d "%~dp0" || goto missing
set "APP_PYTHON=runtime\python.exe"
if not exist "%APP_PYTHON%" set "APP_PYTHON=.venv\Scripts\python.exe"
if not exist "%APP_PYTHON%" goto missing
"%APP_PYTHON%" -X utf8 -B launch.py %*
if errorlevel 1 goto failed
exit /b 0
:missing
echo Полностью распакуйте архив для Windows или установите зависимости по README.md.
:failed
echo При ошибке пришлите текст сообщения без токенов.
pause
exit /b 1
