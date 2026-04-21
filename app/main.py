from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import sys
import tempfile
import time
import uuid
import zlib
from collections import Counter
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any, Callable, Iterable
import csv
import zipfile
from xml.etree import ElementTree as ET

BASE_PATH = Path(__file__).resolve().parent
PACKAGES_PATH = BASE_PATH / "packages"
if str(BASE_PATH) not in sys.path:
    sys.path.insert(0, str(BASE_PATH))
if str(PACKAGES_PATH) not in sys.path:
    sys.path.insert(0, str(PACKAGES_PATH))

import chromadb
import httpx
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

try:
    from docling.document_converter import DocumentConverter
except ImportError:
    DocumentConverter = None

try:
    from .config import PROJECT_ROOT, settings
    from .db import db
    from . import logger  # noqa: F401
except ImportError:
    from config import PROJECT_ROOT, settings
    from db import db
    import logger  # noqa: F401

log = logging.getLogger(__name__)

TEXT_EXTENSIONS = {
    ".bat",
    ".cfg",
    ".conf",
    ".csv",
    ".html",
    ".htm",
    ".ini",
    ".json",
    ".log",
    ".md",
    ".py",
    ".rst",
    ".sql",
    ".text",
    ".toml",
    ".txt",
    ".xml",
    ".yaml",
    ".yml",
}
DOCUMENT_EXTENSIONS = {".pdf", ".docx", ".xlsx"}

DEFAULT_COLLECTION = "default"
CHAT_HISTORY_KEEP_MESSAGES = 8
CHAT_SUMMARY_TRIGGER_MESSAGES = 16
CHAT_SUMMARY_TRIGGER_TOKENS = 3000
CHAT_HISTORY_BUDGET_TOKENS = 2200
PINNED_MEMORY_BUDGET_TOKENS = 500
RETRIEVAL_CONTEXT_BUDGET_TOKENS = 2200
RETRIEVAL_VECTOR_CANDIDATES = 12
RETRIEVAL_KEYWORD_CANDIDATES = 24
RETRIEVAL_MAX_GROUPS = 4
DOC_SUMMARY_BATCH_SIZE = 8
DOC_SUMMARY_CHUNK_TOKEN_LIMIT = 900


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    chat_id: str
    messages: list[ChatMessage]
    collection: str = DEFAULT_COLLECTION
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: int = Field(default=512, ge=64, le=4096)
    top_k: int = Field(default=settings.retrieval_top_k, ge=1, le=12)
    strict_documents: bool = False


class CollectionCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)


class ChatCreateRequest(BaseModel):
    title: str = "New chat"
    collection: str = DEFAULT_COLLECTION


class MessageCreateRequest(BaseModel):
    content: str = Field(min_length=1)
    collection: str = DEFAULT_COLLECTION


class UpdateChatPayload(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)


class UpdateMemoryPayload(BaseModel):
    pinned_memory: str = Field(default="", max_length=4000)


class UpdateMessagePayload(BaseModel):
    content: str = Field(min_length=1)


class AppState:
    def __init__(self) -> None:
        self.chroma = chromadb.PersistentClient(path=settings.chroma_path)
        self.http: httpx.AsyncClient | None = None
        self.upload_jobs: dict[str, dict[str, Any]] = {}
        self.docling_converter: Any | None = None


state = AppState()
app = FastAPI(title="Local RAG ChatBot", version="1.0.0")
app.mount("/static", StaticFiles(directory=settings.static_path), name="static")


def sanitize_collection_name(name: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.strip()).strip("-").lower()
    if not value:
        raise HTTPException(status_code=400, detail="Collection name cannot be empty.")
    return value


def ensure_directories() -> None:
    Path(settings.chroma_path).mkdir(parents=True, exist_ok=True)
    Path(settings.upload_path).mkdir(parents=True, exist_ok=True)
    Path(settings.static_path).mkdir(parents=True, exist_ok=True)


def docling_available() -> bool:
    return DocumentConverter is not None


def get_docling_converter() -> Any | None:
    if not docling_available():
        return None
    if state.docling_converter is None:
        state.docling_converter = DocumentConverter()
    return state.docling_converter


UPLOAD_STAGE_WEIGHTS = {
    "extract": 1.0,
    "chunk": 1.0,
    "embed": 3.0,
    "summarize": 2.0,
    "store": 1.0,
}

UPLOAD_STAGE_EXPECTED_SECONDS = {
    "queued": 1.0,
    "extract": 2.0,
    "chunk": 2.0,
    "embed": 18.0,
    "summarize": 28.0,
    "store": 2.0,
}


def _upload_file_total_units(summarize: bool) -> float:
    return (
        UPLOAD_STAGE_WEIGHTS["extract"]
        + UPLOAD_STAGE_WEIGHTS["chunk"]
        + UPLOAD_STAGE_WEIGHTS["embed"]
        + UPLOAD_STAGE_WEIGHTS["store"]
        + (UPLOAD_STAGE_WEIGHTS["summarize"] if summarize else 0.0)
    )


def _project_upload_progress(job: dict[str, Any]) -> tuple[float, float | None]:
    actual_progress = float(job.get("progress", 0.0) or 0.0)
    if job.get("status") not in {"queued", "running"}:
        return actual_progress, None

    active_weight = float(job.get("active_stage_weight", 0.0) or 0.0)
    total_units = max(1.0, float(job.get("total_units", 1.0) or 1.0))
    stage_started_at = job.get("stage_started_at")
    stage = str(job.get("current_stage") or "queued")
    if not active_weight or not stage_started_at:
        return actual_progress, None

    elapsed_stage = max(0.0, time.time() - float(stage_started_at))
    expected_seconds = max(1.0, UPLOAD_STAGE_EXPECTED_SECONDS.get(stage, 8.0))
    summary_total_tokens = float(job.get("summary_total_tokens", 0.0) or 0.0)
    summary_processed_tokens = float(job.get("summary_processed_tokens", 0.0) or 0.0)
    if stage == "summarize" and summary_total_tokens > 0:
        stage_fraction = min(0.96, summary_processed_tokens / summary_total_tokens)
    else:
        stage_fraction = min(0.92, elapsed_stage / expected_seconds)
    projected = actual_progress + ((active_weight * stage_fraction) / total_units)
    return min(0.98, max(actual_progress, projected)), elapsed_stage


def _estimate_upload_eta_seconds(job: dict[str, Any], projected_progress: float) -> int | None:
    stage_eta = job.get("active_stage_eta_seconds")
    if stage_eta is not None:
        if job.get("current_stage") == "summarize" and int(job.get("summary_processed_tokens", 0) or 0) > 0:
            return max(0, int(round(float(stage_eta))))
        stage_started_at = job.get("stage_started_at")
        elapsed_stage = time.time() - float(stage_started_at) if stage_started_at else 0.0
        return max(0, int(round(float(stage_eta) - elapsed_stage)))
    started_at = job.get("started_at")
    if not started_at or projected_progress <= 0.02 or projected_progress >= 1.0:
        return None
    elapsed = max(0.1, time.time() - float(started_at))
    total_estimated = elapsed / projected_progress
    return max(0, int(round(total_estimated - elapsed)))


def _build_upload_job_payload(job: dict[str, Any]) -> dict[str, Any]:
    projected_progress, active_stage_elapsed = _project_upload_progress(job)
    files_payload = [dict(item) for item in job["files"]]
    current_file = job.get("current_file")
    if job.get("status") in {"queued", "running"} and current_file:
        for file_state in files_payload:
            if file_state.get("filename") == current_file and file_state.get("status") == "running":
                actual_file_progress = float(file_state.get("progress", 0.0) or 0.0)
                stage = str(file_state.get("stage") or job.get("current_stage") or "queued")
                active_weight = float(job.get("active_stage_weight", 0.0) or 0.0)
                current_total_units = float(job.get("current_file_total_units", 1.0) or 1.0)
                stage_started_at = job.get("stage_started_at")
                if active_weight and stage_started_at:
                    elapsed_stage = max(0.0, time.time() - float(stage_started_at))
                    expected_seconds = max(1.0, UPLOAD_STAGE_EXPECTED_SECONDS.get(stage, 8.0))
                    stage_fraction = min(0.92, elapsed_stage / expected_seconds)
                    projected_file_progress = actual_file_progress + ((active_weight * stage_fraction) / current_total_units)
                    file_state["progress"] = round(min(0.98, max(actual_file_progress, projected_file_progress)), 4)
                break
    payload = {
        "id": job["id"],
        "status": job["status"],
        "collection": job["collection"],
        "summarize": job["summarize"],
        "message": job["message"],
        "current_stage": job["current_stage"],
        "current_file": job["current_file"],
        "progress": round(projected_progress, 4),
        "actual_progress": round(float(job.get("progress", 0.0) or 0.0), 4),
        "completed_files": int(job.get("completed_files", 0)),
        "total_files": int(job.get("total_files", 0)),
        "estimated_seconds_remaining": _estimate_upload_eta_seconds(job, projected_progress),
        "active_stage_elapsed_seconds": round(active_stage_elapsed, 1) if active_stage_elapsed is not None else None,
        "files": files_payload,
        "result_files": job.get("result_files", []),
        "errors": job.get("errors", []),
    }
    if job["status"] == "completed":
        payload["collections"] = list_collections()
    return payload


