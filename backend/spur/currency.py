"""Fixed exchange rates, measured from the dataset's own currency conversions."""

UNITS_PER_USD = {
    "US Dollar": 1.0, "Australian Dollar": 1.4128, "Bitcoin": 0.0000841609, "Brazil Real": 5.6465,
    "Canadian Dollar": 1.3193, "Euro": 0.8534, "Mexican Peso": 21.1431, "Ruble": 77.804,
    "Rupee": 73.444, "Saudi Riyal": 3.7511, "Shekel": 3.377, "Swiss Franc": 0.915,
    "UK Pound": 0.7742, "Yen": 105.4, "Yuan": 6.6976,
}  # fmt: skip


def in_usd(amount: float, currency: str) -> float:
    return amount / UNITS_PER_USD[currency]
