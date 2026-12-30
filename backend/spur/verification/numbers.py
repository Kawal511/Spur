"""Check that every number and date in a sentence comes from its evidence."""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from spur.tools.snapshot import Payment

IDS = re.compile(r"\b[TAW]-\d+\b|\bF\d+\.\w+")
ISO_DATE = re.compile(r"\b\d{4}-(\d{2})-(\d{2})\b")
ISO_FULL = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
MONTHS = (
    "january february march april may june july august september october november december"
).split()
MONTH = "|".join(f"{month}|{month[:4]}|{month[:3]}" for month in MONTHS)
DAY_MONTH = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)? ({MONTH})\b\.?(?:,? \d{{4}}\b)?", re.I)
MONTH_DAY = re.compile(rf"\b({MONTH})\.? (\d{{1,2}})(?:st|nd|rd|th)?\b(?:,? \d{{4}}\b)?", re.I)
MONTH_YEAR = re.compile(rf"\b({MONTH})\.? \d{{4}}\b", re.I)
CLOCK = re.compile(r"\b(\d{1,2}):(\d{2})\b")
NUMBER = re.compile(
    r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s?(thousand|million|billion|bn|k|m|b)?\b", re.I
)
SCALES = {"thousand": 1e3, "k": 1e3, "million": 1e6, "m": 1e6, "billion": 1e9, "bn": 1e9, "b": 1e9}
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
WORDS |= {
    word: 10 * n
    for n, word in enumerate("thirty forty fifty sixty seventy eighty ninety".split(), 3)
}
WORD = re.compile(rf"\b({'|'.join(WORDS)})\b", re.I)
ROUGH = re.compile(r"\b(half|dozens?|hundreds?|thousands?|millions?|billions?)\b", re.I)
GLUED = re.compile(r"(?<=[A-Za-z])(?=\d)")
POWER = re.compile(r"\b\d+(?:\.\d+)?e\d+\b", re.I)

BOTH_SIDES = re.compile(
    r"\b(two|2) (?:\w+ )?(accounts|sides|parties|owners|customers|companies|entities|businesses)\b",
    re.I,
)
PERCENT = re.compile(r"\s?(%|per ?cent)", re.I)
HOURS = re.compile(r"[\s-]?(hours?|hrs?|h)\b", re.I)
DAYS = re.compile(r"[\s-]?(?:quiet )?days?\b", re.I)
MONEY_BEFORE = re.compile(r"[$€£]\s?$|USD\s?$")
MONEY_AFTER = re.compile(r"\s?(USD|US dollars?|dollars?)\b", re.I)
ABOUT = re.compile(r"(?:\b(?:about|around|roughly|approximately)|~)\s?(?:[$€£]|USD)?\s?$", re.I)
Unit = Literal["percent", "hours", "money", "other"]


def plain_text(text: str) -> str:
    """Models like special hyphens and spaces, which would hide IDs and numbers from the checks."""
    text = re.sub(r"[\u2010-\u2012\u2212]", "-", unicodedata.normalize("NFKC", text))
    text = re.sub(r"[\u2013-\u2015]", " - ", text)
    return " ".join(text.split())


@dataclass
class Allowed:
    """Everything a sentence may state, taken from the evidence it cites."""

    numbers: set[float] = field(default_factory=set)
    percents: set[float] = field(default_factory=set)
    hours: set[float] = field(default_factory=set)
    dates: set[tuple[int, int]] = field(default_factory=set)
    times: set[tuple[int, int]] = field(default_factory=set)

    def add_fact(self, name: str, value: int | float | str) -> None:
        """The name of a fact says what its number measures. Days become hours."""
        if isinstance(value, str):
            self.add_text(value)
        elif "percent" in name:
            self.percents.add(value)
        elif "hours" in name:
            self.hours.add(value)
        elif "days" in name:
            self.hours.add(value * 24.0)
        else:
            self.numbers.add(value)

    def add_text(self, value: str) -> None:
        text = GLUED.sub(" ", self._take_dates(IDS.sub(" ", value)))
        for found in NUMBER.finditer(text):
            number, _, unit = read_number(found, text)
            target = {"percent": self.percents, "hours": self.hours}.get(unit, self.numbers)
            target.add(number)
        self.numbers.update(WORDS[word.lower()] for word in WORD.findall(text))

    def choices(self, unit: Unit) -> set[float]:
        """A number with a unit must match evidence with that unit: 16% is not 16 hours."""
        named = {"percent": self.percents, "hours": self.hours, "money": self.numbers}
        return named.get(unit, self.numbers | self.percents | self.hours)

    def add_payment(self, payment: Payment) -> None:
        self.numbers.update((payment.paid, payment.received, payment.usd))
        self.add_text(payment.occurred_at.strftime("%Y-%m-%d %H:%M"))

    def add_count(self, items: Iterable[object]) -> None:
        self.numbers.add(len(list(items)))

    def _take_dates(self, text: str) -> str:
        self.numbers.update(float(date[:4]) for date in ISO_FULL.findall(text))
        self.dates.update((int(m), int(d)) for m, d in ISO_DATE.findall(text))
        self.times.update((int(h), int(m)) for h, m in CLOCK.findall(text))
        return CLOCK.sub(" ", ISO_DATE.sub(" ", text))