def _create_upload_job(collection: str, summarize: bool, files: list[dict[str, Any]]) -> dict[str, Any]:
    job_id = uuid.uuid4().hex
    total_units = max(1.0, sum(item["total_units"] for item in files))
    job = {
        "id": job_id,
        "status": "queued",
        "collection": collection,
        "summarize": summarize,
        "message": "Preparing upload job...",
        "current_stage": "queued",
        "current_file": None,
        "progress": 0.0,
        "completed_files": 0,
        "total_files": len(files),
        "completed_units": 0.0,
        "total_units": total_units,
        "active_stage_weight": 0.0,
        "current_file_total_units": 1.0,
        "active_stage_eta_seconds": None,
        "summary_processed_tokens": 0,
        "summary_total_tokens": 0,
        "summary_seconds_per_token": None,
        "stage_started_at": None,
        "files": [
            {
                "filename": item["filename"],
                "size_bytes": item["size_bytes"],
                "status": "queued",
                "stage": "queued",
                "progress": 0.0,
                "total_units": item["total_units"],
                "error": "",
            }
            for item in files
        ],
        "result_files": [],
        "errors": [],
        "started_at": None,
        "finished_at": None,
    }
    state.upload_jobs[job_id] = job
    return job


def _update_upload_job(
    job: dict[str, Any],
    *,
    file_index: int | None = None,
    stage: str | None = None,
    message: str | None = None,
    increment_units: float = 0.0,
    file_status: str | None = None,
    file_progress: float | None = None,
    error: str | None = None,
) -> None:
    previous_stage = job.get("current_stage")
    if increment_units:
        job["completed_units"] = min(job["total_units"], job["completed_units"] + increment_units)
        job["progress"] = min(1.0, job["completed_units"] / max(1.0, job["total_units"]))
    if stage is not None:
        job["current_stage"] = stage
        if stage != previous_stage:
            job["stage_started_at"] = time.time()
            job["active_stage_weight"] = UPLOAD_STAGE_WEIGHTS.get(stage, 0.0)
            job["active_stage_eta_seconds"] = UPLOAD_STAGE_EXPECTED_SECONDS.get(stage)
            if stage != "summarize":
                job["summary_processed_tokens"] = 0
                job["summary_total_tokens"] = 0
                job["summary_seconds_per_token"] = None
    if message is not None:
        job["message"] = message
    if file_index is not None:
        file_state = job["files"][file_index]
        job["current_file"] = file_state["filename"]
        job["current_file_total_units"] = max(1.0, float(file_state.get("total_units", 1.0) or 1.0))
        if stage is not None:
            file_state["stage"] = stage
        if file_status is not None:
            file_state["status"] = file_status
        if file_progress is not None:
            file_state["progress"] = max(0.0, min(1.0, file_progress))
        if error is not None:
            file_state["error"] = error


async def process_upload_job(
    job_id: str,
    collection: str,
    summarize: bool,
    files: list[dict[str, Any]],
) -> None:
    job = state.upload_jobs[job_id]
    job["status"] = "running"
    job["started_at"] = time.time()
    job["stage_started_at"] = time.time()
    job["message"] = "Uploading files..."

    chroma_collection = get_collection(collection)
    target_dir = Path(settings.upload_path) / collection
    target_dir.mkdir(parents=True, exist_ok=True)

    for file_index, file_item in enumerate(files):
        display_name = file_item["filename"] or "upload.txt"
        raw = file_item["raw"]
        file_total_units = file_item["total_units"]

        try:
            size_mb = len(raw) / (1024 * 1024)
            if size_mb > settings.max_upload_mb:
                raise HTTPException(
                    status_code=400,
                    detail=f"{display_name} exceeds the {settings.max_upload_mb} MB limit.",
                )

            _update_upload_job(
                job,
                file_index=file_index,
                stage="extract",
                message=f"Extracting text from {display_name}",
                file_status="running",
                file_progress=0.05,
            )
            sections = build_document_sections(display_name, raw)
            _update_upload_job(
                job,
                file_index=file_index,
                increment_units=UPLOAD_STAGE_WEIGHTS["extract"],
                stage="chunk",
                message=f"Chunking {display_name}",
                file_progress=UPLOAD_STAGE_WEIGHTS["extract"] / file_total_units,
            )

            source_id = uuid.uuid4().hex
            saved_name = f"{source_id}_{Path(display_name).name}"
            saved_path = target_dir / saved_name
            saved_path.write_bytes(raw)

            source_path = str(saved_path.relative_to(PROJECT_ROOT))
            chunk_items = chunk_sections(source_id, display_name, source_path, sections)
            chunk_texts = [item["text"] for item in chunk_items]
            _update_upload_job(
                job,
                file_index=file_index,
                increment_units=UPLOAD_STAGE_WEIGHTS["chunk"],
                stage="embed",
                message=f"Embedding chunks from {display_name}",
                file_progress=(UPLOAD_STAGE_WEIGHTS["extract"] + UPLOAD_STAGE_WEIGHTS["chunk"]) / file_total_units,
            )

            embeddings = await embed_texts(chunk_texts)
            _update_upload_job(
                job,
                file_index=file_index,
                increment_units=UPLOAD_STAGE_WEIGHTS["embed"],
                stage="summarize" if summarize else "store",
                message=(
                    f"Generating summary for {display_name}"
                    if summarize
                    else f"Saving index data for {display_name}"
                ),
                file_progress=(
                    (UPLOAD_STAGE_WEIGHTS["extract"] + UPLOAD_STAGE_WEIGHTS["chunk"] + UPLOAD_STAGE_WEIGHTS["embed"])
                    / file_total_units
                ),
            )

            ids = [item["id"] for item in chunk_items]
            metadatas = [item["metadata"] for item in chunk_items]
            chroma_collection.add(
                ids=ids,
                documents=chunk_texts,
                embeddings=embeddings,
                metadatas=metadatas,
            )

            summaries = {"summary_short": None, "summary_detailed": None}
            if summarize:
                def update_summary_progress(progress: dict[str, Any]) -> None:
                    job["summary_processed_tokens"] = int(progress.get("processed_tokens", 0) or 0)
                    job["summary_total_tokens"] = int(progress.get("total_tokens", 0) or 0)
                    job["summary_seconds_per_token"] = float(progress.get("seconds_per_token", 0.0) or 0.0)
                    job["active_stage_eta_seconds"] = float(progress.get("eta_seconds", 0.0) or 0.0)
                    group_index = int(progress.get("group_index", 0) or 0)
                    group_count = int(progress.get("group_count", 0) or 0)
                    level = int(progress.get("level", 1) or 1)
                    job["message"] = (
                        f"Summarizing {display_name}: level {level}, group {group_index}/{group_count} "
                        f"({job['summary_processed_tokens']}/{job['summary_total_tokens']} est. tokens)"
                    )

                initial_summary_tokens = max(1, int(sum(estimate_tokens(chunk) for chunk in chunk_texts) * 1.25))
                job["summary_processed_tokens"] = 0
                job["summary_total_tokens"] = initial_summary_tokens
                job["summary_seconds_per_token"] = None
                job["active_stage_eta_seconds"] = None
                summaries = await summarize_document(display_name, chunk_texts, update_summary_progress)
                _update_upload_job(
                    job,
                    file_index=file_index,
                    increment_units=UPLOAD_STAGE_WEIGHTS["summarize"],
                    stage="store",
                    message=f"Saving index data for {display_name}",
                    file_progress=(
                        (
                            UPLOAD_STAGE_WEIGHTS["extract"]
                            + UPLOAD_STAGE_WEIGHTS["chunk"]
                            + UPLOAD_STAGE_WEIGHTS["embed"]
                            + UPLOAD_STAGE_WEIGHTS["summarize"]
                        )
                        / file_total_units
                    ),
                )

            document_text = "\n\n".join(section["text"] for section in sections)
            db.add_upload(
                collection_name=collection,
                filename=display_name,
                saved_path=source_path,
                size_bytes=len(raw),
                chunks=len(chunk_items),
                summary=summaries["summary_short"],
                summary_short=summaries["summary_short"],
                summary_detailed=summaries["summary_detailed"],
                metadata={
                    "source_extension": Path(display_name).suffix.lower(),
                    "parser": sections[0]["metadata"].get("parser", "builtin") if sections else "builtin",
                    "section_count": len(sections),
                    "sections": [
                        {
                            "label": section["label"],
                            **section["metadata"],
                        }
                        for section in sections
                    ],
                    "character_count": len(document_text),
                    "token_estimate": estimate_tokens(document_text),
                },
            )

            _update_upload_job(
                job,
                file_index=file_index,
                increment_units=UPLOAD_STAGE_WEIGHTS["store"],
                stage="done",
                message=f"Finished processing {display_name}",
                file_status="completed",
                file_progress=1.0,
            )
            job["completed_files"] += 1
            job["result_files"].append(
                {
                    "filename": display_name,
                    "size_bytes": len(raw),
                    "chunks": len(chunk_items),
                    "summary": summaries["summary_short"],
                    "summary_detailed": summaries["summary_detailed"],
                }
            )
        except Exception as exc:
            log.exception("Upload failed for %s", display_name)
            _update_upload_job(
                job,
                file_index=file_index,
                stage="failed",
                message=f"Failed while processing {display_name}",
                file_status="failed",
                error=str(exc),
            )
            job["errors"].append({"filename": display_name, "detail": str(exc)})

    job["finished_at"] = time.time()
    if job["completed_files"] > 0:
        job["status"] = "completed"
        job["current_stage"] = "done"
        job["current_file"] = None
        job["progress"] = 1.0
        job["active_stage_weight"] = 0.0
        job["stage_started_at"] = None
        failed_count = len(job["errors"])
        if failed_count:
            job["message"] = f"Uploaded {job['completed_files']} file(s); {failed_count} failed."
        else:
            job["message"] = f"Uploaded {job['completed_files']} file(s) successfully."
    else:
        job["status"] = "failed"
        job["current_stage"] = "failed"
        job["active_stage_weight"] = 0.0
        job["stage_started_at"] = None
        job["message"] = "Upload failed."


