# System Overview

## Core layout

- `run_local_rag.bat`: main launcher for the local three-process stack
- `runtime/`: embedded Python 3.11.9 runtime used when `LocalRAGChatBot.exe` is not present
- `bin/`: `llama.cpp` executables, DLLs, and PowerShell helper menus
- `models/`: GGUF chat and embedding models
- `app/main.py`: FastAPI app, retrieval pipeline, upload pipeline, chat orchestration
- `app/config.py`: path resolution, env loading, runtime/frozen mode settings
- `app/db.py`: SQLite persistence for chats, messages, uploads, and rolling summaries
- `app/static/`: browser UI assets for chat and collections pages
- `app/packages/`: portable Python dependencies installed with `--target`
- `data/app.db`: SQLite database
- `data/chroma/`: Chroma persistent vector store
- `data/uploads/`: original uploaded files grouped by collection

## Runtime model

The app is intentionally portable:

- Python is expected from `runtime/python.exe`
- app dependencies are imported from `app/packages`
- `llama.cpp` is expected from `bin/llama-server.exe`
- models are expected from `models/*.gguf`

Document ingestion now prefers `Docling` when available for layout-preserving extraction from document-style files such as PDF, DOCX, XLSX, HTML, Markdown, and plain text. The built-in extractors remain as fallback behavior.

`app/config.py` resolves paths relative to the project root when running locally. It also supports a frozen EXE layout, but that is not the current focus.

## Service boundaries

### 1. Chat model server

- Binary: `bin/llama-server.exe`
- Model: `models/Qwen3.5-0.8B-Q4_K_M.gguf`
- Port: `8080`
- API used by app:
  - `GET /health`
  - `POST /v1/chat/completions`

### 2. Embedding model server

- Binary: `bin/llama-server.exe`
- Model: `models/Qwen3-Embedding-0.6B-Q8_0.gguf`
- Port: `8081`
- API used by app:
  - `GET /health`
  - `POST /v1/embeddings`

### 3. FastAPI app

- Entry: `app/main.py`
- Port: `8000`
- Responsibilities:
  - serve `index.html` and `collections.html`
  - manage chats and messages in SQLite
  - embed retrieved query text with the embedding server
  - query Chroma collections
  - call chat completions on the chat model server
  - stream responses over SSE
  - accept uploads, extract text, chunk, embed, summarize, and store metadata

## Persistence model

### SQLite

`app/db.py` manages:

- `chats`
- `messages`
- `uploads`

Notable persisted fields:

- per-chat rolling summary
- summary message count/token estimate
- per-message usage, timings, citations
- per-upload short summary, detailed summary, metadata JSON

### Chroma

`app/main.py` uses a persistent Chroma client at `data/chroma`.

Collections are created with cosine similarity metadata:

- `metadata={"hnsw:space": "cosine"}`

Each chunk stores metadata such as:

- source file name/path
- section label
- chunk index/total
- sheet name for `.xlsx` uploads

## UI surface

### Chat UI

Main browser app in `app/static/app.js`:

- chat list and search
- collection switching
- message send/streaming
- upload dialog
- theme toggle
- chat management actions

### Collections UI

Collections page in `app/static/collections.js`:

- collection detail cards
- uploaded file list
- summary and metadata display
- upload flow with progress polling

## Retrieval and generation flow

1. User sends a message.
2. FastAPI loads recent messages, rolling summary, and pinned memory from SQLite.
3. If a collection is active, the app rewrites the latest user turn into a standalone retrieval query.
4. The app runs hybrid retrieval:
   - vector search through Chroma embeddings
   - local keyword scoring over stored chunks
   - heuristic reranking
5. Selected chunks are grouped by source/section and trimmed to a token budget before prompt assembly.
6. The app builds a system prompt with:
   - assistant instructions
   - optional pinned memory
   - optional rolling chat summary
   - optional retrieved context with citation labels
7. The app calls the chat model server.
8. Response is stored in SQLite with usage/timing/citation metadata and retrieval debug traces.

## Upload flow

Upload pipeline in `app/main.py`:

1. Receive files through `/api/upload`
2. Validate size against `MAX_UPLOAD_MB`
3. Extract text from supported formats
4. Split content into sections
5. Chunk sections
6. Generate embeddings
7. Optionally summarize documents
8. Store chunks in Chroma
9. Store upload metadata in SQLite
10. Save original file under `data/uploads/<collection>/`
