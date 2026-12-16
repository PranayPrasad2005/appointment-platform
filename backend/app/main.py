from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from .auth.routes import router as auth_router
from . import ratelimit
from .db import engine
from .ratelimit import RateLimited

app = FastAPI(title="Appointment Platform API", version="0.1.0")
app.include_router(auth_router)


@app.exception_handler(RateLimited)
def rate_limited(request: Request, exc: RateLimited) -> JSONResponse:
    return JSONResponse(
        {"detail": "too many attempts, try again later"},
        status_code=429,
        headers={"Retry-After": str(exc.retry_after)},
    )


@app.get("/health")
def health() -> dict:
    """Liveness: the process is up."""
    return {"status": "ok"}


@app.get("/health/ready")
def ready() -> dict:
    """Readiness: the database answers (else 503).

    Rate limiting fails open when Redis is down, so the API keeps serving, but
    it reports "degraded" here so monitoring notices the missing protection.
    """
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(status_code=503, detail="database unavailable")
    limits_ok = ratelimit.available()
    return {
        "status": "ready" if limits_ok else "degraded",
        "database": "ok",
        "rate_limiting": "ok" if limits_ok else "degraded",
    }
