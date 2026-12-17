import json
import re

import pytest

from support_agent import connectors
from support_agent.connectors.base import ConnectorError
from support_agent.connectors.database import DEFAULT_HIDDEN, build, gate
from support_agent.tools import Toolbox

from .fake_github import FakeGitHub

HIDDEN = re.compile(DEFAULT_HIDDEN, re.I)


@pytest.mark.parametrize(
    "sql",
    [
        "select id, status from orders where id = 42",
        "with recent as (select id from orders limit 5) select * from recent",
        "select id from orders union select id from refunds",
        "select count(*), date_trunc('day', created_at) from orders group by 2",
    ],
)
def test_plain_reads_pass(sql):
    gate(sql, HIDDEN)


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        ("delete from orders", "Only SELECT"),
        ("select 1; delete from orders", "exactly one"),
        ("with gone as (delete from orders returning id) select * from gone", "not allowed"),
        ("select * into backup from orders", "not allowed"),
        ("select * from orders for update", "not allowed"),
        ("select pg_sleep(60)", "pg_sleep"),
        ("select * from dblink('host=x', 'select 1') as t(a int)", "dblink"),
        ("select nextval('orders_id_seq')", "nextval"),
        ("select set_config('role', 'admin', false)", "set_config"),
        ("select email from users", "hidden"),
        ("select id from users where lower(email) = 'a'", "hidden"),
        ("set role admin", "Only SELECT"),
        ("selec broken", "SELECT"),
    ],
)
def test_writes_tricks_and_hidden_columns_are_refused(sql, reason):
    with pytest.raises(ConnectorError, match=reason):
        gate(sql, HIDDEN)


class Cursor:
    def __init__(self, conn):
        self.conn = conn
        self.description = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, sql, args=None):
        self.conn.executed.append((sql, args))
        if not sql.startswith("SET"):
            self.description = [type("D", (), {"name": c})() for c in self.conn.columns]

    def fetchmany(self, n):
        return self.conn.rows[:n]


class Connection:
    def __init__(self, columns, rows):
        self.columns, self.rows = columns, rows
        self.executed, self.read_only, self.rolled_back, self.closed = [], False, False, False
        self.kwargs = {}

    def cursor(self):
        return Cursor(self)

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


def tools_for(conn, **env):
    def connect(url, **kwargs):
        conn.kwargs = kwargs
        return conn

    built = build({"DATABASE_URL": "postgresql://ro@replica/app", **env}, connect=connect)
    return {t.name: t for t in built}


def test_run_sql_is_read_only_time_limited_and_rolled_back():
    conn = Connection(["id", "status", "customer_email"], [(1, "stuck", "a@b.c"), (2, "paid", "d@e.f")])
    result = tools_for(conn)["db_run_sql"].fn(sql="select * from orders")
    assert conn.read_only and conn.rolled_back and conn.closed
    assert conn.executed[0][0] == "SET LOCAL statement_timeout = 5000"
    assert conn.kwargs["application_name"] == "support-agent"
    assert result == {
        "columns": ["id", "status", "customer_email"],
        "rows": [[1, "stuck", "[hidden]"], [2, "paid", "[hidden]"]],
        "truncated": False,
    }


def test_rows_are_capped():
    conn = Connection(["id"], [(i,) for i in range(10)])
    result = tools_for(conn, DATABASE_MAX_ROWS="3")["db_run_sql"].fn(sql="select id from orders")
    assert result["rows"] == [[0], [1], [2]] and result["truncated"]


def test_toolbox_masks_secrets_in_data_and_reports_gate_errors():
    conn = Connection(["note"], [("call me on +61 412 345 678, password=hunter22x",)])
    box = Toolbox(FakeGitHub().repo(), list(tools_for(conn).values()))
    rows = json.loads(box.call("db_run_sql", {"sql": "select note from orders"}))["rows"]
    assert rows == [["call me on [phone], password=[REDACTED]"]]
    assert "Only SELECT" in json.loads(box.call("db_run_sql", {"sql": "drop table orders"}))["error"]


def test_connectors_are_off_until_configured():
    tools, statuses = connectors.load({})
    database = next(s for s in statuses if s.name == "database")
    assert tools == [] and not database.enabled and database.missing == ("DATABASE_URL",)
    _, statuses = connectors.load({"DATABASE_URL": "mysql://x"})
    assert "postgres" in next(s for s in statuses if s.name == "database").error


def test_configured_connector_adds_its_tools():
    tools, statuses = connectors.load({"DATABASE_URL": "postgresql://ro@replica/app"})
    assert {t.name for t in tools} == {"db_list_tables", "db_describe_table", "db_run_sql"}
    assert next(s for s in statuses if s.name == "database").enabled
