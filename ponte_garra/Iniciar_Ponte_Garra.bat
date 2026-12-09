@echo off
setlocal
chcp 65001 >nul
rem Rode este arquivo no computador onde o USB da garra (camera do punho) esta ligado.
cd /d "%~dp0"

where py >nul 2>nul
if errorlevel 1 (
    echo Python nao encontrado. Instale o Python 3 ^(python.org^) e tente novamente.
    pause
    exit /b 1
)

set "PONTE_VENV=%LOCALAPPDATA%\ELO\ponte-garra-env"
if not exist "%PONTE_VENV%\Scripts\python.exe" (
    echo Preparando o ambiente da ponte pela primeira vez...
    py -3 -m venv "%PONTE_VENV%"
    if errorlevel 1 (
        echo Nao foi possivel criar o ambiente Python.
        pause
        exit /b 1
    )
)

"%PONTE_VENV%\Scripts\python.exe" -m pip install -q "pyserial>=3.5"
if errorlevel 1 (
    echo Nao foi possivel instalar o pyserial. Confira a internet.
    pause
    exit /b 1
)

echo.
echo Se o Windows perguntar sobre o Firewall, permita o acesso em redes privadas.
echo.
"%PONTE_VENV%\Scripts\python.exe" "%~dp0ponte_garra.py" %*
pause
endlocal
