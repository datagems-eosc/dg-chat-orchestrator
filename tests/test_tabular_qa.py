from uuid import UUID

import pytest

from chat_orchestrator.agent.tools import AgentContext, TabularQATool
from chat_orchestrator.qa import ResultStore, TableStore, TabularQA

from .conftest import (
    DAILY_FILE,
    STATIONS_FILE,
    WEATHER,
    ScriptedLLM,
    sql_reply,
    weather_profile,
    write_weather_files,
)

pytestmark = pytest.mark.anyio

HOT_STATIONS = "SELECT station_id FROM daily WHERE t_max > 32 GROUP BY 1 ORDER BY 1"


@pytest.fixture
def store(tmp_path) -> TableStore:
    write_weather_files(tmp_path / "data")
    return TableStore(tmp_path / "data", tmp_path / "cache")


@pytest.fixture
def results(tmp_path):
    store = ResultStore(tmp_path / "results")
    yield store
    store.close()


async def ask(qa: TabularQA, results: ResultStore, question: str, tables, inputs=()):
    """One call in a session of its own, closed afterwards: the saved result outlives
    the tables it came from."""
    session = qa.session()
    try:
        return await qa.answer(
            question,
            WEATHER,
            weather_profile(),
            tables,
            tables=session,
            results=results,
            inputs=inputs,
        )
    finally:
        session.close()


async def test_the_answer_is_saved_as_a_named_result(store, results):
    llm = ScriptedLLM([sql_reply(HOT_STATIONS)])
    qa = TabularQA(llm, "m", store)

    answer = await ask(qa, results, "Which stations had a day above 32 °C?", [DAILY_FILE])

    assert answer.ok
    assert answer.sql == HOT_STATIONS
    assert answer.table_ids == [DAILY_FILE]
    assert answer.result.name == "r1"
    assert answer.result.head["station_id"].tolist() == ["ST1", "ST3"]
    assert answer.content.startswith("Dataset: Weather stations\nTables: daily (daily.csv, 5 rows)")
    assert f"```sql\n{HOT_STATIONS}\n```" in answer.content
    prompt = llm.calls[0]["messages"][1]["content"]
    assert 'Table "daily" (5 rows)' in prompt
    assert prompt.endswith("Question: Which stations had a day above 32 °C?")


async def test_shared_column_names_are_offered_as_join_keys(store, results):
    llm = ScriptedLLM([sql_reply("SELECT 1 AS n")])

    await ask(TabularQA(llm, "m", store), results, "q", [STATIONS_FILE, DAILY_FILE])

    prompt = llm.calls[0]["messages"][1]["content"]
    assert 'possible join keys): stations."station_id" = daily."station_id"' in prompt


@pytest.mark.parametrize(("thinking", "sent"), [(False, {"enable_thinking": False}), (True, {})])
async def test_reasoning_is_switched_off_only_when_asked(store, results, thinking, sent):
    llm = ScriptedLLM([sql_reply("SELECT 1 AS n")])

    await ask(TabularQA(llm, "m", store, thinking=thinking), results, "q", [DAILY_FILE])

    call = llm.calls[0]
    assert {k: call[k] for k in ("enable_thinking",) if k in call} == sent
    assert call["temperature"] == 0.0


async def test_a_failing_query_goes_back_to_the_model_once(store, results):
    llm = ScriptedLLM([sql_reply("SELECT no_such_column FROM daily"), sql_reply(HOT_STATIONS)])

    answer = await ask(TabularQA(llm, "m", store), results, "q", [DAILY_FILE])

    assert answer.ok and answer.sql == HOT_STATIONS
    retry = llm.calls[1]["messages"]
    assert retry[-2] == {
        "role": "assistant",
        "content": "```sql\nSELECT no_such_column FROM daily\n```",
    }
    assert retry[-1]["content"].startswith("That query failed: Binder Error")


