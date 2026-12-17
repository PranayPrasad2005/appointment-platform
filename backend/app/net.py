"""Request details shared by routers.

client_ip moved here from auth/routes.py in Phase 3a, unchanged, because the
public booking routes rate-limit by IP with exactly the same rule.
"""
from fastapi import Request


def client_ip(request: Request) -> str:
    # Behind the reverse proxy this must be the real client: run uvicorn with
    # --proxy-headers and --forwarded-allow-ips set to the proxy's address.
    return request.client.host if request.client else "unknown"
