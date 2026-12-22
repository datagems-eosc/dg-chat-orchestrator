"""The generated SQL runs behind two guards: ``check_select`` refuses anything but one
plain SELECT, and the workspace connection is read-only with file access off and the
configuration locked. Each guard is tested on its own."""

import duckdb
import pytest

from chat_orchestrator.qa import CodeRefused, TableStore
from chat_orchestrator.qa.tabular import executor
from chat_orchestrator.qa.tabular.executor import check_select, execute_sql, run_select

from .conftest import STATIONS_FILE, WEATHER, weather_profile, write_weather_files

pytestmark = pytest.mark.anyio


@pytest.fixture
def connection():
    with duckdb.connect() as c:
        c.execute("CREATE TABLE t AS SELECT * FROM range(5) AS r(n)")
        yield c


@pytest.fixture
async def workspace(tmp_path):
    write_weather_files(tmp_path / "data")
    store = TableStore(tmp_path / "data", tmp_path / "cache")
    return await store.session().open(WEATHER, weather_profile(), [STATIONS_FILE])


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM t",
        "WITH x AS (SELECT n FROM t) SELECT * FROM x",
        "SELECT * FROM unnest([1, 2])",
        "SELECT * FROM range(3)",
    ],
)
def test_plain_selects_are_accepted(connection, sql):
    check_select(connection, sql)


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        ("DELETE FROM t", "not DELETE"),
        ("INSERT INTO t VALUES (9)", "not INSERT"),
        ("UPDATE t SET n = 0", "not UPDATE"),
        ("CREATE TABLE u (a INT)", "not CREATE"),
        ("DROP TABLE t", "not DROP"),
        ("ATTACH 'other.db' AS other", "not ATTACH"),
        ("COPY t TO 'out.csv'", "not COPY"),
        ("SET threads = 1", "not SET"),
        ("PRAGMA database_list", "not PRAGMA"),
        ("SELECT 1; DELETE FROM t", "expected one statement, got 2"),
        ("SELECT * FROM read_csv('/etc/hosts')", "not allowed: read_csv"),
        ("SELECT * FROM read_text('/etc/hosts')", "not allowed: read_text"),
        ("SELECT * FROM query('SELECT 1')", "not allowed: query"),
        ("SELECT * FROM duckdb_databases()", "not allowed: duckdb_databases"),
        ("SELECT getenv('HOME')", "not allowed: getenv"),
        ("SELECT current_setting('threads')", "not allowed: current_setting"),
        ("SELEC 1", "does not parse"),
    ],
)
def test_everything_else_is_refused(connection, sql, reason):
    with pytest.raises(CodeRefused, match=reason):
        check_select(connection, sql)


def test_run_select_says_when_rows_were_cut(connection):
    columns, rows, cut = run_select(connection, "SELECT n FROM t ORDER BY n", max_rows=3)

    assert columns == ["n"]
    assert rows == [(0,), (1,), (2,)]
    assert cut


async def test_execute_sql_returns_the_rows(workspace):
    frame, cut = await execute_sql(
        workspace, "SELECT city, count(*) AS n FROM stations GROUP BY 1 ORDER BY 1"
    )

    assert frame.to_dict("records") == [{"city": "ATHENS", "n": 2}, {"city": "PATRAS", "n": 1}]
    assert not cut


async def test_execute_sql_refuses_before_running(workspace):
    with pytest.raises(CodeRefused):
        await execute_sql(workspace, "DELETE FROM stations")


async def test_naming_a_file_passes_the_check_but_the_connection_cannot_read_it(
    workspace, tmp_path
):
    secret = tmp_path / "secret.csv"
    secret.write_text("a\n1\n")
    sql = f"SELECT * FROM '{secret}'"
    with duckdb.connect() as plain:
        check_select(plain, sql)  # a replacement scan, not a function call

    with pytest.raises(duckdb.PermissionException):
        await execute_sql(workspace, sql)


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO files.main.\"stations\" VALUES ('ST9', 'X')",
        "ATTACH '{tmp}/other.db' AS other",
        "COPY stations TO '{tmp}/out.csv'",
        "SET enable_external_access = true",
        "SELECT * FROM read_csv('{tmp}/x.csv')",
    ],
)
async def test_the_workspace_connection_is_read_only_and_locked(workspace, tmp_path, sql):
    connection = workspace.connect()
    try:
        with pytest.raises(duckdb.Error):
            connection.execute(sql.format(tmp=tmp_path))
    finally:
        connection.close()


async def test_a_slow_query_is_interrupted(workspace, monkeypatch):
    monkeypatch.setattr(executor, "SQL_TIMEOUT", 0.2)

    with pytest.raises(TimeoutError, match="longer than 0.2 s"):
        await execute_sql(workspace, "SELECT count(*) FROM range(1000000000000) a")
