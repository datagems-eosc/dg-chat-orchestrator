import pytest

from chat_orchestrator.llm import ask, extract_code, parse_json_object, strip_thinking

from .conftest import ScriptedLLM

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("<think>reasoning</think>\nThe answer.", "The answer."),
        ("<THINK>a\nb</THINK> Done", "Done"),
        ("Start <think>ran out of tokens", "Start"),
        (None, ""),
    ],
)
def test_strip_thinking(text, expected):
    assert strip_thinking(text) == expected


def test_extract_code_prefers_the_asked_language():
    text = "Here:\n```python\nx = 1\n```\nand\n```sql\nSELECT 1\n```"

    assert extract_code(text, ("sql",)) == "SELECT 1"
    assert extract_code(text, ("duckdb",)) == "x = 1"  # else the first block
    assert extract_code("SELECT 2", ("sql",)) == "SELECT 2"  # no block: the text


@pytest.mark.parametrize(
    "text",
    [
        '{"found": true}',
        'Sure: ```json\n{"found": true}\n```',
        'The result is {"found": true} as asked.',
    ],
)
def test_parse_json_object(text):
    assert parse_json_object(text) == {"found": True}


@pytest.mark.parametrize("text", ["no json here", "[1, 2]", "{broken"])
def test_parse_json_object_without_an_object(text):
    assert parse_json_object(text) is None


async def test_ask_strips_reasoning_and_passes_enable_thinking_only_when_set():
    llm = ScriptedLLM(["<think>x</think>SELECT 1", "ok"])

    assert await ask(llm, "m", [], max_tokens=10, enable_thinking=False) == "SELECT 1"
    await ask(llm, "m", [], max_tokens=10)

    assert llm.calls[0]["enable_thinking"] is False
    assert "enable_thinking" not in llm.calls[1]
    assert llm.calls[1]["max_tokens"] == 10
