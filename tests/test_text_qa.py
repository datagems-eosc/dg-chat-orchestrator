from uuid import UUID

import pytest

from chat_orchestrator.agent.tools import AgentContext, TextQATool
from chat_orchestrator.clients import CddError
from chat_orchestrator.qa import TextQA
from chat_orchestrator.schemas import Chunk

from .conftest import FakeCdd, FakeLLM

pytestmark = pytest.mark.anyio

BRITANNICA = UUID("d84d1a2e-127d-4393-91d0-afb7e4fd9c68")
OTHER = UUID("129df81c-6200-41f2-b183-c7959b0e4e21")
QUESTION = "How did the 19th-century Encyclopaedia Britannica describe Larissa?"


class AnsweringLLM(FakeLLM):
    async def complete(self, model, messages, **kwargs) -> dict:
        await super().complete(model, messages, **kwargs)
        return {
            "role": "assistant",
            "content": '{"found": true, "answer": "A town of Thessaly [1].", "passages": [1]}',
        }


def chunk(content: str, dataset_id: UUID = BRITANNICA, similarity: float = 1.0) -> Chunk:
    return Chunk(content=content, dataset_id=dataset_id, object_id="f", similarity=similarity)


def context() -> AgentContext:
    return AgentContext(
        question="Which Greek city had the hottest day, and how did Britannica describe it?",
        dataset_ids=[OTHER, BRITANNICA],
        profiles={BRITANNICA: {"name": "19th century knowledge project"}},
        token="user-token",
    )


async def test_searches_for_the_question_and_answers_from_the_search():
    cdd = FakeCdd([chunk("LARISSA, a town of Greece, the chief place of Thessaly.")])
    llm = AnsweringLLM()
    tool = TextQATool(TextQA(llm, "m", cdd, top_k=7))

    result = await tool.run({"question": QUESTION, "dataset_id": str(BRITANNICA)}, context())

    assert cdd.searches == [
        {"query": QUESTION, "dataset_ids": [str(BRITANNICA)], "k": 7, "token": "user-token"}
    ]
    prompt = llm.calls[0]["messages"][1]["content"]
    assert "LARISSA" in prompt
    assert result.ok
    assert result.summary == "Answer found"
    assert result.output.found and result.output.answer in result.content
    assert [(p.number, p.text) for p in result.output.sources] == [
        (1, "LARISSA, a town of Greece, the chief place of Thessaly.")
    ]
    assert result.sources == ((BRITANNICA, "f"),)


async def test_passages_of_other_datasets_in_the_search_are_ignored():
    cdd = FakeCdd([chunk("A passage of another dataset.", dataset_id=OTHER)])
    llm = AnsweringLLM()
    tool = TextQATool(TextQA(llm, "m", cdd))

    result = await tool.run({"question": QUESTION, "dataset_id": str(BRITANNICA)}, context())

    assert result.ok
    assert "returned no passages" in result.content
    assert llm.calls == []


async def test_a_failed_search_is_reported_without_an_llm_call():
    cdd = FakeCdd()
    cdd.error = CddError("forbidden", status_code=403)
    llm = AnsweringLLM()
    tool = TextQATool(TextQA(llm, "m", cdd))

    result = await tool.run({"question": QUESTION, "dataset_id": str(BRITANNICA)}, context())

    assert not result.ok
    assert "not allowed" in result.content
    assert result.error == result.content
    assert llm.calls == []


async def test_only_datasets_of_the_question_can_be_searched():
    cdd = FakeCdd()
    tool = TextQATool(TextQA(AnsweringLLM(), "m", cdd))

    result = await tool.run(
        {"question": QUESTION, "dataset_id": "00000000-0000-0000-0000-000000000000"}, context()
    )

    assert not result.ok
    assert cdd.searches == []


class SearchPerQuery(FakeCdd):
    """Returns the passages listed for the first word of ``by_word`` found in the query."""

    def __init__(self, by_word: dict[str, list[Chunk]], failing: set[str] | None = None):
        super().__init__()
        self.by_word = by_word
        self.failing = failing or set()

    async def search(self, query, dataset_ids, k, token) -> list:
        self.searches.append({"query": query, "dataset_ids": dataset_ids, "k": k, "token": token})
        for word in self.failing:
            if word in query:
                raise CddError("unavailable", status_code=503)
        for word, chunks in self.by_word.items():
            if word in query:
                return chunks[:k]
        return []


def with_cities(cities: list[str], **columns) -> AgentContext:
    import pandas as pd

    ctx = context()
    ctx.results.add(pd.DataFrame({"city": cities, **columns}), 'tabular_qa: "hot cities"')
    return ctx


EACH = "How did the 19th-century Encyclopaedia Britannica describe {value}?"
OVERALL = "How did Britannica describe these cities?"


async def test_passages_sets_how_many_passages_are_asked_for():
    cdd = FakeCdd([chunk("LARISSA, a town of Greece.")])
    tool = TextQATool(TextQA(AnsweringLLM(), "m", cdd))

    await tool.run(
        {"question": QUESTION, "dataset_id": str(BRITANNICA), "passages": 100}, context()
    )
    refused = await tool.run(
        {"question": QUESTION, "dataset_id": str(BRITANNICA), "passages": 500}, context()
    )

    assert cdd.searches[0]["k"] == 100
    assert not refused.ok and "from 1 to 100" in refused.content
    assert len(cdd.searches) == 1


