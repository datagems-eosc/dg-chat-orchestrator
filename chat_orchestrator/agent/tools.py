"""The tools the answer agent will call. Interfaces only for now.

The agent (see ``agent.py``) will loop: ask the LLM what to do next, run the tool
it picks, add the result to the conversation, and stop when the LLM writes the
final answer or a step limit is reached. Tools are offered to the LLM in the
OpenAI function-calling format, which SCAYLE's API accepts.
"""

from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID

from chat_orchestrator.schemas import Chunk


@dataclass
class AgentContext:
    """What one request gives the agent to work with."""

    question: str
    dataset_ids: list[UUID]
    chunks: list[Chunk]
    profiles: dict[UUID, dict[str, Any]]
    token: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    content: str
    dataset_id: UUID | None = None
    object_id: str | None = None


class Tool(Protocol):
    name: str
    description: str
    parameters: dict[str, Any]

    async def run(self, arguments: dict[str, Any], context: AgentContext) -> ToolResult: ...


def tool_spec(tool: Tool) -> dict[str, Any]:
    """The tool in the OpenAI ``tools`` format."""
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters,
        },
    }


class ChunkQATool:
    """Answers a question from the passages cross-dataset discovery returned."""

    name = "chunk_qa"
    description = (
        "Answer a question using only the text passages found for this request. "
        "Returns the answer and the passages it relied on, or says the passages do not "
        "contain the answer."
    )
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": {
            "question": {"type": "string", "description": "The question to answer."},
            "dataset_id": {
                "type": "string",
                "description": "Only use passages of this dataset. Optional.",
            },
        },
        "required": ["question"],
        "additionalProperties": False,
    }

    async def run(self, arguments: dict[str, Any], context: AgentContext) -> ToolResult:
        raise NotImplementedError("chunk_qa is not implemented yet")


class TabularQATool:
    """Answers a question over one CSV or Excel file of a dataset."""

    name = "tabular_qa"
    description = (
        "Answer a specific question over one CSV or Excel file of a dataset, e.g. an "
        "aggregate, a filter or a lookup. Pick the file from the dataset's profile."
    )
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": {
            "question": {"type": "string", "description": "The question to answer."},
            "dataset_id": {"type": "string", "description": "The dataset the file belongs to."},
            "file_id": {
                "type": "string",
                "description": "The FileObject id of the CSV or Excel file, from the profile.",
            },
        },
        "required": ["question", "dataset_id", "file_id"],
        "additionalProperties": False,
    }

    async def run(self, arguments: dict[str, Any], context: AgentContext) -> ToolResult:
        raise NotImplementedError("tabular_qa is not implemented yet")


def default_tools() -> list[Tool]:
    return [ChunkQATool(), TabularQATool()]
