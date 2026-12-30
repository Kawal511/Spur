"""The few signs that code can state by itself, so that no agent has to notice them (D-056)."""

from spur.verification.claims import Draft, LedgerEntry

ROUTINE = "routine checks"


def known_signs(ledger: list[LedgerEntry]) -> list[Draft]:
    """Money passed on, money that returns, and an older relation between the two sides."""
    signs = []
    for entry in ledger:
        facts, call = entry.facts, f"F{entry.number}"
        if earlier := facts.get("earlier_payments_between_sides"):
            top = entry.rows["highest_alerts"][0]
            many = "payments" if earlier != 1 else "payment"
            signs.append(Draft(
                claim=f"{top['from']} and {top['to']} had {earlier} {many} between them before the "
                "strongest alert",
                stance="innocent", confidence=1,
                evidence=[f"{call}.earlier_payments_between_sides", top["from"], top["to"]],
            ))  # fmt: skip
        if facts.get("relays"):
            signs.append(Draft(
                claim=f"{facts['best_through']} received about ${facts['best_about_usd_in']:,} and "
                f"sent on about ${facts['best_about_usd_out']:,} within "
                f"{facts['best_hours_between']} hours",
                stance="suspicious", confidence=1,
                evidence=[
                    f"{call}.best_about_usd_in", f"{call}.best_about_usd_out",
                    f"{call}.best_hours_between", str(facts["best_through"]),
                ],
            ))  # fmt: skip
        if size := facts.get("cycle_size"):
            loop = next(shape for shape in entry.rows["shapes"] if shape["shape"] == "cycle")
            signs.append(Draft(
                claim=f"{size} payments form a loop that brings money back to {loop['centre']}",
                stance="suspicious", confidence=1,
                evidence=[f"{call}.cycle_size", loop["centre"]],
            ))  # fmt: skip
    return signs
