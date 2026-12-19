"""`GET /spike`: the memory report measured once at startup (mounted only when SPIKE_ENABLED)."""

from fastapi import APIRouter, HTTPException, Request

from supportops.spike.report import SpikeReport

router = APIRouter(tags=["spike"])


@router.get("/spike")
async def spike(request: Request) -> SpikeReport:
    """Return the cached report; no per-request work, so callers can't use it to load the box."""
    report: SpikeReport | None = getattr(request.app.state, "spike_report", None)
    if report is None:
        # Defensive only: the lifespan sets the report before the server accepts requests.
        raise HTTPException(status_code=503, detail="spike report not ready")
    return report
