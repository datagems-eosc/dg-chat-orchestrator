import asyncio

from fastapi import APIRouter, Request

from chat_orchestrator import __version__
from chat_orchestrator.clients import CddError, DmmError
from chat_orchestrator.llm import ScayleError
from chat_orchestrator.logging_setup import logger

router = APIRouter(prefix="/monitoring", tags=["Health"])

HEALTH_CHECK_TIMEOUT = 10.0


@router.get("/ready")
async def readiness() -> dict:
    """Readiness probe. Does not depend on SCAYLE, DMM or cross-dataset discovery, so
    that an outage of one does not take the pod out of the Service."""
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


async def _check_cdd(request: Request) -> dict:
    try:
        message = await asyncio.wait_for(
            request.app.state.passage_search.ping(), timeout=HEALTH_CHECK_TIMEOUT
        )
    except (CddError, TimeoutError) as exc:
        return {"status": "degraded", "message": f"Cross-dataset discovery unreachable: {exc!r}"}
    return {"status": "healthy", "message": message}


@router.get("/health-check")
async def check_health(request: Request) -> dict:
    """
    Report whether SCAYLE is reachable with the configured model listed, and whether
    DMM and cross-dataset discovery (the passage search of text_qa) answer.

    Always returns HTTP 200 from a live pod; a problem shows up as `status: degraded`.

    ```json
    {
        "status": "healthy",
        "version": "0.1.0",
        "scayle": {"status": "healthy", "model": "qwen3.8-flash-next", "model_available": true},
        "dmm": {"status": "healthy", "message": "API V1 is running (version: 0.4.7)"},
        "cdd": {"status": "healthy", "message": "CDD is running"}
    }
    ```
    """
    scayle, dmm, cdd = await asyncio.gather(
        _check_scayle(request), _check_dmm(request), _check_cdd(request)
    )
    healthy = all(part["status"] == "healthy" for part in (scayle, dmm, cdd))
    report = {
        "status": "healthy" if healthy else "degraded",
        "version": __version__,
        "scayle": scayle,
        "dmm": dmm,
        "cdd": cdd,
    }
    logger.info("Health check completed", report=report)
    return report
