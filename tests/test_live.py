"""Smoke tests against the real SCAYLE API and the dev DMM.

Run with `make test-live` (needs the VPN and the credentials in .env). The DMM test
also needs LIVE_DMM_TOKEN (a dev AAI access token with DMM's audience) and
LIVE_DATASET_ID.
"""

import json
import os

import pytest

from chat_orchestrator.agent.tools import TabularQATool, TextQATool, tool_spec
from chat_orchestrator.clients import DmmClient
from chat_orchestrator.config import Settings
from chat_orchestrator.llm import ScayleClient

pytestmark = [pytest.mark.live, pytest.mark.anyio]

needs_scayle = pytest.mark.skipif(not os.environ.get("SCAYLE_USERNAME"), reason="SCAYLE_* not set")


def scayle_client(settings: Settings) -> ScayleClient:
    return ScayleClient(
        settings.scayle_base_url,
        settings.scayle_username,
        settings.scayle_password,
        verify_ssl=settings.scayle_verify_ssl,
        timeout=settings.scayle_timeout,
    )


@needs_scayle
async def test_agent_model_is_listed():
    settings = Settings.from_env()
    llm = scayle_client(settings)
    try:
        models = await llm.list_models()
    finally:
        await llm.aclose()

    assert settings.agent_model in models


@needs_scayle
async def test_agent_model_calls_a_tool():
    """The answer agent depends on SCAYLE passing tools through to the model."""
    settings = Settings.from_env()
    llm = scayle_client(settings)
    messages = [
        {
            "role": "system",
            "content": "Answer questions about data by calling the tools. Never answer directly.",
        },
        {
            "role": "user",
            "content": (
                "What is the mean temperature in the table 'temps' (table id t-1) of dataset d-1?"
            ),
        },
    ]
    try:
        message = await llm.complete(
            settings.agent_model,
            messages,
            # The tools' descriptions and parameters, as the agent offers them
            tools=[tool_spec(TextQATool(None)), tool_spec(TabularQATool(None))],
            tool_choice="auto",
            max_tokens=4096,
        )
    finally:
        await llm.aclose()

    calls = message.get("tool_calls") or []
    assert calls, f"no tool call; the model answered: {message.get('content')!r}"
    assert calls[0]["function"]["name"] == "tabular_qa"
    arguments = json.loads(calls[0]["function"]["arguments"])
    assert arguments["tables"] == ["t-1"]


@pytest.mark.skipif(
    not (os.environ.get("LIVE_DMM_TOKEN") and os.environ.get("LIVE_DATASET_ID")),
    reason="LIVE_DMM_TOKEN / LIVE_DATASET_ID not set",
)
async def test_reads_a_profile_from_dmm():
    settings = Settings.from_env()
    dmm = DmmClient(settings.dmm_base_url, settings.dmm_verify_ssl, settings.dmm_timeout)
    try:
        profile = await dmm.get_dataset(
            os.environ["LIVE_DATASET_ID"],
            os.environ["LIVE_DMM_TOKEN"],
            profile_format=settings.dmm_profile_format,
        )
    finally:
        await dmm.aclose()

    assert profile
