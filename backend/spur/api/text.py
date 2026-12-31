"""Clean what people type, before it reaches the database."""

from typing import Any


def one_line(text: Any) -> Any:
    """Replace control characters, which the database refuses, and extra spaces."""
    if not isinstance(text, str):
        return text
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def several_lines(text: Any) -> Any:
    """The same for longer texts, which may have more than one line."""
    if not isinstance(text, str):
        return text
    return "\n".join(one_line(line) for line in text.splitlines()).strip()