def get_collection(name: str):
    safe_name = sanitize_collection_name(name)
    return state.chroma.get_or_create_collection(
        name=safe_name,
        metadata={"hnsw:space": "cosine"},
    )


def collection_counts() -> dict[str, int]:
    counts: dict[str, int] = {}
    for collection in state.chroma.list_collections():
        counts[collection.name] = state.chroma.get_collection(collection.name).count()
    return counts


def list_collections() -> list[dict[str, Any]]:
    chroma_counts = collection_counts()
    uploads = db.list_collection_files()
    file_counts: dict[str, int] = {}
    for item in uploads:
        name = item["collection_name"]
        file_counts[name] = file_counts.get(name, 0) + 1

    all_names = set(chroma_counts) | set(file_counts) | {DEFAULT_COLLECTION}
    items = [
        {
            "name": name,
            "document_count": chroma_counts.get(name, 0),
            "file_count": file_counts.get(name, 0),
        }
        for name in all_names
    ]
    items.sort(key=lambda item: (item["name"] != DEFAULT_COLLECTION, item["name"]))
    return items


def decode_text(raw: bytes) -> str:
    for encoding in ("utf-8", "utf-16", "utf-16-le", "utf-16-be", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def normalize_extracted_text(text: str) -> str:
    text = text.replace("\x00", " ")
    text = re.sub(r"\r\n?", "\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def split_markdown_sections(filename: str, markdown_text: str, extension: str) -> list[dict[str, Any]]:
    normalized = normalize_extracted_text(markdown_text)
    if not normalized:
        return []

    sections: list[dict[str, Any]] = []
    current_label = Path(filename).name
    current_lines: list[str] = []

    def flush() -> None:
        if not current_lines:
            return
        text = normalize_extracted_text("\n".join(current_lines))
        if text:
            sections.append(
                {
                    "label": current_label,
                    "text": text,
                    "metadata": {
                        "source_extension": extension or ".txt",
                        "parser": "docling",
                    },
                }
            )

    for line in normalized.splitlines():
        heading_match = re.match(r"^(#{1,6})\s+(.+)$", line.strip())
        if heading_match and current_lines:
            flush()
            current_lines = []
            current_label = heading_match.group(2).strip()
        current_lines.append(line)
    flush()

    return sections or [
        {
            "label": Path(filename).name,
            "text": normalized,
            "metadata": {
                "source_extension": extension or ".txt",
                "parser": "docling",
            },
        }
    ]


def extract_with_docling(filename: str, raw: bytes) -> list[dict[str, Any]] | None:
    converter = get_docling_converter()
    if converter is None:
        return None

    suffix = Path(filename).suffix or ".bin"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as handle:
        handle.write(raw)
        temp_path = Path(handle.name)

    try:
        result = converter.convert(str(temp_path))
        document = getattr(result, "document", None)
        if document is None:
            return None
        markdown_text = ""
        if hasattr(document, "export_to_markdown"):
            markdown_text = document.export_to_markdown()
        elif hasattr(document, "export_to_text"):
            markdown_text = document.export_to_text()
        sections = split_markdown_sections(filename, markdown_text, Path(filename).suffix.lower())
        if sections:
            return sections
        return None
    except Exception:
        log.exception("Docling extraction failed for %s", filename)
        return None
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except Exception:
            pass


def extract_text_from_csv(raw: bytes) -> str:
    text = decode_text(raw)
    reader = csv.reader(StringIO(text))
    rows = [", ".join((cell or "").strip() for cell in row) for row in reader]
    return "\n".join(row for row in rows if row.strip())


def extract_text_from_docx(raw: bytes) -> str:
    with zipfile.ZipFile(BytesIO(raw)) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
    namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    paragraphs: list[str] = []
    for paragraph in root.findall(".//w:p", namespace):
        parts = [node.text or "" for node in paragraph.findall(".//w:t", namespace)]
        text = "".join(parts).strip()
        if text:
            paragraphs.append(text)
    return "\n".join(paragraphs)


def extract_text_from_xlsx(raw: bytes) -> str:
    namespace = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    rel_namespace = {"r": "http://schemas.openxmlformats.org/package/2006/relationships"}

    with zipfile.ZipFile(BytesIO(raw)) as archive:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in archive.namelist():
            shared_root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            for item in shared_root.findall(".//a:si", namespace):
                shared_strings.append("".join(node.text or "" for node in item.findall(".//a:t", namespace)))

        workbook_root = ET.fromstring(archive.read("xl/workbook.xml"))
        rels_root = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        rel_map = {
            rel.attrib["Id"]: rel.attrib["Target"]
            for rel in rels_root.findall(".//r:Relationship", rel_namespace)
        }

        sheets_output: list[str] = []
        for sheet in workbook_root.findall(".//a:sheets/a:sheet", namespace):
            name = sheet.attrib.get("name", "Sheet")
            rel_id = sheet.attrib.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
            target = rel_map.get(rel_id, "")
            if not target:
                continue
            worksheet_path = target if target.startswith("xl/") else f"xl/{target}"
            worksheet_root = ET.fromstring(archive.read(worksheet_path))
            rows_output = [f"Sheet: {name}"]
            for row in worksheet_root.findall(".//a:sheetData/a:row", namespace):
                values: list[str] = []
                for cell in row.findall("a:c", namespace):
                    value_node = cell.find("a:v", namespace)
                    if value_node is None or value_node.text is None:
                        continue
                    value = value_node.text
                    if cell.attrib.get("t") == "s":
                        index = int(value)
                        value = shared_strings[index] if index < len(shared_strings) else value
                    values.append(value.strip())
                if values:
                    rows_output.append(", ".join(values))
            sheets_output.append("\n".join(rows_output))

    return "\n\n".join(block for block in sheets_output if block.strip())


def _decode_pdf_literal(text: str) -> str:
    text = text.replace(r"\(", "(").replace(r"\)", ")")
    text = text.replace(r"\n", "\n").replace(r"\r", "\n").replace(r"\t", "\t")
    text = text.replace(r"\\", "\\")
    return text


def extract_text_from_pdf(raw: bytes) -> str:
    extracted: list[str] = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, flags=re.DOTALL):
        chunk = match.group(1)
        decoded_chunk = chunk
        for candidate in (chunk,):
            try:
                decoded_chunk = zlib.decompress(candidate)
                break
            except Exception:
                decoded_chunk = candidate
        if b"Tj" not in decoded_chunk and b"TJ" not in decoded_chunk:
            continue
        text_fragment = decoded_chunk.decode("latin-1", errors="ignore")
        extracted.extend(_decode_pdf_literal(item) for item in re.findall(r"\((.*?)\)\s*Tj", text_fragment, flags=re.DOTALL))
        for array_block in re.findall(r"\[(.*?)\]\s*TJ", text_fragment, flags=re.DOTALL):
            extracted.extend(_decode_pdf_literal(item) for item in re.findall(r"\((.*?)\)", array_block, flags=re.DOTALL))

    if extracted:
        return "\n".join(part for part in extracted if part.strip())

    printable = "".join(chr(byte) if 32 <= byte <= 126 or byte in (9, 10, 13) else " " for byte in raw)
    return printable


def extract_text(filename: str, raw: bytes) -> str:
    extension = Path(filename).suffix.lower()
    if extension in TEXT_EXTENSIONS:
        text = extract_text_from_csv(raw) if extension == ".csv" else decode_text(raw)
    elif extension == ".docx":
        text = extract_text_from_docx(raw)
    elif extension == ".xlsx":
        text = extract_text_from_xlsx(raw)
    elif extension == ".pdf":
        text = extract_text_from_pdf(raw)
    else:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type: {extension or 'unknown'}. Upload txt, csv, pdf, docx, or xlsx files.",
        )
    text = normalize_extracted_text(text)
    if not text:
        raise HTTPException(status_code=400, detail=f"{filename} is empty.")
    return text


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def batched(items: Iterable[Any], size: int) -> list[list[Any]]:
    batch: list[Any] = []
    output: list[list[Any]] = []
    for item in items:
        batch.append(item)
        if len(batch) >= size:
            output.append(batch)
            batch = []
    if batch:
        output.append(batch)
    return output


