"""/unsubscribe: public, no login. The signed token says which business and mailbox (unsubscribe.py).

- check and confirm serve the web page: the token comes in the body, from the URL fragment.
- one-click is what mail apps call (RFC 8058): the token is in the query, the answer is a plain
  200, never a redirect. Mail providers send these for many people from a few addresses, so it
  has no per-IP limit; the limit is per token. GET there must not unsubscribe, because mail
  scanners open every link: it sends people to the page instead.
"""
from urllib.parse import quote

from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import PlainTextResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from .. import ratelimit
from ..config import settings
from ..db import tenant_session
from ..names import safe_business_name
from ..net import client_ip
from ..ratelimit import Limit
from . import unsubscribe

router = APIRouter(prefix="/unsubscribe", tags=["unsubscribe"])

PAGE_PER_IP = Limit("unsubscribe:page:ip", max=60, window=3600)
# Only completed ones count, so over the limit means: this token has already done its work.
ONE_CLICK_PER_TOKEN = Limit("unsubscribe:one-click:token", max=5, window=3600)

Token = Field(min_length=20, max_length=200)


class UnsubscribeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Token


class UnsubscribeOut(BaseModel):
    business_name: str


_INVALID = {400: {"description": "invalid_link: not a link from one of our emails"}}


@router.post("/check", responses=_INVALID)
def check(body: UnsubscribeIn, request: Request) -> UnsubscribeOut:
    """Which business a link is about. Changes nothing."""
    ratelimit.hit(PAGE_PER_IP, client_ip(request))
    subscription = unsubscribe.read_token(body.token)
    with tenant_session(subscription.tenant_id) as s:
        return UnsubscribeOut(business_name=safe_business_name(unsubscribe.business_name(s)))


@router.post("", responses=_INVALID)
def confirm(body: UnsubscribeIn, request: Request) -> UnsubscribeOut:
    """Stop this business's review and no-show emails to this address. Safe to repeat."""
    ratelimit.hit(PAGE_PER_IP, client_ip(request))
    subscription = unsubscribe.read_token(body.token)
    with tenant_session(subscription.tenant_id) as s:
        unsubscribe.record(s, subscription)
        return UnsubscribeOut(business_name=safe_business_name(unsubscribe.business_name(s)))


@router.post("/one-click", include_in_schema=False)
def one_click(t: str = Query(min_length=20, max_length=200)) -> PlainTextResponse:
    subscription = unsubscribe.read_token(t)
    try:
        ratelimit.check(ONE_CLICK_PER_TOKEN, t)
    except ratelimit.RateLimited:
        return PlainTextResponse("")
    with tenant_session(subscription.tenant_id) as s:
        unsubscribe.record(s, subscription)
    ratelimit.record(ONE_CLICK_PER_TOKEN, t)
    return PlainTextResponse("")


@router.get("/one-click", include_in_schema=False)
def one_click_page(t: str = Query(default="", max_length=200)) -> Response:
    return RedirectResponse(
        f"{settings.app_base_url}/unsubscribe#t={quote(t, safe='')}",
        status_code=status.HTTP_303_SEE_OTHER,
        headers={"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"},
    )
