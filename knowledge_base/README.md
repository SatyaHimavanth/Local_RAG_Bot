# Local RAG Knowledge Base

This folder is the project memory for the current local RAG chatbot implementation.

Use it as the first place to check when we revisit startup flow, runtime portability, model wiring, or app architecture.

## Current focus

- Local Windows app, not EXE packaging
- Embedded Python runtime in `runtime/`
- Portable Python packages in `app/packages/`
- `llama.cpp` binaries in `bin/`
- GGUF chat and embedding models in `models/`
- FastAPI app and static UI served by `app/main.py`
- Single-entry startup through `run_local_rag.bat`

## Files in this folder

- `system-overview.md`: high-level architecture and folder responsibilities
- `startup-flow.md`: exact `run_local_rag.bat` behavior and three-server startup sequence
- `maintenance-notes.md`: rules for keeping this knowledge base current after code changes

## Snapshot

As of 2026-04-20, the app starts three local services:

1. `llama-server.exe` for chat on `127.0.0.1:8080`
2. `llama-server.exe` for embeddings on `127.0.0.1:8081`
3. FastAPI app on `127.0.0.1:8000`

The launcher uses Windows Terminal panes so all three processes appear in a single terminal window.

Startup now includes:

- a resource mode menu with a computed recommended option
- a reasoning on/off menu for non-`low` resource modes, also with a computed recommended option

Recent app-side architecture changes captured here also include:

- Docling-first document parsing with fallback extraction
- hybrid retrieval plus heuristic reranking
- token-budgeted source grouping for context assembly
- pinned memory per chat
- retrieval debug traces in chat responses
