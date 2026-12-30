"""Save the description of the API. The website's types are generated from it."""

import json
from pathlib import Path

from spur.api.main import app

SAVED = Path("frontend/openapi.json")


def description() -> str:
    return json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"


if __name__ == "__main__":
    SAVED.write_text(description(), encoding="utf-8", newline="\n")
    print(f"Saved {SAVED}")
