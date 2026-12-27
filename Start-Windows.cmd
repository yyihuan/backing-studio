@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONHOME="
set "PYTHONPATH="
set "UV_PROJECT_ENVIRONMENT=%CD%\.venv"
set "UV=uv"
if exist ".local\uv.exe" goto localUV
where uv.exe >nul 2>nul && goto ready
echo Preparing local Python manager...
powershell.exe -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; $dir=New-Item -ItemType Directory -Force '.local'; $zip=Join-Path $dir 'uv.zip'; Invoke-WebRequest -UseBasicParsing 'https://github.com/astral-sh/uv/releases/download/0.12.23/uv-x86_64-pc-windows-msvc.zip' -OutFile $zip -TimeoutSec 240; if((Get-FileHash $zip -Algorithm SHA256).Hash -ne '75d05de6762778c31ee183398de7dd15093fad0ed90b1f236d8205ea5ec00c90'){throw 'uv checksum mismatch'}; Expand-Archive -LiteralPath $zip -DestinationPath $dir.FullName -Force; Remove-Item -LiteralPath $zip"
if errorlevel 1 goto failed
:localUV
set "UV=%CD%\.local\uv.exe"
:ready
"%UV%" sync --locked --no-dev --inexact --python 3.12
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m studio --prepare
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m studio
if errorlevel 1 goto failed
exit /b 0
:failed
echo Unable to start. Check the network, free space and Windows x64 environment.
pause
exit /b 1
