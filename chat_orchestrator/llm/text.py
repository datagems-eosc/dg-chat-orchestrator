"""Reading what the LLM wrote: reasoning blocks, fenced code and JSON."""

import json
import re
from typing import Any

from chat_orchestrator.llm.base import ChatModel

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_FENCE = re.compile(r"```([A-Za-z0-9_+-]*)[ \t]*\n(.*?)```", re.DOTALL)


def strip_thinking(text: str | None) -> str:
    """The text without a reasoning block (``<think>...</think>``) some models emit."""
    text = _THINK.sub("", text or "")
    # An unclosed block: the reasoning ran into the token limit
    if "<think>" in text:
        text = text.split("<think>", 1)[0]
    return text.strip()


def extract_code(text: str, languages: tuple[str, ...]) -> str:
    """The first fenced code block in one of ``languages``, any fenced block, or the text."""
    blocks = _FENCE.findall(text)
    for language, body in blocks:
        if language.lower() in languages:
            return body.strip()
    if blocks:
        return blocks[0][1].strip()
    return text.strip()


def parse_json_object(text: str) -> dict[str, Any] | None:
    """The JSON object in ``text``, also when it is fenced or surrounded by prose."""
    candidate = extract_code(text, ("json",))
    for source in (candidate, text):
        start, end = source.find("{"), source.rfind("}")
        if start == -1 or end <= start:
            continue
        try:
            value = json.loads(source[start : end + 1])
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None


async def ask(
    llm: ChatModel,
    model: str,
    messages: list[dict[str, Any]],
    *,
    max_tokens: int,
    enable_thinking: bool | None = None,
) -> str:
    """One completion without tools; returns the text without any reasoning block.
    ``enable_thinking=False`` asks the model to skip its reasoning; None leaves the
    model's default."""
    extra = {} if enable_thinking is None else {"enable_thinking": enable_thinking}
    message = await llm.complete(model, messages, temperature=0.0, max_tokens=max_tokens, **extra)
    return strip_thinking(message.get("content"))
