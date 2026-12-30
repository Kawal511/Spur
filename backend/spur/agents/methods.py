"""The methods guide: how laundering methods work, and plain rules that pick the cards for a case.

A card explains a method. It never says that a customer used it. The texts are our own words, and
the thresholds are round numbers chosen by judgement, not fitted to any labels.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from spur.verification.claims import LedgerEntry

MAX_CARDS = 3
PASSED_ON_PERCENT = 80
MIN_MOVED_USD = 1_000
MANY_SENDERS = 5
LARGE_USD = 100_000
WAKE_UP_USD = 10_000
QUIET_DAYS = 3
MIN_CASH_PAYMENTS = 5
CASH_SHARE = 0.5
MIN_JUST_UNDER = 3
COMPANIES = ("Corporation", "Partnership")
LARGER_SIZES = ("medium", "large")
LAYER_SHAPES = ("chain_size", "gather_scatter_size", "scatter_gather_size", "bipartite_size")

FFIEC_FLAGS = (
    "FFIEC BSA/AML Manual, Appendix F: Red Flags",
    "https://bsaaml.ffiec.gov/manual/Appendices/07",
)
FFIEC_STRUCTURING = (
    "FFIEC BSA/AML Manual, Appendix G: Structuring",
    "https://bsaaml.ffiec.gov/manual/Appendices/08",
)
FATF_NETWORKS = (
    "FATF: Professional Money Laundering, 2018",
    "https://www.fatf-gafi.org/content/dam/fatf-gafi/reports/"
    "Professional-Money-Laundering.pdf.coredownload.pdf",
)
APG_METHODS = (
    "Asia/Pacific Group on Money Laundering: Typologies",
    "https://apgml.org/typologies/introduction-apg-typologies",
)
COUNCIL_OF_EUROPE = (
    "Council of Europe: Money Laundering Typologies in Moldova, 2020",
    "https://rm.coe.int/ml-typologies-brochure-for-journalists-en/1680a016df",
)
MAS_SPEECH = (
    "Monetary Authority of Singapore: speech on laundering methods, 14 May 2018",
    "https://www.mas.gov.sg/news/speeches/2018/speech-at-the-amlcft-industry-partnership-dialogues",
)


@dataclass(frozen=True)
class Method:
    key: str
    name: str
    how_it_works: str
    signs: str
    innocent: str
    not_shown: str
    source_name: str
    source_url: str


LISTED_PEOPLE = Method(
    "listed_people",
    "Listed people and corruption",
    "Officials who take bribes hide the money, often in accounts of relatives, friends or "
    "companies close to them.",
    "An owner's name and birth year are close to a watchlist entry.",
    "Different people can share a name and a birth year.",
    "Who the person really is, their public role and their family. Our watchlist is invented.",
    *COUNCIL_OF_EUROPE,
)
ROUND_TRIPPING = Method(
    "round_tripping",
    "Round-tripping",
    "Money goes out to other accounts, often companies with the same owner, and soon comes back. "
    "The return is presented as something normal, such as a loan being repaid.",
    "Payments form a loop that ends at the account where it started.",
    "Refunds, repaid loans and transfers inside one company group also come back.",
    "The stated reason for the payments, any contracts, and whether the companies are related.",
    *MAS_SPEECH,
)
MULES = Method(
    "mules",
    "Money mules and funnel accounts",
    "People let others use their accounts, usually for a fee. The accounts collect money from "
    "many senders and quickly pass it on.",
    "Many senders pay one account, and most of the money leaves within a day.",
    "Shops, landlords and club treasurers also collect many payments and pay suppliers fast.",
    "Who controls the account, whether a fee was paid, and what the owner knew.",
    *COUNCIL_OF_EUROPE,
)
SHELL_COMPANIES = Method(
    "shell_companies",
    "Shell companies",
    "A company with little or no real business moves money and hides the person behind it.",
    "A very small company receives large sums and sends most of them on within a day.",
    "New companies, holding companies and agents can move large sums with few staff.",
    "Real owners, staff, addresses and contracts. The company's size and sector are invented.",
    *FFIEC_FLAGS,
)
PROFESSIONAL_NETWORKS = Method(
    "professional_networks",
    "Professional laundering networks",
    "Paid launderers move the money of many clients through layers of accounts and companies, "
    "so that it is hard to follow.",
    "Flagged payments form chains or layers of accounts, and money moves on quickly.",
    "Supply chains, payroll and company groups make the same shapes.",
    "Who runs the accounts, whether they work together, and any contracts or fees.",
    *FATF_NETWORKS,
)
SLEEPING_ACCOUNT = Method(
    "sleeping_account",
    "Sleeping account wakes up",
    "An account with little activity suddenly receives or sends large sums.",
    "No payments out for at least three days before a flagged one, and large sums since.",
    "Seasonal work, a house sale, a yearly bill or a new contract.",
    "Long silence. We have only days of history, so a quiet week may be normal here.",
    *FFIEC_FLAGS,
)
CRYPTO = Method(
    "crypto",
    "Crypto",
    "Money is changed into digital coins and moved between wallets, which makes it harder to "
    "follow.",
    "A flagged payment has the type Bitcoin.",
    "Many people buy, sell or pay with crypto lawfully.",
    "Wallets, exchanges and what happened to the coins. We see only the payment type.",
    *FATF_NETWORKS,
)
CASH_BUSINESSES = Method(
    "cash_businesses",
    "Cash businesses",
    "Criminal cash is mixed with the real sales of a business, so that all of it looks earned.",
    "At least half of a business's payments are in cash.",
    "Shops, cafes and markets take a lot of cash.",
    "Real sales figures. The sector is invented, and cash is not a sign of laundering in this "
    "dataset.",
    *APG_METHODS,
)
PASS_THROUGH = Method(
    "pass_through",
    "Pass-through",
    "Money stays in an account only for a short time before it is sent on, which hides where it "
    "came from.",
    "Most money received leaves within a day, or a similar amount leaves within three days.",
    "Payroll, rent and suppliers are often paid soon after income arrives.",
    "Why the money was sent on, and whether the sender and the receiver know each other.",
    *FFIEC_FLAGS,
)
STRUCTURING = Method(
    "structuring",
    "Structuring",
    "A large amount of cash is split into smaller parts to stay under a reporting limit, such as "
    "$10,000 in the United States.",
    "Several payments just under $10,000. Neutral here: in this dataset they do not separate "
    "laundering from normal payments.",
    "Prices and bills are often just under a round number.",
    "Why an amount was chosen, or cash paid in at different branches.",
    *FFIEC_STRUCTURING,
)

BLIND_SPOTS: tuple[tuple[str, str], ...] = (
    ("Cuckoo smurfing", "Transfer orders from abroad and records of cash paid in at branches"),
    ("Trade-based laundering", "Invoices, prices of goods and shipping papers"),
    ("Loan-back", "Loan contracts and where the lender's money came from"),
    ("Underground banking (hawala)", "Records of the money dealers, because banks never see it"),
    ("Property, casinos and insurance", "Records of sales, bets and policies"),
    ("High-risk countries", "The country of each bank and customer"),
)


class Evidence:
    """The facts of a ledger, by tool and account. A tool that did not run gives no facts."""

    def __init__(self, ledger: list[LedgerEntry]) -> None:
        self.ledger = ledger
        self.accounts = {
            str(entry.inputs["account"]): None for entry in ledger if "account" in entry.inputs
        }

    def facts(self, tool: str, account: str | None = None) -> dict[str, Any]:
        found: dict[str, Any] = {}
        for entry in self.ledger:
            if entry.tool == tool and (account is None or entry.inputs.get("account") == account):
                found |= entry.facts
        return found

    def passes_on(self, account: str) -> bool:
        trail = self.facts("money_trail", account)
        return (
            trail.get("percent_of_received_sent_on_within_24h", 0) >= PASSED_ON_PERCENT
            and trail.get("about_usd_in", 0) >= MIN_MOVED_USD
        )

    def money_moves_on(self) -> bool:
        relays = self.facts("find_relays").get("relays", 0)
        return relays > 0 or any(self.passes_on(account) for account in self.accounts)


def has_listed_person(evidence: Evidence) -> bool:
    return evidence.facts("check_watchlist").get("possible_matches", 0) > 0


def has_loop(evidence: Evidence) -> bool:
    return "cycle_size" in evidence.facts("find_patterns")


def has_mule(evidence: Evidence) -> bool:
    """A larger business is expected to have many senders, so it does not count."""
    return any(
        evidence.passes_on(account)
        and evidence.facts("money_trail", account).get("senders", 0) >= MANY_SENDERS
        and evidence.facts("customer_profile", account).get("size_band") not in LARGER_SIZES
        for account in evidence.accounts
    )


def has_shell_company(evidence: Evidence) -> bool:
    for account in evidence.accounts:
        owner = evidence.facts("customer_profile", account)
        received = evidence.facts("money_trail", account).get("about_usd_in", 0)
        tiny_company = owner.get("owner_type") in COMPANIES and owner.get("size_band") == "micro"
        if tiny_company and received >= LARGE_USD and evidence.passes_on(account):
            return True
    return False


def has_layers(evidence: Evidence) -> bool:
    """One shape is common in normal business, so it needs a second shape or fast money."""
    patterns = evidence.facts("find_patterns")
    shapes = sum(name in patterns for name in LAYER_SHAPES)
    return shapes >= 2 or (shapes == 1 and evidence.money_moves_on())


def has_woken_up(evidence: Evidence) -> bool:
    for account in evidence.accounts:
        history = evidence.facts("account_history", account)
        moved = max(history.get("about_usd_in_since", 0), history.get("about_usd_out_since", 0))
        if history.get("quiet_days_before_alert", 0) >= QUIET_DAYS and moved >= WAKE_UP_USD:
            return True
    return False


def has_crypto_alert(evidence: Evidence) -> bool:
    """No fact names the payment type, so read it from the payments that the tools showed."""
    shown = [
        row
        for entry in evidence.ledger
        for group in entry.rows.values()
        if isinstance(group, list)
        for row in group
        if isinstance(row, dict)
    ]
    return any(row.get("type") == "Bitcoin" and row.get("alert") is True for row in shown)


def has_cash_business(evidence: Evidence) -> bool:
    for account in evidence.accounts:
        owner = evidence.facts("customer_profile", account).get("owner_type")
        history = evidence.facts("account_history", account)
        payments = sum(
            history.get(f"payments_{way}_{period}", 0)
            for way in ("in", "out")
            for period in ("before", "since")
        )
        cash = history.get("cash_payments", 0)
        is_business = owner in (*COMPANIES, "Sole Proprietorship")
        if is_business and cash >= max(MIN_CASH_PAYMENTS, CASH_SHARE * payments):
            return True
    return False


def has_amounts_under_limit(evidence: Evidence) -> bool:
    return any(
        evidence.facts("account_history", account).get("payments_just_under_10000_usd", 0)
        >= MIN_JUST_UNDER
        for account in evidence.accounts
    )


RULES: tuple[tuple[Method, Callable[[Evidence], bool]], ...] = (
    (LISTED_PEOPLE, has_listed_person),
    (ROUND_TRIPPING, has_loop),
    (MULES, has_mule),
    (SHELL_COMPANIES, has_shell_company),
    (PROFESSIONAL_NETWORKS, has_layers),
    (SLEEPING_ACCOUNT, has_woken_up),
    (CRYPTO, has_crypto_alert),
    (CASH_BUSINESSES, has_cash_business),
    (PASS_THROUGH, Evidence.money_moves_on),
    (STRUCTURING, has_amounts_under_limit),
)
METHODS: tuple[Method, ...] = tuple(method for method, _ in RULES)


def fitting_methods(ledger: list[LedgerEntry]) -> list[Method]:
    """Choose the cards whose signs are in the evidence, the most specific first."""
    evidence = Evidence(ledger)
    return [method for method, fits in RULES if fits(evidence)][:MAX_CARDS]


def short_card(method: Method) -> dict[str, str]:
    """The small version for model prompts, because free model quotas are small."""
    return {
        "name": method.name,
        "signs": method.signs,
        "innocent": method.innocent,
        "not_shown": method.not_shown,
    }
