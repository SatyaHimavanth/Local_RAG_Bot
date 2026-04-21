import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

try:
    from .config import settings
except ImportError:
    from config import settings


class Database:
    def __init__(self, db_path: str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        return connection

    def init_db(self) -> None:
        with self.connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS chats (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    collection_name TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    chat_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    reasoning TEXT NOT NULL DEFAULT '',
                    usage_json TEXT NOT NULL DEFAULT '{}',
                    timings_json TEXT NOT NULL DEFAULT '{}',
                    citations_json TEXT NOT NULL DEFAULT '[]',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(chat_id) REFERENCES chats(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS uploads (
                    id TEXT PRIMARY KEY,
                    collection_name TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    saved_path TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    chunks INTEGER NOT NULL,
                    summary TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            self._ensure_column(connection, "chats", "rolling_summary", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(connection, "chats", "summary_message_count", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column(connection, "chats", "summary_token_estimate", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column(connection, "chats", "pinned_memory", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(connection, "messages", "metadata_json", "TEXT NOT NULL DEFAULT '{}'")
            self._ensure_column(connection, "uploads", "summary_short", "TEXT")
            self._ensure_column(connection, "uploads", "summary_detailed", "TEXT")
            self._ensure_column(connection, "uploads", "metadata_json", "TEXT NOT NULL DEFAULT '{}'")

    def _ensure_column(self, connection: sqlite3.Connection, table: str, column: str, definition: str) -> None:
        rows = connection.execute(f"PRAGMA table_info({table})").fetchall()
        existing = {row["name"] if isinstance(row, sqlite3.Row) else row[1] for row in rows}
        if column not in existing:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def list_chats(self) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT c.id, c.title, c.collection_name, c.created_at, c.updated_at,
                       c.rolling_summary, c.summary_message_count, c.summary_token_estimate, c.pinned_memory,
                       COUNT(m.id) AS message_count
                FROM chats c
                LEFT JOIN messages m ON m.chat_id = c.id
                GROUP BY c.id
                ORDER BY c.updated_at DESC, c.created_at DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def create_chat(self, title: str, collection_name: str) -> dict[str, Any]:
        chat_id = uuid.uuid4().hex
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO chats (id, title, collection_name)
                VALUES (?, ?, ?)
                """,
                (chat_id, title, collection_name),
            )
            row = connection.execute(
                """
                SELECT id, title, collection_name, created_at, updated_at,
                       rolling_summary, summary_message_count, summary_token_estimate, pinned_memory
                FROM chats WHERE id = ?
                """,
                (chat_id,),
            ).fetchone()
        return dict(row)

    def get_chat(self, chat_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT id, title, collection_name, created_at, updated_at,
                       rolling_summary, summary_message_count, summary_token_estimate, pinned_memory
                FROM chats WHERE id = ?
                """,
                (chat_id,),
            ).fetchone()
        return dict(row) if row else None

    def update_chat(
        self,
        chat_id: str,
        *,
        title: str | None = None,
        collection_name: str | None = None,
        pinned_memory: str | None = None,
    ) -> None:
        assignments: list[str] = []
        values: list[Any] = []
        if title is not None:
            assignments.append("title = ?")
            values.append(title)
        if collection_name is not None:
            assignments.append("collection_name = ?")
            values.append(collection_name)
        if pinned_memory is not None:
            assignments.append("pinned_memory = ?")
            values.append(pinned_memory)
        if not assignments:
            return
        assignments.append("updated_at = CURRENT_TIMESTAMP")
        values.append(chat_id)
        with self.connect() as connection:
            connection.execute(
                f"UPDATE chats SET {', '.join(assignments)} WHERE id = ?",
                values,
            )

    def update_chat_summary(
        self,
        chat_id: str,
        rolling_summary: str,
        summary_message_count: int,
        summary_token_estimate: int,
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE chats
                SET rolling_summary = ?, summary_message_count = ?, summary_token_estimate = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (rolling_summary, summary_message_count, summary_token_estimate, chat_id),
            )

    def delete_chat(self, chat_id: str) -> None:
        with self.connect() as connection:
            connection.execute("DELETE FROM chats WHERE id = ?", (chat_id,))

    def clear_chat_messages(self, chat_id: str) -> None:
        with self.connect() as connection:
            connection.execute("DELETE FROM messages WHERE chat_id = ?", (chat_id,))
            connection.execute(
                """
                UPDATE chats
                SET rolling_summary = '',
                    summary_message_count = 0,
                    summary_token_estimate = 0,
                    pinned_memory = pinned_memory,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (chat_id,),
            )

    def list_messages(self, chat_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT id, chat_id, role, content, reasoning, usage_json, timings_json, citations_json, metadata_json, created_at
                FROM messages
                WHERE chat_id = ?
                ORDER BY created_at ASC, rowid ASC
                """,
                (chat_id,),
            ).fetchall()
        messages: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["usage"] = json.loads(item.pop("usage_json"))
            item["timings"] = json.loads(item.pop("timings_json"))
            item["citations"] = json.loads(item.pop("citations_json"))
            item["metadata"] = json.loads(item.pop("metadata_json"))
            messages.append(item)
        return messages

    def search_chats(self, query: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT m.id as message_id, m.content, m.chat_id, c.title as chat_title, c.collection_name, 
                       (SELECT COUNT(*) FROM messages m2 WHERE m2.chat_id = c.id) as message_count
                FROM messages m
                JOIN chats c ON m.chat_id = c.id
                WHERE m.content LIKE ? OR c.title LIKE ?
                ORDER BY m.created_at DESC
                LIMIT 50
                """,
                (f"%{query}%", f"%{query}%")
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_message(self, message_id: str) -> None:
        with self.connect() as connection:
            connection.execute("DELETE FROM messages WHERE id = ?", (message_id,))

    def update_message(self, message_id: str, content: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "UPDATE messages SET content = ? WHERE id = ?",
                (content, message_id)
            )

    def add_message(
        self,
        chat_id: str,
        role: str,
        content: str,
        reasoning: str = "",
        usage: dict[str, Any] | None = None,
        timings: dict[str, Any] | None = None,
        citations: list[dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        message_id = uuid.uuid4().hex
        usage = usage or {}
        timings = timings or {}
        citations = citations or []
        metadata = metadata or {}
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO messages (id, chat_id, role, content, reasoning, usage_json, timings_json, citations_json, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    message_id,
                    chat_id,
                    role,
                    content,
                    reasoning,
                    json.dumps(usage),
                    json.dumps(timings),
                    json.dumps(citations),
                    json.dumps(metadata),
                ),
            )
            connection.execute(
                "UPDATE chats SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (chat_id,),
            )
            row = connection.execute(
                """
                SELECT id, chat_id, role, content, reasoning, usage_json, timings_json, citations_json, metadata_json, created_at
                FROM messages
                WHERE id = ?
                """,
                (message_id,),
            ).fetchone()
        item = dict(row)
        item["usage"] = json.loads(item.pop("usage_json"))
        item["timings"] = json.loads(item.pop("timings_json"))
        item["citations"] = json.loads(item.pop("citations_json"))
        item["metadata"] = json.loads(item.pop("metadata_json"))
        return item

    def count_messages(self, chat_id: str) -> int:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS count FROM messages WHERE chat_id = ?",
                (chat_id,),
            ).fetchone()
        return int(row["count"]) if row else 0

    def add_upload(
        self,
        collection_name: str,
        filename: str,
        saved_path: str,
        size_bytes: int,
        chunks: int,
        summary: str | None,
        summary_short: str | None = None,
        summary_detailed: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        upload_id = uuid.uuid4().hex
        metadata = metadata or {}
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO uploads (
                    id, collection_name, filename, saved_path, size_bytes, chunks,
                    summary, summary_short, summary_detailed, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    upload_id,
                    collection_name,
                    filename,
                    saved_path,
                    size_bytes,
                    chunks,
                    summary,
                    summary_short,
                    summary_detailed,
                    json.dumps(metadata),
                ),
            )
            row = connection.execute(
                """
                SELECT id, collection_name, filename, saved_path, size_bytes, chunks,
                       summary, summary_short, summary_detailed, metadata_json, created_at
                FROM uploads WHERE id = ?
                """,
                (upload_id,),
            ).fetchone()
        item = dict(row)
        item["metadata"] = json.loads(item.pop("metadata_json"))
        return item

    def list_collection_files(self, collection_name: str | None = None) -> list[dict[str, Any]]:
        query = """
            SELECT id, collection_name, filename, saved_path, size_bytes, chunks,
                   summary, summary_short, summary_detailed, metadata_json, created_at
            FROM uploads
        """
        values: list[Any] = []
        if collection_name:
            query += " WHERE collection_name = ?"
            values.append(collection_name)
        query += " ORDER BY created_at DESC"
        with self.connect() as connection:
            rows = connection.execute(query, values).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["metadata"] = json.loads(item.pop("metadata_json"))
            items.append(item)
        return items


db = Database(settings.db_path)
