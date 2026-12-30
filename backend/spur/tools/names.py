"""Compare names that may be spelled, ordered or shortened differently."""

import unicodedata
from difflib import SequenceMatcher

SAME_SURNAME = 0.8


def split_name(name: str) -> tuple[str, str]:
    """Return the first name and surname in lower case, also for 'Surname, First'."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    if "," in plain:
        surname, first = plain.split(",", 1)
    else:
        first, _, surname = plain.strip().partition(" ")
    return first.strip(" ."), surname.strip(" .")


def names_match(one: str, other: str) -> bool:
    """First names must agree, or one may be an initial. Surnames may differ slightly."""
    first, surname = split_name(one)
    other_first, other_surname = split_name(other)
    short, long = sorted((first, other_first), key=len)
    if not short or not (short == long or (len(short) == 1 and long.startswith(short))):
        return False
    return SequenceMatcher(None, surname, other_surname).ratio() >= SAME_SURNAME
