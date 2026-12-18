"""Write the API's OpenAPI schema as JSON, for the frontend's generated types.

    python scripts/export_openapi.py ../frontend/openapi.json

Importing the app does not connect to PostgreSQL or Redis, so this runs
anywhere the Python dependencies are installed (locally and in CI). Keys keep
the app's order and the file ends with a newline, so the output is stable and
CI can compare it with the committed copy.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.main import app  # noqa: E402


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: python scripts/export_openapi.py <output.json>")
    out = Path(sys.argv[1])
    out.write_text(json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
