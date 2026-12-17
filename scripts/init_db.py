"""建表 + 建只读角色。用管理员连接执行 sql/schema.sql 与 sql/readonly.sql。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings


def _render_readonly_sql() -> str:
    template = (settings.root_dir / "sql" / "readonly.sql").read_text(encoding="utf-8")
    password = settings.pg_ro_password.replace("'", "''")
    return (
        template.replace("__READONLY_USER__", settings.pg_ro_user)
        .replace("__READONLY_PASSWORD__", password)
        .replace("__DATABASE__", settings.pg_database)
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="建表并创建只读角色")
    parser.add_argument("--skip-schema", action="store_true", help="已建表时跳过 DROP/CREATE")
    args = parser.parse_args()

    with psycopg.connect(settings.admin_conninfo, autocommit=True) as conn, conn.cursor() as cur:
        if not args.skip_schema:
            cur.execute((settings.root_dir / "sql" / "schema.sql").read_text(encoding="utf-8"))
            print("建表完成：9 张原始表")
        cur.execute(_render_readonly_sql())
        print(f"只读角色 {settings.pg_ro_user} 已就绪")

    with psycopg.connect(settings.ro_conninfo, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' ORDER BY table_name"
        )
        names = [row[0] for row in cur.fetchall()]
        print(f"只读账号可见 {len(names)} 张表：{', '.join(names)}")


if __name__ == "__main__":
    main()
