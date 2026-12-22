"""What the rest of the service needs from a chat model."""

from typing import Any, Protocol


class ChatModel(Protocol):
    """An OpenAI-compatible chat client, such as ``ScayleClient``.

    ``complete`` returns the assistant message (``content``, and ``tool_calls`` when
    the model calls tools).
    """

    async def complete(
        self, model: str, messages: list[dict[str, Any]], **kwargs: Any
    ) -> dict[str, Any]: ...

    async def list_models(self) -> list[str]: ...
