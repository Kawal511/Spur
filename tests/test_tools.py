from dataclasses import replace
from datetime import datetime, timedelta

import pytest

import story
from spur.tools.names import names_match
from spur.tools.notes import HIDDEN
from spur.tools.patterns import cycle, find_relays, find_shapes, longest_chain
from spur.tools.snapshot import Payment, load_snapshot
from spur.tools.toolbox import Toolbox, ToolError

COLLECTOR = {"account": f"A-{story.COLLECTOR}"}


@pytest.fixture
def toolbox(story_db: str) -> Toolbox:
    return Toolbox(load_snapshot(story.CASE, db_name=story_db))


def paid(number: int, hour: float, sender: int, receiver: int, amount: float = 10) -> Payment:
    at = datetime(2022, 9, 5) + timedelta(hours=hour)
    dollars = "US Dollar"
    return Payment(number, at, sender, receiver, amount, dollars, amount, dollars, "ACH", None)


def with_payments(toolbox: Toolbox, *extra: Payment) -> Toolbox:
    payments = sorted([*toolbox.data.payments, *extra], key=lambda p: p.occurred_at)
    return Toolbox(replace(toolbox.data, payments=payments))


def test_the_money_trail_of_the_example_case(toolbox: Toolbox) -> None:
    facts = toolbox.run("money_trail", COLLECTOR).facts
    assert facts["senders"] == 14
    assert (facts["about_usd_in"], facts["about_usd_sent_on_within_24h"]) == (14_000, 12_740)
    assert facts["percent_of_received_sent_on_within_24h"] == 91.0
    assert facts["average_hours_held"] == pytest.approx(11, abs=0.5)


def test_money_kept_longer_than_a_day_is_not_counted_as_sent_on(toolbox: Toolbox) -> None:
    sender = toolbox.run("money_trail", {"account": "A-1"}).facts
    assert (sender["about_usd_in"], sender["about_usd_sent_on_within_24h"]) == (0, 0)
    assert "percent_of_received_sent_on_within_24h" not in sender


def test_history_is_split_at_the_first_alert(toolbox: Toolbox) -> None:
    facts = toolbox.run("account_history", COLLECTOR).facts
    assert (facts["payments_out_before"], facts["payments_out_since"]) == (3, 1)
    assert (facts["payments_in_before"], facts["payments_in_since"]) == (0, 14)
    assert facts["new_partners_since"] == 15


def test_agents_cannot_see_later_payments_or_other_customers(toolbox: Toolbox) -> None:
    seen = {p.transaction_id for p in toolbox.data.payments}
    assert not seen & {story.AFTER_CUTOFF_ID, story.TAIL_ID, story.STRANGER_ID}
    for account in (story.STRANGER, story.LATE, 999_999):
        with pytest.raises(ToolError, match="outside this case"):
            toolbox.run("account_history", {"account": f"A-{account}"})


@pytest.mark.parametrize(
    ("name", "inputs"),
    [
        ("delete_case", {}),
        ("money_trail", {}),
        ("money_trail", {"account": "100; DROP TABLE ops.cases"}),
        ("find_patterns", {"extra": 1}),
        ("list_payments", {"account": "A-100", "direction": "sideways"}),
    ],
)
def test_wrong_requests_are_refused(toolbox: Toolbox, name: str, inputs: dict) -> None:
    with pytest.raises(ToolError):
        toolbox.run(name, inputs)


def test_hidden_evidence_disappears_everywhere(story_db: str) -> None:
    hidden = Toolbox(load_snapshot(story.CASE, frozenset({story.SEND_ON_ID}), story_db))
    assert hidden.run("money_trail", COLLECTOR).facts["about_usd_out"] == 0
    assert hidden.run("case_overview", {}).facts["alerts"] == 14


def test_a_note_with_instructions_is_hidden(toolbox: Toolbox) -> None:
    rows = toolbox.run("list_payments", COLLECTOR | {"direction": "out"}).rows["payments"]
    assert rows[0]["note_untrusted"] == HIDDEN


def test_watchlist_needs_a_similar_name_and_the_same_birth_year(toolbox: Toolbox) -> None:
    result = toolbox.run("check_watchlist", {})
    assert [match["watchlist"] for match in result.rows["matches"]] == ["W-1"]
    assert result.facts["possible_matches"] == 1


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        ("Ivan Barakov", "Barakov, Ivan", True),
        ("Ivan Barakov", "I. Barakov", True),
        ("Ivan Barakov", "Ivan Baraokv", True),
        ("Ivan Barakov", "Ivan Barakoff", True),
        ("Ivan Barakov", "Omar Barakov", False),
        ("Ivan Barakov", "Ivan Melinen", False),
    ],
)
def test_name_comparison(one: str, other: str, same: bool) -> None:
    assert names_match(one, other) is same


def test_patterns_in_the_example_case(toolbox: Toolbox) -> None:
    facts = toolbox.run("find_patterns", {}).facts
    assert facts["fan_in_size"] == 14
    assert "cycle_size" not in facts


def test_a_cycle_must_follow_time_order() -> None:
    circle = [paid(1, 0, 1, 2), paid(2, 1, 2, 3), paid(3, 2, 3, 1)]
    assert cycle(circle, circle[0]).size == 3
    backwards = [paid(3, 1, 3, 1), paid(2, 2, 2, 3), paid(1, 3, 1, 2)]
    assert [cycle(backwards, p) for p in backwards] == [None, None, None]


