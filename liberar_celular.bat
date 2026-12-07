@echo off
title Liberar Celular - AURA Corporativo
net session >nul 2>&1
if %errorlevel% neq 0 (
  echo Solicitando permissao de Administrador para liberar o Firewall...
  powershell -Command "Start-Process '%~f0' -Verb RunAs"
  exit /b
)
echo Liberando portas 8790-8795 no Firewall do Windows para o celular no Wi-Fi...
netsh advfirewall firewall delete rule name="CPA Copilot Mobile HTTPS" >nul 2>&1
netsh advfirewall firewall delete rule name="AURA Corporativo Mobile" >nul 2>&1
netsh advfirewall firewall add rule name="AURA Corporativo Mobile" dir=in action=allow protocol=TCP localport=8790-8795 profile=any
if errorlevel 1 (
  echo [ERRO] Nao foi possivel adicionar a regra no Firewall.
) else (
  echo [OK] Portas 8790-8795 liberadas! Agora aponte a camera do celular para o QR Code.
)
echo.
pause
