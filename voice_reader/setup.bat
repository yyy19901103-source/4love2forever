@echo off
rem ============================================================
rem  Voice Reader - setup (1st time only)
rem   1. create Python virtual env (.venv)
rem   2. install packages (pyinstaller, pytest, truststore)
rem   3. download VOICEVOX CORE / ONNX Runtime / dictionary / voice models (about 1.7GB)
rem  Requires Python 3.10 - 3.13 (64bit).
rem  If direct download fails (corporate proxy), it switches to browser mode:
rem    a download page opens; files saved to your Downloads folder are collected.
rem  Browser mode from the start:  setup.bat --browser
rem  Only some voice models:  setup.bat --models 0,2,n0
rem ============================================================
setlocal
cd /d "%~dp0"

set "PY="
where py >nul 2>nul
if not errorlevel 1 (
  for %%V in (3.13 3.12 3.11 3.10) do (
    if not defined PY (
      py -%%V -c "import sys" >nul 2>nul && set "PY=py -%%V"
    )
  )
)
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo [ERROR] Python not found. Install Python 3.10-3.13 64bit.
  goto :fail
)
%PY% -c "import sys,struct; ok=(3,10)<=sys.version_info[:2]<=(3,13) and struct.calcsize('P')==8; print('Python', sys.version.split()[0], '64bit' if struct.calcsize('P')==8 else '32bit'); sys.exit(0 if ok else 1)"
if errorlevel 1 (
  echo [ERROR] Python 3.10-3.13 64bit is required.
  goto :fail
)

if not exist ".venv\Scripts\python.exe" (
  echo [1/3] Creating virtual env .venv ...
  %PY% -m venv .venv
  if errorlevel 1 goto :fail
) else (
  echo [1/3] .venv already exists.
)

echo [2/3] Installing packages ...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements-build.txt
if errorlevel 1 (
  echo [ERROR] pip install failed. Check network / proxy settings.
  goto :fail
)

echo [3/3] Preparing VOICEVOX engine and voice models (about 1.7GB) ...
".venv\Scripts\python.exe" tools\setup_engine.py %*
if errorlevel 1 goto :fail

echo.
echo ===== Setup finished. Next: run.bat (test) or build_exe.bat (make EXE) =====
pause
exit /b 0

:fail
echo.
echo ===== Setup FAILED. See messages above. =====
pause
exit /b 1
