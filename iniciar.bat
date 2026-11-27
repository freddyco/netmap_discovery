@echo off
REM Lanzador de Windows: doble clic (pregunta la IP) o desde CMD con argumentos:
REM    iniciar.bat 10.1.1.1 --vendor huawei --threads 4
REM No hace falta abrir VS Code ni activar ningun entorno.
setlocal
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"

REM 1) Entorno propio del proyecto (.venv)   2) variable CDP_PYTHON   3) entorno conda "cdp_cisco"   4) crear .venv con el Python del sistema
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=%CD%\.venv\Scripts\python.exe"
if not defined PY if defined CDP_PYTHON set "PY=%CDP_PYTHON%"
if not defined PY for %%D in ("%USERPROFILE%\miniconda3" "%LOCALAPPDATA%\miniconda3" "%USERPROFILE%\anaconda3" "%LOCALAPPDATA%\anaconda3" "C:\ProgramData\miniconda3") do if exist "%%~D\envs\cdp_cisco\python.exe" if not defined PY set "PY=%%~D\envs\cdp_cisco\python.exe"
if defined PY goto :run

echo Primera ejecucion: preparando el entorno (solo ocurre una vez, requiere Python 3.10 o superior)...
set "BASE="
where py >nul 2>nul && set "BASE=py -3"
if not defined BASE where python >nul 2>nul && set "BASE=python"
if not defined BASE (
  echo [ERROR] No se encontro Python. Instala Python 3.10+ desde https://www.python.org/downloads/ ^(marca "Add python.exe to PATH"^) y vuelve a abrir este archivo.
  goto :fin
)
%BASE% -m venv .venv || goto :errorenv
".venv\Scripts\python.exe" -m pip install --upgrade pip || goto :errorenv
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :errorenv
set "PY=%CD%\.venv\Scripts\python.exe"
echo Entorno listo.
echo.

:run
REM Un Python de conda necesita sus DLL (ssl, etc.) en el PATH aunque no se "active" el entorno
for %%P in ("%PY%") do set "PYDIR=%%~dpP"
set "PATH=%PYDIR%;%PYDIR%Library\bin;%PYDIR%Scripts;%PATH%"
"%PY%" app.py %*
set "RC=%ERRORLEVEL%"
goto :fin

:errorenv
echo [ERROR] No se pudo preparar el entorno. Revisa los mensajes anteriores (sin internet o sin acceso a pip, por ejemplo).
set "RC=1"

:fin
REM Con doble clic la ventana se cierra sola al terminar: se deja abierta para leer el resultado.
echo %cmdcmdline% | find /i "/c" >nul && (echo. & pause)
exit /b %RC%
