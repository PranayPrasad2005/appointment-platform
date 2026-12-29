"""Render a template into subject, plain text and HTML.

Templates live in app/email/templates as <name>.txt (first line "Subject: ...")
and <name>.html, with $placeholders. Values are HTML-escaped in the HTML part,
so a business called "<script>" cannot inject markup into an email.
Every template can use $product_name.
"""
import html
import pathlib
from dataclasses import dataclass
from string import Template

from ..product import PRODUCT_NAME

TEMPLATES = pathlib.Path(__file__).parent / "templates"


class TemplateError(Exception):
    """Unknown template or missing value: a bug, so the job is dead-lettered."""


@dataclass(frozen=True)
class Rendered:
    subject: str
    text: str
    html: str


def render(name: str, context: dict[str, str]) -> Rendered:
    if not name.replace("_", "").isalnum():
        raise TemplateError(f"bad template name {name!r}")
    try:
        text_source = (TEMPLATES / f"{name}.txt").read_text(encoding="utf-8")
        html_source = (TEMPLATES / f"{name}.html").read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise TemplateError(f"unknown template {name!r}") from exc

    context = {**context, "product_name": PRODUCT_NAME}
    first_line, _, body = text_source.partition("\n")
    if not first_line.startswith("Subject: "):
        raise TemplateError(f"{name}.txt must start with 'Subject: '")
    try:
        subject = Template(first_line.removeprefix("Subject: ")).substitute(context)
        text = Template(body.lstrip("\n")).substitute(context)
        escaped = {k: html.escape(str(v), quote=True) for k, v in context.items()}
        html_body = Template(html_source).substitute(escaped)
    except (KeyError, ValueError) as exc:
        raise TemplateError(f"template {name!r}: missing or bad value {exc}") from exc
    return Rendered(subject=subject, text=text, html=html_body)
