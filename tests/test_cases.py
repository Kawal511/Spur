from datetime import datetime, timedelta

from spur.cases.grouping import Alert, group_alerts

START = datetime(2022, 9, 7)


def alert(number: int, sender: int, receiver: int, hours: float = 0) -> Alert:
    return Alert(number, START + timedelta(hours=hours), sender, receiver)


def sizes(alerts: list[Alert], partners: dict[int, int] | None = None, **limits: object) -> list:
    groups = group_alerts(alerts, partners or {}, **limits)  # type: ignore[arg-type]
    return sorted(sorted(item.alert_id for item in group) for group in groups)


def test_linked_alerts_join_and_unrelated_alerts_stay_apart() -> None:
    chain = [alert(1, 10, 11), alert(2, 11, 12, 5), alert(3, 12, 13, 9)]
    assert sizes([*chain, alert(4, 90, 91, 5)]) == [[1, 2, 3], [4]]


def test_alerts_outside_the_window_stay_apart() -> None:
    assert sizes([alert(1, 10, 11), alert(2, 11, 12, 72)]) == [[1, 2]]
    assert sizes([alert(1, 10, 11), alert(2, 11, 12, 72.1)]) == [[1], [2]]


def test_very_busy_accounts_do_not_join_alerts() -> None:
    assert sizes([alert(1, 10, 99), alert(2, 20, 99, 1)], {99: 101}) == [[1], [2]]
    assert sizes([alert(1, 10, 99), alert(2, 20, 99, 1)], {99: 100}) == [[1, 2]]


def test_a_case_never_exceeds_the_account_limit() -> None:
    alerts = [alert(n, 1, 100 + n, n) for n in range(10)]
    groups = group_alerts(alerts, {}, max_accounts=4)
    assert sum(len(group) for group in groups) == 10
    for group in groups:
        assert len({a for item in group for a in (item.from_account, item.to_account)}) <= 4


def test_order_of_input_does_not_matter() -> None:
    alerts = [alert(n, n % 7, 20 + n % 5, n * 3) for n in range(30)]
    assert sizes(alerts) == sizes(alerts[::-1])
