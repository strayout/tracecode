from __future__ import annotations

from tracecode.config import Settings
from tracecode.storage.base import TraceRepository, validate_run_id
from tracecode.storage.sqlite_repo import SqliteTraceRepository


def create_repository(settings: Settings) -> TraceRepository:
    """Instantiate configured storage backend (auto prefers MySQL when configured & reachable)."""
    want = settings.storage_backend
    mysql_url = settings.mysql_url.strip()
    if want == "mysql" or (want == "auto" and mysql_url):
        if not mysql_url:
            raise ValueError("TRACECODE_MYSQL_URL is required when storage_backend='mysql'.")
        try:
            from tracecode.storage.mysql_repo import MysqlTraceRepository

            return MysqlTraceRepository(mysql_url, settings.runs_dir)
        except Exception:
            if want == "mysql":
                raise
    return SqliteTraceRepository(settings.db_path, settings.runs_dir)


__all__ = ["SqliteTraceRepository", "TraceRepository", "create_repository", "validate_run_id"]
