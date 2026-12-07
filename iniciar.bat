@echo off
title AURA Corporativo - Grupo CPA
cd /d "%~dp0"
echo ===================================================
echo   AURA Corporativo - Grupo CPA
echo ===================================================
echo.
if exist ".venv\Scripts\python.exe" goto :check_deps
echo [1/3] Criando ambiente virtual Python...
python -m venv .venv
if errorlevel 1 goto :fail
:check_deps
if exist ".venv\.deps_ok" goto :run_app
echo [2/3] Instalando dependencias...
".venv\Scripts\python.exe" -m pip install --no-cache-dir -q -r requirements.txt
if errorlevel 1 goto :fail
echo ok > ".venv\.deps_ok"
:run_app
echo Iniciando AURA Corporativo e abrindo navegador...
".venv\Scripts\python.exe" app.py
goto :end
:fail
echo.
echo [ERRO] Algo falhou ao iniciar. Veja a mensagem acima.
:end
echo.
pause
