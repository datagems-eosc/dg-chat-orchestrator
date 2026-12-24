"""text_qa: answers a question from one dataset's text, found by cross-dataset discovery.

Before the LLM is asked, cross-dataset discovery (CDD) is searched for exactly that
question, in that dataset only, with the caller's token. Only the passages this search
returns are used, not those sent with the request: those were found for the user's
whole question, before any step ran, so they rarely cover a step whose question
depends on an earlier result ("How did the Encyclopaedia Britannica describe Larissa?",
once a table step has found Larissa). The passages are numbered, labelled with their
dataset and source (file, title, page, date …), and given to the LLM, which must
answer from them only, cite them as [n], or say that they do not contain the answer.

How an earlier result is used depends on its size, which the agent sees:

- ``answer`` with ``values`` (a general question, for many values): one search for
  the general question ("Which cities are described as port cities?"); only the
  passages that mention one of the values are kept (``passages_mentioning``), and the
  LLM is told which values they mention. The agent can ask for more passages (up to
  CDD's 100), since only the passages this one search returns are checked.
- ``answer_each`` (for a few values, up to ``MAX_VALUE_SEARCHES``): one search per
  value, with the value written into the step's search question ("How did the
  encyclopaedia describe {value}?"). The searches run in parallel; their passages are
  merged without duplicates, each labelled with the value(s) it was found for, and the
  LLM answers the step's overall question once from all of them.

Either way the full list of values never passes through the agent.
"""

import asyncio
import dataclasses
import re
from pathlib import PurePosixPath
from typing import Any, Protocol
from uuid import UUID

from chat_orchestrator.clients.cdd import CddError
from chat_orchestrator.llm import ChatModel, ask, parse_json_object
from chat_orchestrator.qa.models import TextAnswer
from chat_orchestrator.qa.prompts import TEXT_QA_PROMPT
from chat_orchestrator.schemas import Chunk

MAX_PASSAGE_CHARS = 4000
MAX_TOTAL_CHARS = 40000
# Metadata that only repeats ids or locations already shown
_HIDDEN_METADATA = {"dataset_id", "file_object_id", "original_filename", "retrieved_by_query"}
_CITATION = re.compile(r"\[(\d+)\]")
# Shorter values (codes such as "IT") match ordinary words too often
MIN_VALUE_CHARS = 3
MAX_LISTED_MATCHES = 60
DEFAULT_TOP_K = 10
# Searching once per value: at most this many values, this many passages per search
MAX_VALUE_SEARCHES = 10
DEFAULT_TOP_K_PER_VALUE = 3
# Where the value goes in the search question of answer_each
VALUE_PLACEHOLDER = "{value}"
# Searches sent to CDD at the same time
SEARCH_CONCURRENCY = 5
# Metadata key added to each passage of answer_each, shown in its label
FOUND_FOR = "found when searching for"


class PassageSearch(Protocol):
    """Cross-dataset discovery's search (``CddClient``), or a stand-in in tests."""

    async def search(
        self, query: str, dataset_ids: list[str], k: int, token: str | None
    ) -> list[Chunk]: ...


def _source_label(chunk: Chunk, dataset_names: dict[UUID, str]) -> str:
    parts = [f"dataset: {dataset_names.get(chunk.dataset_id, str(chunk.dataset_id))}"]
    filename = chunk.metadata.get("original_filename")
    if isinstance(filename, str) and filename:
        parts.append(f"file: {PurePosixPath(filename).name}")
    for key, value in chunk.metadata.items():
        if key in _HIDDEN_METADATA or value in (None, "", [], {}):
            continue
        parts.append(f"{key}: {value}")
    return "; ".join(parts)


def _passage_text(chunk: Chunk) -> str:
    """The passage as the LLM reads it: on one line, cut at ``MAX_PASSAGE_CHARS``."""
    content = " ".join(chunk.content.split())
    return content if len(content) <= MAX_PASSAGE_CHARS else content[:MAX_PASSAGE_CHARS] + "…"


def _similarity(chunk: Chunk) -> float:
    return chunk.similarity if chunk.similarity is not None else 0.0


def number_passages(
    chunks: list[Chunk], dataset_names: dict[UUID, str], *, keep_order: bool = False
) -> tuple[str, list[Chunk]]:
    """The passages as numbered text for the prompt, most similar first (or in the given
    order), within the length budget; and the passages that made it in, in that order."""
    ordered = chunks if keep_order else sorted(chunks, key=_similarity, reverse=True)
    used: list[Chunk] = []
    blocks: list[str] = []
    total = 0
    for chunk in ordered:
        block = f"[{len(used) + 1}] ({_source_label(chunk, dataset_names)})\n{_passage_text(chunk)}"
        if used and total + len(block) > MAX_TOTAL_CHARS:
            break
        used.append(chunk)
        blocks.append(block)
        total += len(block)
    return "\n\n".join(blocks), used


