"""数据浏览服务：表清单与只读查询（全部经 QueryExecutor / 连接工厂）。"""
from __future__ import annotations

from ..core.db import QueryExecutor

TABLES_SQL = ("SELECT table_name, column_name FROM information_schema.columns "
              "WHERE table_schema = 'main' ORDER BY table_name, ordinal_position")


def table_catalog(executor: QueryExecutor) -> list[dict]:
    """§5.8：`{tables:[{name, columns:[…]}]}`。"""
    result = executor.submit(TABLES_SQL)
    catalog: dict[str, list[str]] = {}
    for name, column in result["rows"]:
        catalog.setdefault(str(name), []).append(str(column))
    return [{"name": n, "columns": c} for n, c in sorted(catalog.items())]


def run_query(executor: QueryExecutor, sql: str) -> dict:
    return executor.submit(sql)
