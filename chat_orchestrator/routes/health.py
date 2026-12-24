import asyncio

from fastapi import APIRouter, Request

from chat_orchestrator import APP_COMMIT, APP_VERSION
from chat_orchestrator.clients import CddError, DmmError, IddError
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
        # The endpoint is public: the cause (hosts, upstream bodies) goes to the log only
        logger.warning("SCAYLE health check failed", error=repr(exc))
        report.update(
            status="degraded",
            model_available=False,
            message="SCAYLE is unreachable or rejected the request; see the service log",
        )
    return report


async def _check_dmm(request: Request) -> dict:
    try:
        message = await asyncio.wait_for(request.app.state.dmm.ping(), timeout=HEALTH_CHECK_TIMEOUT)
    except (DmmError, TimeoutError) as exc:
        logger.warning("DMM health check failed", error=repr(exc))
        return {"status": "degraded", "message": "DMM is unreachable; see the service log"}
    return {"status": "healthy", "message": message}


async def _check_cdd(request: Request) -> dict:
    try:
        message = await asyncio.wait_for(
            request.app.state.passage_search.ping(), timeout=HEALTH_CHECK_TIMEOUT
        )
    except (CddError, TimeoutError) as exc:
        logger.warning("Cross-dataset discovery health check failed", error=repr(exc))
        return {
            "status": "degraded",
            "message": "Cross-dataset discovery is unreachable; see the service log",
        }
    return {"status": "healthy", "message": message}


async def _check_idd(request: Request) -> dict | None:
    idd = request.app.state.idd
    if idd is None:
        return None
    try:
        message = await asyncio.wait_for(idd.ping(), timeout=HEALTH_CHECK_TIMEOUT)
    except (IddError, TimeoutError) as exc:
        logger.warning("In-dataset discovery health check failed", error=repr(exc))
        return {
            "status": "degraded",
            "message": "In-dataset discovery is unreachable; see the service log",
        }
    return {"status": "healthy", "message": message}


@router.get("/health-check")
async def check_health(request: Request) -> dict:
    """
    Report whether SCAYLE is reachable with the configured model listed, and whether
    DMM and cross-dataset discovery (the passage search of text_qa) answer. When
    `IDD_BASE_URL` is set, `idd` reports in-dataset discovery, which answers the
    questions on ERA5-Land alone.

    Always returns HTTP 200 from a live pod; a problem shows up as `status: degraded`.
    `version` is the release tag the image was built from, `commit` its commit (when known).

    ```json
    {
        "status": "healthy",
        "version": "v1.0.0",
        "commit": "0123abc...",
        "scayle": {"status": "healthy", "model": "qwen3.8-flash-next", "model_available": true},
        "dmm": {"status": "healthy", "message": "API V1 is running (version: 0.4.7)"},
        "cdd": {"status": "healthy", "message": "CDD is running"},
        "idd": {"status": "healthy", "message": "IDD is running (version: v1.9.0)"}
    }
    ```
    """
    scayle, dmm, cdd, idd = await asyncio.gather(
        _check_scayle(request), _check_dmm(request), _check_cdd(request), _check_idd(request)
    )
    parts = [part for part in (scayle, dmm, cdd, idd) if part is not None]
    healthy = all(part["status"] == "healthy" for part in parts)
    report: dict = {"status": "healthy" if healthy else "degraded", "version": APP_VERSION}
    if APP_COMMIT:
        report["commit"] = APP_COMMIT
    report.update(scayle=scayle, dmm=dmm, cdd=cdd)
    if idd is not None:
        report["idd"] = idd
    logger.info("Health check completed", report=report)
    return report
