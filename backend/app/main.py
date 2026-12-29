from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from . import access_log, ratelimit
from .auth.routes import router as auth_router
from .automation.unsubscribe_routes import router as unsubscribe_router
from .booking.customer_routes import router as customer_router
from .booking.errors import BookingError
from .booking.public_routes import router as public_booking_router
from .booking.routes import router as booking_router
from .booking.setup_routes import router as booking_setup_router
from .config import settings
from .db import engine
from .product import PRODUCT_NAME
from .ratelimit import RateLimited
from .team.routes import router as team_router

access_log.hide_tokens()

# The internal API for n8n is not here on purpose: see internal_main.py.
app = FastAPI(title=f"{PRODUCT_NAME} API", version="0.1.0")
# The web app runs on its own origin (localhost:3000 in development). Only the
# origins in settings may call with credentials, which the refresh cookie needs;
# any other site gets no CORS headers, so the browser hides the response from it.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
    expose_headers=["Retry-After"],  # the client shows "try again in N seconds" on 429 and 503
    max_age=600,
)
app.include_router(auth_router)
app.include_router(booking_setup_router)
app.include_router(customer_router)
app.include_router(booking_router)
app.include_router(public_booking_router)
app.include_router(team_router)
app.include_router(unsubscribe_router)


@app.exception_handler(BookingError)
def booking_error(request: Request, exc: BookingError) -> JSONResponse:
    """Every booking refusal: its status, a human message and a stable code the frontend can switch on."""
    return JSONResponse(
        {"detail": exc.detail, "code": exc.code, **exc.extra}, status_code=exc.status, headers=exc.headers or None
    )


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