def passages_mentioning(chunks: list[Chunk], values: list[str]) -> tuple[list[Chunk], list[str]]:
    """The passages whose text or title mentions one of the values, as a whole word and
    ignoring case; and the values they mention, in the order given."""
    usable = sorted({v for v in values if len(v) >= MIN_VALUE_CHARS}, key=len, reverse=True)
    if not usable:
        return [], []
    by_folded = {value.casefold(): value for value in usable}
    pattern = re.compile(
        r"(?<!\w)(" + "|".join(re.escape(v) for v in usable) + r")(?!\w)", re.IGNORECASE
    )
    kept: list[Chunk] = []
    mentioned: set[str] = set()
    for chunk in chunks:
        title = chunk.metadata.get("title")
        text = chunk.content + (f"\n{title}" if isinstance(title, str) else "")
        found = {by_folded.get(m.group(1).casefold(), m.group(1)) for m in pattern.finditer(text)}
        if found:
            kept.append(chunk)
            mentioned |= found
    order = {value: index for index, value in enumerate(values)}
    return kept, sorted(mentioned, key=lambda v: order.get(v, len(order)))


def _nothing_found(answer: str, **counts: int) -> TextAnswer:
    return TextAnswer(
        ok=True,
        found=False,
        content=f"Found in passages: no\nAnswer: {answer}",
        answer=answer[0].upper() + answer[1:],
        **counts,
    )


def _search_failed(name: str, exc: CddError) -> TextAnswer:
    reason = (
        "not allowed to search this dataset"
        if exc.status_code in (401, 403)
        else "the search is not available right now"
    )
    return TextAnswer(
        ok=False, found=False, content=f"The passage search in {name} failed: {reason}."
    )


