from chat_orchestrator.agent.tools import tool_spec
from chat_orchestrator.main import create_app

from .conftest import FakeCdd, FakeDmm, FakeLLM, make_settings


def test_default_tools_have_unique_names():
    app = create_app(
        settings=make_settings(), llm=FakeLLM(), dmm=FakeDmm(), passage_search=FakeCdd()
    )
    names = [tool.name for tool in app.state.agent.tools]

    assert names == ["text_qa", "tabular_qa"]


def test_tool_specs_are_openai_functions():
    app = create_app(
        settings=make_settings(), llm=FakeLLM(), dmm=FakeDmm(), passage_search=FakeCdd()
    )
    for tool in app.state.agent.tools:
        spec = tool_spec(tool)

        assert spec["type"] == "function"
        assert spec["function"]["name"] == tool.name
        assert spec["function"]["parameters"]["type"] == "object"
        assert set(spec["function"]["parameters"]["required"]) <= set(
            spec["function"]["parameters"]["properties"]
        )
