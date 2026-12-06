@echo off
rem ============================================================
rem  Voice Work Log - build EXE
rem   output: dist\VoiceWorkLog\VoiceWorkLog.exe  (copy the whole folder)
rem ============================================================
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo .venv not found. Running setup.bat first ...
  call setup.bat
  if errorlevel 1 exit /b 1
)
set "VPY=.venv\Scripts\python.exe"

echo [1/4] Checking packages / model ...
"%VPY%" -m pip install -r requirements-build.txt >nul
if errorlevel 1 (
  echo [ERROR] pip install failed.
  goto :fail
)
"%VPY%" tools\setup_model.py
if errorlevel 1 goto :fail

echo [2/4] Running tests ...
"%VPY%" -m pytest -q tests
if errorlevel 1 (
  echo [ERROR] Tests failed. EXE was NOT built.
  goto :fail
)

echo [3/4] Building EXE with PyInstaller ...
if exist "dist\VoiceWorkLog" rmdir /s /q "dist\VoiceWorkLog"
"%VPY%" -m PyInstaller --noconfirm --clean --onedir --console ^
  --name VoiceWorkLog ^
  --collect-all sherpa_onnx ^
  --collect-all pyopenjtalk --collect-all sudachipy --collect-all sudachidict_core ^
  --exclude-module tkinter --exclude-module pytest ^
  --distpath dist --workpath build ^
  app.py
if errorlevel 1 (
  echo [ERROR] PyInstaller failed.
  goto :fail
)

echo [4/4] Copying web / config / models ...
xcopy /e /i /y /q web "dist\VoiceWorkLog\web" >nul || goto :fail
xcopy /e /i /y /q config "dist\VoiceWorkLog\config" >nul || goto :fail
xcopy /e /i /y /q models "dist\VoiceWorkLog\models" >nul || goto :fail
copy /y README.md "dist\VoiceWorkLog\README.md" >nul

echo [check] Self test of EXE ...
"dist\VoiceWorkLog\VoiceWorkLog.exe" --self-test
if errorlevel 1 (
  echo [ERROR] EXE self test failed.
  goto :fail
)

echo.
echo ===== Done: dist\VoiceWorkLog\VoiceWorkLog.exe =====
echo Copy the whole "dist\VoiceWorkLog" folder to the target PC (Python not needed).
pause
exit /b 0

:fail
echo.
echo ===== Build FAILED. See messages above. =====
pause
exit /b 1