async def test_a_refused_query_is_not_run_and_fails_after_the_retry(store, results):
    llm = ScriptedLLM([sql_reply("DELETE FROM daily"), sql_reply("DROP TABLE daily")])

    answer = await ask(TabularQA(llm, "m", store), results, "q", [DAILY_FILE])

    assert not answer.ok
    assert "only SELECT queries are allowed, not DROP" in answer.content
    assert results.names == []


async def test_a_reply_without_a_query(store, results):
    llm = ScriptedLLM(["", ""])

    answer = await ask(TabularQA(llm, "m", store), results, "q", [DAILY_FILE])

    assert not answer.ok and "the model wrote no query" in answer.content


async def test_earlier_results_are_used_as_tables(store, results):
    llm = ScriptedLLM(
        [
            sql_reply(HOT_STATIONS),
            sql_reply("SELECT city FROM stations WHERE station_id IN (SELECT station_id FROM r1)"),
        ]
    )
    qa = TabularQA(llm, "m", store)
    first = await ask(qa, results, "hot stations", [DAILY_FILE])

    second = await ask(qa, results, "their cities", [STATIONS_FILE], inputs=[first.result])

    assert second.result.name == "r2"
    assert sorted(second.result.head["city"]) == ["ATHENS", "PATRAS"]
    assert '"r1" (2 rows)' in llm.calls[1]["messages"][1]["content"]
    assert "Earlier results used: r1 (2 rows)" in second.content


async def test_unknown_tables_are_reported_without_an_llm_call(store, results):
    llm = ScriptedLLM([])

    answer = await ask(TabularQA(llm, "m", store), results, "q", ["nothing.csv"])

    assert not answer.ok and answer.content.startswith("Cannot use those tables: no table")


# The tool the agent calls


def context(results: ResultStore) -> AgentContext:
    return AgentContext(
        question="q",
        dataset_ids=[UUID(WEATHER)],
        profiles={UUID(WEATHER): weather_profile()},
        results=results,
    )


async def test_the_tool_reports_the_query_and_the_result_name(store, results):
    tool = TabularQATool(TabularQA(ScriptedLLM([sql_reply(HOT_STATIONS)]), "m", store))

    result = await tool.run(
        {"question": "hot stations", "dataset_id": WEATHER, "tables": [DAILY_FILE]},
        context(results),
    )

    assert result.ok
    assert result.summary == "2 rows"
    assert (result.output.result_name, result.output.sql) == ("r1", HOT_STATIONS)
    assert result.output.row_count == len(result.output.rows) == 2
    assert result.sources == ((UUID(WEATHER), DAILY_FILE),)


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"dataset_id": WEATHER, "tables": [DAILY_FILE]}, "The question argument is missing."),
        ({"question": "q", "dataset_id": WEATHER}, "The tables argument is missing."),
        ({"question": "q", "dataset_id": "nope", "tables": ["x"]}, "'nope' is not a dataset id"),
        (
            {
                "question": "q",
                "dataset_id": "00000000-0000-0000-0000-000000000000",
                "tables": ["x"],
            },
            "is not among the loaded datasets",
        ),
        (
            {"question": "q", "dataset_id": WEATHER, "tables": [DAILY_FILE], "inputs": ["r7"]},
            "Invalid inputs: there is no result 'r7'",
        ),
    ],
)
async def test_the_tool_refuses_bad_arguments(store, results, arguments, message):
    tool = TabularQATool(TabularQA(ScriptedLLM([]), "m", store))

    result = await tool.run(arguments, context(results))

    assert not result.ok and message in result.content


async def test_a_failed_query_shows_no_raw_error(store, results):
    llm = ScriptedLLM([sql_reply("SELECT nope FROM daily"), sql_reply("SELECT nope FROM daily")])

    result = await TabularQATool(TabularQA(llm, "m", store)).run(
        {"question": "q", "dataset_id": WEATHER, "tables": [DAILY_FILE]}, context(results)
    )

    assert not result.ok
    assert "Binder Error" in result.content  # the model needs it
    assert result.error == "No working query could be written for this question."
