from pathlib import Path

import duckdb
import pandas as pd
import pytest

from chat_orchestrator.profiles import DatabaseInfo
from chat_orchestrator.qa import DatabaseAccess, ResultStore, TableError, TableStore
from chat_orchestrator.qa.tabular.store import Source

from .conftest import DAILY_FILE, STATIONS_FILE, WEATHER, file_object, weather_profile
from .conftest import write_weather_files as write_files

pytestmark = pytest.mark.anyio


@pytest.fixture
def data_root(tmp_path) -> Path:
    root = tmp_path / "data"
    write_files(root)
    return root


@pytest.fixture
def store(tmp_path, data_root) -> TableStore:
    return TableStore(data_root, tmp_path / "cache")


async def test_open_names_and_describes_the_tables(store):
    workspace = await store.session().open(WEATHER, weather_profile(), [STATIONS_FILE, DAILY_FILE])

    assert workspace.dataset_name == "Weather stations"
    assert [t.name for t in workspace.tables] == ["stations", "daily"]
    assert [t.row_count for t in workspace.tables] == [3, 5]
    stations = workspace.tables[0].description
    assert stations.startswith('Table "stations" (3 rows) from file stations.csv. Columns:')
    assert "- \"city\" VARCHAR, 2 distinct values: 'ATHENS', 'PATRAS'" in stations
    assert '"t_max" DOUBLE, min 29.0, max 36.5' in workspace.tables[1].description
    assert workspace.databases == []


async def test_tables_can_be_named_by_file_name(store):
    workspace = await store.session().open(WEATHER, weather_profile(), ["daily.csv"])

    assert workspace.tables[0].table_id == DAILY_FILE


def snapshot(folder: Path) -> dict[str, tuple[int, int]]:
    return {str(p): (p.stat().st_size, p.stat().st_mtime_ns) for p in folder.rglob("*")}


async def test_a_session_builds_each_dataset_once_and_close_deletes_it(tmp_path, store, data_root):
    data_before = snapshot(data_root)
    tables = store.session()
    await tables.open(WEATHER, weather_profile(), [STATIONS_FILE])
    await tables.open(WEATHER, weather_profile(), [DAILY_FILE])
    folder = tables.folder
    assert folder is not None and folder.parent == tmp_path / "cache"
    assert len(list(folder.glob("*.duckdb"))) == 1

    tables.close()

    assert tables.folder is None and not folder.exists()
    assert list((tmp_path / "cache").iterdir()) == []
    # The data files (S3 in Kubernetes) are only read
    assert snapshot(data_root) == data_before
    with pytest.raises(TableError, match="already closed"):
        await tables.open(WEATHER, weather_profile(), [STATIONS_FILE])


async def test_each_session_reads_the_files_again(store, data_root):
    first = store.session()
    await first.open(WEATHER, weather_profile(), [STATIONS_FILE])
    (data_root / "dataset" / WEATHER / "stations.csv").write_text("station_id,city\nST1,X\n")
    second = store.session()

    workspace = await second.open(WEATHER, weather_profile(), [STATIONS_FILE])

    assert workspace.tables[0].row_count == 1
    assert first.folder != second.folder
    first.close()
    second.close()


@pytest.mark.parametrize(
    ("refs", "message"),
    [
        ([], "no tables were named"),
        (["nothing.csv"], "no table 'nothing.csv' in Weather stations. Tables: file-stations"),
        ([str(i) for i in range(13)], "at most 12 tables"),
    ],
)
async def test_bad_table_names_are_refused(store, refs, message):
    with pytest.raises(TableError, match=message):
        await store.session().open(WEATHER, weather_profile(), refs)


async def test_a_missing_file_is_reported(store, data_root):
    (data_root / "dataset" / WEATHER / "daily.csv").unlink()

    with pytest.raises(TableError, match="daily.csv is not available locally"):
        await store.session().open(WEATHER, weather_profile(), [DAILY_FILE])


async def test_files_above_the_size_limit_are_refused(tmp_path, data_root):
    store = TableStore(data_root, tmp_path / "cache", max_file_mb=0)

    with pytest.raises(TableError, match="above the 0 MB limit"):
        await store.session().open(WEATHER, weather_profile(), [STATIONS_FILE])


def test_locations_map_into_the_data_root(store, data_root):
    expected = data_root.resolve() / "dataset" / WEATHER / "a.csv"

    assert store.resolve(f"s3://dataset/{WEATHER}/a.csv") == expected
    assert store.resolve(f"/s3/dataset/{WEATHER}/a.csv") == expected


