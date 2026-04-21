# Maintenance Notes

## Goal

Keep this folder aligned with the real code so it remains a reliable memory aid for future work.

## When to update the knowledge base

Update this folder whenever code changes affect:

- startup flow in `run_local_rag.bat`
- runtime paths or env resolution in `app/config.py`
- server ports, model names, or model roles
- FastAPI routes in `app/main.py`
- persistence schema in `app/db.py`
- upload pipeline, chunking, retrieval, summarization, or streaming behavior
- Docling integration or fallback extraction behavior
- UI capabilities in `app/static/`
- helper scripts in `bin/` that influence launcher behavior
- recommendation heuristics for startup menus

## Minimum update checklist

For any meaningful architecture change:

1. Update `knowledge_base/README.md` if the project focus or service list changed.
2. Update `knowledge_base/startup-flow.md` if launcher steps, ports, panes, env vars, or readiness checks changed.
3. Update `knowledge_base/system-overview.md` if responsibilities, persistence, or data flow changed.

## Current assumptions to watch

- embedded Python stays in `runtime/`
- portable packages stay in `app/packages/`
- chat server stays on `8080`
- embedding server stays on `8081`
- FastAPI stays on `8000`
- `run_local_rag.bat` remains the main local launcher

If any of those change, update the docs in the same edit whenever possible.

## Suggested doc style

- prefer concrete paths over generic descriptions
- prefer actual ports and filenames over placeholders
- record current behavior, not future intent
- keep notes short enough to scan during debugging
