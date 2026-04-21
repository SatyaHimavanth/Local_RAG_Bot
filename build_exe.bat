@echo off
setlocal EnableExtensions

cd /d "%~dp0"

set "ROOT=%cd%"
set "PYTHON_EXE=%ROOT%\runtime\python.exe"
set "DIST_DIR=%ROOT%\dist\LocalRAGChatBot"
set "PYI_DIST_DIR=%ROOT%\build\pyinstaller_dist"
set "PYI_APP_DIR=%PYI_DIST_DIR%\LocalRAGChatBot"
set "PYTHONNOUSERSITE=1"
set "PYTHONUSERBASE=%ROOT%\.py_userbase"

if not exist "%PYTHONUSERBASE%" mkdir "%PYTHONUSERBASE%"

if not exist "%PYTHON_EXE%" (
  echo Embedded Python was not found at "%PYTHON_EXE%".
  echo Install or extract Python 3.11.9 embeddable into the runtime folder first.
  exit /b 1
)

"%PYTHON_EXE%" -m PyInstaller --version >nul 2>nul
if errorlevel 1 (
  echo PyInstaller was not found. Installing into the embedded runtime...
  "%PYTHON_EXE%" -m pip install pyinstaller
  if errorlevel 1 exit /b 1
)

echo Building LocalRAGChatBot.exe...
"%PYTHON_EXE%" -m PyInstaller --noconfirm --clean --distpath "%PYI_DIST_DIR%" "%ROOT%\LocalRAGChatBot.spec"
if errorlevel 1 exit /b 1

if exist "%DIST_DIR%" rmdir /s /q "%DIST_DIR%"
xcopy "%PYI_APP_DIR%" "%DIST_DIR%\" /e /i /y >nul
mkdir "%DIST_DIR%\bin"
mkdir "%DIST_DIR%\config"
mkdir "%DIST_DIR%\data"
mkdir "%DIST_DIR%\logs"
mkdir "%DIST_DIR%\models"

copy /y "%ROOT%\run_local_rag.bat" "%DIST_DIR%\run_local_rag.bat" >nul
copy /y "%ROOT%\README.md" "%DIST_DIR%\README.md" >nul
if exist "%ROOT%\bin\resource_menu.ps1" copy /y "%ROOT%\bin\resource_menu.ps1" "%DIST_DIR%\bin\resource_menu.ps1" >nul
if exist "%ROOT%\bin\browser_menu.ps1" copy /y "%ROOT%\bin\browser_menu.ps1" "%DIST_DIR%\bin\browser_menu.ps1" >nul

if exist "%ROOT%\config\.env" (
  copy /y "%ROOT%\config\.env" "%DIST_DIR%\config\.env" >nul
) else (
  > "%DIST_DIR%\config\.env" echo LLAMA_SERVER_PATH=bin/llama-server.exe
  >> "%DIST_DIR%\config\.env" echo CHAT_MODEL_PATH=models/Qwen3.5-0.8B-Q4_K_M.gguf
  >> "%DIST_DIR%\config\.env" echo EMBEDDING_MODEL_PATH=models/Qwen3-Embedding-0.6B-Q8_0.gguf
  >> "%DIST_DIR%\config\.env" echo PORT=8000
)

echo.
echo Build complete:
echo   %DIST_DIR%
echo.
echo External folders kept beside the EXE:
echo   bin, config, data, logs, models
echo.
echo Copy llama.cpp files into bin and GGUF models into models before running run_local_rag.bat.
exit /b 0
