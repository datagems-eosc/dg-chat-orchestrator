import pandas as pd
import pytest

from chat_orchestrator.qa import ResultError, ResultStore
from chat_orchestrator.qa.results import input_names


@pytest.fixture
def store(tmp_path):
    results = ResultStore(tmp_path / "results")
    yield results
    results.close()


def cities() -> pd.DataFrame:
    return pd.DataFrame({"city": ["ATHENS", "PATRAS", "ATHENS", None], "hot_days": [3, 1, 2, 0]})


def test_results_are_saved_under_consecutive_names(store):
    first = store.add(cities(), "from tabular_qa on stations")
    second = store.add(pd.DataFrame({"n": [1]}), "from tabular_qa on daily")

    assert (first.name, second.name) == ("r1", "r2")
    assert store.names == ["r1", "r2"]
    assert first.row_count == 4
    assert first.columns == [("city", "VARCHAR"), ("hot_days", "BIGINT")]
    assert store.path.exists()


def test_preview_and_description(store):
    result = store.add(cities(), "from tabular_qa on stations")

    preview = result.preview()
    assert preview.startswith(
        'Saved as r1: 4 rows. To use it in a later step, pass inputs: ["r1"].'
    )
    assert "| ATHENS | 3 |" in preview
    described = result.describe()
    assert described.startswith('"r1" (4 rows), from tabular_qa on stations. Columns:')
    assert '- "city" VARCHAR, e.g. ATHENS, PATRAS' in described


def test_an_empty_result_says_so(store):
    result = store.add(pd.DataFrame({"city": pd.Series([], dtype="object")}), "nothing")

    assert result.preview().endswith("The result has no rows.")


def test_large_results_are_cut_at_the_limit(tmp_path):
    store = ResultStore(tmp_path, max_rows=3)
    try:
        result = store.add(pd.DataFrame({"n": range(10)}), "many")
    finally:
        store.close()

    assert result.cut and result.row_count == 3
    assert "cut at the storage limit" in result.describe()


def test_repeated_column_names_are_made_unique(store):
    frame = pd.DataFrame([[1, 2]], columns=["n", "n"])

    assert [c for c, _ in store.add(frame, "join").columns] == ["n", "n_2"]


def test_text_values_are_distinct_and_in_the_result_order(store):
    result = store.add(cities(), "from tabular_qa on stations")

    assert result.text_columns == ["city"]
    assert result.text_values() == ["ATHENS", "PATRAS"]
    assert result.column_values(["hot_days"]) == ["3", "1", "2", "0"]


def test_get_returns_each_result_once_and_refuses_unknown_names(store):
    first = store.add(cities(), "a")

    assert store.get(["r1", " r1 "]) == [first]
    with pytest.raises(ResultError, match="there is no result 'r2'; saved results: r1"):
        store.get(["r2"])


def test_no_more_than_max_results(tmp_path):
    store = ResultStore(tmp_path, max_results=1)
    store.add(cities(), "a")
    try:
        with pytest.raises(ResultError, match="no more than 1 results"):
            store.add(cities(), "b")
    finally:
        store.close()


def test_close_deletes_the_results_database(tmp_path):
    store = ResultStore(tmp_path)
    store.add(cities(), "a")
    folder = store.path.parent

    store.close()

    assert not folder.exists()
    assert store.names == [] and store.path is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, []), ("", []), (["r1", "r2"], ["r1", "r2"]), ("r1, r3", ["r1", "r3"])],
)
def test_input_names(value, expected):
    assert input_names(value) == expected


@pytest.mark.parametrize("value", [["cities"], [1], {"r1": True}])
def test_input_names_refuses_what_is_not_a_result_name(value):
    with pytest.raises(ResultError):
        input_names(value)