def build_document_sections(filename: str, raw: bytes) -> list[dict[str, Any]]:
    extension = Path(filename).suffix.lower()
    if extension in DOCUMENT_EXTENSIONS or extension in {".html", ".htm", ".md", ".txt"}:
        docling_sections = extract_with_docling(filename, raw)
        if docling_sections:
            return docling_sections
    if extension == ".xlsx":
        return extract_xlsx_sections(filename, raw)

    text = extract_text(filename, raw)
    return [
        {
            "label": Path(filename).name,
            "text": text,
            "metadata": {"source_extension": extension or ".txt"},
        }
    ]


def extract_xlsx_sections(filename: str, raw: bytes) -> list[dict[str, Any]]:
    namespace = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    rel_namespace = {"r": "http://schemas.openxmlformats.org/package/2006/relationships"}

    with zipfile.ZipFile(BytesIO(raw)) as archive:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in archive.namelist():
            shared_root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            for item in shared_root.findall(".//a:si", namespace):
                shared_strings.append("".join(node.text or "" for node in item.findall(".//a:t", namespace)))

        workbook_root = ET.fromstring(archive.read("xl/workbook.xml"))
        rels_root = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        rel_map = {
            rel.attrib["Id"]: rel.attrib["Target"]
            for rel in rels_root.findall(".//r:Relationship", rel_namespace)
        }

        sections: list[dict[str, Any]] = []
        for sheet in workbook_root.findall(".//a:sheets/a:sheet", namespace):
            name = sheet.attrib.get("name", "Sheet")
            rel_id = sheet.attrib.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
            target = rel_map.get(rel_id, "")
            if not target:
                continue
            worksheet_path = target if target.startswith("xl/") else f"xl/{target}"
            worksheet_root = ET.fromstring(archive.read(worksheet_path))
            rows_output: list[str] = [f"Sheet: {name}"]
            row_count = 0
            for row in worksheet_root.findall(".//a:sheetData/a:row", namespace):
                values: list[str] = []
                for cell in row.findall("a:c", namespace):
                    value_node = cell.find("a:v", namespace)
                    if value_node is None or value_node.text is None:
                        continue
                    value = value_node.text
                    if cell.attrib.get("t") == "s":
                        index = int(value)
                        value = shared_strings[index] if index < len(shared_strings) else value
                    values.append(value.strip())
                if values:
                    rows_output.append(", ".join(values))
                    row_count += 1
            text = normalize_extracted_text("\n".join(rows_output))
            if text:
                sections.append(
                    {
                        "label": f"{Path(filename).name} / {name}",
                        "text": text,
                        "metadata": {
                            "source_extension": ".xlsx",
                            "sheet_name": name,
                            "row_count": row_count,
                        },
                    }
                )
        return sections