def read_number(found: re.Match[str], text: str) -> tuple[float, float, Unit]:
    """Return the value, the size of its last written digit, and its unit. Days become hours."""
    whole, decimals, scale = found.groups()
    factor = SCALES[scale.lower()] if scale else 1.0
    before, after = text[: found.start()], text[found.end() :]
    unit: Unit = "other"
    if PERCENT.match(after):
        unit = "percent"
    elif HOURS.match(after):
        unit = "hours"
    elif DAYS.match(after):
        unit, factor = "hours", factor * 24
    elif MONEY_BEFORE.search(before) or MONEY_AFTER.match(after):
        unit = "money"
    value = float(whole.replace(",", "") + (decimals or "")) * factor
    return value, factor * 10.0 ** -(len(decimals) - 1 if decimals else 0), unit


def fits(stated: float, step: float, allowed: float) -> bool:
    """Counts must be exact. Measured amounts may be rounded to the precision that was written."""
    if isinstance(allowed, int) and allowed < 1000:
        return stated == allowed
    return abs(stated - allowed) <= max(step / 2, abs(allowed) * 0.005) + 1e-9


def fits_roughly(found: re.Match[str], text: str, stated: float, allowed: float) -> bool:
    """After "about", an amount may end in zeros: 4,234 is about 4,200. At most 2% may be lost."""
    digits = found[1].replace(",", "")
    zeros = len(digits) - len(digits.rstrip("0"))
    if found[2] or found[3] or stated < 1000 or not ABOUT.search(text[: found.start()]):
        return False
    return abs(stated - allowed) <= min(10**zeros / 2, 0.02 * abs(allowed))


def unsupported(text: str, allowed: Allowed) -> list[str]:
    """Return the numbers and dates in the text that the evidence does not contain."""
    problems: list[str] = []

    def check_date(month: int, day: int, shown: str) -> str:
        if (month, day) not in allowed.dates:
            problems.append(shown)
        return " "

    def month_number(name: str) -> int:
        return next(i for i, m in enumerate(MONTHS, 1) if m.startswith(name.lower()[:3]))

    text = BOTH_SIDES.sub(" ", IDS.sub(" ", plain_text(text)))
    text = ISO_DATE.sub(lambda m: check_date(int(m[1]), int(m[2]), m[0]), text)
    text = DAY_MONTH.sub(lambda m: check_date(month_number(m[2]), int(m[1]), m[0]), text)
    text = MONTH_DAY.sub(lambda m: check_date(month_number(m[1]), int(m[2]), m[0]), text)
    for found in MONTH_YEAR.finditer(text):
        if month_number(found[1]) not in {month for month, _ in allowed.dates}:
            problems.append(found[0])
    text = MONTH_YEAR.sub(" ", text)
    for hour, minute in CLOCK.findall(text):
        if (int(hour), int(minute)) not in allowed.times:
            problems.append(f"{hour}:{minute}")
    text = CLOCK.sub(" ", text)
    problems += POWER.findall(text)
    text = GLUED.sub(" ", POWER.sub(" ", text))
    for found in NUMBER.finditer(text):
        stated, step, unit = read_number(found, text)
        if not any(
            fits(stated, step, number) or fits_roughly(found, text, stated, number)
            for number in allowed.choices(unit)
        ):
            problems.append(found[0].strip())
    for found in WORD.finditer(text):
        percent = PERCENT.match(text[found.end() :])
        if WORDS[found[1].lower()] not in (allowed.percents if percent else allowed.numbers):
            problems.append(found[1])
    for found in ROUGH.finditer(NUMBER.sub(" ", text)):
        near_half = found[1].lower() == "half" and any(fits(50, 1, p) for p in allowed.percents)
        if not near_half:
            problems.append(found[1])
    return problems


def amounts_beside_a_percentage(text: str) -> list[float]:
    """Return the money amounts in a sentence that also contains a percentage."""
    text = CLOCK.sub(" ", ISO_DATE.sub(" ", IDS.sub(" ", plain_text(text))))
    numbers = [read_number(found, text) for found in NUMBER.finditer(text)]
    if not any(unit == "percent" for _, _, unit in numbers):
        return []
    return [value for value, _, unit in numbers if unit == "money"]
