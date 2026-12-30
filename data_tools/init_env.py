"""Create .env with random local passwords, or add settings that a newer version needs."""

import re
import secrets
from pathlib import Path

SETTING = re.compile(r"^(SPUR_\w+)=", re.M)


def fill_passwords(text: str) -> str:
    return re.sub(r"PASSWORD=$", lambda _: f"PASSWORD={secrets.token_hex(24)}", text, flags=re.M)


def main(folder: Path = Path()) -> None:
    """Existing values are never changed. Missing lines are added at the end."""
    target = folder / ".env"
    template = (folder / ".env.example").read_text(encoding="utf-8")
    if not target.exists():
        target.write_text(fill_passwords(template), encoding="utf-8")
        print("Created .env with random passwords")
        return
    current = target.read_text(encoding="utf-8")
    known = set(SETTING.findall(current))
    missing = [
        line
        for line in template.splitlines()
        if (found := SETTING.match(line)) and found[1] not in known
    ]
    if not missing:
        print(".env already has every setting; nothing changed")
        return
    end = "" if current.endswith("\n") else "\n"
    added = fill_passwords("\n".join(missing) + "\n")
    with target.open("a", encoding="utf-8") as file:
        file.write(end + added)
    names = ", ".join(line.split("=")[0] for line in missing)
    print(f"Added to .env: {names}")


if __name__ == "__main__":
    main()
