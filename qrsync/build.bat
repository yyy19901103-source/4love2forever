@echo off
rem ===== QRSync build (PyInstaller onedir) =====
rem Requires: Python 3.11-3.13 64bit on the build PC.
rem Internet (or internal PyPI mirror) is used ONLY here to fetch libraries.
rem The generated qrsync.exe never communicates over the network.
rem (This file is ASCII-only on purpose to avoid cmd.exe code page issues.)
setlocal
cd /d %~dp0
rem Force UTF-8 mode so pip/pytest/pyinstaller do not decode files as cp932.
set PYTHONUTF8=1

rem Use the 'py' launcher if present, otherwise 'python' on PATH.
set PYEXE=python
where py >nul 2>nul && set PYEXE=py -3
%PYEXE% --version || goto :err
if not exist .venv (
  %PYEXE% -m venv .venv || goto :err
)
call .venv\Scripts\activate.bat || goto :err
python -m pip install -r requirements-dev.txt || goto :err

echo --- [1/3] tests ---
python -m pytest -q tests || goto :err

echo --- [2/3] pyinstaller ---
pyinstaller --noconfirm --clean qrsync.spec || goto :err

echo --- [3/3] dist folder ---
copy /y config.json dist\qrsync\ >/dev/null || goto :err
copy /y README_*.md dist\qrsync\ >/dev/null || goto :err
python tools\collect_licenses.py dist\qrsync\THIRD_PARTY_LICENSES.txt || goto :err
if not exist dist\qrsync\logs mkdir dist\qrsync\logs

echo.
echo DONE: distribute the whole dist\qrsync folder. Start qrsync.exe.
endlocal
exit /b 0

:err
echo.
echo *** BUILD FAILED - see messages above ***
endlocal
exit /b 1