@pytest.mark.parametrize(
    ("url", "message"),
    [("s3://dataset/../../etc/passwd", "outside the data folder"), (None, "no location")],
)
def test_locations_outside_the_data_root_are_refused(store, url, message):
    with pytest.raises(TableError, match=message):
        store.resolve(url)


async def test_earlier_results_join_with_the_tables(store, tmp_path):
    workspace = await store.session().open(WEATHER, weather_profile(), [STATIONS_FILE])
    results = ResultStore(tmp_path / "results")
    r1 = results.add(pd.DataFrame({"city": ["PATRAS"]}), "a")
    try:
        connection = workspace.connect([r1])
        rows = connection.execute("SELECT station_id FROM stations JOIN r1 USING (city)").fetchall()
        connection.close()
    finally:
        results.close()

    assert rows == [("ST3",)]


async def test_results_of_different_requests_cannot_be_mixed(store, tmp_path):
    workspace = await store.session().open(WEATHER, weather_profile(), [STATIONS_FILE])
    first, second = ResultStore(tmp_path / "a"), ResultStore(tmp_path / "b")
    try:
        inputs = [
            first.add(pd.DataFrame({"n": [1]}), "a"),
            second.add(pd.DataFrame({"n": [2]}), "b"),
        ]
        with pytest.raises(TableError, match="different requests"):
            workspace.connect(inputs)
    finally:
        first.close()
        second.close()


# Databases


def database_profile(database_url: str = "postgresql://db.example:5433/ds_hotels") -> dict:
    return {
        "name": "Hotels",
        "distribution": [
            {"@type": "dg:DatabaseConnection", "@id": "db", "contentUrl": database_url},
            file_object(
                "table-hotels",
                "hotels",
                "ds_hotels.public.hotels",
                encoding="text/sql",
                containedIn={"@id": "db"},
            ),
        ],
        "recordSet": [],
    }


def test_postgres_is_attached_with_the_read_only_user(tmp_path):
    store = TableStore(tmp_path, tmp_path, databases=DatabaseAccess(user="reader", password="p'w"))
    database = DatabaseInfo("db", "ds_hotels", "postgresql://db.example:5433/ds_hotels")

    source = store.database_source(database, "ds_hotels")

    assert (source.kind, source.local, source.label) == ("postgres", False, "ds_hotels")
    for part in ("host='db.example'", "port='5433'", "dbname='ds_hotels'", "user='reader'"):
        assert part in source.target
    assert "password='p\\'w'" in source.target
    assert "default_transaction_read_only=on" in source.target
    assert "p'w" not in repr(source)  # the connection string is kept out of logs


@pytest.mark.parametrize(
    ("access", "url", "message"),
    [
        (DatabaseAccess(), "postgresql://db.example/ds_hotels", "no database user"),
        (DatabaseAccess(user="reader"), "mysql://db.example/x", "no usable PostgreSQL address"),
    ],
)
def test_databases_that_cannot_be_attached(tmp_path, access, url, message):
    store = TableStore(tmp_path, tmp_path, databases=access)

    with pytest.raises(TableError, match=message):
        store.database_source(DatabaseInfo("db", "ds_hotels", url), "ds_hotels")


class DuckDBFileStore(TableStore):
    """Attaches a DuckDB file instead of PostgreSQL, as a subclass may."""

    def __init__(self, *args, database_file: Path, **kwargs):
        super().__init__(*args, **kwargs)
        self.database_file = database_file

    def database_source(self, database: DatabaseInfo, alias: str) -> Source:
        return Source(alias, "duckdb", str(self.database_file), True, database.name)


async def test_database_tables_are_opened_through_database_source(tmp_path):
    database_file = tmp_path / "ds_hotels.duckdb"
    with duckdb.connect(str(database_file)) as connection:
        connection.execute("CREATE SCHEMA public")
        connection.execute("CREATE TABLE public.hotels AS SELECT 1 AS hotel_id, 5 AS stars")
    store = DuckDBFileStore(tmp_path, tmp_path / "cache", database_file=database_file)

    workspace = await store.session().open("hotels-id", database_profile(), ["table-hotels"])

    assert workspace.databases == ["ds_hotels"]
    assert workspace.tables[0].name == "hotels"
    connection = workspace.connect()
    assert connection.execute("SELECT stars FROM hotels").fetchall() == [(5,)]
    connection.close()
