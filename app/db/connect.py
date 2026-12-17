"""只读连接。三重约束：只读账号 + 只读事务 + statement_timeout。"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import psycopg

from ..config import settings


@contextmanager
def readonly_connection() -> Iterator[psycopg.Connection]:
    options = (
        f"-c statement_timeout={settings.statement_timeout_ms} "
        "-c idle_in_transaction_session_timeout=10000"
    )
    conn = psycopg.connect(settings.ro_conninfo, options=options, connect_timeout=5)
    try:
        conn.read_only = True
        yield conn
    finally:
        conn.close()
