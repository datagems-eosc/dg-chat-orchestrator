from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

MAX_QUESTION_LENGTH = 4000
MAX_DATASETS = 20
MAX_CHUNK_LENGTH = 20000

EXAMPLE_DATASET_ID = "9b25bc46-8bd3-4f7f-94b4-52dbc38c130f"


class Chunk(BaseModel):
    """A passage cross-dataset discovery found for a text_qa search. Same fields as
    its search results; internal, not part of the API."""

    model_config = ConfigDict(extra="ignore")

    content: str = Field(min_length=1, max_length=MAX_CHUNK_LENGTH)
    dataset_id: UUID
    object_id: str | None = Field(
        default=None, max_length=256, description="The FileObject or record the text is from."
    )
    similarity: float | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


# The API uses camelCase names, like the rest of the platform (dg-app-ui#421).
# Requests are validated by those names only; responses can also be built in code
# with the Python names.
_REQUEST_CONFIG = ConfigDict(alias_generator=to_camel, serialize_by_alias=True)
_RESPONSE_CONFIG = ConfigDict(
    alias_generator=to_camel, serialize_by_alias=True, validate_by_name=True
)


class AnswerRequest(BaseModel):
    model_config = ConfigDict(
        **_REQUEST_CONFIG,
        json_schema_extra={
            "examples": [
                {
                    "conversationId": "7d0c4f6e-2b1a-4c9e-9f3d-5a8e1c2b7d40",
                    "question": "What was the mean temperature in Athens in 2020?",
                    "datasetIds": [EXAMPLE_DATASET_ID],
                }
            ]
        },
    )

    conversation_id: UUID | None = Field(
        default=None,
        description="The chat this question belongs to, for the logs. The Gateway "
        "keeps the conversation.",
    )
    question: str = Field(
        min_length=1, max_length=MAX_QUESTION_LENGTH, description="The user's question."
    )
    dataset_ids: list[UUID] = Field(
        min_length=1,
        max_length=MAX_DATASETS,
        description="The datasets selected for this question.",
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
    """One thing the agent did: loading a profile, calling a tool, writing the answer.

    Internal: steps are logged, not returned.
    """

    action: str = Field(description="e.g. load_profile, plan, text_qa, tabular_qa, final_answer")
    status: StepStatus
    dataset_id: UUID | None = None
    detail: str | None = None
    latency_ms: int


# Response: the ``execution`` section (dg-feature-tracking#4, O3/O4)


class ExecutionStatus(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"


class ErrorInfo(BaseModel):
    """An error in the common error format (dg-feature-tracking#9)."""

    model_config = ConfigDict(extra="allow", serialize_by_alias=True, validate_by_name=True)

    status_code: int | None = Field(
        default=None,
        alias="statusCode",
        description="The HTTP status of the called service; only in `causes`.",
    )
    source: str = Field(description="The component that produced the error.")
    code: str | int = Field(description="Stable error code within the component.")
    visibility: Literal["user", "system"] = Field(
        description="`user`: the message may be shown as is; `system`: show a generic one."
    )
    message: str
    context: dict[str, Any] | None = None
    correlation_id: str | None = Field(default=None, alias="correlationId")
    causes: list[dict[str, Any]] | None = Field(
        default=None, description="Errors of the services called, the initial cause last."
    )


class MarkdownOutput(BaseModel):
    model_config = _RESPONSE_CONFIG

    id: str
    type: Literal["markdown"] = "markdown"
    data: str = Field(description="The answer, in Markdown, without raw HTML.")


class Execution(BaseModel):
    model_config = _RESPONSE_CONFIG

    status: ExecutionStatus = Field(
        description="`partial` when part of the input could not be used, e.g. a dataset "
        "that could not be read; the reasons are in `errors`."
    )
    outputs: list[MarkdownOutput]
    errors: list[ErrorInfo] = Field(
        default_factory=list, description="Problems that did not stop the answer."
    )


class AnswerResponse(BaseModel):
    model_config = ConfigDict(
        **_RESPONSE_CONFIG,
        json_schema_extra={
            "examples": [
                {
                    "conversationId": "7d0c4f6e-2b1a-4c9e-9f3d-5a8e1c2b7d40",
                    "execution": {
                        "status": "complete",
                        "outputs": [
                            {
                                "id": "answer",
                                "type": "markdown",
                                "data": "### Mean temperature in Athens, 2020\n\n...",
                            },
                        ],
                        "errors": [],
                    },
                }
            ]
        },
    )

    conversation_id: UUID | None = None
    execution: Execution
