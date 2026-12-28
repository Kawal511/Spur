"""The GNN must read only earlier minutes, and read the right accounts."""

import numpy as np
import pytest

torch = pytest.importorskip("torch", reason="The gnn dependency group is not installed")

from ml import gnn  # noqa: E402

COUNT = 600


@pytest.fixture(scope="module")
def payments() -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(3)
    minute = np.sort(rng.integers(0, 60, COUNT) * 25)
    return (
        rng.integers(1, 15, COUNT), rng.integers(1, 15, COUNT), minute,
        rng.random((COUNT, 11)).astype(np.float32),
    )  # fmt: skip


def test_latest_events_match_plain_filtering(payments: tuple[np.ndarray, ...]) -> None:
    sender, receiver, minute, traits = payments
    graph = gnn.make_graph(sender, receiver, minute, traits, "cpu")
    for row in range(0, COUNT, 7):
        account, now = int(sender[row]), int(minute[row])
        other, _, mask, _ = gnn.latest_events(
            graph, torch.tensor([account]), torch.tensor([now]), 10
        )
        past = [
            (minute[i], int(receiver[i] if sender[i] == account else sender[i]))
            for i in range(COUNT)
            if minute[i] < now and account in (sender[i], receiver[i])
        ]
        assert int(mask.sum()) == min(len(past), 10)
        expected = sorted(past, key=lambda item: item[0])[-10:]
        oldest = expected[0][0] if expected else None
        certain = sorted(o for at, o in expected if at != oldest)
        assert not [o for o in certain if o not in other[mask].tolist()]


def test_changing_the_present_and_future_changes_no_earlier_score(
    payments: tuple[np.ndarray, ...],
) -> None:
    """Scramble everything from one minute onwards except the scored rows' own details."""
    sender, receiver, minute, traits = payments
    torch.manual_seed(0)
    model = gnn.BackwardGNN(traits.shape[1])
    cut = minute[COUNT // 2]
    scored = np.flatnonzero(minute <= cut)
    others = np.flatnonzero(minute > cut)
    before = gnn.score_gnn(model, gnn.make_graph(sender, receiver, minute, traits, "cpu"), scored)
    rng = np.random.default_rng(9)
    new_sender, new_receiver, new_traits = sender.copy(), receiver.copy(), traits.copy()
    new_sender[others] = rng.integers(1, 15, len(others))
    new_receiver[others] = rng.integers(1, 15, len(others))
    new_traits[others] = rng.random((len(others), traits.shape[1]))
    changed = gnn.make_graph(new_sender, new_receiver, minute, new_traits, "cpu")
    np.testing.assert_allclose(gnn.score_gnn(model, changed, scored), before, atol=1e-5)
    kept = gnn.make_graph(sender[scored], receiver[scored], minute[scored], traits[scored], "cpu")
    np.testing.assert_allclose(gnn.score_gnn(model, kept, scored), before, atol=1e-5)


def test_payments_in_the_same_minute_are_ignored() -> None:
    sender, receiver = np.array([1, 1, 1]), np.array([2, 3, 4])
    minute = np.array([5, 9, 9])
    graph = gnn.make_graph(sender, receiver, minute, np.zeros((3, 11), np.float32), "cpu")
    other, _, mask, _ = gnn.latest_events(graph, torch.tensor([1]), torch.tensor([9]), 5)
    assert other[mask].tolist() == [2]


def test_it_can_learn_a_simple_pattern(payments: tuple[np.ndarray, ...]) -> None:
    sender, receiver, minute, traits = payments
    y = (traits[:, 0] > 0.8).astype(np.int8)
    graph = gnn.make_graph(sender, receiver, minute, traits, "cpu")
    rows = np.arange(COUNT)
    _, log = gnn.train_gnn(graph, y, rows[:450], rows[450:], epochs=8, batch=64)
    assert max(entry["day_7_pr_auc"] for entry in log) > 0.8


def test_partners_are_counted_as_people_not_payments() -> None:
    """Five payments from one account must not look like one payment from each of five."""
    torch.manual_seed(1)
    layer = gnn.ByPartner(4).eval()
    events, mask = torch.ones(2, 5, 4), torch.ones(2, 5, dtype=torch.bool)
    partner = torch.tensor([[7, 7, 7, 7, 7], [1, 2, 3, 4, 5]])
    with torch.no_grad():
        one, five = layer(events, partner, mask)
        assert not torch.allclose(one, five, atol=1e-3)
        order = torch.tensor([3, 0, 4, 1, 2])
        torch.testing.assert_close(layer(events, partner[:, order], mask)[1], five)


def test_best_threshold_gives_the_highest_f1() -> None:
    from ml.papers import best_threshold

    y = np.array([1, 0, 1, 0, 0, 1])
    score = np.array([0.9, 0.8, 0.7, 0.4, 0.3, 0.1])
    assert best_threshold(y, score) == 0.7
