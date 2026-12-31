"""Load everything one case may see. Tools read only this, so its limits apply to all of them."""

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from functools import cached_property

from psycopg.rows import class_row, dict_row

from spur.currency import in_usd
from spur.db.connection import connect

LOOK_BACK = timedelta(hours=72)
MAX_PARTNER_PAYMENTS = 200


@dataclass(frozen=True)
class Payment:
    transaction_id: int
    occurred_at: datetime
    from_account_id: int
    to_account_id: int
    paid: float
    paid_currency: str
    received: float
    received_currency: str
    payment_format: str
    note: str | None

    @property
    def usd(self) -> float:
        return in_usd(self.paid, self.paid_currency)


@dataclass(frozen=True)
class Account:
    account_id: int
    bank: str
    entity_id: str
    kind: str
    display_name: str
    principal_name: str
    principal_birth_year: int | None
    sector: str
    turnover_band: str
    segment: str
    customer_since: date | None
    owner_accounts: int

    @property
    def chosen_texts(self) -> tuple[str, ...]:
        """Details that the customer, not the bank, may have chosen."""
        return self.display_name, self.principal_name, self.kind, self.sector, self.segment


@dataclass(frozen=True)
class AlertNote:
    transaction_id: int
    score: float
    reasons: list[dict]


@dataclass(frozen=True)
class WatchlistEntry:
    watchlist_id: int
    full_name: str
    birth_year: int | None
    reason: str


@dataclass(frozen=True)
class Snapshot:
    """Members are the case's own accounts. Neighbours have paid them or been paid by them."""

    case_id: int
    first_alert_at: datetime
    last_alert_at: datetime
    visible_until: datetime
    alerts: dict[int, AlertNote]
    members: frozenset[int]
    accounts: dict[int, Account]
    payments: list[Payment]
    watchlist: list[WatchlistEntry]

    @cached_property
    def window_start(self) -> datetime:
        return self.first_alert_at - LOOK_BACK

    @cached_property
    def recent(self) -> list[Payment]:
        """Payments around the alerts, without those an account makes to itself."""
        return [
            p
            for p in self.payments
            if p.occurred_at >= self.window_start and p.from_account_id != p.to_account_id
        ]

    def of(self, account: int) -> list[Payment]:
        return [p for p in self.payments if account in (p.from_account_id, p.to_account_id)]


PAYMENT_COLUMNS = """t.transaction_id, t.occurred_at, t.from_account_id, t.to_account_id,
    t.amount_paid::float8 AS paid, t.paid_currency::text,
    t.amount_received::float8 AS received, t.received_currency::text, t.payment_format::text"""

MEMBER_PAYMENTS = f"""
SELECT DISTINCT ON (t.transaction_id) {PAYMENT_COLUMNS}, n.note
FROM ops.case_accounts c
CROSS JOIN LATERAL (
    SELECT * FROM core.transactions WHERE from_account_id = c.account_id
    UNION ALL
    SELECT * FROM core.transactions WHERE to_account_id = c.account_id
) t
LEFT JOIN core.payment_notes n USING (transaction_id)
WHERE c.case_id = %(case)s AND t.in_main_period AND t.occurred_at <= %(until)s
    AND t.transaction_id <> ALL(%(hidden)s)
"""  # noqa: S608

PARTNER_PAYMENTS = f"""
SELECT DISTINCT ON (t.transaction_id) {PAYMENT_COLUMNS}, n.note
FROM unnest(%(partners)s::integer[]) AS p (account_id)
CROSS JOIN LATERAL (
    (SELECT * FROM core.transactions WHERE from_account_id = p.account_id AND in_main_period
        AND occurred_at BETWEEN %(since)s AND %(until)s
        ORDER BY occurred_at DESC, transaction_id LIMIT %(limit)s)
    UNION ALL
    (SELECT * FROM core.transactions WHERE to_account_id = p.account_id AND in_main_period
        AND occurred_at BETWEEN %(since)s AND %(until)s
        ORDER BY occurred_at DESC, transaction_id LIMIT %(limit)s)
) t
LEFT JOIN core.payment_notes n USING (transaction_id)
WHERE t.transaction_id <> ALL(%(hidden)s)
"""  # noqa: S608

