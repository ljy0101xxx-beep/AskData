"""参数集中管理：所有可调项都从环境变量读，代码里不再散落魔法数字。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _env_str(key: str, default: str = "") -> str:
    return (os.getenv(key) or default).strip()


def _env_int(key: str, default: int) -> int:
    raw = _env_str(key)
    return int(raw) if raw else default


def _env_float(key: str, default: float) -> float:
    raw = _env_str(key)
    return float(raw) if raw else default


@dataclass(frozen=True)
class Settings:
    root_dir: Path = ROOT
    schema_path: Path = ROOT / "app" / "schema" / "schema.yaml"
    metrics_path: Path = ROOT / "app" / "schema" / "metrics.yaml"

    pg_host: str = _env_str("PG_HOST", "localhost")
    pg_port: int = _env_int("PG_PORT", 5432)
    pg_database: str = _env_str("PG_DATABASE", "olist")
    pg_admin_user: str = _env_str("PG_ADMIN_USER", "askdata")
    pg_admin_password: str = _env_str("PG_ADMIN_PASSWORD", "")
    pg_ro_user: str = _env_str("PG_RO_USER", "readonly_analyst")
    pg_ro_password: str = _env_str("PG_RO_PASSWORD", "")

    llm_provider: str = _env_str("LLM_PROVIDER", "deepseek")
    llm_base_url: str = _env_str("LLM_BASE_URL", "https://api.deepseek.com/v1")
    llm_api_key: str = _env_str("LLM_API_KEY", "")
    llm_model: str = _env_str("LLM_MODEL", "deepseek-chat")
    llm_temperature: float = _env_float("LLM_TEMPERATURE", 0.0)

    kaggle_api_token: str = _env_str("KAGGLE_API_TOKEN", "")

    embedding_base_url: str = _env_str(
        "EMBEDDING_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
    )
    embedding_api_key: str = _env_str("EMBEDDING_API_KEY", "")
    embedding_model: str = _env_str("EMBEDDING_MODEL", "text-embedding-v3")
    schema_index_dir: Path = ROOT / _env_str("SCHEMA_INDEX_DIR", "runs/schema_index")

    schema_mode: str = _env_str("SCHEMA_MODE", "full")
    schema_recall_top_k: int = _env_int("SCHEMA_RECALL_TOP_K", 5)
    max_repair_rounds: int = _env_int("MAX_REPAIR_ROUNDS", 2)
    max_llm_calls: int = _env_int("MAX_LLM_CALLS", 3)
    statement_timeout_ms: int = _env_int("STATEMENT_TIMEOUT_MS", 8000)
    row_limit: int = _env_int("ROW_LIMIT", 200)
    col_limit: int = _env_int("COL_LIMIT", 30)
    explain_cost_threshold: float = _env_float("EXPLAIN_COST_THRESHOLD", 50000)
    trace_dir: Path = ROOT / _env_str("TRACE_DIR", "runs/traces")

    @property
    def ro_conninfo(self) -> str:
        return self._conninfo(self.pg_ro_user, self.pg_ro_password)

    @property
    def admin_conninfo(self) -> str:
        return self._conninfo(self.pg_admin_user, self.pg_admin_password)

    def _conninfo(self, user: str, password: str) -> str:
        # psycopg 接受 key=value 形式；密码可能出现空格或引号，统一用单引号包裹并转义
        escaped = password.replace("\\", "\\\\").replace("'", "\\'")
        return (
            f"host={self.pg_host} port={self.pg_port} dbname={self.pg_database} "
            f"user={user} password='{escaped}'"
        )


settings = Settings()