def chunk_sections(
    source_id: str,
    source_name: str,
    source_path: str,
    sections: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    chunks_payload: list[dict[str, Any]] = []
    for section_index, section in enumerate(sections, start=1):
        text_chunks = chunk_text(section["text"])
        section_label = section.get("label", source_name)
        base_meta = section.get("metadata", {})
        for chunk_index, chunk in enumerate(text_chunks, start=1):
            metadata = {
                "source_id": source_id,
                "source_name": source_name,
                "source_path": source_path,
                "chunk_index": chunk_index,
                "chunk_total": len(text_chunks),
                "section_index": section_index,
                "section_label": section_label,
                **base_meta,
            }
            chunks_payload.append(
                {
                    "id": f"{source_id}:{section_index}:{chunk_index}",
                    "text": chunk,
                    "metadata": metadata,
                }
            )
    return chunks_payload


def chunk_text(text: str, chunk_size: int = 1200, overlap: int = 200) -> list[str]:
    normalized = re.sub(r"\r\n?", "\n", text).strip()
    if len(normalized) <= chunk_size:
        return [normalized]

    chunks: list[str] = []
    cursor = 0
    text_length = len(normalized)

    while cursor < text_length:
        end = min(cursor + chunk_size, text_length)
        window = normalized[cursor:end]
        if end < text_length:
            split_at = max(window.rfind("\n\n"), window.rfind("\n"), window.rfind(". "))
            if split_at > chunk_size // 2:
                end = cursor + split_at + 1
                window = normalized[cursor:end]
        chunks.append(window.strip())
        if end >= text_length:
            break
        cursor = max(end - overlap, cursor + 1)

    return [chunk for chunk in chunks if chunk]


def build_context(results: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    documents = results.get("documents", [[]])[0]
    metadatas = results.get("metadatas", [[]])[0]
    distances = results.get("distances", [[]])[0]

    citations: list[dict[str, Any]] = []
    blocks: list[str] = []

    for index, document in enumerate(documents, start=1):
        metadata = metadatas[index - 1] if index - 1 < len(metadatas) else {}
        distance = distances[index - 1] if index - 1 < len(distances) else None
        similarity = None if distance is None else round(max(0.0, 1.0 - float(distance)), 4)
        label = metadata.get("source_name", f"Chunk {index}")
        chunk_index = metadata.get("chunk_index", 0)
        section_label = metadata.get("section_label")
        heading = f"[{index}] {label}"
        if section_label:
            heading += f" / {section_label}"
        heading += f" (chunk {chunk_index})"
        blocks.append(f"{heading}\n{document}")
        citations.append(
            {
                "index": index,
                "source_name": label,
                "chunk_index": chunk_index,
                "source_path": metadata.get("source_path"),
                "similarity": similarity,
                "section_label": section_label,
                "sheet_name": metadata.get("sheet_name"),
                "source_extension": metadata.get("source_extension"),
            }
        )

    return "\n\n".join(blocks), citations


def tokenize_keywords(text: str) -> list[str]:
    terms = re.findall(r"[a-zA-Z0-9_]{2,}", text.lower())
    stopwords = {
        "the", "and", "for", "with", "that", "this", "from", "into", "your", "about", "have", "what", "when",
        "where", "which", "would", "could", "should", "there", "their", "then", "than", "were", "been", "will",
        "chat", "file", "document", "documents", "please", "need", "help", "using", "used", "show", "tell",
    }
    return [term for term in terms if term not in stopwords]


def keyword_overlap_score(query_terms: list[str], text: str, metadata: dict[str, Any]) -> float:
    if not query_terms:
        return 0.0
    haystack = " ".join(
        [
            text.lower(),
            str(metadata.get("source_name", "")).lower(),
            str(metadata.get("section_label", "")).lower(),
            str(metadata.get("sheet_name", "")).lower(),
        ]
    )
    counts = Counter(re.findall(r"[a-zA-Z0-9_]{2,}", haystack))
    matched = sum(1 for term in set(query_terms) if counts.get(term))
    weighted = sum(min(3, counts.get(term, 0)) for term in query_terms)
    phrase_bonus = 0.0
    joined_query = " ".join(query_terms)
    if joined_query and joined_query in haystack:
        phrase_bonus = 0.3
    return matched / max(1, len(set(query_terms))) + (weighted / max(2, len(query_terms) * 2)) + phrase_bonus


def normalize_candidate(candidate: dict[str, Any]) -> dict[str, Any]:
    metadata = dict(candidate.get("metadata") or {})
    source_name = metadata.get("source_name") or metadata.get("filename") or "Unknown source"
    section_label = metadata.get("section_label") or source_name
    metadata["source_name"] = source_name
    metadata["section_label"] = section_label
    candidate["metadata"] = metadata
    candidate["group_key"] = f"{metadata.get('source_path') or source_name}::{section_label}"
    candidate["token_estimate"] = estimate_tokens(candidate.get("document", ""))
    return candidate


def rerank_candidates(
    query_text: str,
    query_terms: list[str],
    vector_results: dict[str, Any],
    all_documents: list[dict[str, Any]],
    top_k: int,
) -> list[dict[str, Any]]:
    candidates: dict[str, dict[str, Any]] = {}

    vector_docs = vector_results.get("documents", [[]])[0]
    vector_metas = vector_results.get("metadatas", [[]])[0]
    vector_distances = vector_results.get("distances", [[]])[0]

    for index, document in enumerate(vector_docs):
        metadata = vector_metas[index] if index < len(vector_metas) else {}
        distance = float(vector_distances[index]) if index < len(vector_distances) and vector_distances[index] is not None else 1.0
        candidate_id = metadata.get("source_id") and f"{metadata.get('source_id')}:{metadata.get('section_index')}:{metadata.get('chunk_index')}"
        candidate_id = candidate_id or f"vector-{index}"
        candidates[candidate_id] = normalize_candidate(
            {
                "id": candidate_id,
                "document": document,
                "metadata": metadata,
                "vector_similarity": max(0.0, 1.0 - distance),
                "distance": distance,
                "keyword_score": keyword_overlap_score(query_terms, document, metadata),
                "retrieval_mode": "vector",
            }
        )

    keyword_ranked: list[dict[str, Any]] = []
    for item in all_documents:
        keyword_score = keyword_overlap_score(query_terms, item["document"], item["metadata"])
        if keyword_score <= 0:
            continue
        keyword_ranked.append(
            normalize_candidate(
                {
                    **item,
                    "keyword_score": keyword_score,
                    "vector_similarity": 0.0,
                    "distance": None,
                    "retrieval_mode": "keyword",
                }
            )
        )
    keyword_ranked.sort(key=lambda item: item["keyword_score"], reverse=True)

    for item in keyword_ranked[: max(RETRIEVAL_KEYWORD_CANDIDATES, top_k * 4)]:
        candidate_id = item["id"]
        existing = candidates.get(candidate_id)
        if existing:
            existing["keyword_score"] = max(existing.get("keyword_score", 0.0), item["keyword_score"])
            existing["retrieval_mode"] = "hybrid"
        else:
            candidates[candidate_id] = item

    ranked = list(candidates.values())
    for item in ranked:
        source_bonus = 0.08 if any(term in str(item["metadata"].get("source_name", "")).lower() for term in query_terms) else 0.0
        section_bonus = 0.05 if any(term in str(item["metadata"].get("section_label", "")).lower() for term in query_terms) else 0.0
        item["score"] = round(
            (item.get("vector_similarity", 0.0) * 0.62)
            + (item.get("keyword_score", 0.0) * 0.33)
            + source_bonus
            + section_bonus,
            4,
        )
        item["preview"] = item["document"][:280].strip()

    ranked.sort(key=lambda item: (item["score"], item.get("vector_similarity", 0.0), item.get("keyword_score", 0.0)), reverse=True)
    return ranked[: max(top_k * 3, 8)]


def build_context_from_candidates(
    candidates: list[dict[str, Any]],
    *,
    top_k: int,
    token_budget: int = RETRIEVAL_CONTEXT_BUDGET_TOKENS,
) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in candidates:
        grouped.setdefault(item["group_key"], []).append(item)

    selected_blocks: list[str] = []
    citations: list[dict[str, Any]] = []
    selected_candidates: list[dict[str, Any]] = []
    consumed_tokens = 0

    ranked_groups = sorted(
        grouped.values(),
        key=lambda items: max(entry["score"] for entry in items),
        reverse=True,
    )[:RETRIEVAL_MAX_GROUPS]

    citation_index = 1
    for group in ranked_groups:
        group.sort(key=lambda item: item["score"], reverse=True)
        kept: list[dict[str, Any]] = []
        for item in group[:3]:
            if len(selected_candidates) >= max(top_k, 1) and consumed_tokens >= token_budget:
                break
            next_tokens = consumed_tokens + item["token_estimate"]
            if kept and next_tokens > token_budget:
                continue
            if not kept and next_tokens > token_budget and selected_candidates:
                continue
            kept.append(item)
            selected_candidates.append(item)
            consumed_tokens = next_tokens
        if not kept:
            continue
        primary = kept[0]
        heading = f"[{citation_index}] {primary['metadata'].get('source_name')} / {primary['metadata'].get('section_label')}"
        block_parts = [heading]
        for item in kept:
            chunk_index = int(item["metadata"].get("chunk_index", 0) or 0)
            block_parts.append(f"(chunk {chunk_index}) {item['document']}")
            citations.append(
                {
                    "index": citation_index,
                    "filename": primary["metadata"].get("source_name"),
                    "source_name": primary["metadata"].get("source_name"),
                    "chunk_index": chunk_index,
                    "source_path": item["metadata"].get("source_path"),
                    "similarity": round(item.get("vector_similarity", 0.0), 4) if item.get("vector_similarity") is not None else None,
                    "rerank_score": item["score"],
                    "keyword_score": round(item.get("keyword_score", 0.0), 4),
                    "section_label": item["metadata"].get("section_label"),
                    "sheet_name": item["metadata"].get("sheet_name"),
                    "source_extension": item["metadata"].get("source_extension"),
                    "preview": item.get("preview", ""),
                    "retrieval_mode": item.get("retrieval_mode"),
                }
            )
        selected_blocks.append("\n".join(block_parts))
        citation_index += 1

    retrieval_debug = {
        "token_budget": token_budget,
        "consumed_tokens": consumed_tokens,
        "group_count": len(ranked_groups),
        "selected_count": len(selected_candidates),
        "candidates": [
            {
                "filename": item["metadata"].get("source_name"),
                "section_label": item["metadata"].get("section_label"),
                "chunk_index": item["metadata"].get("chunk_index"),
                "source_path": item["metadata"].get("source_path"),
                "score": item["score"],
                "vector_similarity": round(item.get("vector_similarity", 0.0), 4),
                "keyword_score": round(item.get("keyword_score", 0.0), 4),
                "retrieval_mode": item.get("retrieval_mode"),
                "preview": item.get("preview", ""),
            }
            for item in candidates[:12]
        ],
        "selected": [
            {
                "filename": item["metadata"].get("source_name"),
                "section_label": item["metadata"].get("section_label"),
                "chunk_index": item["metadata"].get("chunk_index"),
                "score": item["score"],
            }
            for item in selected_candidates
        ],
    }
    return "\n\n".join(selected_blocks), citations, retrieval_debug


def build_chat_title(content: str) -> str:
    cleaned = " ".join(content.split())
    if not cleaned:
        return "New chat"
    return cleaned[:60] + ("..." if len(cleaned) > 60 else "")


def get_chat_or_404(chat_id: str) -> dict[str, Any]:
    chat = db.get_chat(chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found.")
    return chat


def serialize_chat(chat: dict[str, Any]) -> dict[str, Any]:
    item = dict(chat)
    item["message_count"] = db.count_messages(item["id"])
    return item


def get_chat_model_label() -> str:
    return Path(settings.chat_model_path).name


async def llama_get(url: str) -> dict[str, Any]:
    if state.http is None:
        raise RuntimeError("HTTP client is not ready.")
    response = await state.http.get(url)
    response.raise_for_status()
    return response.json()


async def llama_post(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    if state.http is None:
        raise RuntimeError("HTTP client is not ready.")
    response = await state.http.post(url, json=payload)
    response.raise_for_status()
    return response.json()


async def embed_texts(inputs: list[str]) -> list[list[float]]:
    url = f"http://127.0.0.1:{settings.embedding_port}/v1/embeddings"
    payload = {"input": inputs}
    data = await llama_post(url, payload)
    return [item["embedding"] for item in data["data"]]


async def call_chat_model(
    messages: list[ChatMessage],
    *,
    temperature: float,
    max_tokens: int,
    enable_thinking: bool,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "messages": [message.model_dump() for message in messages],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
        "prefill_assistant": False,
    }
    if not enable_thinking:
        payload["chat_template_kwargs"] = {"enable_thinking": False}
    return await llama_post(f"http://127.0.0.1:{settings.chat_port}/v1/chat/completions", payload)


async def summarize_chunk_group(
    title: str,
    chunk_group: list[str],
    *,
    detailed: bool,
) -> str:
    style = (
        "Write a concise but information-dense summary with structure and key details."
        if detailed
        else "Write a short summary in 5 bullet points focused on the most important facts."
    )
    body = "\n\n".join(f"[Part {index}] {chunk}" for index, chunk in enumerate(chunk_group, start=1))
    response = await call_chat_model(
        [
            ChatMessage(
                role="system",
                content="You summarize documents accurately and compactly. Preserve important facts and section meaning.",
            ),
            ChatMessage(
                role="user",
                content=f"Summarize the following parts from '{title}'. {style}\n\n{body}",
            ),
        ],
        temperature=0.2,
        max_tokens=420 if detailed else 220,
        enable_thinking=False,
    )
    return response["choices"][0]["message"].get("content", "").strip()


async def summarize_document_from_chunks(filename: str, chunks: list[str]) -> dict[str, str]:
    return await summarize_document_from_chunks_with_progress(filename, chunks)


async def summarize_document_from_chunks_with_progress(
    filename: str,
    chunks: list[str],
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, str]:
    if not chunks:
        return {"summary_short": "", "summary_detailed": ""}

    reduced = chunks[:]
    estimated_total_tokens = max(1, int(sum(estimate_tokens(chunk) for chunk in chunks) * 1.25))
    processed_tokens = 0
    elapsed_seconds = 0.0

    def report_progress(level: int, group_index: int, group_count: int, group_tokens: int, elapsed: float) -> None:
        nonlocal processed_tokens, elapsed_seconds, estimated_total_tokens
        processed_tokens += max(1, group_tokens)
        elapsed_seconds += max(0.001, elapsed)
        seconds_per_token = elapsed_seconds / max(1, processed_tokens)
        if processed_tokens > estimated_total_tokens:
            estimated_total_tokens = processed_tokens
        remaining_tokens = max(0, estimated_total_tokens - processed_tokens)
        if progress_callback:
            progress_callback(
                {
                    "level": level,
                    "group_index": group_index,
                    "group_count": group_count,
                    "processed_tokens": processed_tokens,
                    "total_tokens": estimated_total_tokens,
                    "seconds_per_token": seconds_per_token,
                    "eta_seconds": remaining_tokens * seconds_per_token,
                }
            )

    level = 1
    while len(reduced) > 1:
        next_level: list[str] = []
        groups = batched(reduced, DOC_SUMMARY_BATCH_SIZE)
        for group_index, group in enumerate(groups, start=1):
            group_tokens = max(1, sum(estimate_tokens(item) for item in group))
            started = time.perf_counter()
            next_level.append(await summarize_chunk_group(filename, group, detailed=True))
            report_progress(level, group_index, len(groups), group_tokens, time.perf_counter() - started)
        reduced = next_level
        reduced_tokens = sum(estimate_tokens(item) for item in reduced)
        estimated_total_tokens = max(estimated_total_tokens, processed_tokens + int(reduced_tokens * 1.15))
        level += 1

    summary_detailed = reduced[0]
    final_tokens = max(1, estimate_tokens(summary_detailed))
    started = time.perf_counter()
    summary_short = await summarize_chunk_group(filename, [summary_detailed], detailed=False)
    report_progress(level, 1, 1, final_tokens, time.perf_counter() - started)
    return {
        "summary_short": summary_short,
        "summary_detailed": summary_detailed,
    }


async def summarize_chat_history(previous_summary: str, messages: list[dict[str, Any]]) -> str:
    if not messages:
        return previous_summary

    transcript_parts: list[str] = []
    if previous_summary.strip():
        transcript_parts.append(f"Existing conversation summary:\n{previous_summary.strip()}")
    transcript_parts.append("New conversation turns:")
    transcript_parts.extend(f"{message['role'].upper()}: {message['content']}" for message in messages)
    transcript = "\n".join(transcript_parts)

    response = await call_chat_model(
        [
            ChatMessage(
                role="system",
                content=(
                    "You maintain a rolling memory summary for a conversation. "
                    "Preserve user preferences, tasks, decisions, unresolved questions, and important facts."
                ),
            ),
            ChatMessage(
                role="user",
                content=(
                    "Create an updated conversation memory summary from the material below. "
                    "Keep it concise but complete enough to replace older turns.\n\n"
                    f"{transcript}"
                ),
            ),
        ],
        temperature=0.2,
        max_tokens=320,
        enable_thinking=False,
    )
    return response["choices"][0]["message"].get("content", "").strip()


async def build_query_for_retrieval(cleaned_messages: list[ChatMessage], chat_summary: str, pinned_memory: str) -> str:
    user_messages = [message.content.strip() for message in cleaned_messages if message.role == "user" and message.content.strip()]
    if not user_messages:
        return ""
    latest = user_messages[-1]
    if len(user_messages) == 1 and len(latest) < 180:
        return latest
    recent_user_context = "\n".join(user_messages[-3:])
    response = await call_chat_model(
        [
            ChatMessage(
                role="system",
                content=(
                    "Rewrite the latest user request into a standalone retrieval query. "
                    "Preserve important proper nouns, filenames, and constraints. Return only the rewritten query."
                ),
            ),
            ChatMessage(
                role="user",
                content=(
                    f"Pinned memory:\n{pinned_memory or '(none)'}\n\n"
                    f"Conversation summary:\n{chat_summary or '(none)'}\n\n"
                    f"Recent user turns:\n{recent_user_context}\n\n"
                    f"Latest turn:\n{latest}"
                ),
            ),
        ],
        temperature=0.1,
        max_tokens=120,
        enable_thinking=False,
    )
    rewritten = response["choices"][0]["message"].get("content", "").strip()
    return rewritten or latest


async def prepare_chat_request(
    messages: list[ChatMessage],
    chat_id: str | None,
    collection: str | None,
    top_k: int,
    strict_documents: bool = False,
) -> tuple[list[ChatMessage], list[dict[str, Any]], dict[str, Any]]:
    cleaned_messages = list(messages)
    while cleaned_messages and cleaned_messages[-1].role == "assistant" and not cleaned_messages[-1].content.strip():
        cleaned_messages.pop()
    chat_summary = ""
    summarized_count = 0
    pinned_memory = ""

    if chat_id:
        chat = get_chat_or_404(chat_id)
        chat_summary = (chat.get("rolling_summary") or "").strip()
        pinned_memory = (chat.get("pinned_memory") or "").strip()
        summarized_count = int(chat.get("summary_message_count") or 0)
        persisted_messages = db.list_messages(chat_id)
        summarized_count = min(summarized_count, len(persisted_messages))
        unsummarized = persisted_messages[summarized_count:]
        unsummarized_token_estimate = sum(estimate_tokens(item["content"]) for item in unsummarized)
        if len(unsummarized) > CHAT_SUMMARY_TRIGGER_MESSAGES or unsummarized_token_estimate > CHAT_SUMMARY_TRIGGER_TOKENS:
            messages_to_summarize = unsummarized[:-CHAT_HISTORY_KEEP_MESSAGES] if len(unsummarized) > CHAT_HISTORY_KEEP_MESSAGES else []
            if messages_to_summarize:
                updated_summary = await summarize_chat_history(chat_summary, messages_to_summarize)
                summarized_count += len(messages_to_summarize)
                db.update_chat_summary(chat_id, updated_summary, summarized_count, estimate_tokens(updated_summary))
                chat_summary = updated_summary

    recent_messages = cleaned_messages[-CHAT_HISTORY_KEEP_MESSAGES * 2 :]
    while recent_messages and estimate_tokens("\n".join(message.content for message in recent_messages if message.content)) > CHAT_HISTORY_BUDGET_TOKENS:
        recent_messages = recent_messages[1:]
        if recent_messages and recent_messages[0].role == "assistant":
            recent_messages = recent_messages[1:]

    retrieved_context = ""
    citations: list[dict[str, Any]] = []
    retrieval_debug: dict[str, Any] = {
        "enabled": bool(collection),
        "query_text": "",
        "query_terms": [],
        "candidates": [],
        "selected": [],
        "token_budget": RETRIEVAL_CONTEXT_BUDGET_TOKENS,
        "consumed_tokens": 0,
    }

    if collection:
        safe_collection = sanitize_collection_name(collection)
        chroma_collection = get_collection(safe_collection)
        if chroma_collection.count() > 0:
            query_text = await build_query_for_retrieval(cleaned_messages, chat_summary, pinned_memory)
            retrieval_debug["query_text"] = query_text
            if query_text.strip():
                query_embedding = (await embed_texts([query_text]))[0]
                vector_results = chroma_collection.query(
                    query_embeddings=[query_embedding],
                    n_results=max(RETRIEVAL_VECTOR_CANDIDATES, top_k * 2),
                    include=["documents", "metadatas", "distances"],
                )
                raw_docs = chroma_collection.get(include=["documents", "metadatas"])
                all_documents: list[dict[str, Any]] = []
                for index, document in enumerate(raw_docs.get("documents", []) or []):
                    metadata = (raw_docs.get("metadatas", []) or [])[index] if index < len(raw_docs.get("metadatas", []) or []) else {}
                    if not document:
                        continue
                    candidate_id = metadata.get("source_id") and f"{metadata.get('source_id')}:{metadata.get('section_index')}:{metadata.get('chunk_index')}"
                    all_documents.append(
                        normalize_candidate(
                            {
                                "id": candidate_id or f"all-{index}",
                                "document": document,
                                "metadata": metadata,
                            }
                        )
                    )
                query_terms = tokenize_keywords(query_text)
                retrieval_debug["query_terms"] = query_terms
                reranked = rerank_candidates(query_text, query_terms, vector_results, all_documents, top_k)
                retrieved_context, citations, debug_info = build_context_from_candidates(reranked, top_k=top_k)
                retrieval_debug.update(debug_info)

    system_prompt = (
        "You are a local AI assistant. "
        "You receive recent conversation turns and, when needed, a rolling memory summary of older turns. "
        "When retrieved context documents are provided, use them and cite sources like [1] or [2]. "
        + (
            "If the retrieved documents do not contain the answer, clearly say so and do not rely on outside knowledge."
            if strict_documents
            else "If the retrieved documents do not contain the answer, seamlessly answer using your general knowledge or the conversational history."
        )
    )

    if pinned_memory:
        system_prompt += f"\n\nPinned memory:\n{pinned_memory[: PINNED_MEMORY_BUDGET_TOKENS * 4]}"

    if chat_summary:
        system_prompt += f"\n\nConversation memory summary:\n{chat_summary}"

    if retrieved_context:
        system_prompt += f"\n\nRetrieved context documents for this query:\n\n{retrieved_context}"

    system_messages = [
        ChatMessage(
            role="system",
            content=system_prompt,
        )
    ]

    return [*system_messages, *recent_messages], citations, retrieval_debug


async def run_chat_completion(
    messages: list[ChatMessage],
    chat_id: str | None,
    collection: str | None,
    temperature: float,
    max_tokens: int,
    top_k: int,
    strict_documents: bool = False,
) -> dict[str, Any]:
    final_messages, citations, retrieval_debug = await prepare_chat_request(
        messages,
        chat_id,
        collection,
        top_k,
        strict_documents=strict_documents,
    )

    started = time.perf_counter()
    response = await call_chat_model(
        final_messages,
        temperature=temperature,
        max_tokens=max_tokens,
        enable_thinking=True,
    )
    elapsed = time.perf_counter() - started

    choice = response["choices"][0]["message"]
    usage = response.get("usage", {})
    completion_tokens = int(usage.get("completion_tokens", 0))
    tokens_per_second = round(completion_tokens / elapsed, 2) if elapsed > 0 else 0.0
    answer = choice.get("content", "").strip()
    reasoning = choice.get("reasoning_content", "")

    if not answer:
        fallback_started = time.perf_counter()
        fallback_response = await call_chat_model(
            final_messages,
            temperature=min(temperature, 0.3),
            max_tokens=max_tokens,
            enable_thinking=False,
        )
        elapsed += time.perf_counter() - fallback_started
        fallback_choice = fallback_response["choices"][0]["message"]
        fallback_usage = fallback_response.get("usage", {})
        answer = fallback_choice.get("content", "").strip()
        usage = {
            "prompt_tokens": int(usage.get("prompt_tokens", 0)) + int(fallback_usage.get("prompt_tokens", 0)),
            "completion_tokens": int(usage.get("completion_tokens", 0)) + int(fallback_usage.get("completion_tokens", 0)),
            "total_tokens": int(usage.get("total_tokens", 0)) + int(fallback_usage.get("total_tokens", 0)),
        }
        completion_tokens = int(usage.get("completion_tokens", 0))
        tokens_per_second = round(completion_tokens / elapsed, 2) if elapsed > 0 else 0.0

    return {
        "answer": answer,
        "reasoning": reasoning,
        "usage": usage,
        "timings": {
            "duration_seconds": round(elapsed, 2),
            "tokens_per_second": tokens_per_second,
            "prompt_tokens": int(usage.get("prompt_tokens", 0)),
            "completion_tokens": completion_tokens,
            "total_tokens": int(usage.get("total_tokens", 0)),
        },
        "citations": citations,
        "retrieval_debug": retrieval_debug,
        "model_name": get_chat_model_label(),
    }


def sse_event(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def stream_chat_completion(payload: ChatRequest):
    chat = get_chat_or_404(payload.chat_id)
    safe_collection = sanitize_collection_name(payload.collection)
    if chat["collection_name"] != safe_collection:
        db.update_chat(payload.chat_id, collection_name=safe_collection)

    final_messages, citations, retrieval_debug = await prepare_chat_request(
        payload.messages,
        payload.chat_id,
        safe_collection,
        payload.top_k,
        strict_documents=payload.strict_documents,
    )
    llama_payload = {
        "messages": [message.model_dump() for message in final_messages],
        "temperature": payload.temperature,
        "max_tokens": payload.max_tokens,
        "stream": True,
        "stream_options": {"include_usage": True},
        "prefill_assistant": False,
    }

    async def event_stream():
        answer_parts: list[str] = []
        reasoning_parts: list[str] = []
        usage: dict[str, Any] = {}
        started = time.perf_counter()
        retrieval_debug = {}
        try:
            yield sse_event(
                "meta",
                {
                    "citations": citations,
                    "model_name": get_chat_model_label(),
                    "retrieval_debug": retrieval_debug,
                },
            )
            if state.http is None:
                raise RuntimeError("HTTP client is not ready.")

            async with state.http.stream(
                "POST",
                f"http://127.0.0.1:{settings.chat_port}/v1/chat/completions",
                json=llama_payload,
                timeout=None,
            ) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line or not line.startswith("data: "):
                        continue
                    raw = line[6:].strip()
                    if raw == "[DONE]":
                        break
                    chunk = json.loads(raw)
                    usage_chunk = chunk.get("usage")
                    if usage_chunk:
                        usage = usage_chunk
                    choices = chunk.get("choices", [])
                    if not choices:
                        continue
                    delta = choices[0].get("delta", {})
                    if delta.get("content"):
                        answer_parts.append(delta["content"])
                        yield sse_event("delta", {"content": delta["content"]})
                    if delta.get("reasoning_content"):
                        reasoning_parts.append(delta["reasoning_content"])
                        yield sse_event("reasoning", {"content": delta["reasoning_content"]})

            answer = "".join(answer_parts).strip()
            reasoning = "".join(reasoning_parts).strip()
            elapsed = time.perf_counter() - started

            if not answer:
                fallback = await run_chat_completion(
                    messages=payload.messages,
                    chat_id=payload.chat_id,
                    collection=safe_collection,
                    temperature=payload.temperature,
                    max_tokens=payload.max_tokens,
                    top_k=payload.top_k,
                    strict_documents=payload.strict_documents,
                )
                answer = fallback["answer"]
                reasoning = reasoning or fallback["reasoning"]
                usage = fallback["usage"]
                elapsed = fallback["timings"]["duration_seconds"]
                retrieval_debug = fallback["retrieval_debug"]
                if answer:
                    yield sse_event("delta", {"content": answer})

            completion_tokens = int(usage.get("completion_tokens", 0))
            timings = {
                "duration_seconds": round(float(elapsed), 2),
                "tokens_per_second": round(completion_tokens / elapsed, 2) if elapsed and completion_tokens else 0.0,
                "prompt_tokens": int(usage.get("prompt_tokens", 0)),
                "completion_tokens": completion_tokens,
                "total_tokens": int(usage.get("total_tokens", 0)),
            }

            message = db.add_message(
                payload.chat_id,
                role="assistant",
                content=answer,
                reasoning=reasoning,
                usage=usage,
                timings=timings,
                citations=citations,
                metadata={"retrieval_debug": retrieval_debug},
            )
            db.update_chat(payload.chat_id, collection_name=safe_collection)

            yield sse_event(
                "done",
                {
                    "message": {
                        "id": message["id"],
                        "role": "assistant",
                        "content": answer,
                        "reasoning": reasoning,
                    },
                    "usage": usage,
                    "timings": timings,
                    "citations": citations,
                    "retrieval_debug": retrieval_debug,
                    "chat": serialize_chat(get_chat_or_404(payload.chat_id)),
                },
            )
        except Exception as exc:
            log.exception("Streaming chat failed.")
            yield sse_event("error", {"detail": str(exc)})

    return StreamingResponse(event_stream(), media_type="text/event-stream")


async def summarize_document(
    filename: str,
    chunks: list[str],
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, str]:
    try:
        return await summarize_document_from_chunks_with_progress(filename, chunks, progress_callback)
    except Exception as exc:
        log.exception("Summarization failed")
        return {
            "summary_short": f"Failed to generate summary: {str(exc)}",
            "summary_detailed": "",
        }


def collection_details_payload() -> list[dict[str, Any]]:
    uploads = db.list_collection_files()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for upload in uploads:
        grouped.setdefault(upload["collection_name"], []).append(upload)

    details: list[dict[str, Any]] = []
    for collection in list_collections():
        files = grouped.get(collection["name"], [])
        details.append(
            {
                **collection,
                "files": files,
            }
        )
    return details


@app.on_event("startup")
async def startup() -> None:
    ensure_directories()
    db.init_db()
    get_collection(DEFAULT_COLLECTION)
    state.http = httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0))
    log.info("Local RAG app ready.")


@app.on_event("shutdown")
async def shutdown() -> None:
    if state.http is not None:
        await state.http.aclose()


@app.get("/")
async def root() -> FileResponse:
    return FileResponse(Path(settings.static_path) / "index.html")


@app.get("/collections")
async def collections_page() -> FileResponse:
    return FileResponse(Path(settings.static_path) / "collections.html")


@app.get("/api/health")
async def health() -> dict[str, Any]:
    chat_ok = False
    embedding_ok = False

    try:
        await llama_get(f"http://127.0.0.1:{settings.chat_port}/health")
        chat_ok = True
    except Exception:
        pass

    try:
        await llama_get(f"http://127.0.0.1:{settings.embedding_port}/health")
        embedding_ok = True
    except Exception:
        pass

    return {
        "ok": chat_ok and embedding_ok,
        "chat_server": chat_ok,
        "embedding_server": embedding_ok,
    }


@app.get("/api/bootstrap")
async def bootstrap() -> dict[str, Any]:
    return {
        "collections": list_collections(),
        "chats": db.list_chats(),
        "settings": {
            "default_collection": DEFAULT_COLLECTION,
            "retrieval_top_k": settings.retrieval_top_k,
            "max_upload_mb": settings.max_upload_mb,
            "chat_model_name": get_chat_model_label(),
            "docling_available": docling_available(),
        },
    }


@app.get("/api/chats")
async def list_chats_endpoint() -> dict[str, Any]:
    return {"chats": db.list_chats()}


@app.post("/api/chats")
async def create_chat_endpoint(payload: ChatCreateRequest) -> dict[str, Any]:
    chat = db.create_chat(payload.title, sanitize_collection_name(payload.collection))
    return {"chat": serialize_chat(chat), "chats": db.list_chats()}


@app.get("/api/search")
async def search_endpoint(q: str = "") -> dict[str, Any]:
    if not q.strip():
        return {"chats": db.list_chats()}
    return {"chats": db.search_chats(q.strip())}


@app.get("/api/chats/{chat_id}")
async def get_chat_endpoint(chat_id: str) -> dict[str, Any]:
    chat = get_chat_or_404(chat_id)
    return {
        "chat": serialize_chat(chat),
        "messages": db.list_messages(chat_id),
    }


@app.post("/api/chats/{chat_id}/messages")
async def add_user_message_endpoint(chat_id: str, payload: MessageCreateRequest) -> dict[str, Any]:
    chat = get_chat_or_404(chat_id)
    safe_collection = sanitize_collection_name(payload.collection)
    message = db.add_message(chat_id, role="user", content=payload.content)

    if db.count_messages(chat_id) == 1:
        db.update_chat(chat_id, title=build_chat_title(payload.content), collection_name=safe_collection)
    else:
        db.update_chat(chat_id, collection_name=safe_collection)

    return {
        "chat": serialize_chat(get_chat_or_404(chat_id)),
        "message": message,
        "chats": db.list_chats(),
    }


@app.delete("/api/chats/{chat_id}")
async def delete_chat_endpoint(chat_id: str) -> dict[str, Any]:
    db.delete_chat(chat_id)
    return {"status": "ok", "chats": db.list_chats()}


@app.patch("/api/chats/{chat_id}")
async def update_chat_endpoint(chat_id: str, payload: UpdateChatPayload) -> dict[str, Any]:
    chat = get_chat_or_404(chat_id)
    if payload.title is not None:
        db.update_chat(chat["id"], title=payload.title.strip())
    return {"status": "ok", "chat": serialize_chat(get_chat_or_404(chat_id)), "chats": db.list_chats()}


@app.put("/api/chats/{chat_id}/memory")
async def update_chat_memory_endpoint(chat_id: str, payload: UpdateMemoryPayload) -> dict[str, Any]:
    chat = get_chat_or_404(chat_id)
    db.update_chat(chat["id"], pinned_memory=payload.pinned_memory.strip())
    return {"status": "ok", "chat": serialize_chat(get_chat_or_404(chat_id)), "chats": db.list_chats()}


@app.post("/api/chats/{chat_id}/clear")
async def clear_chat_endpoint(chat_id: str) -> dict[str, Any]:
    get_chat_or_404(chat_id)
    db.clear_chat_messages(chat_id)
    return {"status": "ok", "chat": serialize_chat(get_chat_or_404(chat_id)), "messages": []}


@app.delete("/api/messages/{message_id}")
async def delete_message_endpoint(message_id: str) -> dict[str, Any]:
    db.delete_message(message_id)
    return {"status": "ok"}


@app.put("/api/messages/{message_id}")
async def update_message_endpoint(message_id: str, payload: UpdateMessagePayload) -> dict[str, Any]:
    db.update_message(message_id, payload.content)
    return {"status": "ok"}


@app.post("/api/chat")
async def chat(payload: ChatRequest) -> dict[str, Any]:
    result = await run_chat_completion(
        messages=payload.messages,
        chat_id=payload.chat_id,
        collection=payload.collection,
        temperature=payload.temperature,
        max_tokens=payload.max_tokens,
        top_k=payload.top_k,
        strict_documents=payload.strict_documents,
    )
    return {
        "message": {
            "role": "assistant",
            "content": result["answer"],
            "reasoning": result["reasoning"],
        },
        "citations": result["citations"],
        "usage": result["usage"],
        "timings": result["timings"],
        "retrieval_debug": result["retrieval_debug"],
        "collection": payload.collection,
    }


@app.post("/api/chat/stream")
async def stream_chat(payload: ChatRequest) -> StreamingResponse:
    return await stream_chat_completion(payload)


@app.get("/api/collections")
async def collections() -> dict[str, Any]:
    return {"collections": list_collections()}


@app.get("/api/collections/details")
async def collections_details() -> dict[str, Any]:
    return {"collections": collection_details_payload()}


@app.post("/api/collections")
async def create_collection(payload: CollectionCreateRequest) -> dict[str, Any]:
    name = sanitize_collection_name(payload.name)
    get_collection(name)
    return {"collection": {"name": name}, "collections": list_collections()}


@app.post("/api/upload")
async def upload_files(
    collection: str = Form(DEFAULT_COLLECTION),
    summarize: bool = Form(False),
    files: list[UploadFile] = File(...),
) -> dict[str, Any]:
    safe_collection = sanitize_collection_name(collection)
    prepared_files: list[dict[str, Any]] = []
    for upload in files:
        raw = await upload.read()
        if not raw:
            continue
        prepared_files.append(
            {
                "filename": upload.filename or "upload.txt",
                "raw": raw,
                "size_bytes": len(raw),
                "total_units": _upload_file_total_units(summarize),
            }
        )

    if not prepared_files:
        raise HTTPException(status_code=400, detail="Choose at least one non-empty file.")

    job = _create_upload_job(safe_collection, summarize, prepared_files)
    asyncio.create_task(process_upload_job(job["id"], safe_collection, summarize, prepared_files))
    return {"job": _build_upload_job_payload(job)}


@app.get("/api/upload/{job_id}")
async def upload_job_status(job_id: str) -> dict[str, Any]:
    job = state.upload_jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Upload job not found.")
    return {"job": _build_upload_job_payload(job)}


if __name__ == "__main__":
    uvicorn.run(app, host=settings.host, port=settings.port, reload=False)
