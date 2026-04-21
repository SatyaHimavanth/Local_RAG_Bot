@echo off
setlocal EnableExtensions EnableDelayedExpansion

if /i "%~1"=="chat-pane" goto :chat_pane
if /i "%~1"=="embed-pane" goto :embed_pane
if /i "%~1"=="app-pane" goto :app_pane

cd /d "%~dp0"
set "ROOT=%cd%"
set "PYTHON_EXE=%ROOT%\runtime\python.exe"
set "APP_EXE=%ROOT%\LocalRAGChatBot.exe"
set "LLAMA_SERVER=%ROOT%\bin\llama-server.exe"
set "CHAT_MODEL=%ROOT%\models\Qwen3.5-0.8B-Q4_K_M.gguf"
set "EMBED_MODEL=%ROOT%\models\Qwen3-Embedding-0.6B-Q8_0.gguf"
set "APP_PORT=8000"
set "CHAT_PORT=8080"
set "EMBEDDING_PORT=8081"
set "HOST=127.0.0.1"
set "N_GPU_LAYERS=0"
set "PYTHONUNBUFFERED=1"
set "CHAT_REASONING_MODE=off"

if not exist "%APP_EXE%" if not exist "%PYTHON_EXE%" (
  echo Neither LocalRAGChatBot.exe nor embedded Python was found.
  echo Expected one of:
  echo   "%APP_EXE%"
  echo   "%PYTHON_EXE%"
  exit /b 1
)

if not exist "%LLAMA_SERVER%" (
  echo llama-server.exe was not found at "%LLAMA_SERVER%".
  exit /b 1
)

if not exist "%CHAT_MODEL%" (
  echo Chat model was not found at "%CHAT_MODEL%".
  exit /b 1
)

if not exist "%EMBED_MODEL%" (
  echo Embedding model was not found at "%EMBED_MODEL%".
  exit /b 1
)

set "MENU_OUT=%TEMP%\rag_menu_out.txt"
if exist "%MENU_OUT%" del "%MENU_OUT%"

powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\bin\resource_menu.ps1" "%MENU_OUT%"

if not exist "%MENU_OUT%" (
    echo Failed to get resource selection.
    exit /b 1
)

for /f "usebackq tokens=1,* delims=:" %%A in ("%MENU_OUT%") do (
    set "MENU_STATUS=%%A"
    set "MENU_VAL=%%B"
)
del "%MENU_OUT%"

if "%MENU_STATUS%"=="EXIT" (
    echo Exiting application.
    exit /b 0
)
if "%MENU_STATUS%"=="CLOSE_APPS" (
    exit /b 1
)
if "%MENU_STATUS%"=="INCOMPATIBLE" (
    echo System specs not suitable: %MENU_VAL%
    echo This application cannot run on this device.
    pause
    exit /b 1
)
if "%MENU_STATUS%"=="SELECTION" (
    set "RESOURCE_MODE=%MENU_VAL%"
) else (
    echo Failed to get resource selection.
    exit /b 1
)

if "%RESOURCE_MODE%"=="low" (
    set "THREADS=2"
    set "CHAT_CTX=4096"
    set "EMBED_CTX=4096"
) else if "%RESOURCE_MODE%"=="medium" (
    for /f %%I in ('powershell -Command "[Math]::Max(2, [Math]::Floor([Environment]::ProcessorCount / 2))"') do set "THREADS=%%I"
    set "CHAT_CTX=16384"
    set "EMBED_CTX=8192"
) else if "%RESOURCE_MODE%"=="high" (
    for /f %%I in ('powershell -Command "[Math]::Max(2, [Environment]::ProcessorCount - 1)"') do set "THREADS=%%I"
    set "CHAT_CTX=32768"
    set "EMBED_CTX=32768"
)

if /i not "%RESOURCE_MODE%"=="low" (
    set "REASONING_OUT=%TEMP%\rag_reasoning_out.txt"
    if exist "%REASONING_OUT%" del "%REASONING_OUT%"

    powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\bin\reasoning_menu.ps1" "%REASONING_OUT%" "%RESOURCE_MODE%"

    if not exist "%REASONING_OUT%" (
        echo Failed to get reasoning selection.
        exit /b 1
    )

    for /f "usebackq tokens=1,* delims=:" %%A in ("%REASONING_OUT%") do (
        set "REASONING_STATUS=%%A"
        set "REASONING_VAL=%%B"
    )
    del "%REASONING_OUT%"

    if /i "!REASONING_STATUS!"=="SELECTION" (
        set "CHAT_REASONING_MODE=!REASONING_VAL!"
    ) else (
        echo Failed to get reasoning selection.
        exit /b 1
    )
)

set "BROWSER_OUT=%TEMP%\rag_browser_out.txt"
if exist "%BROWSER_OUT%" del "%BROWSER_OUT%"

powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\bin\browser_menu.ps1" "%BROWSER_OUT%"

if exist "%BROWSER_OUT%" (
    for /f "usebackq tokens=* delims=" %%A in ("%BROWSER_OUT%") do (
        set "BROWSER_CHOICE=%%A"
    )
    del "%BROWSER_OUT%"
) else (
    set "BROWSER_CHOICE=none"
)
if not defined BROWSER_CHOICE set "BROWSER_CHOICE=none"

set "PORT=%APP_PORT%"
set "CHAT_MODEL_PATH=%CHAT_MODEL%"
set "EMBEDDING_MODEL_PATH=%EMBED_MODEL%"
set "CHAT_CONTEXT_LENGTH=%CHAT_CTX%"
set "EMBEDDING_CONTEXT_LENGTH=%EMBED_CTX%"

echo Chat ctx-size: %CHAT_CTX% ^(0 = load from GGUF model metadata^)
echo Embedding ctx-size: %EMBED_CTX% ^(0 = load from GGUF model metadata^)
echo Threads: %THREADS%
echo Chat reasoning mode: %CHAT_REASONING_MODE%

where wt >nul 2>nul
if errorlevel 1 (
  echo Windows Terminal ^(`wt`^) was not found. Install Windows Terminal to use the single-window three-pane launcher.
  exit /b 1
)

start "Local RAG Stack" wt -w 0 new-tab --title "Local RAG Stack" cmd /k ""%~f0" chat-pane"
powershell -NoProfile -Command "Start-Sleep -Milliseconds 900"
wt -w 0 split-pane -H cmd /k ""%~f0" app-pane"
powershell -NoProfile -Command "Start-Sleep -Milliseconds 900"
wt -w 0 move-focus up
wt -w 0 split-pane -V cmd /k ""%~f0" embed-pane"

echo Waiting for chat model server...
powershell -NoProfile -Command "$ErrorActionPreference='SilentlyContinue'; $deadline=(Get-Date).AddMinutes(5); while((Get-Date) -lt $deadline){ try { Invoke-RestMethod 'http://127.0.0.1:%CHAT_PORT%/health' | Out-Null; exit 0 } catch { Start-Sleep -Seconds 2 } }; exit 1"
if errorlevel 1 (
  echo Chat server did not become ready in time.
  exit /b 1
)

echo Waiting for embedding model server...
powershell -NoProfile -Command "$ErrorActionPreference='SilentlyContinue'; $deadline=(Get-Date).AddMinutes(5); while((Get-Date) -lt $deadline){ try { Invoke-RestMethod 'http://127.0.0.1:%EMBEDDING_PORT%/health' | Out-Null; exit 0 } catch { Start-Sleep -Seconds 2 } }; exit 1"
if errorlevel 1 (
  echo Embedding server did not become ready in time.
  exit /b 1
)

echo Waiting for web app...
powershell -NoProfile -Command "$ErrorActionPreference='SilentlyContinue'; $deadline=(Get-Date).AddMinutes(2); while((Get-Date) -lt $deadline){ try { Invoke-RestMethod 'http://127.0.0.1:%APP_PORT%/api/health' | Out-Null; exit 0 } catch { Start-Sleep -Seconds 1 } }; exit 1"
if errorlevel 1 (
  echo FastAPI app did not become ready in time.
  exit /b 1
)

if /i "%BROWSER_CHOICE%"=="default" (
    start "" "http://%HOST%:%APP_PORT%/"
) else if /i "%BROWSER_CHOICE%"=="none" (
    echo.
) else (
    start "" "%BROWSER_CHOICE%" "http://%HOST%:%APP_PORT%/"
)

echo Local RAG app is running at http://%HOST%:%APP_PORT%/
exit /b 0

:chat_pane
title Local RAG Chat Server
cd /d "%~dp0"
"%LLAMA_SERVER%" -m "%CHAT_MODEL%" --host %HOST% --port %CHAT_PORT% --ctx-size %CHAT_CTX% --threads %THREADS% --n-gpu-layers %N_GPU_LAYERS% --perf --jinja --reasoning-format deepseek --reasoning %CHAT_REASONING_MODE%
exit /b %errorlevel%

:embed_pane
title Local RAG Embedding Server
cd /d "%~dp0"
"%LLAMA_SERVER%" -m "%EMBED_MODEL%" --host %HOST% --port %EMBEDDING_PORT% --ctx-size %EMBED_CTX% --threads %THREADS% --n-gpu-layers %N_GPU_LAYERS% --perf --embeddings
exit /b %errorlevel%

:app_pane
title Local RAG FastAPI
cd /d "%~dp0"
if exist "%APP_EXE%" (
  "%APP_EXE%"
) else (
  "%PYTHON_EXE%" "%ROOT%\app\main.py"
)
exit /b %errorlevel%
