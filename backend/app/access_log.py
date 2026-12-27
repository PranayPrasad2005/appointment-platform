"""Keep unsubscribe tokens out of uvicorn's access log.

One-click unsubscribing puts its token in the query string (?t=...), because the
mail provider posts to exactly the URL in the header. uvicorn logs the path with
its query, so a filter on its access logger blanks the value first.
"""
import logging
import re

_TOKEN = re.compile(r"([?&]t=)[^&\s]*")


class HideTokens(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(_TOKEN.sub(r"\1[hidden]", a) if isinstance(a, str) else a for a in record.args)
        return True


def hide_tokens() -> None:
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, HideTokens) for f in logger.filters):
        logger.addFilter(HideTokens())
