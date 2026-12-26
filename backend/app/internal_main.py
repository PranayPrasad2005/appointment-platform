"""The internal API, for n8n only. Its own app, on its own port:

    uvicorn app.internal_main:app --host 127.0.0.1 --port 8001

The public API (main.py) does not contain these routes, so no mistake in the
reverse proxy can expose them, and they are in neither /docs nor the frontend's
generated types. In production this port is reachable only on the private
network: see "Keeping the internal API internal" in SETUP.md. The service
credential is the second lock, not the first.
"""
import logging

from fastapi import FastAPI, HTTPException
from sqlalchemy import text

from .automation.routes import router as automation_router
from .db import engine

# uvicorn sets up only its own loggers; ours must show every call.
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="Internal API", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(automation_router)


@app.get("/health/ready")
def ready() -> dict:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(status_code=503, detail="database unavailable")
    return {"status": "ready"}
