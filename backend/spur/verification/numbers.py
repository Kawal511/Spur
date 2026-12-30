"""Check that every number and date in a sentence comes from its evidence."""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from spur.tools.snapshot import Payment

IDS = re.compile(r"\b[TAW]-\d+\b|\bF\d+\.\w+")
ISO_DATE = re.compile(r"\b\d{4}-(\d{2})-(\d{2})\b")
MONTHS = (
    "january february march april may june july august september october november december"
).split()
MONTH = "|".join(f"{month}|{month[:4]}|{month[:3]}" for month in MONTHS)
DAY_MONTH = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)? ({MONTH})\b\.?(?:,? \d{{4}}\b)?", re.I)
MONTH_DAY = re.compile(rf"\b({MONTH})\.? (\d{{1,2}})(?:st|nd|rd|th)?\b(?:,? \d{{4}}\b)?", re.I)
CLOCK = re.compile(r"\b(\d{1,2}):(\d{2})\b")
NUMBER = re.compile(
    r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s?(thousand|million|billion|k|m|bn)?\b", re.I
)
SCALES = {"thousand": 1e3, "k": 1e3, "million": 1e6, "m": 1e6, "billion": 1e9, "bn": 1e9}
WORDS = {
    word: number
    for number, word in enumerate(
        (
            "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
            "sixteen seventeen eighteen nineteen twenty"
        ).split(),
        start=2,
    )
}
WORD = re.compile(rf"\b({'|'.join(WORDS)})\b", re.I)


@dataclass
class Allowed:
    """Everything a sentence may state, taken from the evidence it cites."""

    numbers: set[float] = field(default_factory=set)
    dates: set[tuple[int, int]] = field(default_factory=set)
    times: set[tuple[int, int]] = field(default_factory=set)

    def add_value(self, value: int | float | str) -> None:
        if isinstance(value, str):
            text = self._take_dates(IDS.sub(" ", value))
            self.numbers.update(read_number(found)[0] for found in NUMBER.finditer(text))
            self.numbers.update(WORDS[word.lower()] for word in WORD.findall(text))
        else:
            self.numbers.add(value)

    def add_payment(self, payment: Payment) -> None:
        self.numbers.update((payment.paid, payment.received, payment.usd))
        self.add_value(payment.occurred_at.strftime("%Y-%m-%d %H:%M"))

    def add_count(self, items: Iterable[object]) -> None:
        self.numbers.add(len(list(items)))

    def _take_dates(self, text: str) -> str:
        self.dates.update((int(m), int(d)) for m, d in ISO_DATE.findall(text))
        self.times.update((int(h), int(m)) for h, m in CLOCK.findall(text))
        return CLOCK.sub(" ", ISO_DATE.sub(" ", text))


def read_number(found: re.Match[str]) -> tuple[float, float]:
    """Return the value, and the size of its last written digit: 10.4 million gives 100,000."""
    whole, decimals, scale = found.groups()
    factor = SCALES[scale.lower()] if scale else 1.0
    value = float(whole.replace(",", "") + (decimals or "")) * factor
    return value, factor * 10.0 ** -(len(decimals) - 1 if decimals else 0)


def fits(stated: float, step: float, allowed: float) -> bool:
    """Counts must be exact. Measured amounts may be rounded to the precision that was written."""
    if isinstance(allowed, int) and allowed < 1000:
        return stated == allowed
    return abs(stated - allowed) <= max(step / 2, abs(allowed) * 0.005) + 1e-9


def unsupported(text: str, allowed: Allowed) -> list[str]:
    """Return the numbers and dates in the text that the evidence does not contain."""
    problems: list[str] = []

    def check_date(month: int, day: int, shown: str) -> str:
        if (month, day) not in allowed.dates:
            problems.append(shown)
        return " "

    def month_number(name: str) -> int:
        return next(i for i, m in enumerate(MONTHS, 1) if m.startswith(name.lower()[:3]))

    text = IDS.sub(" ", text)
    text = ISO_DATE.sub(lambda m: check_date(int(m[1]), int(m[2]), m[0]), text)
    text = DAY_MONTH.sub(lambda m: check_date(month_number(m[2]), int(m[1]), m[0]), text)
    text = MONTH_DAY.sub(lambda m: check_date(month_number(m[1]), int(m[2]), m[0]), text)
    for hour, minute in CLOCK.findall(text):
        if (int(hour), int(minute)) not in allowed.times:
            problems.append(f"{hour}:{minute}")
    text = CLOCK.sub(" ", text)
    for found in NUMBER.finditer(text):
        stated, step = read_number(found)
        if not any(fits(stated, step, number) for number in allowed.numbers):
            problems.append(found[0].strip())
    for found in WORD.finditer(text):
        if WORDS[found[1].lower()] not in allowed.numbers:
            problems.append(found[1])
    return problems
