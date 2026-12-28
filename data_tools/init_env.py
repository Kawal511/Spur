"""Create .env with random local passwords. Never overwrites an existing file."""

import re
import secrets
from pathlib import Path


def main() -> None:
    target = Path(".env")
    if target.exists():
        print(".env already exists; nothing changed")
        return
    template = Path(".env.example").read_text(encoding="utf-8")
    filled = re.sub(
        r"PASSWORD=$", lambda _: f"PASSWORD={secrets.token_hex(24)}", template, flags=re.M
    )
    target.write_text(filled, encoding="utf-8")
    print("Created .env with random passwords")


if __name__ == "__main__":
    main()
