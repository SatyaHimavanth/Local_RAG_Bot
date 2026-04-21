# Startup Flow

## Purpose

`run_local_rag.bat` launches the full local stack in one Windows Terminal window with three panes:

- chat model server
- embedding model server
- FastAPI app

## Startup sequence

### 1. Resolve paths and defaults

The batch file sets:

- `ROOT`
- `PYTHON_EXE=%ROOT%\runtime\python.exe`
- `APP_EXE=%ROOT%\LocalRAGChatBot.exe`
- `LLAMA_SERVER=%ROOT%\bin\llama-server.exe`
- `CHAT_MODEL=%ROOT%\models\Qwen3.5-0.8B-Q4_K_M.gguf`
- `EMBED_MODEL=%ROOT%\models\Qwen3-Embedding-0.6B-Q8_0.gguf`
- `APP_PORT=8000`
- `CHAT_PORT=8080`
- `EMBEDDING_PORT=8081`
- `HOST=127.0.0.1`
- `N_GPU_LAYERS=0`
- `PYTHONUNBUFFERED=1`

`CHAT_REASONING_MODE` now defaults to `off` and is only changed by the reasoning selection step for non-`low` resource modes.

### 2. Validate required components

The launcher exits early if any of these are missing:

- `LocalRAGChatBot.exe` and `runtime\python.exe` both missing
- `bin\llama-server.exe`
- chat GGUF model
- embedding GGUF model

### 3. Ask for resource mode

The script runs:

- `bin/resource_menu.ps1`

Expected outcomes:

- `EXIT`
- `CLOSE_APPS`
- `INCOMPATIBLE:<reason>`
- `SELECTION:low|medium|high`

The menu now pre-selects and labels a recommended mode based on available CPU threads and RAM.

Resource mode determines thread count and context sizes:

- `low`
  - `THREADS=2`
  - `CHAT_CTX=4096`
  - `EMBED_CTX=4096`
- `medium`
  - `THREADS=max(2, floor(cpu_count / 2))`
  - `CHAT_CTX=16384`
  - `EMBED_CTX=8192`
- `high`
  - `THREADS=max(2, cpu_count - 1)`
  - `CHAT_CTX=32768`
  - `EMBED_CTX=32768`

### 4. Ask for reasoning mode

If the selected resource mode is not `low`, the script runs:

- `bin/reasoning_menu.ps1`

Behavior:

- shown only for `medium` and `high`
- offers `off` and `on`
- highlights a recommended option based on current machine resources
- on `low`, reasoning is forced to `off` and no extra menu is shown

### 5. Ask for browser choice

The script runs:

- `bin/browser_menu.ps1`

Behavior:

- `default`: open default system browser
- `none`: do not auto-open
- any other returned value: launch that executable with the app URL

### 6. Export runtime config for the app

The batch file sets environment variables before launching panes:

- `PORT`
- `CHAT_MODEL_PATH`
- `EMBEDDING_MODEL_PATH`
- `CHAT_CONTEXT_LENGTH`
- `EMBEDDING_CONTEXT_LENGTH`

Those values are read by `app/config.py`.

### 7. Require Windows Terminal

The launcher checks `wt`. If Windows Terminal is missing, startup stops.

### 8. Open three panes

Pane commands:

- `chat-pane`
  - runs `llama-server.exe` with chat model
- `app-pane`
  - runs `LocalRAGChatBot.exe` if present, otherwise `runtime\python.exe app\main.py`
- `embed-pane`
  - runs `llama-server.exe` with embedding model

The panes are created in one `wt` window using `new-tab`, `split-pane -H`, `move-focus up`, and `split-pane -V`.

## Exact server commands

### Chat pane

```bat
"%LLAMA_SERVER%" -m "%CHAT_MODEL%" --host %HOST% --port %CHAT_PORT% --ctx-size %CHAT_CTX% --threads %THREADS% --n-gpu-layers %N_GPU_LAYERS% --perf --jinja --reasoning-format deepseek --reasoning %CHAT_REASONING_MODE%
```

Notes:

- uses `--jinja`
- uses `--reasoning-format deepseek`
- reasoning value now comes from the startup reasoning selection

### Embedding pane

```bat
"%LLAMA_SERVER%" -m "%EMBED_MODEL%" --host %HOST% --port %EMBEDDING_PORT% --ctx-size %EMBED_CTX% --threads %THREADS% --n-gpu-layers %N_GPU_LAYERS% --perf --embeddings
```

### App pane

```bat
if exist "%APP_EXE%" (
  "%APP_EXE%"
) else (
  "%PYTHON_EXE%" "%ROOT%\app\main.py"
)
```

## Readiness checks

After launching panes, the batch file waits for:

1. `http://127.0.0.1:8080/health`
2. `http://127.0.0.1:8081/health`
3. `http://127.0.0.1:8000/api/health`

Timeouts:

- chat server: 5 minutes
- embedding server: 5 minutes
- FastAPI app: 2 minutes

Only after all three are healthy does the script open the browser and print the final URL.

## How FastAPI uses the two llama servers

Inside `app/main.py`:

- embeddings are requested from `http://127.0.0.1:<embedding_port>/v1/embeddings`
- chat completions are requested from `http://127.0.0.1:<chat_port>/v1/chat/completions`
- app health checks call both `/health` endpoints and expose combined status through `/api/health`

## Important current behavior

- The launcher prefers the local embedded runtime over a system Python install.
- The app imports dependencies from `app/packages`.
- `run_local_rag.bat` is the canonical single-command local startup path.
- The three-process layout is already implemented and centered around one Windows Terminal window, not one raw console process.