class TextQA:
    def __init__(
        self,
        llm: ChatModel,
        model: str,
        search: PassageSearch,
        *,
        top_k: int = DEFAULT_TOP_K,
        top_k_per_value: int = DEFAULT_TOP_K_PER_VALUE,
        max_value_searches: int = MAX_VALUE_SEARCHES,
        max_tokens: int = 4096,
    ):
        self._llm = llm
        self._model = model
        self._search = search
        self._top_k = top_k
        self._top_k_per_value = top_k_per_value
        self.max_value_searches = max_value_searches
        self._max_tokens = max_tokens

    async def answer(
        self,
        question: str,
        dataset_id: UUID,
        dataset_names: dict[UUID, str],
        *,
        token: str | None = None,
        values: list[str] | None = None,
        values_from: str = "",
        top_k: int | None = None,
    ) -> TextAnswer:
        """Search ``dataset_id`` for ``question`` and answer it from the passages found.
        With ``values``, only passages mentioning one of them are used; ``values_from``
        names where the values came from, e.g. "r2". ``top_k`` is how many passages to
        ask the search for (default: the configured number)."""
        name = dataset_names.get(dataset_id, str(dataset_id))
        k = top_k or self._top_k
        try:
            hits = await self._search.search(question, [str(dataset_id)], k, token)
        except CddError as exc:
            return _search_failed(name, exc)
        selected = [c for c in hits if c.dataset_id == dataset_id]
        if not selected:
            return _nothing_found(f"the search in {name} returned no passages for this question.")
        searched = len(selected)
        note = ""
        if values is not None:
            selected, mentioned = passages_mentioning(selected, values)
            if not selected:
                return _nothing_found(
                    f"none of the {searched} passages mentions any of the {len(values)} values "
                    f"of {values_from or 'the inputs'}.",
                    passages_found=searched,
                )
            listed = ", ".join(mentioned[:MAX_LISTED_MATCHES])
            if len(mentioned) > MAX_LISTED_MATCHES:
                listed += f" … ({len(mentioned)} in all)"
            note = (
                f"These {len(selected)} of {searched} passages were chosen because they mention "
                f"values from {values_from or 'an earlier result'} ({len(values)} values in "
                f"all). The values they mention: {listed}.\n\n"
            )
        return await self._ask(question, selected, note, dataset_names, searched=searched)

    async def answer_each(
        self,
        question: str,
        search_question: str,
        values: list[str],
        dataset_id: UUID,
        dataset_names: dict[UUID, str],
        *,
        token: str | None = None,
        values_from: str = "",
        top_k: int | None = None,
    ) -> TextAnswer:
        """Search ``dataset_id`` once per value, with ``search_question``'s
        ``{value}`` replaced by it, and answer ``question`` once from all the passages
        found. ``top_k`` is the number of passages per search."""
        name = dataset_names.get(dataset_id, str(dataset_id))
        if not values:
            return TextAnswer(
                ok=False, found=False, content="There are no values to search for.", searches=0
            )
        if len(values) > self.max_value_searches:
            return TextAnswer(
                ok=False,
                found=False,
                content=f"Searching once per value is only for up to {self.max_value_searches} "
                f"values, not {len(values)}.",
                searches=0,
            )
        k = top_k or self._top_k_per_value
        limit = asyncio.Semaphore(SEARCH_CONCURRENCY)

        async def search(value: str) -> list[Chunk]:
            async with limit:
                query = search_question.replace(VALUE_PLACEHOLDER, value)
                return await self._search.search(query, [str(dataset_id)], k, token)

        outcomes = await asyncio.gather(*(search(v) for v in values), return_exceptions=True)

        merged: dict[tuple[str | None, str], Chunk] = {}
        found_for: dict[tuple[str | None, str], list[str]] = {}
        first_value: dict[tuple[str | None, str], int] = {}
        failed: list[str] = []
        empty: list[str] = []
        error: CddError | None = None
        for index, (value, outcome) in enumerate(zip(values, outcomes, strict=True)):
            if isinstance(outcome, CddError):
                failed.append(value)
                error = outcome
                continue
            if isinstance(outcome, BaseException):
                raise outcome
            hits = [c for c in outcome if c.dataset_id == dataset_id]
            if not hits:
                empty.append(value)
            for chunk in hits:
                key = (chunk.object_id, chunk.content)
                if key not in merged:
                    merged[key], found_for[key], first_value[key] = chunk, [], index
                elif _similarity(chunk) > _similarity(merged[key]):
                    merged[key] = chunk
                if value not in found_for[key]:
                    found_for[key].append(value)
        counts = {"searches": len(values), "failed_searches": len(failed)}
        if error is not None and len(failed) == len(values):
            return dataclasses.replace(_search_failed(name, error), **counts)
        if not merged:
            return _nothing_found(
                f"none of the {len(values)} searches in {name} returned passages.", **counts
            )
        ordered = sorted(merged, key=lambda key: (first_value[key], -_similarity(merged[key])))
        labelled = [
            merged[key].model_copy(
                update={"metadata": {**merged[key].metadata, FOUND_FOR: ", ".join(found_for[key])}}
            )
            for key in ordered
        ]
        note = (
            f"These {len(labelled)} passages were found by searching {name} once for each of "
            f"the {len(values)} values of {values_from or 'an earlier result'}, with the "
            f'question "{search_question}" ({VALUE_PLACEHOLDER} replaced by the value). Each '
            f"passage says which value(s) it was found for."
        )
        if failed:
            note += f" The searches for {', '.join(failed)} failed."
        if empty:
            note += f" The searches for {', '.join(empty)} returned no passages."
        answer = await self._ask(
            question,
            labelled,
            note + "\n\n",
            dataset_names,
            searched=len(labelled),
            keep_order=True,
        )
        return dataclasses.replace(answer, **counts)

    async def _ask(
        self,
        question: str,
        selected: list[Chunk],
        note: str,
        dataset_names: dict[UUID, str],
        *,
        searched: int,
        keep_order: bool = False,
    ) -> TextAnswer:
        """Ask the LLM to answer ``question`` from ``selected``; read its citations."""
        passages, used = number_passages(selected, dataset_names, keep_order=keep_order)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": TEXT_QA_PROMPT},
            {
                "role": "user",
                "content": f"{note}Passages:\n\n{passages}\n\nQuestion: {question}",
            },
        ]
        reply = await ask(self._llm, self._model, messages, max_tokens=self._max_tokens)

        parsed = parse_json_object(reply) or {}
        answer = str(parsed.get("answer") or reply).strip()
        found = bool(parsed.get("found", True))
        numbers = parsed.get("passages")
        if not isinstance(numbers, list):
            numbers = _CITATION.findall(answer)
        cited: list[Chunk] = []
        for number in numbers:
            try:
                index = int(number) - 1
            except (TypeError, ValueError):
                continue
            if 0 <= index < len(used) and used[index] not in cited:
                cited.append(used[index])

        sources = [f"[{used.index(c) + 1}] {_source_label(c, dataset_names)}" for c in cited]
        content = f"Found in passages: {'yes' if found else 'no'}\nAnswer: {answer}"
        if sources:
            content += "\nPassages used:\n" + "\n".join(sources)
        return TextAnswer(
            ok=True,
            found=found,
            content=content,
            answer=answer,
            cited=[(used.index(c) + 1, _passage_text(c)) for c in cited],
            sources=list(dict.fromkeys((c.dataset_id, c.object_id) for c in cited)),
            passages_found=searched,
        )
