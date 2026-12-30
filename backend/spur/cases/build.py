"""Turn the newest model's alerts into cases. Safe to run repeatedly: it adds cases only once."""

from datetime import timedelta

from spur.cases.describe import describe_all
from spur.cases.grouping import Alert, group_alerts
from spur.db.connection import connect

FOLLOW_UP = timedelta(hours=24)

PARTNERS = """
SELECT mine, count(DISTINCT other) FROM (
    SELECT from_account_id AS mine, to_account_id AS other FROM core.transactions
    WHERE from_account_id = ANY(%(accounts)s) AND in_main_period
    UNION ALL
    SELECT to_account_id, from_account_id FROM core.transactions
    WHERE to_account_id = ANY(%(accounts)s) AND in_main_period
) AS both_sides WHERE mine <> other GROUP BY mine
"""


def build(db_name: str | None = None) -> tuple[str, int]:
    """Return the model version and the number of cases added."""
    with connect("app", db_name) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('spur.cases.build'))")
        newest = conn.execute(
            "SELECT model_version FROM ops.model_versions ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        if newest is None:
            raise RuntimeError("There are no alerts yet. Run ml.evaluate first.")
        version = newest[0]
        if conn.execute(
            "SELECT 1 FROM ops.cases WHERE model_version = %s LIMIT 1", (version,)
        ).fetchone():
            return version, 0
        rows = conn.execute(
            """SELECT alert_id, occurred_at, from_account_id, to_account_id, score
               FROM ops.alerts JOIN core.transactions USING (transaction_id)
               WHERE model_version = %s""",
            (version,),
        ).fetchall()
        scores = {row[0]: row[4] for row in rows}
        accounts = sorted({account for row in rows for account in row[2:4]})
        partners = dict(conn.execute(PARTNERS, {"accounts": accounts}).fetchall())
        data_end = conn.execute(
            "SELECT max(occurred_at) FROM core.transactions WHERE in_main_period"
        ).fetchone()[0]
        groups = group_alerts([Alert(*row[:4]) for row in rows], partners)
        with conn.cursor() as cursor:
            for group in groups:
                last = group[-1].occurred_at
                risk = max(scores[alert.alert_id] for alert in group)
                case_id = cursor.execute(
                    """INSERT INTO ops.cases
                       (model_version, risk, first_alert_at, last_alert_at, visible_until)
                       VALUES (%s, %s, %s, %s, %s) RETURNING case_id""",
                    (version, risk, group[0].occurred_at, last, min(last + FOLLOW_UP, data_end)),
                ).fetchone()[0]
                cursor.executemany(
                    "INSERT INTO ops.case_alerts (alert_id, case_id) VALUES (%s, %s)",
                    [(alert.alert_id, case_id) for alert in group],
                )
                members = {a for alert in group for a in (alert.from_account, alert.to_account)}
                cursor.executemany(
                    "INSERT INTO ops.case_accounts (case_id, account_id) VALUES (%s, %s)",
                    [(case_id, account) for account in sorted(members)],
                )
    return version, len(groups)


if __name__ == "__main__":
    model, added = build()
    print(f"{model}: {added} cases added" if added else f"{model}: cases already exist")
    print(f"{describe_all()} cases described")
