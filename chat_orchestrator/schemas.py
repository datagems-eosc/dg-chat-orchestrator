from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_QUESTION_LENGTH = 4000
MAX_DATASETS = 20
MAX_CHUNKS = 100
MAX_CHUNK_LENGTH = 20000

EXAMPLE_DATASET_ID = "9b25bc46-8bd3-4f7f-94b4-52dbc38c130f"


class Chunk(BaseModel):
    """A passage cross-dataset discovery found. Same fields as its search results."""

    model_config = ConfigDict(extra="ignore")

    content: str = Field(min_length=1, max_length=MAX_CHUNK_LENGTH)
    dataset_id: UUID
    object_id: str | None = Field(
        default=None, max_length=256, description="The FileObject or record the text is from."
    )
    similarity: float | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class AnswerRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "question": "What was the mean temperature in Athens in 2020?",
                    "dataset_ids": [EXAMPLE_DATASET_ID],
                },
                {
                    "question": "Which teaching methods does the course recommend?",
                    "dataset_ids": [EXAMPLE_DATASET_ID],
                    "chunks": [
                        {
                            "content": "Students work in pairs on worked examples...",
                            "dataset_id": EXAMPLE_DATASET_ID,
                            "object_id": "38d53b0e-c88f-4509-aeea-f9cfa189eab2",
                            "similarity": 0.82,
                        }
                    ],
                },
            ]
        }
    )

    question: str = Field(
        min_length=1, max_length=MAX_QUESTION_LENGTH, description="The user's question."
    )
    dataset_ids: list[UUID] = Field(
        min_length=1,
        max_length=MAX_DATASETS,
        description="Datasets cross-dataset discovery found for the question.",
    )
    chunks: list[Chunk] = Field(
        default_factory=list,
        max_length=MAX_CHUNKS,
        description="Passages cross-dataset discovery found, when it returned any.",
    )

    @field_validator("question")
    @classmethod
    def _strip_question(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("question must not be blank")
        return value

    @field_validator("dataset_ids")
    @classmethod
    def _dedupe(cls, value: list[UUID]) -> list[UUID]:
        return list(dict.fromkeys(value))


class StepStatus(StrEnum):
    OK = "ok"
    FAILED = "failed"


class AgentStep(BaseModel):
    """One thing the agent did: loading a profile, calling a tool, writing the answer."""

    action: str = Field(description="e.g. load_profile, chunk_qa, tabular_qa, final_answer")
    status: StepStatus
    dataset_id: UUID | None = None
    detail: str | None = Field(default=None, description="Short, user-safe explanation.")
    latency_ms: int


class Source(BaseModel):
    dataset_id: UUID
    name: str | None = None
    object_id: str | None = None


class AnswerResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "answer": "**Mock answer.** ...",
                    "sources": [{"dataset_id": EXAMPLE_DATASET_ID, "name": "Athens weather"}],
                    "steps": [
                        {
                            "action": "load_profile",
                            "status": "ok",
                            "dataset_id": EXAMPLE_DATASET_ID,
                            "latency_ms": 180,
                        }
                    ],
                    "mode": "mock",
                    "model": None,
                }
            ]
        }
    )

    answer: str = Field(description="The reply, in Markdown.")
    sources: list[Source] = Field(description="Datasets (and objects) the answer draws on.")
    steps: list[AgentStep] = Field(description="What the agent did, in order.")
    mode: str = Field(description="How the answer was produced. 'mock' for now.")
    model: str | None = Field(description="The LLM that wrote the answer; null for mocks.")