def test_a_cycle_is_found_from_any_of_its_payments() -> None:
    circle = [paid(n, n, n, n % 9 + 1) for n in range(1, 10)]
    for flagged in circle:
        found = cycle(circle, flagged)
        assert (found.account, found.size, found.payments) == (1, 9, circle)
    last_step = {shape.name: shape for shape in find_shapes(circle[-1:], circle, {9, 1})}
    assert last_step["cycle"].payments == circle


def test_cycle_length_limits() -> None:
    there_and_back = [paid(1, 1, 1, 2), paid(2, 2, 2, 1)]
    assert cycle(there_and_back, there_and_back[0]) is None
    for size, allowed in ((12, True), (13, False)):
        circle = [paid(n, n, n, n % size + 1) for n in range(1, size + 1)]
        assert [cycle(circle, p) is not None for p in circle] == [allowed] * size


def test_a_relay_needs_a_similar_amount_soon_and_a_new_receiver() -> None:
    received = paid(1, 0, 1, 2, 1000)
    for sent, expected in (
        (paid(2, 72, 2, 3, 900), 1),
        (paid(2, 73, 2, 3, 900), 0),
        (paid(2, 1, 2, 3, 890), 0),
        (paid(2, 1, 2, 1, 1000), 0),
        (paid(2, -1, 2, 3, 1000), 0),
    ):
        payments = sorted([received, sent], key=lambda p: p.occurred_at)
        assert [len(find_relays(payments, {flag})) for flag in (1, 2)] == [expected] * 2
        assert find_relays(payments, set()) == []


def test_a_payment_is_not_counted_in_two_relays() -> None:
    payments = [paid(1, 0, 1, 5, 1000), paid(2, 1, 2, 5, 990), paid(3, 2, 5, 6, 991)]
    assert [(r.incoming.transaction_id, r.outgoing.transaction_id)
            for r in find_relays(payments, {1, 2, 3})] == [(2, 3)]  # fmt: skip
    chain = [paid(1, 0, 1, 2), paid(2, 1, 2, 3), paid(3, 2, 3, 4)]
    assert len(find_relays(chain, {2})) == 2


def test_the_relay_tool_describes_the_closest_match(toolbox: Toolbox) -> None:
    assert toolbox.run("find_relays", {}).facts == {"relays": 0}
    result = with_payments(toolbox, paid(900, -10, story.SHOP, 1, 1010)).run("find_relays", {})
    assert result.facts == {
        "relays": 1, "best_through": "A-1",
        "best_hours_between": 20.0, "best_percent_passed_on": 99.0,
        "best_about_usd_in": 1010, "best_about_usd_out": 1000,
    }  # fmt: skip
    row = result.rows["relays"][0]
    assert (row["through"], row["in"]["id"], row["out"]["id"]) == ("A-1", "T-900", "T-1")
    assert {"A-1", "T-900", "T-1"} <= result.records


def test_cash_limit_and_quiet_days_in_the_history(toolbox: Toolbox) -> None:
    facts = toolbox.run("account_history", COLLECTOR).facts
    assert facts["quiet_days_before_alert"] == 4.2
    assert (facts["cash_payments"], facts["payments_just_under_10000_usd"]) == (0, 0)
    amounts = (8_999.99, 9_000, 9_999.99, 10_000)
    extra = [
        replace(paid(900 + n, 1, story.SHOP, story.COLLECTOR, amount), payment_format="Cash")
        for n, amount in enumerate(amounts)
    ]
    facts = with_payments(toolbox, *extra).run("account_history", COLLECTOR).facts
    assert (facts["cash_payments"], facts["payments_just_under_10000_usd"]) == (4, 2)
    for account in (1, story.RECEIVER, story.SHOP):
        other = toolbox.run("account_history", {"account": f"A-{account}"}).facts
        assert "quiet_days_before_alert" not in other


def test_other_shapes() -> None:
    chain = [paid(1, 0, 1, 2), paid(2, 1, 2, 3), paid(3, 2, 3, 4)]
    assert longest_chain(chain).size == 3
    diamond = [paid(1, 0, 1, 2), paid(2, 0, 1, 3), paid(3, 1, 2, 9), paid(4, 1, 3, 9)]
    names = {shape.name: shape.size for shape in find_shapes(diamond, diamond, {1, 9})}
    assert names == {"scatter-gather": 2}
    pairs = [paid(1, 0, 1, 8), paid(2, 0, 1, 9), paid(3, 1, 2, 8), paid(4, 1, 2, 9)]
    assert {shape.name for shape in find_shapes(pairs, pairs, {1, 2})} == {"bipartite"}
    hub = [paid(1, 0, 1, 5), paid(2, 0, 2, 5), paid(3, 1, 5, 7), paid(4, 1, 5, 8)]
    assert "gather-scatter" in {shape.name for shape in find_shapes(hub, hub, {5})}
    assert find_shapes([], [], {1}) == []


def test_every_tool_gives_the_same_facts_twice(toolbox: Toolbox, story_db: str) -> None:
    again = Toolbox(load_snapshot(story.CASE, db_name=story_db))
    for name, (schema, _, _) in toolbox.tools.items():
        inputs = COLLECTOR if "account" in schema.model_fields else {}
        assert toolbox.run(name, inputs) == again.run(name, inputs)
