from fastapi import FastAPI, HTTPException
from sqlalchemy import text

from .db import engine

app = FastAPI(title="Appointment Platform API", version="0.1.0")


@app.get("/health")
def health() -> dict:
    """Liveness: the process is up."""
    return {"status": "ok"}


@app.get("/health/ready")
def ready() -> dict:
    """Readiness: the database answers."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(status_code=503, detail="database unavailable")
    return {"status": "ready"}
