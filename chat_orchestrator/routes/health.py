import asyncio

from fastapi import APIRouter, Request

from chat_orchestrator import __version__
from chat_orchestrator.clients import DmmError
from chat_orchestrator.llm import ScayleError
from chat_orchestrator.logging_setup import logger

router = APIRouter(prefix="/monitoring", tags=["Health"])

HEALTH_CHECK_TIMEOUT = 10.0


@router.get("/ready")
async def readiness() -> dict:
    """Readiness probe. Does not depend on SCAYLE or DMM, so that an outage of either
    does not take the pod out of the Service."""
    return {"status": "ready"}


async def _check_scayle(request: Request) -> dict:
    model = request.app.state.settings.agent_model
    report = {"status": "healthy", "model": model, "model_available": True}
    try:
        models = await asyncio.wait_for(
            request.app.state.llm.list_models(), timeout=HEALTH_CHECK_TIMEOUT
        )
        if model not in models:
            report.update(
                status="degraded",
                model_available=False,
                message=f"Model {model!r} is not listed (ids are case sensitive)",
            )
    except (ScayleError, TimeoutError) as exc:
        report.update(
            status="degraded", model_available=False, message=f"SCAYLE unreachable: {exc!r}"
        )
    return report


async def _check_dmm(request: Request) -> dict:
    try:
        message = await asyncio.wait_for(request.app.state.dmm.ping(), timeout=HEALTH_CHECK_TIMEOUT)
    except (DmmError, TimeoutError) as exc:
        return {"status": "degraded", "message": f"DMM unreachable: {exc!r}"}
    return {"status": "healthy", "message": message}


@router.get("/health-check")
async def check_health(request: Request) -> dict:
    """
    Report whether SCAYLE is reachable with the configured model listed, and whether
    DMM answers.

    Always returns HTTP 200 from a live pod; a problem shows up as `status: degraded`.

    ```json
    {
        "status": "healthy",
        "version": "0.1.0",
        "scayle": {"status": "healthy", "model": "qwen3.8-flash-next", "model_available": true},
        "dmm": {"status": "healthy", "message": "API V1 is running (version: 0.4.7)"}
    }
    ```
    """
    scayle, dmm = await asyncio.gather(_check_scayle(request), _check_dmm(request))
    healthy = scayle["status"] == "healthy" and dmm["status"] == "healthy"
    report = {
        "status": "healthy" if healthy else "degraded",
        "version": __version__,
        "scayle": scayle,
        "dmm": dmm,
    }
    logger.info("Health check completed", report=report)
    return report
