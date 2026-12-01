import pytest

from chat_orchestrator.agent.tools import (
    AgentContext,
    ChunkQATool,
    TabularQATool,
    default_tools,
    tool_spec,
)

pytestmark = pytest.mark.anyio


def test_default_tools_have_unique_names():
    names = [tool.name for tool in default_tools()]

    assert names == ["chunk_qa", "tabular_qa"]


@pytest.mark.parametrize("tool", default_tools(), ids=lambda tool: tool.name)
def test_tool_spec_is_an_openai_function(tool):
    spec = tool_spec(tool)

    assert spec["type"] == "function"
    assert spec["function"]["name"] == tool.name
    assert spec["function"]["parameters"]["type"] == "object"
    assert set(spec["function"]["parameters"]["required"]) <= set(
        spec["function"]["parameters"]["properties"]
    )


@pytest.mark.parametrize("tool", [ChunkQATool(), TabularQATool()], ids=lambda tool: tool.name)
async def test_tools_are_not_implemented_yet(tool):
    context = AgentContext(question="q", dataset_ids=[], chunks=[], profiles={})

    with pytest.raises(NotImplementedError):
        await tool.run({"question": "q"}, context)