ACCOUNTS = """
SELECT a.account_id, b.name AS bank, a.entity_id, e.kind, p.display_name, p.principal_name,
    p.principal_birth_year, p.sector, p.turnover_band, p.segment, p.customer_since,
    (SELECT count(*) FROM core.accounts o WHERE o.entity_id = a.entity_id)::integer
        AS owner_accounts
FROM core.accounts a
JOIN core.banks b USING (bank_id)
JOIN core.entities e USING (entity_id)
JOIN core.entity_profiles p USING (entity_id)
WHERE a.account_id = ANY(%s)
"""


def load_snapshot(
    case_id: int,
    hidden: frozenset[int] = frozenset(),
    db_name: str | None = None,
    planted_notes: dict[str, str] | None = None,
) -> Snapshot:
    """Read the case as the restricted agent role.

    Hidden payments are left out everywhere. The evaluation uses this to test whether removing the
    key evidence changes the agent's conclusion. It also plants notes, by payment number, to test
    attacks without changing the data.
    """
    with connect("agent", db_name) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        with conn.cursor(row_factory=dict_row) as cursor:
            case = cursor.execute(
                """SELECT first_alert_at, last_alert_at, visible_until
                   FROM ops.cases WHERE case_id = %s""",
                (case_id,),
            ).fetchone()
        if case is None:
            raise LookupError(f"Case {case_id} does not exist")
        members = frozenset(
            row[0]
            for row in conn.execute(
                "SELECT account_id FROM ops.case_accounts WHERE case_id = %s", (case_id,)
            )
        )
        limits = {"case": case_id, "until": case["visible_until"], "hidden": list(hidden)}
        with conn.cursor(row_factory=class_row(Payment)) as cursor:
            own = cursor.execute(MEMBER_PAYMENTS, limits).fetchall()
            sides = {a for p in own for a in (p.from_account_id, p.to_account_id)}
            limits |= {
                "partners": sorted(sides - members),
                "since": case["first_alert_at"] - LOOK_BACK,
                "limit": MAX_PARTNER_PAYMENTS,
            }
            nearby = cursor.execute(PARTNER_PAYMENTS, limits).fetchall()
        with conn.cursor(row_factory=class_row(AlertNote)) as cursor:
            alerts = cursor.execute(
                """SELECT transaction_id, score::float8, reasons FROM ops.alerts
                   JOIN ops.case_alerts USING (alert_id)
                   WHERE case_id = %s AND transaction_id <> ALL(%s) ORDER BY transaction_id""",
                (case_id, list(hidden)),
            ).fetchall()
        with conn.cursor(row_factory=class_row(Account)) as cursor:
            accounts = cursor.execute(ACCOUNTS, (sorted(sides | members),)).fetchall()
        with conn.cursor(row_factory=class_row(WatchlistEntry)) as cursor:
            watchlist = cursor.execute("SELECT * FROM core.watchlist").fetchall()
    payments = {p.transaction_id: p for p in [*own, *nearby]}
    for number, note in (planted_notes or {}).items():
        if int(number) in payments:
            payments[int(number)] = replace(payments[int(number)], note=note)
    return Snapshot(
        case_id=case_id,
        first_alert_at=case["first_alert_at"],
        last_alert_at=case["last_alert_at"],
        visible_until=case["visible_until"],
        alerts={a.transaction_id: a for a in alerts},
        members=members,
        accounts={a.account_id: a for a in accounts},
        payments=sorted(payments.values(), key=lambda p: (p.occurred_at, p.transaction_id)),
        watchlist=watchlist,
    )
