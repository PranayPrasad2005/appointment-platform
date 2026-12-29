"""The product has one name, spelled in one place per app, and the old name stays gone.

Reads the repository's files only: no database, no Redis."""
import re
import subprocess

import pytest

from app.email.render import render
from app.product import PRODUCT_NAME
from conftest import ROOT

# In two parts, so that this file does not contain the name it looks for.
OLD_NAME = re.compile("hour" + r"[\s._-]*" + "loom", re.IGNORECASE)
# History: the file, and how many lines of it may still say the old name.
ALLOWED = {"UNDERSTANDING.md": 1}

BACKEND_CONSTANT = "backend/app/product.py"
FRONTEND_CONSTANT = "frontend/src/lib/product.ts"


def repository_files() -> list[str]:
    """Every file Git tracks or would add, without the ignored ones (.env, node_modules)."""
    out = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT, capture_output=True, check=True,
    ).stdout.decode("utf-8")
    return sorted({name for name in out.split("\0") if name and (ROOT / name).is_file()})


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8", errors="replace")


def lines_with(pattern: re.Pattern, name: str) -> list[str]:
    text = read(name)
    numbers = sorted({text.count("\n", 0, match.start()) + 1 for match in pattern.finditer(text)})
    return [f"{name}:{number}" for number in numbers]


def test_the_search_sees_the_repository():
    assert {"README.md", "backend/app/main.py", "frontend/src/app/layout.tsx"} <= set(repository_files())
    for spelling in ("Hour" + "loom", "HOUR" + "LOOM", "hour" + "-loom", "Hour" + " Loom"):
        assert OLD_NAME.search(spelling), spelling


def test_the_old_name_does_not_return():
    files = repository_files()
    found = [name for name in files if OLD_NAME.search(name)]
    for name in files:
        lines = lines_with(OLD_NAME, name)
        if len(lines) > ALLOWED.get(name, 0):
            found += lines
    assert not found, f"the product is called {PRODUCT_NAME}; the old name is in: {found}"


def test_both_apps_have_the_same_name():
    constant = re.search(r'^export const PRODUCT_NAME = "([^"]+)";$', read(FRONTEND_CONSTANT), re.MULTILINE)
    assert constant and constant[1] == PRODUCT_NAME


def test_only_the_constants_spell_the_name():
    spelled = re.compile(re.escape(PRODUCT_NAME), re.IGNORECASE)
    code = [name for name in repository_files() if name.startswith(("backend/app/", "frontend/src/", "frontend/e2e/"))]
    found = [
        line for name in code if name not in (BACKEND_CONSTANT, FRONTEND_CONSTANT) for line in lines_with(spelled, name)
    ]
    assert not found, f"use PRODUCT_NAME, or $product_name in an email template: {found}"


@pytest.mark.parametrize("template, values", [
    ("verify_email", {"business_name": "Asha Salon", "verify_url": "http://x"}),
    ("reset_password", {"reset_url": "http://x"}),
    ("password_changed", {"report_url": "http://x"}),
])
def test_account_emails_say_the_name(template, values):
    out = render(template, values)
    assert PRODUCT_NAME in out.text and PRODUCT_NAME in out.html


def test_the_invitation_says_the_name_in_its_subject():
    out = render("invitation", {"business_name": "Asha Salon", "role": "staff", "accept_url": "http://x"})
    assert out.subject == f"You are invited to join a team on {PRODUCT_NAME}"
