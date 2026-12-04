@echo off
rem ===== QRSync build (PyInstaller onedir) =====
rem Requires: Python 3.11-3.13 64bit on the build PC.
rem Internet (or internal PyPI mirror) is used ONLY here to fetch libraries.
rem The generated qrsync.exe never communicates over the network.
rem (This file is ASCII-only on purpose to avoid cmd.exe code page issues.)
setlocal
cd /d %~dp0
rem NOTE: do not force PYTHONUTF8 here. A user pip.ini written in cp932 (common on
rem Japanese PCs, e.g. proxy settings) then fails to load and venv/ensurepip aborts.
rem All build input files are ASCII-only instead.
set PYTHONUTF8=

rem Use the 'py' launcher if present, otherwise 'python' on PATH.
set PYEXE=python
where py >nul 2>nul && set PYEXE=py -3
%PYEXE% --version || goto :err

rem Recreate the venv if a previous attempt left it half-made (no pip).
if exist .venv if not exist .venv\Scripts\pip.exe rmdir /s /q .venv
if not exist .venv (
  %PYEXE% -m venv .venv || goto :venverr
)
call .venv\Scripts\activate.bat || goto :err
python -m pip install -r requirements-dev.txt || goto :err

echo --- [1/3] tests ---
python -m pytest -q tests || goto :err

echo --- [2/3] pyinstaller ---
pyinstaller --noconfirm --clean qrsync.spec || goto :err

echo --- [3/3] dist folder ---
python tools\finish_dist.py || goto :err

echo.
echo DONE: distribute the whole dist\qrsync folder. Start qrsync.exe.
endlocal
exit /b 0

:venverr
echo.
echo *** Could not create the Python virtual environment (.venv). ***
echo To see the detailed reason, run these two lines and send a screenshot:
echo     %PYEXE% -m venv --without-pip .venv_check
echo     .venv_check\Scripts\python -m ensurepip
if exist .venv rmdir /s /q .venv

:err
echo.
echo *** BUILD FAILED - see messages above ***
endlocal
exit /b 1
