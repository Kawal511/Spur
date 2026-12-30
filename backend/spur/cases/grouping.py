"""Join related alerts into cases with plain code, so the same alerts always give the same cases."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

WINDOW = timedelta(hours=72)
MAX_ACCOUNTS = 50
HUB_PARTNERS = 100


@dataclass(frozen=True)
class Alert:
    alert_id: int
    occurred_at: datetime
    from_account: int
    to_account: int


def group_alerts(
    alerts: Iterable[Alert],
    partners: Mapping[int, int],
    window: timedelta = WINDOW,
    max_accounts: int = MAX_ACCOUNTS,
    hub_partners: int = HUB_PARTNERS,
) -> list[list[Alert]]:
    """Join alerts that share an account within the window.

    Accounts with very many partners never join alerts, or unrelated alerts would become one case.
    A join that would exceed the account limit is skipped, so the alerts stay in separate cases.
    """
    ordered = sorted(alerts, key=lambda alert: (alert.occurred_at, alert.alert_id))
    parent = list(range(len(ordered)))
    accounts = [{alert.from_account, alert.to_account} for alert in ordered]
    latest: dict[int, int] = {}

    def root(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for index, alert in enumerate(ordered):
        for account in sorted({alert.from_account, alert.to_account}):
            if partners.get(account, 0) > hub_partners:
                continue
            earlier = latest.get(account)
            latest[account] = index
            if earlier is None or alert.occurred_at - ordered[earlier].occurred_at > window:
                continue
            old, new = root(earlier), root(index)
            if old != new and len(accounts[old] | accounts[new]) <= max_accounts:
                parent[new] = old
                accounts[old] |= accounts[new]
    groups: dict[int, list[Alert]] = defaultdict(list)
    for index, alert in enumerate(ordered):
        groups[root(index)].append(alert)
    return list(groups.values())
