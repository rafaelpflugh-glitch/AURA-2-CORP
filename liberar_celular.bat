@echo off
title Liberar Celular - CPA Copilot
echo Liberando porta HTTPS local (8791) no Firewall do Windows para acesso do celular no Wi-Fi...
netsh advfirewall firewall delete rule name="CPA Copilot Mobile HTTPS" >nul 2>&1
netsh advfirewall firewall add rule name="CPA Copilot Mobile HTTPS" dir=in action=allow protocol=TCP localport=8791-8795 profile=private,domain
if errorlevel 1 (
  echo.
  echo Execute este arquivo clicando com o botao direito -> 'Executar como administrador'.
) else (
  echo.
  echo Porta liberada com sucesso! Agora voce pode ler o QR Code no celular.
)
echo.
pause
