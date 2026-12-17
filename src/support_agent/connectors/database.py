import re
from collections.abc import Callable, Mapping
from typing import Any

from ..tools import STRING, Tool, params
from .base import ConnectorError, number, setting

SUMMARY = "Read-only SQL on a Postgres database (a read replica, ideally)"
REQUIRED = ("DATABASE_URL",)
DEFAULT_HIDDEN = r"password|passwd|secret|token|api_?key|ssn|tax_?id|card|cvv|iban|email|phone|address|birth"
MAX_CHARS = 60_000
BLOCKED_FUNCTIONS = {
    "pg_sleep", "pg_sleep_for", "pg_sleep_until", "dblink", "dblink_exec", "dblink_connect", "pg_read_file",
    "pg_read_binary_file", "pg_ls_dir", "pg_stat_file", "lo_import", "lo_export", "lo_get", "lo_put",
    "set_config", "nextval", "setval", "pg_terminate_backend", "pg_cancel_backend", "pg_reload_conf",
    "pg_advisory_lock", "pg_advisory_xact_lock", "pg_try_advisory_lock", "txid_current", "pg_notify",
    "query_to_xml", "pg_logical_emit_message",
}  # fmt: skip


def gate(sql: str, hidden: re.Pattern[str]) -> None:
    """Allow exactly one plain SELECT (WITH and UNION included). The database role must still be read-only:
    this check is a second wall, not the only one."""
    import sqlglot
    from sqlglot import exp
    from sqlglot.errors import ParseError

    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except ParseError as exc:
        raise ConnectorError(f"Could not parse the SQL: {str(exc).splitlines()[0]}") from exc
    if len(statements) != 1:
        raise ConnectorError("Send exactly one statement.")
    root = statements[0]
    if not isinstance(root, exp.Select | exp.Union | exp.Intersect | exp.Except):
        raise ConnectorError("Only SELECT queries are allowed.")
    forbidden = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter, exp.Command,
                 exp.Into, exp.Lock, exp.Set, exp.Transaction, exp.Commit, exp.Rollback, exp.Copy)  # fmt: skip
    for node in root.walk():
        if isinstance(node, forbidden):
            raise ConnectorError(f"{node.key.upper()} is not allowed; only plain reads.")
        if isinstance(node, exp.Func):
            name = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
            if name in BLOCKED_FUNCTIONS or name.startswith(("dblink", "pg_advisory", "lo_")):
                raise ConnectorError(f"The function {name} is not allowed.")
        if isinstance(node, exp.Column) and hidden.search(node.name):
            raise ConnectorError(f"The column {node.name} holds personal or secret data and is hidden.")


def jsonable(value: Any) -> Any:
    return value if value is None or isinstance(value, bool | int | float | str) else str(value)


class Database:
    def __init__(self, url: str, max_rows: int, timeout_ms: int, hidden: re.Pattern[str], connect: Callable):
        self.url = url
        self.max_rows = max_rows
        self.timeout_ms = timeout_ms
        self.hidden = hidden
        self.connect = connect

    def query(self, sql: str, args: tuple = ()) -> dict[str, Any]:
        conn = self.connect(self.url, connect_timeout=10, application_name="support-agent", autocommit=False)
        try:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute(f"SET LOCAL statement_timeout = {int(self.timeout_ms)}")
                cur.execute(f"SET LOCAL lock_timeout = {int(self.timeout_ms)}")
                cur.execute(sql, args or None)
                columns = [d.name for d in cur.description or []]
                rows = cur.fetchmany(self.max_rows + 1)
        finally:
            conn.rollback()
            conn.close()
        masked = [i for i, c in enumerate(columns) if self.hidden.search(c)]
        out = [[("[hidden]" if i in masked else jsonable(v)) for i, v in enumerate(row)] for row in rows]
        result = {"columns": columns, "rows": out[: self.max_rows], "truncated": len(out) > self.max_rows}
        while len(str(result["rows"])) > MAX_CHARS and result["rows"]:
            result["rows"] = result["rows"][: len(result["rows"]) // 2]
            result["truncated"] = True
        return result

    def run_sql(self, sql: str) -> dict[str, Any]:
        gate(sql, self.hidden)
        return self.query(sql)

    def list_tables(self, schema: str = "public") -> dict[str, Any]:
        return self.query(
            "select table_name, table_type from information_schema.tables where table_schema = %s order by 1",
            (schema,),
        )

    def describe_table(self, table: str, schema: str = "public") -> dict[str, Any]:
        return self.query(
            "select column_name, data_type, is_nullable from information_schema.columns "
            "where table_schema = %s and table_name = %s order by ordinal_position",
            (schema, table),
        )


def build(env: Mapping[str, str], connect: Callable | None = None) -> list[Tool]:
    url = setting(env, "DATABASE_URL")
    if not url.startswith(("postgres://", "postgresql://")):
        raise ConnectorError("DATABASE_URL must be a postgres:// or postgresql:// URL")
    if connect is None:
        import psycopg

        connect = psycopg.connect
    hidden = re.compile(setting(env, "DATABASE_HIDDEN_COLUMNS", DEFAULT_HIDDEN), re.I)
    db = Database(url, number(env, "DATABASE_MAX_ROWS", 200), number(env, "DATABASE_TIMEOUT_MS", 5000), hidden, connect)
    return [
        Tool("db_list_tables", "Production database: list tables in a schema.", params(schema=STRING),
             db.list_tables, data=True),
        Tool("db_describe_table", "Production database: a table's columns and types. Look before you query.",
             params(("table",), table=STRING, schema=STRING), db.describe_table, data=True),
        Tool("db_run_sql",
             "Production database: run ONE read-only SELECT (WITH and UNION allowed) in a read-only transaction. "
             "Filter tightly and select only the columns you need; at most "
             f"{db.max_rows} rows come back. Personal and secret columns are hidden.",
             params(("sql",), sql=STRING), db.run_sql, data=True),
    ]  # fmt: skip
