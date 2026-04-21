import os
import sys
from dataclasses import dataclass
from pathlib import Path

APP_SOURCE_PATH = Path(__file__).resolve().parent
if str(APP_SOURCE_PATH) not in sys.path:
    sys.path.insert(0, str(APP_SOURCE_PATH))
if str(APP_SOURCE_PATH / "packages") not in sys.path:
    sys.path.insert(0, str(APP_SOURCE_PATH / "packages"))

from dotenv import load_dotenv


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_external_root() -> Path:
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return APP_SOURCE_PATH.parent


def get_bundle_root() -> Path:
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return get_external_root()


def get_base_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return APP_SOURCE_PATH


BASE_PATH = get_base_path()
PROJECT_ROOT = get_external_root()
BUNDLE_ROOT = get_bundle_root()
ENV_PATH = PROJECT_ROOT / "config" / ".env"

# Keep embedded Python packages importable when running from the local app folder.
if not is_frozen():
    sys.path.insert(0, str(APP_SOURCE_PATH / "packages"))

load_dotenv(ENV_PATH)


def resolve_path(raw_path: str, *, root: Path = PROJECT_ROOT) -> str:
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = root / candidate
    return str(candidate)


def resolve_static_path() -> str:
    configured = os.getenv("STATIC_PATH")
    if configured:
        return resolve_path(configured)
    if is_frozen():
        return str(BUNDLE_ROOT / "app" / "static")
    return resolve_path("app/static")


@dataclass(frozen=True)
class Settings:
    llama_cli_path: str
    llama_server_path: str
    chat_model_path: str
    embedding_model_path: str
    chat_context_length: int
    embedding_context_length: int
    chat_model_format: str
    host: str
    port: int
    chat_port: int
    embedding_port: int
    threads: int
    n_gpu_layers: str
    chroma_path: str
    db_path: str
    upload_path: str
    static_path: str
    max_upload_mb: int
    retrieval_top_k: int


settings = Settings(
    llama_cli_path=resolve_path(os.getenv("LLAMA_PATH", "bin/llama-cli.exe")),
    llama_server_path=resolve_path(os.getenv("LLAMA_SERVER_PATH", "bin/llama-server.exe")),
    chat_model_path=resolve_path(
        os.getenv("CHAT_MODEL_PATH")
        or os.getenv("MODEL_PATH", "models/Qwen3.5-0.8B-Q4_K_M.gguf")
    ),
    embedding_model_path=resolve_path(
        os.getenv("EMBEDDING_MODEL_PATH")
        or os.getenv("EMBED_MODEL_PATH", "models/Qwen3-Embedding-0.6B-Q8_0.gguf")
    ),
    chat_context_length=int(os.getenv("CHAT_CONTEXT_LENGTH", "0")),
    embedding_context_length=int(os.getenv("EMBEDDING_CONTEXT_LENGTH", "0")),
    chat_model_format=os.getenv("CHAT_MODEL_FORMAT", "qwen"),
    host=os.getenv("HOST", "127.0.0.1"),
    port=int(os.getenv("PORT", 8000)),
    chat_port=int(os.getenv("CHAT_PORT", 8080)),
    embedding_port=int(os.getenv("EMBEDDING_PORT", 8081)),
    threads=int(os.getenv("THREADS", "4")),
    n_gpu_layers=os.getenv("N_GPU_LAYERS", "0"),
    chroma_path=resolve_path(os.getenv("CHROMA_PATH", "data/chroma")),
    db_path=resolve_path(os.getenv("DB_PATH", "data/app.db")),
    upload_path=resolve_path(os.getenv("UPLOAD_PATH", "data/uploads")),
    static_path=resolve_static_path(),
    max_upload_mb=int(os.getenv("MAX_UPLOAD_MB", "20")),
    retrieval_top_k=int(os.getenv("RETRIEVAL_TOP_K", "5")),
)
