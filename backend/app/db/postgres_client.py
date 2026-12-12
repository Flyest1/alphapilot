"""PostgREST-compatible query builder over a direct PostgreSQL connection.

SupabaseRepository and LedgerRepository were written against supabase-py's
``client.table(...)``/``client.rpc(...)`` builders. This module implements the
small subset of that interface they use, on top of psycopg, so the same
repository code runs against any PostgreSQL database reachable by a
``DATABASE_URL`` (for example Neon) without Supabase's HTTP API.

Results are serialized by PostgreSQL itself (``json_agg``/``to_json``), the
same way PostgREST builds its responses, so timestamps, numerics and JSON
columns reach callers in the shape they already expect.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from threading import RLock
from typing import Any

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_TYPE = re.compile(r"^[A-Za-z_][A-Za-z0-9_ ]*(\[\])?$")
_FILTER_OPS = {"eq": "=", "neq": "<>", "lt": "<", "lte": "<=", "gt": ">", "gte": ">="}


class PostgresAPIError(Exception):
    """Database error carrying the SQLSTATE as ``code`` like postgrest's APIError."""

    def __init__(self, message: str, code: str | None = None, details: str | None = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details


class PostgresConnectionError(ConnectionError):
    """Connection failure. ``sent`` is False when the statement never reached the server."""

    def __init__(self, message: str, *, sent: bool):
        super().__init__(message)
        self.sent = sent


@dataclass
class PostgresResponse:
    data: Any
    count: int | None = None


@dataclass
class _Request:
    http_method: str


def _ident(name: str) -> str:
    if not _IDENT.match(name):
        raise ValueError(f"Unsupported identifier: {name!r}")
    return f'"{name}"'


def _split_top_level(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for char in text:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        if char == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    if current:
        parts.append("".join(current).strip())
    return [part for part in parts if part]


def _filter_text(value: Any) -> str:
    # postgrest-py formats filter values with str(); keep the same spelling.
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


class PostgresClient:
    """Minimal supabase-py ``Client`` replacement backed by one psycopg connection."""

    def __init__(self, dsn: str, *, connect_timeout: int = 15) -> None:
        if not dsn:
            raise RuntimeError("DATABASE_URL is missing")
        self._dsn = dsn
        self._connect_timeout = connect_timeout
        self._conn: Any = None
        self._lock = RLock()
        self._columns: dict[str, dict[str, str]] = {}
        self._functions: dict[str, list[dict[str, Any]]] = {}

    # supabase-py compatible entry points -------------------------------------------------
    def table(self, name: str) -> "TableQuery":
        return TableQuery(self, name)

    def from_(self, name: str) -> "TableQuery":
        return self.table(name)

    def rpc(self, name: str, params: dict[str, Any] | None = None, get: bool = False) -> "RpcQuery":
        return RpcQuery(self, name, params or {}, get=get)

    # connection handling ----------------------------------------------------------------
    def _connect(self) -> Any:
        import psycopg

        try:
            # prepare_threshold=None keeps the client safe behind transaction poolers.
            return psycopg.connect(
                self._dsn,
                autocommit=True,
                prepare_threshold=None,
                connect_timeout=self._connect_timeout,
            )
        except psycopg.OperationalError as exc:
            raise PostgresConnectionError(str(exc), sent=False) from exc

    def fetch_value(self, sql: str, params: list[Any] | tuple[Any, ...] = ()) -> Any:
        import psycopg

        with self._lock:
            if self._conn is None or self._conn.closed:
                self._conn = self._connect()
            try:
                with self._conn.cursor() as cursor:
                    cursor.execute(sql, params)
                    row = cursor.fetchone()
                    return row[0] if row else None
            except psycopg.OperationalError as exc:
                broken = self._conn.closed or self._conn.broken
                if broken:
                    self._conn = None
                    raise PostgresConnectionError(str(exc), sent=True) from exc
                raise PostgresAPIError(str(exc), getattr(exc, "sqlstate", None)) from exc
            except psycopg.Error as exc:
                diag = getattr(exc, "diag", None)
                raise PostgresAPIError(
                    str(exc).strip(),
                    getattr(exc, "sqlstate", None),
                    getattr(diag, "message_detail", None),
                ) from exc

    def close(self) -> None:
        with self._lock:
            if self._conn is not None and not self._conn.closed:
                self._conn.close()
            self._conn = None

    # catalog lookups ---------------------------------------------------------------------
    def columns(self, table: str) -> dict[str, str]:
        if table not in self._columns:
            rows = self.fetch_value(
                """
                select coalesce(json_object_agg(a.attname, format_type(a.atttypid, a.atttypmod)),
                                '{}'::json)
                from pg_attribute a
                where a.attrelid = to_regclass(%s) and a.attnum > 0 and not a.attisdropped
                """,
                [f"public.{_ident(table)}"],
            )
            if not rows:
                raise PostgresAPIError(f'relation "public.{table}" does not exist', "42P01")
            self._columns[table] = dict(rows)
        return self._columns[table]

    def computed_field(self, table: str, name: str) -> bool:
        exists = self.fetch_value(
            """
            select exists(
              select 1 from pg_proc p join pg_namespace n on n.oid = p.pronamespace
              where n.nspname = 'public' and p.proname = %s and p.pronargs = 1
                and p.proargtypes[0] = to_regtype(%s)
            )
            """,
            [name, f"public.{_ident(table)}"],
        )
        return bool(exists)

    def functions(self, name: str) -> list[dict[str, Any]]:
        if name not in self._functions:
            rows = self.fetch_value(
                """
                select coalesce(json_agg(json_build_object(
                  'args', coalesce(p.proargnames[1:p.pronargs], array[]::text[]),
                  'types', (select coalesce(array_agg(format_type(t, null) order by i), '{}')
                            from unnest(p.proargtypes) with ordinality as u(t, i)),
                  'retset', p.proretset)), '[]'::json)
                from pg_proc p join pg_namespace n on n.oid = p.pronamespace
                where n.nspname = 'public' and p.proname = %s
                """,
                [name],
            )
            self._functions[name] = list(rows or [])
        return self._functions[name]


class _Filters:
    def __init__(self) -> None:
        self._filters: list[tuple[str, list[Any]]] = []

    def _column(self, name: str) -> str:
        return f"t.{_ident(name)}"

    def _cast(self, column: str) -> str:
        column_type = self.client.columns(self.table_name).get(column)  # type: ignore[attr-defined]
        if column_type is None:
            raise PostgresAPIError(f'column "{column}" does not exist', "42703")
        if not _TYPE.match(column_type):
            raise PostgresAPIError(f"unsupported column type {column_type}", "42804")
        return column_type

    def _condition(self, column: str, operator: str, value: Any) -> tuple[str, list[Any]]:
        if operator == "is":
            keyword = {"null": "null", "true": "true", "false": "false"}.get(str(value).lower())
            if keyword is None:
                raise ValueError(f"Unsupported is filter value: {value!r}")
            return f"{self._column(column)} is {keyword}", []
        if operator == "in":
            values = [_filter_text(item) for item in value]
            return (
                f"{self._column(column)} = any(%s::{self._cast(column)}[])",
                [values],
            )
        sql_operator = _FILTER_OPS.get(operator)
        if sql_operator is None:
            raise ValueError(f"Unsupported filter operator: {operator}")
        return (
            f"{self._column(column)} {sql_operator} %s::{self._cast(column)}",
            [_filter_text(value)],
        )

    def _add(self, column: str, operator: str, value: Any):
        self._filters.append(self._condition(column, operator, value))
        return self

    def eq(self, column: str, value: Any):
        return self._add(column, "eq", value)

    def neq(self, column: str, value: Any):
        return self._add(column, "neq", value)

    def lt(self, column: str, value: Any):
        return self._add(column, "lt", value)

    def lte(self, column: str, value: Any):
        return self._add(column, "lte", value)

    def gt(self, column: str, value: Any):
        return self._add(column, "gt", value)

    def gte(self, column: str, value: Any):
        return self._add(column, "gte", value)

    def in_(self, column: str, values: list[Any]):
        return self._add(column, "in", list(values))

    def is_(self, column: str, value: Any):
        return self._add(column, "is", value)

    def match(self, query: dict[str, Any]):
        for column, value in query.items():
            self.eq(column, value)
        return self

    def _parse_logic(self, expression: str, joiner: str) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        for part in _split_top_level(expression):
            nested = re.match(r"^(and|or)\((.*)\)$", part)
            if nested:
                sql, nested_params = self._parse_logic(nested.group(2), nested.group(1))
            else:
                column, operator, value = part.split(".", 2)
                sql, nested_params = self._condition(column, operator, value)
            clauses.append(f"({sql})")
            params.extend(nested_params)
        return f" {joiner} ".join(clauses), params

    def or_(self, filters: str):
        self._filters.append(self._parse_logic(filters, "or"))
        return self

    def _where(self) -> tuple[str, list[Any]]:
        if not self._filters:
            return "", []
        params: list[Any] = []
        for _, values in self._filters:
            params.extend(values)
        return " where " + " and ".join(f"({sql})" for sql, _ in self._filters), params


class TableQuery(_Filters):
    def __init__(self, client: PostgresClient, table_name: str) -> None:
        super().__init__()
        self.client = client
        self.table_name = table_name
        self.request = _Request("GET")
        self._action = "select"
        self._columns = "*"
        self._count = False
        self._head = False
        self._order: list[str] = []
        self._limit: int | None = None
        self._offset: int | None = None
        self._payload: Any = None
        self._on_conflict: str | None = None

    # actions ------------------------------------------------------------------------------
    def select(self, columns: str = "*", count: str | None = None, head: bool = False):
        self._columns = columns or "*"
        self._count = count is not None
        self._head = head
        return self

    def insert(self, data: dict[str, Any] | list[dict[str, Any]], **_: Any):
        self._action, self._payload, self.request = "insert", data, _Request("POST")
        return self

    def upsert(self, data: dict[str, Any] | list[dict[str, Any]], on_conflict: str = "", **_):
        self._action, self._payload, self.request = "upsert", data, _Request("POST")
        self._on_conflict = on_conflict
        return self

    def update(self, data: dict[str, Any], **_: Any):
        self._action, self._payload, self.request = "update", data, _Request("PATCH")
        return self

    def delete(self, **_: Any):
        self._action, self.request = "delete", _Request("DELETE")
        return self

    # modifiers ----------------------------------------------------------------------------
    def order(self, column: str, *, desc: bool = False, nullsfirst: bool | None = None, **_):
        clause = f"t.{_ident(column)} {'desc' if desc else 'asc'}"
        if nullsfirst is not None:
            clause += " nulls first" if nullsfirst else " nulls last"
        self._order.append(clause)
        return self

    def limit(self, size: int, **_: Any):
        self._limit = int(size)
        return self

    def range(self, start: int, end: int, **_: Any):
        self._offset = int(start)
        self._limit = int(end) - int(start) + 1
        return self

    # SQL ----------------------------------------------------------------------------------
    def _select_list(self) -> str:
        expressions = []
        columns = self.client.columns(self.table_name)
        for item in _split_top_level(self._columns):
            if item == "*":
                expressions.append("t.*")
                continue
            alias = None
            if ":" in item and "::" not in item.split(":", 1)[0] + ":":
                alias, item = item.split(":", 1)
            cast = None
            if "::" in item:
                item, cast = item.split("::", 1)
                if not _TYPE.match(cast):
                    raise ValueError(f"Unsupported cast: {cast}")
            parts = re.split(r"(->>|->)", item)
            base = parts[0]
            if base in columns:
                sql = f"t.{_ident(base)}"
            elif len(parts) == 1 and self.client.computed_field(self.table_name, base):
                sql = f"public.{_ident(base)}(t)"
            else:
                raise PostgresAPIError(f'column "{base}" does not exist', "42703")
            for arrow, key in zip(parts[1::2], parts[2::2]):
                if not _IDENT.match(key):
                    raise ValueError(f"Unsupported JSON path: {key!r}")
                sql += f"{arrow}'{key}'"
            if cast:
                sql = f"({sql})::{cast}"
            default_alias = parts[-1] if len(parts) > 1 else base
            expressions.append(f"{sql} as {_ident(alias or default_alias)}")
        return ", ".join(expressions)

    def _rows(self) -> list[dict[str, Any]]:
        rows = self._payload if isinstance(self._payload, list) else [self._payload]
        if not rows or not all(isinstance(row, dict) for row in rows):
            raise ValueError("insert/upsert/update payload must be an object or list of objects")
        return rows

    def _payload_columns(self, rows: list[dict[str, Any]]) -> list[str]:
        known = self.client.columns(self.table_name)
        names: list[str] = []
        for row in rows:
            for key in row:
                if key not in known:
                    raise PostgresAPIError(f'column "{key}" does not exist', "PGRST204")
                if key not in names:
                    names.append(key)
        return names

    def _build(self) -> tuple[str, list[Any]]:
        table = f"public.{_ident(self.table_name)}"
        where, params = self._where()
        aggregate = "select coalesce(json_agg(r), '[]'::json) from {source} r"
        if self._action == "select":
            if self._head and self._count:
                return f"select count(*) from {table} t{where}", params
            sql = f"select {self._select_list()} from {table} t{where}"
            if self._order:
                sql += " order by " + ", ".join(self._order)
            if self._limit is not None:
                sql += f" limit {self._limit}"
            if self._offset is not None:
                sql += f" offset {self._offset}"
            return aggregate.format(source=f"({sql})"), params
        if self._action in {"insert", "upsert"}:
            rows = self._rows()
            names = self._payload_columns(rows)
            column_list = ", ".join(_ident(name) for name in names)
            sql = (
                f"insert into {table} as t ({column_list}) select {column_list} "
                f"from json_populate_recordset(null::{table}, %s::json)"
            )
            if self._action == "upsert":
                conflict = [name.strip() for name in (self._on_conflict or "").split(",") if name]
                if not conflict:
                    raise ValueError("upsert requires on_conflict columns")
                updates = [name for name in names if name not in conflict]
                target = ", ".join(_ident(name) for name in conflict)
                if updates:
                    assignments = ", ".join(
                        f"{_ident(name)} = excluded.{_ident(name)}" for name in updates
                    )
                    sql += f" on conflict ({target}) do update set {assignments}"
                else:
                    sql += f" on conflict ({target}) do nothing"
            sql += " returning t.*"
            return f"with w as ({sql}) " + aggregate.format(source="w"), [json.dumps(rows)]
        if self._action == "update":
            row = self._rows()[0]
            names = self._payload_columns([row])
            assignments = ", ".join(f"{_ident(name)} = s.{_ident(name)}" for name in names)
            sql = (
                f"update {table} as t set {assignments} "
                f"from json_populate_record(null::{table}, %s::json) as s{where} returning t.*"
            )
            return f"with w as ({sql}) " + aggregate.format(source="w"), [
                json.dumps(row),
                *params,
            ]
        if self._action == "delete":
            sql = f"delete from {table} as t{where} returning t.*"
            return f"with w as ({sql}) " + aggregate.format(source="w"), params
        raise ValueError(f"Unsupported action: {self._action}")

    def execute(self) -> PostgresResponse:
        sql, params = self._build()
        value = self.client.fetch_value(sql, params)
        if self._action == "select" and self._head and self._count:
            return PostgresResponse(data=[], count=int(value or 0))
        rows = list(value or [])
        return PostgresResponse(data=rows, count=len(rows) if self._count else None)


class RpcQuery:
    def __init__(self, client: PostgresClient, name: str, params: dict[str, Any], *, get: bool):
        self.client = client
        self.name = name
        self.params = params
        self.request = _Request("GET" if get else "POST")

    def _signature(self) -> dict[str, Any]:
        wanted = set(self.params)
        for candidate in self.client.functions(self.name):
            if set(candidate["args"]) == wanted:
                return candidate
        raise PostgresAPIError(
            f"Could not find the function public.{self.name}({', '.join(sorted(wanted))})",
            "PGRST202",
        )

    def execute(self) -> PostgresResponse:
        signature = self._signature()
        arguments: list[str] = []
        values: list[Any] = []
        for name, arg_type in zip(signature["args"], signature["types"]):
            if not _TYPE.match(arg_type):
                raise PostgresAPIError(f"unsupported argument type {arg_type}", "42804")
            value = self.params[name]
            if value is None:
                arguments.append(f"{_ident(name)} => null::{arg_type}")
                continue
            if arg_type in {"json", "jsonb"} or arg_type.endswith("[]"):
                arguments.append(
                    f"{_ident(name)} => %s::{arg_type}"
                    if arg_type in {"json", "jsonb"}
                    else f"{_ident(name)} => array(select json_array_elements_text(%s::json))"
                    f"::{arg_type}"
                )
                values.append(json.dumps(value))
            else:
                arguments.append(f"{_ident(name)} => %s::{arg_type}")
                values.append(_filter_text(value))
        call = f"public.{_ident(self.name)}({', '.join(arguments)})"
        if signature["retset"]:
            sql = f"select coalesce(json_agg(r), '[]'::json) from {call} r"
        else:
            sql = f"select to_json({call})"
        return PostgresResponse(data=self.client.fetch_value(sql, values))


def create_operating_client(environ: Any = None) -> Any:
    """Client for operator scripts: DATABASE_URL first, Supabase service role otherwise."""
    import os

    env = os.environ if environ is None else environ
    dsn = (env.get("DATABASE_URL") or "").strip()
    if dsn:
        return PostgresClient(dsn)
    from supabase import create_client

    return create_client(env["SUPABASE_URL"], env["SUPABASE_SERVICE_ROLE_KEY"])


def database_endpoint_label(dsn: str) -> str:
    """First host label of a PostgreSQL URL without a pooler suffix (Neon endpoint id)."""
    from urllib.parse import urlparse

    host = urlparse(dsn).hostname or ""
    label = host.split(".", 1)[0]
    return label.removesuffix("-pooler")
