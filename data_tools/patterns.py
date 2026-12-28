"""Read the laundering pattern file, which groups transactions into named schemes."""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

BEGIN = re.compile(r"BEGIN LAUNDERING ATTEMPT - ([A-Z-]+)(?::\s*(.*))?$")
END = re.compile(r"END LAUNDERING ATTEMPT - ([A-Z-]+)")


@dataclass
class Scheme:
    scheme_id: int
    pattern: str
    detail: str
    rows: list[list[str]] = field(default_factory=list)


def parse_patterns(lines: Iterable[str]) -> list[Scheme]:
    """Return schemes in file order, and fail on anything that does not fit the format."""
    schemes: list[Scheme] = []
    current: Scheme | None = None
    for number, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line:
            continue
        if begin := BEGIN.match(line):
            if current:
                raise ValueError(f"Line {number}: scheme started before the last one ended")
            current = Scheme(len(schemes) + 1, begin[1], (begin[2] or "").strip())
        elif end := END.match(line):
            if not current or current.pattern != end[1] or not current.rows:
                raise ValueError(f"Line {number}: unexpected end of scheme")
            schemes.append(current)
            current = None
        else:
            values = line.split(",")
            if not current or len(values) != 11:
                raise ValueError(f"Line {number}: expected a transaction inside a scheme")
            current.rows.append(values)
    if current:
        raise ValueError("The file ends inside a scheme")
    return schemes
