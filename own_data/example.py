"""Write a small made-up dataset in a different shape, to try the commands or to test them."""

import csv
import random
from datetime import datetime, timedelta
from pathlib import Path

FOLDER = Path("data/own/example-files")
START = datetime(2025, 3, 1)
BANKS = ["Nordbank", "Rheinkasse", "Credit du Lac", "Banco Azul"]
TYPES = ["SEPA", "SEPA Instant", "Card", "Cash desk"]
SETTINGS = """\
name = "example"
synthetic = true

[payments]
file = "payments.csv"
time = "Booking date"
from_account = "Debtor IBAN"
to_account = "Creditor IBAN"
from_bank = "Debtor bank"
to_bank = "Creditor bank"
amount = "Amount"
currency = "Ccy"
type = "Scheme"
note = "Remittance"
label = "Reported"

[accounts]
file = "customers.csv"
account = "IBAN"
bank = "Bank"
owner = "Customer no"
owner_name = "Customer"
sector = "Branch"

[watchlist]
file = "watchlist.csv"
name = "Name"
reason = "List"

[reading]
time_format = "%d.%m.%Y %H:%M"
decimal_comma = true
laundering_values = ["ja"]

[training]
alerts_per_day = 15

[units_per_usd]
EUR = 0.92
CHF = 0.88

[payment_types]
"SEPA" = "ACH"
"SEPA Instant" = "Wire"
"Card" = "Credit Card"
"Cash desk" = "Cash"
"""


def money(value: float) -> str:
    return f"{value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def payments(rng: random.Random, accounts: list[tuple[str, str]], days: int) -> list[list[str]]:
    """Regular trade between fixed partners, plus rings that collect money and pass it on."""
    partners = {a: rng.sample(accounts, 6) for a in accounts}
    rows: list[tuple[datetime, list[str]]] = []

    def pay(
        when: datetime, sender: tuple[str, str], receiver: tuple[str, str], amount: float,
        kind: str, note: str, known: bool,
    ) -> None:  # fmt: skip
        currency = "CHF" if sender[1] == "Credit du Lac" else "EUR"
        rows.append((when, [
            f"{when:%d.%m.%Y %H:%M}", *sender, *receiver, money(amount), currency, kind, note,
            "ja" if known else "nein",
        ]))  # fmt: skip

    for day in range(days):
        for _ in range(len(accounts)):
            sender = rng.choice(accounts)
            receiver = rng.choice(partners[sender] if rng.random() < 0.9 else accounts)
            when = START + timedelta(days=day, minutes=rng.randrange(7 * 60, 20 * 60))
            pay(when, sender, receiver, rng.lognormvariate(6, 1.1), rng.choice(TYPES),
                f"Invoice {rng.randrange(1000, 9999)}", False)  # fmt: skip
        hub, exit_account, *senders = rng.sample(accounts, 9)
        began = START + timedelta(days=day, minutes=rng.randrange(6 * 60, 14 * 60))
        total = 0.0
        for step, sender in enumerate(senders):
            amount = rng.uniform(8000, 9900)
            total += amount
            pay(began + timedelta(minutes=17 * step), sender, hub, amount, "SEPA Instant",
                "Consulting", True)  # fmt: skip
        pay(began + timedelta(hours=4), hub, exit_account, total * 0.98, "SEPA Instant",
            "Settlement", True)  # fmt: skip
    return [row for _, row in sorted(rows, key=lambda item: item[0])]


def write(folder: Path = FOLDER, size: int = 400, days: int = 60) -> None:
    """All names and numbers are invented, and the same on every run."""
    rng = random.Random(11)  # noqa: S311
    folder.mkdir(parents=True, exist_ok=True)
    accounts = [(f"XX{10_000_000 + 37 * i}", rng.choice(BANKS)) for i in range(size)]

    def save(name: str, header: list[str], rows: list[list[str]]) -> None:
        with (folder / name).open("w", newline="", encoding="utf-8") as file:
            csv.writer(file, delimiter=";").writerows([header, *rows])

    save(
        "payments.csv",
        ["Booking date", "Debtor IBAN", "Debtor bank", "Creditor IBAN", "Creditor bank", "Amount",
         "Ccy", "Scheme", "Remittance", "Reported"],
        payments(rng, accounts, days),
    )  # fmt: skip
    save(
        "customers.csv",
        ["IBAN", "Bank", "Customer no", "Customer", "Branch"],
        [[iban, bank, f"K{i // 2}", f"Firma {i // 2}", rng.choice(["Trade", "Services"])]
         for i, (iban, bank) in enumerate(accounts)],
    )  # fmt: skip
    save("watchlist.csv", ["Name", "List"], [["Firma 7", "Example list"]])
    (folder / "settings.toml").write_text(SETTINGS, encoding="utf-8")
    print(f"Wrote an example to {folder}. Next, with a new database name:")
    print(f"python -m own_data all --settings {(folder / 'settings.toml').as_posix()}")
