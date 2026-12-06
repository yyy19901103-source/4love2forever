@echo off
rem ============================================================
rem  Voice Reader - build EXE
rem   output: dist\VoiceReader\VoiceReader.exe  (copy the whole folder)
rem ============================================================
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo .venv not found. Running setup.bat first ...
  call setup.bat
  if errorlevel 1 exit /b 1
)
set "VPY=.venv\Scripts\python.exe"

echo [1/4] Checking packages / engine ...
"%VPY%" -m pip install -r requirements-build.txt >nul
if errorlevel 1 (
  echo [ERROR] pip install failed.
  goto :fail
)
"%VPY%" -c "import voicevox_core" >nul 2>nul
if errorlevel 1 (
  "%VPY%" tools\setup_engine.py
  if errorlevel 1 goto :fail
)
if not exist "engine\vvms\*.vvm" (
  "%VPY%" tools\setup_engine.py
  if errorlevel 1 goto :fail
)

echo [2/4] Running tests ...
"%VPY%" -m pytest -q tests
if errorlevel 1 (
  echo [ERROR] Tests failed. EXE was NOT built.
  goto :fail
)

echo [3/4] Building EXE with PyInstaller ...
if exist "dist\VoiceReader" rmdir /s /q "dist\VoiceReader"
"%VPY%" -m PyInstaller --noconfirm --clean --onedir --console ^
  --name VoiceReader ^
  --collect-all voicevox_core ^
  --exclude-module tkinter --exclude-module pytest --exclude-module numpy ^
  --distpath dist --workpath build ^
  app.py
if errorlevel 1 (
  echo [ERROR] PyInstaller failed.
  goto :fail
)

echo [4/4] Copying web / config / engine (about 1.8GB, please wait) ...
xcopy /e /i /y /q web "dist\VoiceReader\web" >nul || goto :fail
xcopy /e /i /y /q config "dist\VoiceReader\config" >nul || goto :fail
xcopy /e /i /y /q engine "dist\VoiceReader\engine" >nul || goto :fail
copy /y README.md "dist\VoiceReader\README.md" >nul

echo [check] Self test of EXE ...
"dist\VoiceReader\VoiceReader.exe" --self-test
if errorlevel 1 (
  echo [ERROR] EXE self test failed.
  goto :fail
)

echo.
echo ===== Done: dist\VoiceReader\VoiceReader.exe =====
echo Copy the whole "dist\VoiceReader" folder to the target PC (Python not needed).
pause
exit /b 0

:fail
echo.
echo ===== Build FAILED. See messages above. =====
pause
exit /b 1