async def test_search_each_searches_once_per_value_and_answers_once():
    larissa = Chunk(content="LARISSA, a town of Thessaly.", dataset_id=BRITANNICA, object_id="a")
    volos = Chunk(content="VOLO, a port of Thessaly.", dataset_id=BRITANNICA, object_id="b")
    both = Chunk(
        content="LARISSA and VOLO are joined by rail.", dataset_id=BRITANNICA, object_id="c"
    )
    cdd = SearchPerQuery({"Larissa": [larissa, both], "Volos": [volos, both]})
    llm = AnsweringLLM()
    tool = TextQATool(TextQA(llm, "m", cdd))
    ctx = with_cities(["Larissa", "Volos", "Larissa"])

    result = await tool.run(
        {
            "question": OVERALL,
            "dataset_id": str(BRITANNICA),
            "inputs": ["r1"],
            "search_each": EACH,
        },
        ctx,
    )

    assert [s["query"] for s in cdd.searches] == [
        EACH.replace("{value}", "Larissa"),
        EACH.replace("{value}", "Volos"),
    ]
    assert {s["k"] for s in cdd.searches} == {3}
    assert len(llm.calls) == 1
    prompt = llm.calls[0]["messages"][1]["content"]
    assert prompt.count("joined by rail") == 1  # found twice, used once
    assert "found when searching for: Larissa, Volos" in prompt
    assert prompt.rstrip().endswith(f"Question: {OVERALL}")
    assert result.ok
    assert result.summary == "Answer found"


async def test_search_each_is_refused_for_too_many_values():
    cdd = SearchPerQuery({})
    tool = TextQATool(TextQA(AnsweringLLM(), "m", cdd))
    ctx = with_cities([f"City {n}" for n in range(11)])

    result = await tool.run(
        {"question": OVERALL, "dataset_id": str(BRITANNICA), "inputs": ["r1"], "search_each": EACH},
        ctx,
    )

    assert not result.ok
    assert "more than 10 values" in result.content and "general question" in result.content
    assert cdd.searches == []


async def test_search_each_needs_the_placeholder_and_one_value_column():
    cdd = SearchPerQuery({})
    tool = TextQATool(TextQA(AnsweringLLM(), "m", cdd))
    ctx = with_cities(["Larissa"], country=["Greece"])
    arguments = {"question": OVERALL, "dataset_id": str(BRITANNICA), "inputs": ["r1"]}

    no_placeholder = await tool.run({**arguments, "search_each": "Describe the city."}, ctx)
    no_column = await tool.run({**arguments, "search_each": EACH}, ctx)
    with_column = await tool.run({**arguments, "search_each": EACH, "value_column": "city"}, ctx)

    assert not no_placeholder.ok and "{value}" in no_placeholder.content
    assert not no_column.ok and "value_column" in no_column.content
    assert [s["query"] for s in cdd.searches] == [EACH.replace("{value}", "Larissa")]
    assert with_column.ok


async def test_search_each_goes_on_when_some_searches_fail():
    larissa = Chunk(content="LARISSA, a town of Thessaly.", dataset_id=BRITANNICA, object_id="a")
    cdd = SearchPerQuery({"Larissa": [larissa]}, failing={"Volos"})
    llm = AnsweringLLM()
    tool = TextQATool(TextQA(llm, "m", cdd))

    result = await tool.run(
        {"question": OVERALL, "dataset_id": str(BRITANNICA), "inputs": ["r1"], "search_each": EACH},
        with_cities(["Larissa", "Volos"]),
    )

    assert result.ok
    assert result.summary == "Answer found, 1 of 2 searches failed"
    assert "The searches for Volos failed." in llm.calls[0]["messages"][1]["content"]


def table_profile(name: str, files: list[tuple[str, str, str]]) -> dict:
    """A profile with the given (id, file name, format) files, none with columns."""
    return {
        "name": name,
        "distribution": [
            {"@type": "cr:FileObject", "@id": fid, "name": fname, "encodingFormat": fmt}
            for fid, fname, fmt in files
        ],
    }


async def test_a_dataset_with_only_tables_is_refused_without_searching():
    cdd = FakeCdd([chunk("a row")])
    llm = AnsweringLLM()
    tool = TextQATool(TextQA(llm, "m", cdd))
    ctx = context()
    ctx.profiles[OTHER] = table_profile(
        "Weather", [("t1", "cities.csv", "text/csv"), ("t2", "stations.csv", "text/csv")]
    )

    result = await tool.run({"question": QUESTION, "dataset_id": str(OTHER)}, ctx)

    assert not result.ok
    assert result.error == "This dataset has only tables, so its text cannot be searched."
    assert "text_qa is not valid for Weather: it has only tables" in result.content
    assert "use tabular_qa" in result.content.lower() and "t1 (cities.csv)" in result.content
    assert cdd.searches == [] and llm.calls == []


async def test_a_dataset_with_tables_and_text_is_searched():
    cdd = FakeCdd([chunk("LARISSA, a town of Greece.")])
    tool = TextQATool(TextQA(AnsweringLLM(), "m", cdd))
    ctx = context()
    ctx.profiles[BRITANNICA] = table_profile(
        "Mixed", [("t1", "cities.csv", "text/csv"), ("d1", "articles.pdf", "application/pdf")]
    )

    result = await tool.run({"question": QUESTION, "dataset_id": str(BRITANNICA)}, ctx)

    assert result.ok and len(cdd.searches) == 1


async def test_a_json_file_without_columns_counts_as_text():
    cdd = FakeCdd([chunk("LARISSA, a town of Greece.")])
    tool = TextQATool(TextQA(AnsweringLLM(), "m", cdd))
    ctx = context()
    ctx.profiles[BRITANNICA] = table_profile(
        "Britannica", [("j1", "kp_editions.json", "application/json")]
    )

    result = await tool.run({"question": QUESTION, "dataset_id": str(BRITANNICA)}, ctx)

    assert result.ok and len(cdd.searches) == 1
