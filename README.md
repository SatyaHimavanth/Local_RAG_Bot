# Project Setup
- **Step1**: Download and extract python 3.11.9 embeddedable package to `runtime` folder.
- **Step2**: Un comment `import site` from `runtime\python311._pth`
- **Step3**: Download the device-compatible `llama.cpp` Windows release zip and extract the full package into the `bin` folder. Do not copy only `llama-cli.exe`; keep the bundled DLL files with it.
- **Step4**: Download and place chat and embedding gguf models in `models` folder.
- **Step5**: Install pip to embeddedable python using `get-pip.py` file from [get-pip.py](https://bootstrap.pypa.io/get-pip.py)

Reference links:
- [Python 3.11.9 embeddedable package](https://www.python.org/downloads/release/python-3119/)
- [llama-cli.exe from zip](https://github.com/ggml-org/llama.cpp/releases)
- [Qwen3.5-2B-GGUF](https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/tree/main)
- [Qwen3.5-0.8B-GGUF](https://huggingface.co/unsloth/Qwen3.5-0.8B-GGUF/tree/main)
- [Qwen3-Embedding-0.6B-GGUF](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/tree/main)


## To install python packages use below command:
```bash
runtime\python.exe -m pip install --target=app/packages <package-name>
```
(or)
```bash
runtime\python.exe -m pip install --target=app/packages -r requirements.txt
```
- This helps in portability


## Setup llama.cpp server 
```bash
bin\llama-server.exe -m models\Qwen3.5-0.8B-Q4_K_M.gguf --host 0.0.0.0 --port 8080 --ctx-size 4096 --threads 4 --n-gpu-layers 0 --reasoning off
```
```bash
bin\llama-server.exe -m models\Qwen3-Embedding-0.6B-Q8_0.gguf --host 0.0.0.0 --port 8081 --ctx-size 4096 --threads 4 --n-gpu-layers 0
```
### Note:
- (Qwen3.5-0.8B-Q4_K_M context window is 262,144 tokens)
- (Qwen3-Embedding-0.6B-Q8_0 context windows in 32k tokens)


## Run project
```bash
runtime\python.exe app\main.py
```
(or)
```bash
runtime\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## One-click launcher
```bat
run_local_rag.bat
```

- Starts the llama.cpp chat server on `localhost:8080`
- Starts the llama.cpp embedding server on `localhost:8081`
- Starts the FastAPI + static UI app on `localhost:8000`
- Detects GGUF context windows automatically and passes them to `llama-server.exe`
- Uses `--reasoning off` for Qwen3.5 chat models because current llama.cpp builds prefer that over `--chat-template-kwargs '{"enable_thinking": false}'`
- Opens the browser automatically after all services are ready

## Build Windows EXE
```bat
build_exe.bat
```

The build creates `dist\LocalRAGChatBot\LocalRAGChatBot.exe` plus external folders beside it:
- `bin` for `llama-server.exe`, llama.cpp DLLs, and launcher PowerShell scripts
- `models` for GGUF chat and embedding models
- `config` for `.env`
- `data` for SQLite, Chroma, and uploaded files
- `logs` for future log output

The build uses a one-folder EXE layout. `LocalRAGChatBot.exe` and its `_internal` runtime folder contain the Python app dependencies and static UI files, while models, Chroma data, uploads, config, logs, and llama.cpp binaries stay outside beside the EXE. Copy the llama.cpp release files into `dist\LocalRAGChatBot\bin` and GGUF files into `dist\LocalRAGChatBot\models`, then run `dist\LocalRAGChatBot\run_local_rag.bat`.

## App features
- Persistent chat history stored in SQLite at `data/app.db`
- `/collections` page to browse collections, uploaded files, and saved summaries
- Streaming chat responses in the main chat UI

## Current upload support
- Text-based files such as `.txt`, `.md`, `.json`, `.csv`, `.py`, `.html`, `.yaml`, `.toml`, `.log`
- Document uploads: `.pdf`, `.docx`, `.xlsx` with multi-sheet extraction
- Upload modal supports selecting an existing collection, creating a new collection, and optionally generating a summary of each uploaded document

